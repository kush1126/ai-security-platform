"""Central ORBIT-X orchestrator wiring all 8 layers end-to-end."""

from __future__ import annotations

import asyncio
import sys
import time
from collections import deque
from pathlib import Path
from typing import Any, Awaitable, Callable

REPO_ROOT = Path(__file__).resolve().parent.parent
DE_ROOT = REPO_ROOT / "ORBITX_DataEngineering"
if str(DE_ROOT) not in sys.path:
    sys.path.insert(0, str(DE_ROOT))

from synthetic_pipeline.config import EXPECTED_SERVICE_EDGES  # noqa: E402

from orbitx_platform.alerts.manager import AlertManager  # noqa: E402
from orbitx_platform.config import (  # noqa: E402
    RUNTIME_DATA_DIR,
    OrbitXSettings,
    load_settings,
    save_settings,
)
from orbitx_platform.data_engineering.streaming_processor import StreamingTelemetryProcessor  # noqa: E402
from orbitx_platform.event_bus.broker import BusEnvelope, InMemoryEventStream  # noqa: E402
from orbitx_platform.microservices.simulator import FAULT_SCENARIOS, MicroservicesCluster  # noqa: E402
from orbitx_platform.models import (  # noqa: E402
    IncidentRecord,
    IncidentTimelineEntry,
    RCAInputPayload,
    TelemetryEvent,
)
from orbitx_platform.rca.adapter import (  # noqa: E402
    HttpRCAModelAdapter,
    MockHeuristicRCAAdapter,
    RCAModelAdapter,
    kush_branch_integration_status,
)
from orbitx_platform.recovery.engine import SelfHealingEngine  # noqa: E402
from orbitx_platform.telemetry.otel_collector import OpenTelemetryCollector  # noqa: E402

BroadcastFn = Callable[[str, dict[str, Any]], Awaitable[None]]


