"""Comprehensive automated test suite for the ORBIT-X real-time platform.

Uses isolated `tmp_path` directories exclusively — never modifies existing datasets.
"""

from __future__ import annotations

import asyncio
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from starlette.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from orbitx_platform.alerts.manager import AlertManager  # noqa: E402
from orbitx_platform.api.server import create_app  # noqa: E402
from orbitx_platform.config import AlertThresholds, OrbitXSettings, RecoveryPolicy  # noqa: E402
from orbitx_platform.data_engineering.streaming_processor import StreamingTelemetryProcessor  # noqa: E402
from orbitx_platform.engine import OrbitXPlatform  # noqa: E402
from orbitx_platform.event_bus.broker import BusEnvelope, InMemoryEventStream  # noqa: E402
from orbitx_platform.microservices.simulator import MicroservicesCluster  # noqa: E402
from orbitx_platform.models import IncidentRecord, RCAInputPayload, TelemetryEvent  # noqa: E402
from orbitx_platform.rca.adapter import MockHeuristicRCAAdapter  # noqa: E402
from orbitx_platform.recovery.engine import SelfHealingEngine  # noqa: E402
from orbitx_platform.recovery.verifier import RecoveryVerifier  # noqa: E402
from orbitx_platform.telemetry.otel_collector import OpenTelemetryCollector  # noqa: E402


def _make_event(modality: str, payload: dict, event_id: str, ts: str | None = None) -> TelemetryEvent:
    now = ts or datetime.now(timezone.utc).isoformat()
    return TelemetryEvent(
        event_id=event_id,
        modality=modality,
        timestamp=now,
        ingested_at_ns=time.perf_counter_ns(),
        source_type="synthetic",
        payload=payload,
        trace_id=payload.get("trace_id"),
    )


def test_otel_collector_emits_real_w3c_spans_and_logs() -> None:
    captured: list[TelemetryEvent] = []
    cluster = MicroservicesCluster(seed=1)
    collector = OpenTelemetryCollector(emit_callback=captured.append)
    flow = cluster.simulate_request_flow(flow_type="checkout", inject_alias=False)
    trace_id = collector.emit_trace_flow(flow)
    collector.shutdown()

    assert len(trace_id) == 32
    spans = [e for e in captured if e.modality == "trace"]
    logs = [e for e in captured if e.modality == "log"]
    assert len(spans) == len(flow["steps"])
    assert len(logs) == len(flow["steps"])
    assert all(s.trace_id == trace_id for s in spans)
    root = [s for s in spans if s.payload["parent_span_id"] is None]
    assert len(root) == 1
    assert all(s.payload["parent_span_id"] is not None for s in spans if s is not root[0])


def test_streaming_de_validation_timestamps_aliases_duplicates_and_ooo() -> None:
    de = StreamingTelemetryProcessor()
    t2 = datetime(2027, 1, 1, 12, 0, 10, tzinfo=timezone.utc).isoformat()
    t1 = datetime(2027, 1, 1, 12, 0, 5, tzinfo=timezone.utc).isoformat()

    # Valid alias-normalized log
    r1 = de.process_event(_make_event("log", {"timestamp": t2, "service_name": "Payment-Service", "severity": "ERROR", "message": "boom", "trace_id": "abc123"}, "e1", t2))
    assert r1["accepted"] is True
    assert r1["record"]["service_name"] == "payment"
    assert r1["record"]["service_alias_applied"] is True

    # Exact duplicate log quarantined
    r2 = de.process_event(_make_event("log", {"timestamp": t2, "service_name": "payment", "severity": "ERROR", "message": "boom", "trace_id": "abc123"}, "e2", t2))
    assert r2["quarantined"] is True
    assert r2["reason"] == "exact_duplicate"

    # Out-of-order valid log
    r3 = de.process_event(_make_event("log", {"timestamp": t1, "service_name": "payment", "severity": "INFO", "message": "earlier", "trace_id": "abc123"}, "e3", t1))
    assert r3["accepted"] is True
    assert r3["record"]["out_of_order"] is True

    # Malformed timestamp & blank message quarantined
    r4 = de.process_event(_make_event("log", {"timestamp": "bad-ts", "service_name": "auth", "severity": "WARN", "message": ""}, "e4", "bad-ts"))
    assert r4["quarantined"] is True
    assert "invalid_timestamp" in r4["reason"]

    # Out-of-range metric quarantined
    r5 = de.process_event(_make_event("metric", {"timestamp": t2, "service_name": "auth", "cpu_usage": 150.0, "memory_usage": 40.0, "request_count": 2, "error_rate": 0.1, "response_latency_ms": 20.0}, "e5", t2))
    assert r5["quarantined"] is True

    stats = de.get_stats()
    assert stats["reconciled"] is True
    assert stats["valid_records"] == 2
    assert stats["quarantined_records"] == 3
    assert stats["duplicates_quarantined"] == 1
    assert stats["service_aliases_normalized"] == 1
    assert stats["out_of_order_events"] == 1


