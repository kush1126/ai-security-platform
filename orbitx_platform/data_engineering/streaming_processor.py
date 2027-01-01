"""Layer 3: Continuous streaming adapter reusing Nihar's ORBITX_DataEngineering rules.

Does NOT rerun the offline pipeline repeatedly. Imports and reuses canonical constants,
validation/normalization helpers, and read-only RCAEval loader directly from
`ORBITX_DataEngineering/` without modifying offline workflows or datasets.
"""

from __future__ import annotations

import json
import sys
import time
from collections import OrderedDict, deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DE_ROOT = REPO_ROOT / "ORBITX_DataEngineering"
if str(DE_ROOT) not in sys.path:
    sys.path.insert(0, str(DE_ROOT))

from docker_integration.data_loader import OrbitXDataLoader  # noqa: E402
from synthetic_pipeline.config import (  # noqa: E402
    CANONICAL_SERVICES,
    EXPECTED_SERVICE_EDGES,
    VALID_SEVERITIES,
    VALID_TRACE_STATUSES,
)
from synthetic_pipeline.preprocessing import (  # noqa: E402
    _normalize_service,
    _parse_iso_utc,
)

from orbitx_platform.models import TelemetryEvent, utc_now_iso  # noqa: E402

NON_CAUSAL_NOTE = (
    "Streaming correlation associates co-occurring telemetry across logs, metrics, and traces "
    "and does not establish root cause. Root-cause reasoning belongs to the AI/ML RCA layer."
)


class _BoundedSeenSet:
    """Bounded LRU set for O(1) streaming deduplication."""

    def __init__(self, max_size: int = 10000) -> None:
        self._max_size = max_size
        self._items: OrderedDict[tuple[Any, ...], None] = OrderedDict()

    def seen_or_add(self, key: tuple[Any, ...]) -> bool:
        if key in self._items:
            self._items.move_to_end(key)
            return True
        self._items[key] = None
        if len(self._items) > self._max_size:
            self._items.popitem(last=False)
        return False