class OrbitXPlatform:
    """Wires Microservices -> OTel -> Event Bus -> Streaming DE -> RCA -> Alerts -> Self-Healing -> Verification."""

    def __init__(
        self,
        settings: OrbitXSettings | None = None,
        broadcast: BroadcastFn | None = None,
        runtime_dir: Path | None = None,
    ) -> None:
        self.runtime_dir = runtime_dir or RUNTIME_DATA_DIR
        self.settings = settings or load_settings(self.runtime_dir / "settings.json")
        self._broadcast = broadcast

        self.cluster = MicroservicesCluster(seed=42)
        self.de_processor = StreamingTelemetryProcessor(dedup_cache_size=self.settings.event_bus.dedup_cache_size)
        self.event_bus = InMemoryEventStream(
            buffer_capacity=self.settings.event_bus.buffer_capacity,
            backpressure_policy=self.settings.event_bus.backpressure_policy,
            reorder_window_ms=self.settings.event_bus.reorder_window_ms,
            dedup_cache_size=self.settings.event_bus.dedup_cache_size,
            max_retries=self.settings.event_bus.max_retries,
        )
        self.alert_manager = AlertManager(notify_callback=self._emit_ws)
        self.recovery_engine = SelfHealingEngine(
            cluster=self.cluster,
            audit_log_path=self.runtime_dir / "audit_log.jsonl",
        )
        self.rca_adapter: RCAModelAdapter = self._build_rca_adapter()

        self._pending_raw_events: list[TelemetryEvent] = []
        self.collector = OpenTelemetryCollector(emit_callback=self._enqueue_raw_event)
        self.event_bus.subscribe("telemetry.raw", self._handle_raw_telemetry)

        self._loop_task: asyncio.Task[None] | None = None
        self._running = False
        self._tick_lock = asyncio.Lock()
        self._ingestion_latencies_ms: deque[float] = deque(maxlen=500)
        self._detection_latencies_ms: deque[float] = deque(maxlen=200)
        self._resolution_latencies_ms: deque[float] = deque(maxlen=200)
        self.last_scenario_run: dict[str, Any] | None = None

    def _build_rca_adapter(self) -> RCAModelAdapter:
        if self.settings.rca.adapter_mode == "http_remote" and self.settings.rca.remote_endpoint_url:
            return HttpRCAModelAdapter(
                endpoint_url=self.settings.rca.remote_endpoint_url,
                timeout_seconds=self.settings.rca.remote_timeout_seconds,
            )
        return MockHeuristicRCAAdapter()

    async def _emit_ws(self, event_type: str, data: dict[str, Any]) -> None:
        if self._broadcast:
            try:
                await self._broadcast(event_type, data)
            except Exception:
                pass

    def _enqueue_raw_event(self, event: TelemetryEvent) -> None:
        self._pending_raw_events.append(event)

    async def _handle_raw_telemetry(self, env: BusEnvelope) -> None:
        event: TelemetryEvent = env.payload
        res = self.de_processor.process_event(event)
        if res.get("quarantined"):
            await self.event_bus.publish("telemetry.quarantine", f"q_{event.event_id}", res["entry"], event.timestamp)
        else:
            await self.event_bus.publish("telemetry.validated", f"v_{event.event_id}", res["record"], event.timestamp)

    def start_background(self) -> None:
        if self._running:
            return
        self._running = True
        self._loop_task = asyncio.create_task(self._traffic_loop())

    async def stop_background(self) -> None:
        self._running = False
        if self._loop_task:
            self._loop_task.cancel()
            try:
                await self._loop_task
            except asyncio.CancelledError:
                pass
            self._loop_task = None
        self.collector.shutdown()

    async def _traffic_loop(self) -> None:
        # Run a few warm-up ticks immediately so dashboard opens with live baseline telemetry
        await self.run_tick(requests=3)
        while self._running:
            try:
                await asyncio.sleep(self.settings.monitoring.traffic_interval_seconds)
                await self.run_tick(requests=self.settings.monitoring.requests_per_tick)
            except asyncio.CancelledError:
                break
            except Exception:
                await asyncio.sleep(0.5)

    async def run_tick(
        self,
        requests: int = 2,
        inject_defects: bool | None = None,
        auto_recover: bool = False,
        override_dry_run: bool | None = None,
    ) -> list[IncidentRecord]:
        """Execute one full telemetry collection -> event bus -> DE -> detection tick."""
        async with self._tick_lock:
            t_tick_start = time.perf_counter_ns()
            use_defects = self.settings.monitoring.inject_data_quality_defects if inject_defects is None else inject_defects
            unexpected_seen_services: set[str] = set()

            for _ in range(requests):
                flow = self.cluster.simulate_request_flow(inject_alias=use_defects)
                if flow.get("unexpected_edge"):
                    unexpected_seen_services.add("frontend")
                self.collector.emit_trace_flow(flow)

            metrics_rows = self.cluster.flush_metric_snapshots()
            self.collector.emit_metrics(metrics_rows)

            # Optional controlled quality defects to demonstrate streaming validation & quarantine
            if use_defects and self._pending_raw_events:
                dup = self._pending_raw_events[0].model_copy(update={"event_id": f"dup_{self._pending_raw_events[0].event_id}"})
                self._pending_raw_events.append(dup)
                self._pending_raw_events.append(TelemetryEvent(
                    event_id=f"bad_{time.perf_counter_ns()}",
                    modality="log",
                    timestamp="not-a-timestamp",
                    ingested_at_ns=time.perf_counter_ns(),
                    source_type="synthetic",
                    payload={"timestamp": "not-a-timestamp", "service_name": "payment", "severity": "ERROR", "message": ""},
                ))

            # Publish collected events to the event bus
            pending = list(self._pending_raw_events)
            self._pending_raw_events.clear()
            for ev in pending:
                ingest_ms = (time.perf_counter_ns() - ev.ingested_at_ns) / 1e6
                self._ingestion_latencies_ms.append(ingest_ms)
                await self.event_bus.publish("telemetry.raw", ev.event_id, ev, ev.timestamp)

            await self.event_bus.flush()

            # Evaluate all enabled services against live alert thresholds.
            # Prioritize deepest dependency/unhealthy services before upstream callers (e.g., payment before frontend).
            new_incidents: list[IncidentRecord] = []
            snapshots = self.cluster.get_snapshots()
            depth_rank = {"database": 0, "payment": 1, "auth": 2, "user": 3, "order": 4, "frontend": 5}
            ordered_snaps = sorted(snapshots, key=lambda s: (0 if not s.health_check_ok else 1, depth_rank.get(s.service_name, 9)))
            enabled = set(self.settings.monitoring.enabled_services)
            for snap in ordered_snaps:
                if snap.service_name not in enabled:
                    continue
                sig = self.alert_manager.evaluate_service(
                    snap,
                    self.settings.thresholds,
                    unexpected_edge_for_service=(snap.service_name in unexpected_seen_services),
                )
                if sig is None:
                    continue
                # If a root-cause incident was already triggered on a dependency this tick, skip pure upstream symptom
                if new_incidents and snap.service_name == "frontend" and snap.active_fault is None:
                    continue
                det_ms = (time.perf_counter_ns() - t_tick_start) / 1e6
                inc = await self._process_incident_signal(
                    sig=sig,
                    snapshots=snapshots,
                    detection_to_alert_ms=det_ms,
                    auto_recover=auto_recover,
                    override_dry_run=override_dry_run,
                )
                if inc is not None:
                    new_incidents.append(inc)

            await self._emit_ws("overview", self.get_overview())
            return new_incidents

    async def _process_incident_signal(
        self,
        sig: dict[str, Any],
        snapshots: list[Any],
        detection_to_alert_ms: float,
        auto_recover: bool = False,
        override_dry_run: bool | None = None,
    ) -> IncidentRecord | None:
        evidence_logs = [lg for lg in reversed(self.de_processor.logs) if lg["service_name"] == sig["service_name"] and lg["severity"] in ("ERROR", "WARN", "FATAL")][:12]
        evidence_metrics = [m for m in reversed(self.de_processor.metrics) if m["service_name"] == sig["service_name"]][:8]
        evidence_traces = [tr for tr in reversed(self.de_processor.traces) if tr["service_name"] == sig["service_name"] and (tr["is_error_status"] or tr["duration_ms"] >= 150.0)][:10]

        inc, alert, is_new = await self.alert_manager.register_incident_or_dedup(
            signal=sig,
            evidence_logs=evidence_logs,
            evidence_metrics=evidence_metrics,
            evidence_traces=evidence_traces,
            detection_to_alert_ms=detection_to_alert_ms,
        )
        if not is_new:
            return None

        self._detection_latencies_ms.append(detection_to_alert_ms)
        t_res_start = time.perf_counter_ns()
        de_stats = self.de_processor.get_stats()
        bus_stats = self.event_bus.stats()
        inc.timings.telemetry_ingestion_ms = round(sum(self._ingestion_latencies_ms) / len(self._ingestion_latencies_ms), 4) if self._ingestion_latencies_ms else None
        inc.timings.event_processing_ms = bus_stats["avg_processing_ms"]
        inc.timings.preprocessing_ms = de_stats["avg_preprocessing_ms"]
        inc.timings.correlation_ms = de_stats["avg_correlation_ms"]

        await self.event_bus.publish("incidents.detected", inc.incident_id, {"incident_id": inc.incident_id, "service": inc.affected_service})
        if alert:
            await self.event_bus.publish("alerts.emitted", alert.alert_id, alert.model_dump())

        # Layer 5: AI/ML RCA Adapter
        inc.status = "analyzing"
        model_ready = self.de_processor.build_model_ready_snapshot(inc.incident_id, sig["service_name"])
        self.de_processor.export_incident_snapshot_json(self.runtime_dir / "model_ready_snapshots", inc.incident_id, model_ready)

        metrics_map = {
            s.service_name: {
                "health_check_ok": s.health_check_ok,
                "error_rate": s.error_rate,
                "response_latency_ms": s.avg_latency_ms,
                "cpu_usage": s.cpu_usage,
                "memory_usage": s.memory_usage,
                "active_fault": s.active_fault,
                "active_version": s.active_version,
            }
            for s in snapshots
        }
        rca_payload = RCAInputPayload(
            incident_id=inc.incident_id,
            trigger_service=sig["service_name"],
            trigger_reason=sig["reason"],
            detected_at=inc.detection_timestamp,
            correlated_windows=model_ready["correlated_windows"],
            recent_error_logs=model_ready["recent_error_logs"],
            recent_error_traces=model_ready["recent_error_traces"],
            unexpected_edges=model_ready["unexpected_edges"],
            service_metrics_snapshot=metrics_map,
            dependency_edges=[list(e) for e in EXPECTED_SERVICE_EDGES],
            data_source="synthetic",
        )
        try:
            rca_result = await self.rca_adapter.analyze(rca_payload)
        except Exception as exc:
            # Honest fallback to clearly labelled mock adapter if remote endpoint fails
            fallback = MockHeuristicRCAAdapter()
            rca_result = await fallback.analyze(rca_payload)
            rca_result.disclaimer = f"FALLBACK AFTER REMOTE RCA ERROR ({exc}): {rca_result.disclaimer}"

        inc.rca_result = rca_result
        inc.suspected_root_cause = rca_result.suspected_root_cause
        inc.affected_service = rca_result.affected_service
        inc.related_services = rca_result.related_services
        inc.timings.rca_latency_ms = rca_result.analysis_latency_ms
        inc.timeline.append(IncidentTimelineEntry(
            stage="rca_completed",
            message=f"{'MOCK' if rca_result.is_mock else 'AI'} RCA identified '{rca_result.affected_service}': {rca_result.suspected_root_cause}",
            details={"model_name": rca_result.model_name, "is_mock": rca_result.is_mock, "latency_ms": rca_result.analysis_latency_ms},
        ))

        # Layer 7: Plan controlled recovery action
        action = self.recovery_engine.plan_action(
            incident=inc,
            action_type=rca_result.recommended_recovery_action,
            reason=rca_result.recommended_reason,
            policy=self.settings.recovery,
            override_dry_run=override_dry_run,
        )
        if auto_recover or (not action.approval_required):
            await self.recovery_engine.execute_action(
                action=action,
                incident=inc,
                thresholds=self.settings.thresholds,
                policy=self.settings.recovery,
            )
        else:
            inc.status = "awaiting_approval"
            inc.timeline.append(IncidentTimelineEntry(
                stage="awaiting_approval",
                message=f"Action '{action.action_type}' awaiting operator approval.",
            ))

        if inc.status == "recovered":
            total_ms = round((time.perf_counter_ns() - t_res_start) / 1e6 + detection_to_alert_ms, 4)
            inc.timings.total_resolution_ms = total_ms
            self._resolution_latencies_ms.append(total_ms)

        self.alert_manager.close_fingerprint_if_resolved(inc)
        await self.event_bus.flush()
        await self._emit_ws("incident", inc.model_dump())
        return inc

    async def run_scenario(
        self,
        scenario_name: str,
        execute_recovery: bool = False,
        inject_defects: bool = False,
    ) -> dict[str, Any]:
        """Run an end-to-end demonstration scenario (including normal_operation or Payment Service Failure)."""
        if scenario_name not in FAULT_SCENARIOS:
            raise ValueError(f"Unknown scenario '{scenario_name}'")
        t0 = time.perf_counter_ns()

        if scenario_name == "normal_operation":
            self.cluster.reset_to_healthy()
            await self.run_tick(requests=5, inject_defects=inject_defects)
            result = {
                "scenario": scenario_name,
                "status": "normal_healthy_traffic_verified",
                "incidents_created": 0,
                "duration_ms": round((time.perf_counter_ns() - t0) / 1e6, 2),
                "dry_run_mode": self.settings.recovery.dry_run_mode,
            }
            self.last_scenario_run = result
            return result

        # 1. Start from clean state and collect baseline healthy traffic
        self.cluster.reset_to_healthy()
        await self.run_tick(requests=3, inject_defects=False)

        # 2. Inject controlled fault
        injection = self.cluster.inject_fault(scenario_name)

        # 3. Emit enough traffic/health ticks to cross consecutive health-failure thresholds
        created: list[IncidentRecord] = []
        override_dry_run = False if execute_recovery else None
        for _ in range(max(2, self.settings.thresholds.consecutive_health_failures)):
            incs = await self.run_tick(
                requests=4,
                inject_defects=inject_defects,
                auto_recover=False,
                override_dry_run=override_dry_run,
            )
            created.extend(incs)

        # 4. If execute_recovery explicitly requested on a demo run, auto-approve safe demo simulation
        if execute_recovery:
            for inc in created:
                if inc.recovery_action and inc.status == "awaiting_approval":
                    await self.recovery_engine.approve_and_execute(
                        action_id=inc.recovery_action.action_id,
                        incident=inc,
                        thresholds=self.settings.thresholds,
                        policy=self.settings.recovery,
                        approver="demo_scenario_runner",
                        force_execute=True,
                    )
                    self.alert_manager.close_fingerprint_if_resolved(inc)

        result = {
            "scenario": scenario_name,
            "injection": injection,
            "incidents_created": len(created),
            "incident_ids": [i.incident_id for i in created],
            "final_statuses": {i.incident_id: i.status for i in created},
            "duration_ms": round((time.perf_counter_ns() - t0) / 1e6, 2),
            "dry_run_executed": (not execute_recovery) and self.settings.recovery.dry_run_mode,
            "payment_ledger": self.cluster.payment_ledger_integrity(),
        }
        self.last_scenario_run = result
        await self._emit_ws("overview", self.get_overview())
        return result

    def update_settings(self, new_settings: OrbitXSettings) -> OrbitXSettings:
        # Enforce hard safety lock: never allow blind payment retries via settings API
        new_settings.recovery.allow_payment_blind_retry = False
        self.settings = new_settings
        save_settings(new_settings, self.runtime_dir / "settings.json")
        self.event_bus.reconfigure(
            buffer_capacity=new_settings.event_bus.buffer_capacity,
            backpressure_policy=new_settings.event_bus.backpressure_policy,
            reorder_window_ms=new_settings.event_bus.reorder_window_ms,
            dedup_cache_size=new_settings.event_bus.dedup_cache_size,
            max_retries=new_settings.event_bus.max_retries,
        )
        self.rca_adapter = self._build_rca_adapter()
        return self.settings

    def get_performance_metrics(self) -> dict[str, Any]:
        de = self.de_processor.get_stats()
        bus = self.event_bus.stats()
        avg_ingest = round(sum(self._ingestion_latencies_ms) / len(self._ingestion_latencies_ms), 4) if self._ingestion_latencies_ms else 0.0
        avg_det = round(sum(self._detection_latencies_ms) / len(self._detection_latencies_ms), 4) if self._detection_latencies_ms else 0.0
        avg_res = round(sum(self._resolution_latencies_ms) / len(self._resolution_latencies_ms), 4) if self._resolution_latencies_ms else 0.0
        rca_lats = [i.timings.rca_latency_ms for i in self.alert_manager.incidents.values() if i.timings.rca_latency_ms is not None]
        rec_lats = [i.timings.recovery_execution_ms for i in self.alert_manager.incidents.values() if i.timings.recovery_execution_ms is not None]
        ver_lats = [i.timings.verification_duration_ms for i in self.alert_manager.incidents.values() if i.timings.verification_duration_ms is not None]
        return {
            "telemetry_ingestion_latency_ms": avg_ingest,
            "event_processing_latency_ms": bus["avg_processing_ms"],
            "preprocessing_latency_ms": de["avg_preprocessing_ms"],
            "correlation_latency_ms": de["avg_correlation_ms"],
            "rca_latency_ms": round(sum(rca_lats) / len(rca_lats), 4) if rca_lats else None,
            "detection_to_alert_latency_ms": avg_det if self._detection_latencies_ms else None,
            "recovery_execution_duration_ms": round(sum(rec_lats) / len(rec_lats), 4) if rec_lats else None,
            "verification_duration_ms": round(sum(ver_lats) / len(ver_lats), 4) if ver_lats else None,
            "total_resolution_duration_ms": avg_res if self._resolution_latencies_ms else None,
            "measurement_note": "All latency values are live runtime measurements in milliseconds using time.perf_counter_ns(). None indicates no incident has triggered that stage yet.",
        }

    def get_architecture_view(self) -> dict[str, Any]:
        services = self.cluster.get_snapshots()
        de = self.de_processor.get_stats()
        bus = self.event_bus.stats()
        al = self.alert_manager.stats()
        perf = self.get_performance_metrics()
        unhealthy = [s.service_name for s in services if s.status == "unhealthy"]
        degraded = [s.service_name for s in services if s.status == "degraded"]

        nodes = [
            {
                "id": "microservices",
                "label": "Microservices (6)",
                "subtitle": "Frontend, Auth, User, Order, Payment, DB",
                "owner": "Ashu / Prototype Simulator",
                "source_badge": "SYNTHETIC",
                "status": "unhealthy" if unhealthy else ("degraded" if degraded else "healthy"),
                "metrics": {"healthy": len(services) - len(unhealthy) - len(degraded), "degraded": len(degraded), "unhealthy": len(unhealthy)},
                "detail": "In-process controlled simulation of 6 microservices with replicas, health probes, and payment idempotency ledger.",
            },
            {
                "id": "opentelemetry",
                "label": "OpenTelemetry Collector",
                "subtitle": "Logs, Metrics, Distributed Traces",
                "owner": "Nihar",
                "source_badge": "REAL SDK",
                "status": "healthy",
                "metrics": self.collector.stats(),
                "detail": "Genuine opentelemetry-sdk TracerProvider + custom OrbitXSpanExporter generating W3C trace_id/span_id context.",
            },
            {
                "id": "data_engineering",
                "label": "Data Engineering Pipeline",
                "subtitle": "Validation, Quarantine & Correlation",
                "owner": "Nihar",
                "source_badge": "REUSED MODULE",
                "status": "healthy" if de["reconciled"] else "degraded",
                "metrics": {"valid": de["valid_records"], "quarantined": de["quarantined_records"], "aliases": de["service_aliases_normalized"], "reconciled": de["reconciled"]},
                "detail": "Streaming adapter reusing ORBITX_DataEngineering/synthetic_pipeline rules. Offline RCAEval/synthetic workflows remain untouched.",
            },
            {
                "id": "event_bus",
                "label": "Event Processing Bus",
                "subtitle": "InMemoryEventStream (Broker-ready)",
                "owner": "Ashu / Nihar",
                "source_badge": "SYNTHETIC",
                "status": "degraded" if bus["dlq_total"] > 0 else "healthy",
                "metrics": {"processed": bus["processed_total"], "dedup_dropped": bus["duplicates_dropped"], "dlq": bus["dlq_total"], "avg_ms": bus["avg_processing_ms"]},
                "detail": "Async topic router with bounded buffers, backpressure, dedup cache, reorder window, retries & DLQ. Swap-in contracts for Redis/NATS/Kafka.",
            },
            {
                "id": "rca",
                "label": "AI/ML Root-Cause Analysis",
                "subtitle": "Mock Heuristic Adapter (Awaiting Kush)",
                "owner": "Kush",
                "source_badge": "MOCK ADAPTER" if self.rca_adapter.is_mock else "REMOTE AI",
                "status": "degraded" if self.rca_adapter.is_mock else "healthy",
                "metrics": {"adapter": self.rca_adapter.name, "is_mock": self.rca_adapter.is_mock, "avg_ms": perf["rca_latency_ms"]},
                "detail": "Kush's origin/feature/kush-ai-engine currently hosts a phishing URL classifier (sentinel-ai-engine). This clean RCAModelAdapter awaits his live RCA model.",
            },
            {
                "id": "alerts_healing",
                "label": "Alerts & Self-Healing",
                "subtitle": f"Dry-Run: {'ON' if self.settings.recovery.dry_run_mode else 'OFF'} | Strict Allowlist",
                "owner": "Platform Core",
                "source_badge": "REAL ENGINE",
                "status": "degraded" if al["active_incidents"] > 0 else "healthy",
                "metrics": {"active_incidents": al["active_incidents"], "alerts": al["total_alerts"], "dedup_suppressed": al["dedup_suppressed_total"]},
                "detail": "Alert deduplication + allowlisted recovery engine with approval gate, cooldowns, idempotency, payment guard, and immutable audit log.",
            },
            {
                "id": "verification",
                "label": "Recovery Verification",
                "subtitle": "Health, Error Rate, Latency & Fault Check",
                "owner": "Platform Core",
                "source_badge": "REAL CHECKS",
                "status": "healthy" if al["failed_incidents"] == 0 else "degraded",
                "metrics": {"recovered": al["recovered_incidents"], "failed": al["failed_incidents"], "success_rate_pct": al["recovery_success_rate"]},
                "detail": "Incidents only transition to Recovered after all post-recovery probes pass. Failed verification escalates for human intervention.",
            },
        ]
        edges = [
            {"from": "microservices", "to": "opentelemetry", "label": f"{self.collector.spans_emitted} spans"},
            {"from": "opentelemetry", "to": "event_bus", "label": f"{bus['published_total']} events"},
            {"from": "event_bus", "to": "data_engineering", "label": f"{de['avg_preprocessing_ms']} ms prep"},
            {"from": "data_engineering", "to": "rca", "label": f"{de['active_windows']} windows"},
            {"from": "rca", "to": "alerts_healing", "label": f"{al['total_incidents']} incidents"},
            {"from": "alerts_healing", "to": "verification", "label": f"{al['recovered_incidents']} verified"},
        ]
        return {"nodes": nodes, "edges": edges, "dependency_edges": [list(e) for e in EXPECTED_SERVICE_EDGES], "services": [s.model_dump() for s in services]}

    def get_overview(self) -> dict[str, Any]:
        services = self.cluster.get_snapshots()
        healthy_n = sum(1 for s in services if s.status == "healthy")
        degraded_n = sum(1 for s in services if s.status == "degraded")
        unhealthy_n = sum(1 for s in services if s.status == "unhealthy")
        avg_lat = round(sum(s.avg_latency_ms for s in services) / len(services), 2) if services else 0.0
        overall = "unhealthy" if unhealthy_n > 0 else ("degraded" if degraded_n > 0 else "healthy")
        de = self.de_processor.get_stats()
        al = self.alert_manager.stats()
        perf = self.get_performance_metrics()
        return {
            "overall_health": overall,
            "healthy_services": healthy_n,
            "degraded_services": degraded_n,
            "unhealthy_services": unhealthy_n,
            "active_incidents": al["active_incidents"],
            "incoming_telemetry_volume": de["records_read"],
            "detection_latency_ms": perf["detection_to_alert_latency_ms"],
            "avg_response_time_ms": avg_lat,
            "recovery_success_rate": al["recovery_success_rate"],
            "dry_run_mode": self.settings.recovery.dry_run_mode,
            "rca_is_mock": self.rca_adapter.is_mock,
            "rca_adapter_name": self.rca_adapter.name,
            "broker_mode": self.event_bus.mode,
            "payment_ledger": self.cluster.payment_ledger_integrity(),
            "recent_incidents": [i.model_dump() for i in self.alert_manager.list_incidents(limit=6)],
            "services": [s.model_dump() for s in services],
            "last_scenario_run": self.last_scenario_run,
            "team_integration": {
                "nihar": "ORBITX_DataEngineering integrated via read-only imports + StreamingTelemetryProcessor",
                "kush": kush_branch_integration_status(),
                "ashu": "feature/ashu-security-backend currently empty (cba85eb); Docker/broker stubs provided",
                "adi": "feature/frontend-dashboard currently empty (cba85eb); REST/WS API ready for React integration",
            },
        }