def test_streaming_de_cross_service_correlation_and_unexpected_edge() -> None:
    de = StreamingTelemetryProcessor()
    ts = datetime(2027, 1, 1, 12, 0, 10, tzinfo=timezone.utc).isoformat()
    de.process_event(_make_event("log", {"timestamp": ts, "service_name": "frontend", "severity": "WARN", "message": "direct db call", "trace_id": "t_edge"}, "l1", ts))
    de.process_event(_make_event("trace", {"trace_id": "t_edge", "span_id": "s1", "parent_span_id": None, "service_name": "frontend", "operation_name": "GET /debug", "start_timestamp": ts, "duration_ms": 12.0, "status": "OK"}, "tr1", ts))
    de.process_event(_make_event("trace", {"trace_id": "t_edge", "span_id": "s2", "parent_span_id": "s1", "service_name": "database", "operation_name": "SELECT user_record", "start_timestamp": ts, "duration_ms": 6.0, "status": "OK"}, "tr2", ts))

    stats = de.get_stats()
    assert stats["exact_log_trace_matches"] == 1
    assert stats["unexpected_edges_detected"] == 1
    assert de.unexpected_edges[-1]["caller_service"] == "frontend"
    assert de.unexpected_edges[-1]["callee_service"] == "database"


def test_event_bus_dedup_ooo_backpressure_retries_and_dlq() -> None:
    async def _run() -> None:
        bus = InMemoryEventStream(buffer_capacity=3, backpressure_policy="drop_oldest", reorder_window_ms=100, max_retries=2)
        seen: list[str] = []
        attempts_by_id: dict[str, int] = {}

        async def flaky_handler(env: BusEnvelope) -> None:
            attempts_by_id[env.event_id] = attempts_by_id.get(env.event_id, 0) + 1
            if env.event_id == "always_fail":
                raise RuntimeError("boom")
            if env.event_id == "flaky_once" and attempts_by_id[env.event_id] == 1:
                raise RuntimeError("transient")
            seen.append(env.event_id)

        bus.subscribe("t", flaky_handler)
        t_later = (datetime.now(timezone.utc) + timedelta(seconds=5)).isoformat()
        t_early = datetime.now(timezone.utc).isoformat()

        assert (await bus.publish("t", "ok1", {}, t_later))["accepted"] is True
        # Duplicate rejected
        assert (await bus.publish("t", "ok1", {}, t_later))["accepted"] is False
        # Out-of-order buffered
        ooo = await bus.publish("t", "ooo1", {}, t_early)
        assert ooo["reordered"] is True
        await bus.publish("t", "flaky_once", {}, t_later)
        await bus.publish("t", "always_fail", {}, t_later)
        await bus.flush()

        s = bus.stats()
        assert s["duplicates_dropped"] == 1
        assert s["out_of_order_buffered"] == 1
        assert s["retries_total"] >= 3  # 1 retry for flaky_once + 2 for always_fail
        assert s["dlq_total"] == 1
        assert "flaky_once" in seen
        assert "ooo1" in seen

    asyncio.run(_run())


def test_alert_manager_deduplicates_active_incidents() -> None:
    async def _run() -> None:
        mgr = AlertManager()
        sig = {"service_name": "payment", "severity": "critical", "fingerprint": "payment:payment_unavailable", "reason": "health_check_failure", "scenario_name": "payment_unavailable"}
        inc1, alt1, new1 = await mgr.register_incident_or_dedup(sig, [], [], [], 1.2)
        inc2, alt2, new2 = await mgr.register_incident_or_dedup(sig, [], [], [], 1.4)
        assert new1 is True and alt1 is not None
        assert new2 is False and alt2 is None
        assert inc1.incident_id == inc2.incident_id
        assert inc1.deduped_suppressed_count == 1
        assert mgr.stats()["total_alerts"] == 1

    asyncio.run(_run())