class StreamingTelemetryProcessor:
    """Continuous event-by-event ingestion, validation, normalization & correlation engine."""

    def __init__(
        self,
        dedup_cache_size: int = 10000,
        ring_buffer_size: int = 600,
        max_windows: int = 360,
    ) -> None:
        self._dedup = _BoundedSeenSet(max_size=dedup_cache_size)
        self._expected_edges = set(EXPECTED_SERVICE_EDGES)

        # Bounded live state for dashboard & RCA correlation windows
        self.logs: deque[dict[str, Any]] = deque(maxlen=ring_buffer_size)
        self.metrics: deque[dict[str, Any]] = deque(maxlen=ring_buffer_size)
        self.traces: deque[dict[str, Any]] = deque(maxlen=ring_buffer_size)
        self.quarantine: deque[dict[str, Any]] = deque(maxlen=300)
        self.unexpected_edges: deque[dict[str, Any]] = deque(maxlen=200)

        # Exact correlation indexes (bounded)
        self._span_to_service: OrderedDict[str, str] = OrderedDict()
        self._known_trace_ids: OrderedDict[str, None] = OrderedDict()
        self._trace_spans: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
        self._trace_logs: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()

        # Rolling 1-second correlated windows keyed by (second_iso, service_name)
        self._windows: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()
        self._max_windows = max_windows

        # Watermark timestamps for out-of-order detection
        self._high_watermark: dict[str, datetime] = {}

        # Reconciliation & latency stats
        self.stats: dict[str, Any] = {
            "records_read": 0,
            "valid_records": 0,
            "quarantined_records": 0,
            "duplicates_quarantined": 0,
            "malformed_records": 0,
            "invalid_timestamps": 0,
            "service_aliases_normalized": 0,
            "out_of_order_events": 0,
            "exact_log_trace_matches": 0,
            "unexpected_edges_detected": 0,
            "by_modality": {"log": 0, "metric": 0, "trace": 0},
        }
        self._prep_latencies_ms: deque[float] = deque(maxlen=500)
        self._corr_latencies_ms: deque[float] = deque(maxlen=500)

    def _remember_trace_id(self, trace_id: str) -> None:
        self._known_trace_ids[trace_id] = None
        self._known_trace_ids.move_to_end(trace_id)
        if len(self._known_trace_ids) > 2000:
            old_tid, _ = self._known_trace_ids.popitem(last=False)
            self._trace_spans.pop(old_tid, None)
            self._trace_logs.pop(old_tid, None)

    def _check_out_of_order(self, modality: str, ts: datetime) -> bool:
        prev = self._high_watermark.get(modality)
        if prev is None or ts >= prev:
            self._high_watermark[modality] = ts
            return False
        self.stats["out_of_order_events"] += 1
        return True

    def _get_or_create_window(self, second_iso: str, service_name: str) -> dict[str, Any]:
        key = (second_iso, service_name)
        if key not in self._windows:
            self._windows[key] = {
                "timestamp_second_utc": second_iso,
                "service_name": service_name,
                "cpu_usage": None,
                "memory_usage": None,
                "request_count": 0,
                "error_rate": None,
                "response_latency_ms": None,
                "log_count": 0,
                "log_error_count": 0,
                "log_warn_count": 0,
                "log_exact_trace_matches": 0,
                "trace_span_count": 0,
                "trace_error_span_count": 0,
                "trace_duration_sum_ms": 0.0,
                "trace_max_duration_ms": 0.0,
                "unexpected_outbound_calls": 0,
                "has_logs": False,
                "has_metrics": False,
                "has_traces": False,
                "modalities_present_count": 0,
                "correlation_method": "single_modality_only",
            }
            if len(self._windows) > self._max_windows:
                self._windows.popitem(last=False)
        else:
            self._windows.move_to_end(key)
        return self._windows[key]

    def _update_window_modality_meta(self, win: dict[str, Any]) -> None:
        count = int(win["has_logs"]) + int(win["has_metrics"]) + int(win["has_traces"])
        win["modalities_present_count"] = count
        if win["log_exact_trace_matches"] > 0:
            win["correlation_method"] = "exact_trace_id_and_time_window"
        elif count >= 2:
            win["correlation_method"] = "time_based_service_window"
        else:
            win["correlation_method"] = "single_modality_only"

    def _quarantine_record(self, event: TelemetryEvent, reason: str, raw_obj: Any) -> dict[str, Any]:
        self.stats["quarantined_records"] += 1
        entry = {
            "event_id": event.event_id,
            "modality": event.modality,
            "quarantined_at": utc_now_iso(),
            "reason": reason,
            "raw": raw_obj,
        }
        self.quarantine.append(entry)
        return {"accepted": False, "quarantined": True, "reason": reason, "entry": entry}

    def process_event(self, event: TelemetryEvent) -> dict[str, Any]:
        """Validate, normalize, deduplicate, and incrementally correlate one streaming event."""
        t0 = time.perf_counter_ns()
        self.stats["records_read"] += 1

        obj = event.payload
        if not isinstance(obj, dict):
            self.stats["malformed_records"] += 1
            return self._quarantine_record(event, "non_object_payload", obj)

        if event.modality == "log":
            res = self._process_log(event, obj)
        elif event.modality == "metric":
            res = self._process_metric(event, obj)
        elif event.modality == "trace":
            res = self._process_trace(event, obj)
        else:
            self.stats["malformed_records"] += 1
            res = self._quarantine_record(event, f"unsupported_modality:{event.modality}", obj)

        t_prep = time.perf_counter_ns()
        self._prep_latencies_ms.append((t_prep - t0) / 1e6)

        if res["accepted"]:
            t_corr_start = time.perf_counter_ns()
            self._correlate_record(event.modality, res["record"])
            self._corr_latencies_ms.append((time.perf_counter_ns() - t_corr_start) / 1e6)
            res["preprocessing_ms"] = round((t_prep - t0) / 1e6, 4)
            res["correlation_ms"] = round(self._corr_latencies_ms[-1], 4)
        return res

    def _process_log(self, event: TelemetryEvent, obj: dict[str, Any]) -> dict[str, Any]:
        reasons: list[str] = []
        raw_ts = obj.get("timestamp") or event.timestamp
        ts = _parse_iso_utc(raw_ts)
        if ts is None:
            self.stats["invalid_timestamps"] += 1
            reasons.append("invalid_timestamp")

        orig_svc = obj.get("service_name")
        svc, alias_applied, _ = _normalize_service(orig_svc)
        if svc is None:
            reasons.append("missing_service_name")

        raw_msg = obj.get("message")
        msg = str(raw_msg).strip() if raw_msg is not None else ""
        if not msg:
            reasons.append("missing_or_blank_message")

        raw_sev = obj.get("severity")
        sev = str(raw_sev).strip().upper() if raw_sev is not None and str(raw_sev).strip() else "UNKNOWN"
        if sev == "WARNING":
            sev = "WARN"
        if sev not in VALID_SEVERITIES:
            sev = "UNKNOWN"

        if reasons:
            if any(r.startswith("missing_") for r in reasons):
                self.stats["malformed_records"] += 1
            return self._quarantine_record(event, ";".join(reasons), obj)

        assert ts is not None and svc is not None
        trace_id = str(obj.get("trace_id")).strip() if obj.get("trace_id") not in (None, "") else None
        scenario_id = str(obj.get("scenario_id") or "live_stream").strip()
        incident_id = str(obj.get("incident_id")).strip() if obj.get("incident_id") not in (None, "") else None

        dedup_key = ("log", ts.isoformat(), svc, sev, msg, trace_id)
        if self._dedup.seen_or_add(dedup_key):
            self.stats["duplicates_quarantined"] += 1
            return self._quarantine_record(event, "exact_duplicate", obj)

        is_ooo = self._check_out_of_order("log", ts)
        if alias_applied:
            self.stats["service_aliases_normalized"] += 1

        record = {
            "event_id": event.event_id,
            "timestamp_utc": ts.isoformat(),
            "second_utc": ts.replace(microsecond=0).isoformat(),
            "service_name": svc,
            "original_service_name": str(orig_svc),
            "service_alias_applied": bool(alias_applied),
            "severity": sev,
            "message": msg,
            "trace_id": trace_id,
            "scenario_id": scenario_id,
            "incident_id": incident_id,
            "out_of_order": is_ooo,
            "exact_trace_match": False,
            "tenant_id": str(obj.get("tenant_id") or event.tenant_id),
            "resource_id": str(obj.get("resource_id") or event.resource_id) if (obj.get("resource_id") or event.resource_id) else None,
            "metric_scope": str(obj.get("metric_scope") or event.metric_scope),
            "source_type": event.source_type,
        }
        self.logs.append(record)
        self.stats["valid_records"] += 1
        self.stats["by_modality"]["log"] += 1
        return {"accepted": True, "quarantined": False, "record": record}

    def _process_metric(self, event: TelemetryEvent, obj: dict[str, Any]) -> dict[str, Any]:
        numeric_cols = ("cpu_usage", "memory_usage", "request_count", "error_rate", "response_latency_ms")
        reasons: list[str] = []
        ts = _parse_iso_utc(obj.get("timestamp") or event.timestamp)
        if ts is None:
            self.stats["invalid_timestamps"] += 1
            reasons.append("invalid_timestamp")

        orig_svc = obj.get("service_name")
        svc, alias_applied, _ = _normalize_service(orig_svc)
        if svc is None:
            reasons.append("missing_service_name")

        parsed: dict[str, float | None] = {}
        has_missing = False
        for col in numeric_cols:
            raw_val = obj.get(col)
            if raw_val is None or str(raw_val).strip() == "":
                parsed[col] = None
                has_missing = True
                continue
            try:
                num = float(raw_val)
                if not np.isfinite(num):
                    reasons.append(f"infinite_value:{col}")
                elif col in ("cpu_usage", "memory_usage") and not (0.0 <= num <= 100.0):
                    reasons.append(f"out_of_range:{col}")
                elif col == "error_rate" and not (0.0 <= num <= 1.0):
                    reasons.append(f"out_of_range:{col}")
                elif col in ("request_count", "response_latency_ms") and num < 0.0:
                    reasons.append(f"negative_value:{col}")
                else:
                    parsed[col] = num
            except (TypeError, ValueError):
                reasons.append(f"invalid_dtype:{col}")

        if reasons:
            self.stats["malformed_records"] += 1
            return self._quarantine_record(event, ";".join(reasons), obj)

        assert ts is not None and svc is not None
        dedup_key = (
            "metric", ts.isoformat(), svc,
            parsed.get("cpu_usage"), parsed.get("memory_usage"),
            parsed.get("request_count"), parsed.get("error_rate"),
            parsed.get("response_latency_ms"),
        )
        if self._dedup.seen_or_add(dedup_key):
            self.stats["duplicates_quarantined"] += 1
            return self._quarantine_record(event, "exact_duplicate", obj)

        is_ooo = self._check_out_of_order("metric", ts)
        if alias_applied:
            self.stats["service_aliases_normalized"] += 1

        record = {
            "event_id": event.event_id,
            "timestamp_utc": ts.isoformat(),
            "second_utc": ts.replace(microsecond=0).isoformat(),
            "service_name": svc,
            "original_service_name": str(orig_svc),
            "service_alias_applied": bool(alias_applied),
            "cpu_usage": parsed.get("cpu_usage"),
            "memory_usage": parsed.get("memory_usage"),
            "request_count": int(parsed["request_count"]) if parsed.get("request_count") is not None else None,
            "error_rate": parsed.get("error_rate"),
            "response_latency_ms": parsed.get("response_latency_ms"),
            "health_check_ok": bool(obj.get("health_check_ok", True)),
            "has_missing_metric": has_missing,
            "out_of_order": is_ooo,
            "scenario_id": str(obj.get("scenario_id") or "live_stream"),
            "tenant_id": str(obj.get("tenant_id") or event.tenant_id),
            "resource_id": str(obj.get("resource_id") or event.resource_id) if (obj.get("resource_id") or event.resource_id) else None,
            "metric_scope": str(obj.get("metric_scope") or event.metric_scope),
            "source_type": event.source_type,
        }
        self.metrics.append(record)
        self.stats["valid_records"] += 1
        self.stats["by_modality"]["metric"] += 1
        return {"accepted": True, "quarantined": False, "record": record}

    def _process_trace(self, event: TelemetryEvent, obj: dict[str, Any]) -> dict[str, Any]:
        reasons: list[str] = []
        trace_id = str(obj.get("trace_id")).strip() if obj.get("trace_id") not in (None, "") else None
        span_id = str(obj.get("span_id")).strip() if obj.get("span_id") not in (None, "") else None
        if not trace_id or not span_id:
            reasons.append("missing_trace_or_span_id")

        ts = _parse_iso_utc(obj.get("start_timestamp") or event.timestamp)
        if ts is None:
            self.stats["invalid_timestamps"] += 1
            reasons.append("invalid_start_timestamp")

        orig_svc = obj.get("service_name")
        svc, alias_applied, _ = _normalize_service(orig_svc)
        if svc is None:
            reasons.append("missing_service_name")

        dur_ms: float | None = None
        try:
            dur_ms = float(obj.get("duration_ms"))
            if not np.isfinite(dur_ms) or dur_ms < 0.0:
                reasons.append("invalid_duration_ms")
        except (TypeError, ValueError):
            reasons.append("invalid_duration_dtype")

        if reasons:
            self.stats["malformed_records"] += 1
            return self._quarantine_record(event, ";".join(reasons), obj)

        assert ts is not None and svc is not None and trace_id is not None and span_id is not None and dur_ms is not None
        parent_span_id = str(obj.get("parent_span_id")).strip() if obj.get("parent_span_id") not in (None, "") else None
        raw_status = str(obj.get("status") or "UNKNOWN").strip().upper()
        if raw_status not in VALID_TRACE_STATUSES:
            raw_status = "UNKNOWN"

        dedup_key = ("trace", trace_id, span_id, parent_span_id, svc, raw_status)
        if self._dedup.seen_or_add(dedup_key):
            self.stats["duplicates_quarantined"] += 1
            return self._quarantine_record(event, "exact_duplicate_span", obj)

        is_ooo = self._check_out_of_order("trace", ts)
        if alias_applied:
            self.stats["service_aliases_normalized"] += 1

        record = {
            "event_id": event.event_id,
            "trace_id": trace_id,
            "span_id": span_id,
            "parent_span_id": parent_span_id,
            "service_name": svc,
            "original_service_name": str(orig_svc),
            "service_alias_applied": bool(alias_applied),
            "operation_name": str(obj.get("operation_name") or "UNKNOWN").strip(),
            "start_timestamp_utc": ts.isoformat(),
            "second_utc": ts.replace(microsecond=0).isoformat(),
            "duration_ms": round(float(dur_ms), 3),
            "status": raw_status,
            "is_error_status": raw_status != "OK",
            "is_root_span": parent_span_id is None,
            "out_of_order": is_ooo,
            "scenario_id": str(obj.get("scenario_id") or "live_stream"),
            "tenant_id": str(obj.get("tenant_id") or event.tenant_id),
            "resource_id": str(obj.get("resource_id") or event.resource_id) if (obj.get("resource_id") or event.resource_id) else None,
            "metric_scope": str(obj.get("metric_scope") or event.metric_scope),
            "source_type": event.source_type,
        }
        self.traces.append(record)
        self.stats["valid_records"] += 1
        self.stats["by_modality"]["trace"] += 1
        return {"accepted": True, "quarantined": False, "record": record}

    def _correlate_record(self, modality: str, rec: dict[str, Any]) -> None:
        win = self._get_or_create_window(rec["second_utc"], rec["service_name"])

        if modality == "metric":
            win["has_metrics"] = True
            win["cpu_usage"] = rec["cpu_usage"]
            win["memory_usage"] = rec["memory_usage"]
            win["request_count"] = (win["request_count"] or 0) + (rec["request_count"] or 0)
            win["error_rate"] = rec["error_rate"]
            win["response_latency_ms"] = rec["response_latency_ms"]

        elif modality == "trace":
            win["has_traces"] = True
            win["trace_span_count"] += 1
            if rec["is_error_status"]:
                win["trace_error_span_count"] += 1
            win["trace_duration_sum_ms"] += rec["duration_ms"]
            win["trace_max_duration_ms"] = max(win["trace_max_duration_ms"], rec["duration_ms"])

            tid = rec["trace_id"]
            self._remember_trace_id(tid)
            self._span_to_service[rec["span_id"]] = rec["service_name"]
            if len(self._span_to_service) > 8000:
                self._span_to_service.popitem(last=False)
            self._trace_spans.setdefault(tid, []).append(rec)

            # Retroactively mark logs that arrived earlier with the same trace_id
            if tid in self._trace_logs:
                for lg in self._trace_logs[tid]:
                    if not lg["exact_trace_match"]:
                        lg["exact_trace_match"] = True
                        self.stats["exact_log_trace_matches"] += 1
                        lwin = self._get_or_create_window(lg["second_utc"], lg["service_name"])
                        lwin["log_exact_trace_matches"] += 1
                        self._update_window_modality_meta(lwin)

            # Detect unexpected cross-service parent->child calls
            parent_id = rec["parent_span_id"]
            if parent_id and parent_id in self._span_to_service:
                caller = self._span_to_service[parent_id]
                callee = rec["service_name"]
                if caller != callee and (caller, callee) not in self._expected_edges:
                    self.stats["unexpected_edges_detected"] += 1
                    win["unexpected_outbound_calls"] += 1
                    self.unexpected_edges.append({
                        "trace_id": tid,
                        "span_id": rec["span_id"],
                        "parent_span_id": parent_id,
                        "caller_service": caller,
                        "callee_service": callee,
                        "operation_name": rec["operation_name"],
                        "timestamp_utc": rec["start_timestamp_utc"],
                    })

        elif modality == "log":
            win["has_logs"] = True
            win["log_count"] += 1
            if rec["severity"] in ("ERROR", "FATAL"):
                win["log_error_count"] += 1
            elif rec["severity"] == "WARN":
                win["log_warn_count"] += 1
            tid = rec["trace_id"]
            if tid:
                self._trace_logs.setdefault(tid, []).append(rec)
                if tid in self._known_trace_ids:
                    rec["exact_trace_match"] = True
                    self.stats["exact_log_trace_matches"] += 1
                    win["log_exact_trace_matches"] += 1

        self._update_window_modality_meta(win)

    def get_correlated_windows(self, limit: int = 80) -> list[dict[str, Any]]:
        rows = list(self._windows.values())[-limit:]
        return list(reversed(rows))

    def get_grouped_traces(self, limit: int = 25) -> list[dict[str, Any]]:
        grouped: list[dict[str, Any]] = []
        for tid in reversed(list(self._trace_spans.keys())[-limit:]):
            spans = sorted(self._trace_spans[tid], key=lambda s: s["start_timestamp_utc"])
            if not spans:
                continue
            root = next((s for s in spans if s["is_root_span"]), spans[0])
            has_err = any(s["is_error_status"] for s in spans)
            grouped.append({
                "trace_id": tid,
                "root_service": root["service_name"],
                "root_operation": root["operation_name"],
                "start_timestamp_utc": root["start_timestamp_utc"],
                "total_duration_ms": round(max(s["duration_ms"] for s in spans), 2),
                "span_count": len(spans),
                "has_error": has_err,
                "spans": spans,
            })
        return grouped

    def build_model_ready_snapshot(self, incident_id: str, target_service: str, limit_windows: int = 30) -> dict[str, Any]:
        """Build a clean, correlated model-ready payload for the AI/ML RCA layer."""
        windows = self.get_correlated_windows(limit=limit_windows)
        error_logs = [lg for lg in reversed(self.logs) if lg["severity"] in ("ERROR", "WARN", "FATAL")][:20]
        error_traces = [tr for tr in reversed(self.traces) if tr["is_error_status"] or tr["duration_ms"] >= 200.0][:20]
        return {
            "incident_id": incident_id,
            "target_service": target_service,
            "generated_at_utc": utc_now_iso(),
            "non_causal_note": NON_CAUSAL_NOTE,
            "correlated_windows": windows,
            "recent_error_logs": error_logs,
            "recent_error_traces": error_traces,
            "unexpected_edges": list(self.unexpected_edges)[-15:],
        }

    def export_incident_snapshot_json(self, output_dir: Path, incident_id: str, snapshot: dict[str, Any]) -> Path:
        """Persist a model-ready incident window snapshot without altering existing datasets."""
        output_dir.mkdir(parents=True, exist_ok=True)
        path = output_dir / f"{incident_id}_model_ready.json"
        path.write_text(json.dumps(snapshot, indent=2, default=str), encoding="utf-8")
        return path

    def get_stats(self) -> dict[str, Any]:
        reconciled = (
            self.stats["valid_records"] + self.stats["quarantined_records"] == self.stats["records_read"]
        )
        avg_prep = round(float(np.mean(self._prep_latencies_ms)), 4) if self._prep_latencies_ms else 0.0
        avg_corr = round(float(np.mean(self._corr_latencies_ms)), 4) if self._corr_latencies_ms else 0.0
        return {
            **self.stats,
            "reconciled": reconciled,
            "canonical_services": list(CANONICAL_SERVICES),
            "expected_edges_count": len(EXPECTED_SERVICE_EDGES),
            "active_windows": len(self._windows),
            "avg_preprocessing_ms": avg_prep,
            "avg_correlation_ms": avg_corr,
            "non_causal_note": NON_CAUSAL_NOTE,
        }

    @staticmethod
    def get_rcaeval_dataset_status() -> dict[str, Any]:
        """Read-only status check of Nihar's existing RCAEval dataset via OrbitXDataLoader."""
        try:
            loader = OrbitXDataLoader()
            hc = loader.health_check()
            return {"status": "available", "source": "ORBITX_DataEngineering (read-only)", **hc}
        except Exception as exc:
            return {"status": "unavailable", "error": str(exc)}