def test_mock_rca_adapter_is_honestly_labelled() -> None:
    async def _run() -> None:
        adapter = MockHeuristicRCAAdapter()
        payload = RCAInputPayload(
            incident_id="INC-TEST",
            trigger_service="frontend",
            trigger_reason="error_rate_critical",
            detected_at=datetime.now(timezone.utc).isoformat(),
            correlated_windows=[],
            recent_error_logs=[],
            recent_error_traces=[],
            unexpected_edges=[],
            service_metrics_snapshot={
                "frontend": {"health_check_ok": True, "error_rate": 0.4, "response_latency_ms": 520.0, "cpu_usage": 30.0},
                "payment": {"health_check_ok": False, "error_rate": 0.95, "response_latency_ms": 510.0, "cpu_usage": 85.0},
            },
            dependency_edges=[["frontend", "order"], ["order", "payment"]],
        )
        res = await adapter.analyze(payload)
        assert res.is_mock is True
        assert res.model_type == "mock_heuristic_adapter"
        assert res.confidence_score is None
        assert res.affected_service == "payment"
        assert "MOCK" in res.disclaimer
        assert res.recommended_recovery_action == "route_traffic_to_healthy_replica"

    asyncio.run(_run())


def test_recovery_safety_allowlist_dry_run_idempotency_and_payment_guard(tmp_path: Path) -> None:
    async def _run() -> None:
        cluster = MicroservicesCluster(seed=10)
        # Verify payment idempotency prevents duplicate charges
        p1 = cluster.process_payment_idempotent("idem-key-1", 4900)
        p2 = cluster.process_payment_idempotent("idem-key-1", 4900)
        assert p1["payment_id"] == p2["payment_id"]
        assert p2["deduplicated"] is True
        assert cluster.payment_ledger_integrity()["duplicate_transactions_created"] == 0

        engine = SelfHealingEngine(cluster, audit_log_path=tmp_path / "audit.jsonl")
        policy = RecoveryPolicy(dry_run_mode=True, cooldown_seconds=0.0, verification_interval_seconds=0.05)
        thresholds = AlertThresholds()

        cluster.inject_fault("payment_unavailable")
        inc = IncidentRecord(
            incident_id="INC-SAFE-1",
            fingerprint="payment:payment_unavailable",
            title="Payment down",
            severity="critical",
            status="detected",
            affected_service="payment",
            trigger_reason="health_check_failure",
            scenario_name="payment_unavailable",
        )

        # 1. Disallowed action blocked by allowlist
        bad_act = engine.plan_action(inc, "shell_exec_rm_rf", "bad", policy, override_dry_run=False)
        await engine.execute_action(bad_act, inc, thresholds, policy)
        assert bad_act.execution_status == "blocked"
        assert inc.status == "requires_human_intervention"

        # 2. Dry-run mode does NOT alter unhealthy service state
        dry_act = engine.plan_action(inc, "route_traffic_to_healthy_replica", "shift traffic", policy)
        await engine.execute_action(dry_act, inc, thresholds, policy)
        assert dry_act.execution_status == "dry_run_simulated"
        assert cluster.check_health("payment")["healthy"] is False

        # 3. Actual simulated execution succeeds + verifies + enforces idempotency
        real_act = engine.plan_action(inc, "route_traffic_to_healthy_replica", "shift traffic", policy, override_dry_run=False)
        await engine.execute_action(real_act, inc, thresholds, policy)
        assert real_act.execution_status == "succeeded"
        assert real_act.verification_status == "passed"
        assert inc.status == "recovered"

        # Repeating same action key is skipped by idempotency guard
        dup_act = engine.plan_action(inc, "route_traffic_to_healthy_replica", "dup", policy, override_dry_run=False)
        await engine.execute_action(dup_act, inc, thresholds, policy)
        assert dup_act.execution_status == "skipped_duplicate"

    asyncio.run(_run())


def test_verification_fails_when_fault_remains_active() -> None:
    async def _run() -> None:
        cluster = MicroservicesCluster(seed=5)
        cluster.inject_fault("payment_unavailable")
        verifier = RecoveryVerifier()
        res = await verifier.verify(
            cluster=cluster,
            service_name="payment",
            original_fault="payment_unavailable",
            thresholds=AlertThresholds(),
            policy=RecoveryPolicy(verification_probes=2, verification_interval_seconds=0.05),
        )
        assert res["passed"] is False
        assert res["post_health_ok"] is False

    asyncio.run(_run())


def test_end_to_end_payment_failure_and_normal_operation(tmp_path: Path) -> None:
    async def _run() -> None:
        settings = OrbitXSettings()
        settings.recovery.cooldown_seconds = 0.0
        settings.recovery.verification_interval_seconds = 0.05
        platform = OrbitXPlatform(settings=settings, runtime_dir=tmp_path)

        # Normal operation creates zero incidents
        normal = await platform.run_scenario("normal_operation", execute_recovery=False)
        assert normal["incidents_created"] == 0

        # End-to-end Payment Service Failure -> RCA -> Alert -> Failover -> Verify -> Recovered
        pay = await platform.run_scenario("payment_unavailable", execute_recovery=True, inject_defects=True)
        assert pay["incidents_created"] >= 1
        assert pay["payment_ledger"]["duplicate_transactions_created"] == 0
        inc_id = pay["incident_ids"][0]
        inc = platform.alert_manager.incidents[inc_id]
        assert inc.status == "recovered"
        assert inc.rca_result is not None and inc.rca_result.is_mock is True
        assert inc.recovery_action is not None and inc.recovery_action.verification_status == "passed"
        assert inc.timings.detection_to_alert_ms is not None
        assert inc.timings.recovery_execution_ms is not None
        assert inc.timings.verification_duration_ms is not None
        assert platform.de_processor.get_stats()["reconciled"] is True
        assert platform.de_processor.get_stats()["quarantined_records"] >= 1

        # Verify model-ready snapshot file was exported to isolated tmp_path
        snap_file = tmp_path / "model_ready_snapshots" / f"{inc_id}_model_ready.json"
        assert snap_file.exists()
        platform.collector.shutdown()

    asyncio.run(_run())


def test_rest_api_endpoints_and_settings_hard_safety_lock(tmp_path: Path) -> None:
    settings = OrbitXSettings()
    settings.recovery.cooldown_seconds = 0.0
    settings.recovery.verification_interval_seconds = 0.05
    platform = OrbitXPlatform(settings=settings, runtime_dir=tmp_path)
    app = create_app(platform=platform, start_background=False)

    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        assert client.get("/api/health").json()["status"] == "ok"
        assert client.get("/api/overview").json()["healthy_services"] == 6
        assert len(client.get("/api/architecture").json()["nodes"]) == 7

        # Attempt to flip hard safety lock via API — must be rejected/forced False
        cfg = client.get("/api/settings").json()
        cfg["recovery"]["allow_payment_blind_retry"] = True
        put = client.put("/api/settings", json=cfg)
        assert put.status_code == 200
        assert put.json()["settings"]["recovery"]["allow_payment_blind_retry"] is False

        # Trigger scenario via REST API
        scn = client.post("/api/scenarios/run", json={"scenario": "payment_unavailable", "execute_recovery": True})
        assert scn.status_code == 200
        assert scn.json()["result"]["incidents_created"] >= 1

        incs = client.get("/api/incidents").json()["incidents"]
        assert len(incs) >= 1
        assert client.get(f"/api/incidents/{incs[0]['incident_id']}").status_code == 200
        assert len(client.get("/api/alerts").json()["alerts"]) >= 1
        assert len(client.get("/api/recovery").json()["audit_log"]) >= 1
        assert client.get("/api/telemetry").json()["de_stats"]["reconciled"] is True
        assert client.get("/api/performance").status_code == 200

    platform.collector.shutdown()


def test_runtime_metrics_no_fake_overrides_and_all_six_verification_scenarios(tmp_path: Path) -> None:
    async def _run() -> None:
        settings = OrbitXSettings()
        settings.recovery.cooldown_seconds = 0.0
        settings.recovery.verification_interval_seconds = 0.02
        platform = OrbitXPlatform(settings=settings, runtime_dir=tmp_path)

        # Before any requests, latency and error_rate MUST be None (N/A), never hardcoded baselines
        pre_snaps = platform.cluster.get_snapshots()
        assert all(s.cpu_usage is None and s.memory_usage is None for s in pre_snaps)
        assert all(s.avg_latency_ms is None and s.error_rate is None for s in pre_snaps)

        # Real psutil process metrics MUST be present
        pt = platform.cluster.get_runtime_process_metrics()
        assert pt["source"] == "psutil_runtime"
        assert pt["process_memory_rss_mb"] > 0
        assert pt["per_service_os_metrics_available"] is False

        # Health check updates all 8 components
        hc = platform.run_system_health_check()
        assert len(hc["components"]) == 8
        assert len(hc["pipeline_stages"]) == 7
        assert all(c["status"] == "running" and c["connected"] is True for c in hc["components"])

        # Run all 6 end-to-end scenarios and verify every report is persisted with deltas
        for scn in (
            "normal_operation",
            "payment_unavailable",
            "high_latency",
            "database_connection_failure",
            "elevated_error_rate",
            "health_check_failure",
        ):
            rep = await platform.run_scenario(scn, execute_recovery=True, inject_defects=True)
            assert rep["test_id"].startswith("TST-")
            assert rep["events_received"] > 0
            assert rep["events_processed"] > 0
            assert rep["payment_duplicates_created"] == 0
            assert rep["status"] == "PASSED", f"Scenario {scn} failed: {rep['failure_reason']}"
            assert (tmp_path / "verification_reports" / f"{rep['test_id']}.json").exists()

        platform.collector.shutdown()

    asyncio.run(_run())


def test_forensic_fixes_evidence_rca_replica_isolation_and_idempotency(tmp_path: Path) -> None:
    """Verifies all 3 forensic audit fixes from INC-0021-245B39."""
    async def _run() -> None:
        # --- Test A: RCA must NOT claim HTTP 503 when only health-check failure exists ---
        adapter = MockHeuristicRCAAdapter()
        hc_only_payload = RCAInputPayload(
            incident_id="INC-HC-ONLY",
            trigger_service="payment",
            trigger_reason="health_check_failure",
            detected_at=datetime.now(timezone.utc).isoformat(),
            correlated_windows=[],
            recent_error_logs=[],
            recent_error_traces=[],
            unexpected_edges=[],
            service_metrics_snapshot={
                "payment": {"health_check_ok": False, "error_rate": None, "response_latency_ms": None, "active_fault": "payment_unavailable"},
            },
            dependency_edges=[["frontend", "order"], ["order", "payment"]],
        )
        hc_res = await adapter.analyze(hc_only_payload)
        assert hc_res.is_mock is True
        assert "503" not in hc_res.suspected_root_cause
        assert "health-check failure only" in hc_res.suspected_root_cause
        assert "no HTTP error logs or error traces" in hc_res.suspected_root_cause
        assert "Observed (health_check_probe)" in hc_res.suspected_root_cause

        # --- Test B: Payment failure scenario generates real failure logs/traces, isolates payment-1, and separates idempotency ---
        settings = OrbitXSettings()
        settings.recovery.cooldown_seconds = 0.0
        settings.recovery.verification_interval_seconds = 0.02
        platform = OrbitXPlatform(settings=settings, runtime_dir=tmp_path)

        # Seed prior session-wide payment transactions BEFORE the test run
        platform.cluster.process_payment_idempotent("prior-session-tx-1", 1000)
        platform.cluster.process_payment_idempotent("prior-session-tx-2", 1000)
        assert platform.cluster.payment_ledger_integrity()["unique_payments_authorized"] == 2

        rep = await platform.run_scenario("payment_unavailable", execute_recovery=True, inject_defects=True)
        assert rep["status"] == "PASSED"
        assert rep["incidents_created"] >= 1

        inc = platform.alert_manager.incidents[rep["incident_ids"][0]]
        # 1. Actual checkout failure telemetry captured on payment
        assert len(inc.evidence_logs) > 0, "Expected actual payment ERROR logs"
        assert len(inc.evidence_traces) > 0, "Expected actual payment ERROR trace spans"
        assert any("503" in lg["message"] for lg in inc.evidence_logs)
        # 2. Exact log <-> trace correlation preserved
        log_tids = {lg["trace_id"] for lg in inc.evidence_logs if lg.get("trace_id")}
        trace_tids = {tr["trace_id"] for tr in inc.evidence_traces if tr.get("trace_id")}
        assert len(log_tids & trace_tids) > 0
        assert rep["correlated_events"] > 0
        # 3. RCA explicitly cites observed 503 error logs/traces & distinguishes observed vs inferred
        assert inc.rca_result is not None and inc.rca_result.is_mock is True
        assert "503" in inc.rca_result.suspected_root_cause
        assert "Observed (" in inc.rca_result.suspected_root_cause
        assert "Inferred:" in inc.rca_result.suspected_root_cause
        assert any(e.modality == "log" for e in inc.rca_result.supporting_evidence)
        assert any(e.modality == "trace" for e in inc.rca_result.supporting_evidence)
        # 4. Recovery routed traffic to healthy replica & kept original payment-1 isolated
        pay_reps = {r.replica_id: r for r in platform.cluster.services["payment"].replicas}
        assert pay_reps["payment-1"].healthy is False
        assert pay_reps["payment-1"].receiving_traffic is False
        assert pay_reps["payment-2"].healthy is True
        assert pay_reps["payment-2"].receiving_traffic is True
        # 5. All 5 post-recovery verification checks passed
        assert inc.recovery_action is not None
        assert len(inc.recovery_action.verification_checks) == 5
        assert all(c.passed for c in inc.recovery_action.verification_checks)
        # 6. Payment idempotency counters cleanly separated (incident vs test vs session)
        pm = inc.recovery_action.payment_metrics
        assert pm is not None
        assert pm["current_incident_authorized_transactions"] == 3  # 3 verification checkout probes
        assert pm["current_incident_duplicate_transactions"] == 0
        assert pm["session_authorized_transactions"] > pm["current_incident_authorized_transactions"]
        assert rep["payment_metrics"]["session_authorized_transactions"] == pm["session_authorized_transactions"]
        assert rep["payment_metrics"]["test_authorized_transactions"] < rep["payment_metrics"]["session_authorized_transactions"]
        assert rep["payment_metrics"]["test_duplicate_transactions"] == 0
        assert rep["payment_metrics"]["session_duplicate_transactions"] == 0
        idemp_check = next(c for c in inc.recovery_action.verification_checks if c.check_name == "payment_idempotency_integrity")
        assert "Incident:" in idemp_check.detail and "Session:" in idemp_check.detail

        platform.collector.shutdown()

    asyncio.run(_run())


def test_metric_origin_separation_and_multi_tenant_schema_readiness() -> None:
    cluster = MicroservicesCluster(seed=1)
    pt = cluster.get_runtime_process_metrics()
    assert pt["orbitx_host_metrics"]["label"] == "ORBIT-X Host Metrics"
    assert pt["orbitx_host_metrics"]["metric_scope"] == "orbitx_host"
    assert pt["orbitx_process_metrics"]["label"] == "ORBIT-X Process Metrics"
    assert pt["orbitx_process_metrics"]["metric_scope"] == "orbitx_process"
    cust = pt["customer_infrastructure_metrics"]
    assert cust["metric_scope"] == "customer_infrastructure"
    assert cust["connected"] is False
    assert cust["tenants"] == {}
    assert cust["registered_tenants"] == []

    snaps = cluster.get_snapshots()
    assert all(s.metric_scope == "simulated_service" for s in snaps)
    assert all(s.tenant_id == "simulation-local" and s.resource_id == f"sim-{s.service_name}" for s in snaps)
    assert all(s.cpu_usage is None and s.memory_usage is None for s in snaps)

    # Multi-tenant telemetry event preserves tenant_id, resource_id, and customer metric_scope through DE
    de = StreamingTelemetryProcessor()
    ts = datetime(2027, 1, 1, 12, 0, 10, tzinfo=timezone.utc).isoformat()
    ev = TelemetryEvent(
        event_id="cust_met_1",
        modality="metric",
        timestamp=ts,
        ingested_at_ns=time.perf_counter_ns(),
        source_type="real",
        metric_scope="customer_infrastructure",
        tenant_id="acme-corp",
        resource_id="prod-eks-node-01",
        payload={
            "timestamp": ts,
            "service_name": "payment",
            "cpu_usage": 42.5,
            "memory_usage": 61.0,
            "request_count": 12,
            "error_rate": 0.0,
            "response_latency_ms": 18.4,
        },
    )
    res = de.process_event(ev)
    assert res["accepted"] is True
    assert res["record"]["tenant_id"] == "acme-corp"
    assert res["record"]["resource_id"] == "prod-eks-node-01"
    assert res["record"]["metric_scope"] == "customer_infrastructure"
