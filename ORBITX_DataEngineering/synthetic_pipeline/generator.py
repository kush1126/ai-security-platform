"""Controlled, harmless synthetic microservices telemetry generator for ORBIT-X.

Generates repeatable raw logs (JSONL), metrics (CSV), and distributed traces (JSONL)
for 6 microservices (`frontend`, `auth`, `user`, `order`, `payment`, `database`).

Safety guarantee:
- Purely synthetic in-memory simulation writing local telemetry files only.
- Zero malware, viruses, worms, destructive payloads, network calls, or exploits.
"""

from __future__ import annotations

import csv
import hashlib
import json
import random
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from synthetic_pipeline.config import (
    BASE_START_EPOCH_S,
    CANONICAL_SERVICES,
    DEFAULT_SCENARIO_ORDER,
    RAW_SYNTHETIC_DIR,
    SCENARIO_CATALOG,
    SERVICE_BASELINES,
    ScenarioSpec,
)

# Deliberate alternate spellings used when injecting realistic service-name drift
_ALIAS_VARIANTS: dict[str, str] = {
    "frontend": "Frontend-Service",
    "auth": "authservice",
    "user": "user-service",
    "order": "ORDERSERVICE",
    "payment": "payment-service",
    "database": "db-service",
}

_TRACE_COUNTER_MAX = 16**16


def _det_hex(rng: random.Random, length: int) -> str:
    return f"{rng.getrandbits(length * 4):0{length}x}"


def _iso_utc(epoch_s: float) -> str:
    return datetime.fromtimestamp(epoch_s, tz=timezone.utc).isoformat()


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _resolve_scenarios(scenarios: list[str] | None) -> list[ScenarioSpec]:
    names = list(scenarios) if scenarios else list(DEFAULT_SCENARIO_ORDER)
    resolved: list[ScenarioSpec] = []
    for name in names:
        if name not in SCENARIO_CATALOG:
            raise ValueError(f"Unknown scenario '{name}'. Valid options: {list(SCENARIO_CATALOG)}")
        resolved.append(SCENARIO_CATALOG[name])
    return resolved


def _generate_request_tree(
    rng: random.Random,
    spec: ScenarioSpec,
    in_incident: bool,
    incident_id: str | None,
    base_ts: float,
    req_index: int,
    logs_out: list[dict[str, Any]],
    traces_out: list[dict[str, Any]],
    counters: dict[str, int],
) -> None:
    """Emit one synthetic distributed request across the microservice call graph."""
    trace_id = _det_hex(rng, 32)
    root_span_id = _det_hex(rng, 16)
    scn_id = spec.scenario_id
    params = spec.parameters
    user_ref = f"user_{1000 + (req_index % 120)}"
    if in_incident and spec.scenario_name == "unusual_access_pattern":
        user_ref = f"user_seq_{req_index:05d}"

    def add_span_and_log(
        svc: str,
        span_id: str,
        parent_span_id: str | None,
        op: str,
        start_ts: float,
        duration_ms: float,
        status: str,
        severity: str,
        message: str,
    ) -> None:
        traces_out.append({
            "trace_id": trace_id,
            "span_id": span_id,
            "parent_span_id": parent_span_id,
            "service_name": svc,
            "operation_name": op,
            "start_timestamp": _iso_utc(start_ts),
            "duration_ms": round(duration_ms, 3),
            "status": status,
            "scenario_id": scn_id,
            "incident_id": incident_id if in_incident else None,
        })
        logs_out.append({
            "timestamp": _iso_utc(start_ts + duration_ms / 1000.0 * 0.5),
            "service_name": svc,
            "severity": severity,
            "message": f"{message} trace_id={trace_id} span_id={span_id}",
            "trace_id": trace_id,
            "scenario_id": scn_id,
            "incident_id": incident_id if in_incident else None,
        })
        counters["request_count"][svc] += 1
        counters["latency_sum"][svc] += duration_ms
        if status != "OK":
            counters["error_count"][svc] += 1

    # Unexpected direct frontend -> database call simulation
    if (
        in_incident
        and spec.scenario_name == "unexpected_service_communication"
        and rng.random() < params["unexpected_call_prob"]
    ):
        fe_dur = max(4.0, rng.gauss(30.0, 5.0))
        db_dur = max(2.0, rng.gauss(14.0, 3.0))
        add_span_and_log(
            "frontend", root_span_id, None, "GET /internal/direct-query", base_ts, fe_dur,
            "OK", "WARN", f"Direct database access initiated by frontend for {user_ref}",
        )
        add_span_and_log(
            "database", _det_hex(rng, 16), root_span_id, "SELECT direct_table_scan", base_ts + 0.004, db_dur,
            "OK", "WARN", f"Unexpected caller=frontend executed direct query for {user_ref}",
        )
        return

    # Unusual access pattern simulation on user service
    if in_incident and spec.scenario_name == "unusual_access_pattern":
        fe_dur = max(5.0, rng.gauss(29.0, 4.0))
        usr_dur = max(4.0, rng.gauss(24.0, 5.0))
        db_dur = max(2.0, rng.gauss(15.0, 3.0))
        usr_span = _det_hex(rng, 16)
        unusual_op = params["unusual_endpoint"]
        sev = "WARN" if rng.random() < params["warn_prob"] else "INFO"
        add_span_and_log(
            "frontend", root_span_id, None, unusual_op, base_ts, fe_dur,
            "OK", sev, f"Unusual sequential access pattern observed for {user_ref}",
        )
        add_span_and_log(
            "user", usr_span, root_span_id, unusual_op, base_ts + 0.003, usr_dur,
            "OK", sev, f"Sequential profile batch read pattern for {user_ref} (synthetic simulation)",
        )
        add_span_and_log(
            "database", _det_hex(rng, 16), usr_span, "SELECT user_record_range", base_ts + 0.007, db_dur,
            "OK", "INFO", f"Range query completed for {user_ref}",
        )
        return

    # Standard request flows: auth login OR order creation OR user profile lookup
    flow = "order"
    if in_incident and spec.scenario_name == "repeated_auth_failures":
        flow = "auth"
    else:
        flow = rng.choices(["order", "auth", "profile"], weights=[0.5, 0.25, 0.25], k=1)[0]

    lat_factor = 1.0
    if in_incident and spec.scenario_name in {"high_request_frequency", "abnormal_resource_consumption", "sudden_latency_spike", "abnormal_error_rate"}:
        lat_factor = float(params.get("latency_factor", 1.0))

    if flow == "auth":
        auth_fail = False
        if in_incident and spec.scenario_name == "repeated_auth_failures":
            auth_fail = rng.random() < params["auth_failure_prob"]
        else:
            auth_fail = rng.random() < 0.01

        auth_dur = max(3.0, rng.gauss(SERVICE_BASELINES["auth"]["latency_ms"], 3.5))
        fe_dur = auth_dur + max(3.0, rng.gauss(10.0, 2.0))
        auth_status = "UNAUTHORIZED" if auth_fail else "OK"
        auth_sev = "ERROR" if auth_fail else "INFO"
        auth_msg = (
            f"Simulated authentication failure (invalid synthetic token) for {user_ref}"
            if auth_fail
            else f"Authentication succeeded for {user_ref}"
        )
        auth_span = _det_hex(rng, 16)
        add_span_and_log(
            "frontend", root_span_id, None, "POST /login", base_ts, fe_dur,
            auth_status, "WARN" if auth_fail else "INFO", f"Login request received for {user_ref}",
        )
        add_span_and_log(
            "auth", auth_span, root_span_id, "POST /auth/verify", base_ts + 0.002, auth_dur,
            auth_status, auth_sev, auth_msg,
        )
        if not auth_fail:
            db_dur = max(1.5, rng.gauss(SERVICE_BASELINES["database"]["latency_ms"], 2.0))
            add_span_and_log(
                "database", _det_hex(rng, 16), auth_span, "SELECT session_token", base_ts + 0.005, db_dur,
                "OK", "INFO", f"Session lookup succeeded for {user_ref}",
            )
        return

    if flow == "profile":
        usr_dur = max(3.0, rng.gauss(SERVICE_BASELINES["user"]["latency_ms"], 2.5))
        db_dur = max(1.5, rng.gauss(SERVICE_BASELINES["database"]["latency_ms"], 2.0))
        fe_dur = usr_dur + max(4.0, rng.gauss(11.0, 2.0))
        usr_span = _det_hex(rng, 16)
        add_span_and_log(
            "frontend", root_span_id, None, "GET /profile", base_ts, fe_dur,
            "OK", "INFO", f"Profile request received for {user_ref}",
        )
        add_span_and_log(
            "user", usr_span, root_span_id, "GET /users/profile", base_ts + 0.003, usr_dur,
            "OK", "INFO", f"Fetched profile for {user_ref}",
        )
        add_span_and_log(
            "database", _det_hex(rng, 16), usr_span, "SELECT user_record", base_ts + 0.006, db_dur,
            "OK", "INFO", f"User record read for {user_ref}",
        )
        return

    # Order creation flow: frontend -> order -> (user, payment, database)
    order_lat_mult = lat_factor if (in_incident and spec.scenario_name == "sudden_latency_spike") else 1.0
    pay_lat_mult = lat_factor if (in_incident and spec.scenario_name in {"abnormal_resource_consumption", "abnormal_error_rate"}) else 1.0
    fe_lat_mult = lat_factor if (in_incident and spec.scenario_name == "high_request_frequency") else 1.0

    order_timeout = in_incident and spec.scenario_name == "sudden_latency_spike" and rng.random() < params["timeout_prob"]
    payment_error = (
        in_incident and spec.scenario_name == "abnormal_error_rate" and rng.random() < params["error_prob"]
    ) or (rng.random() < 0.005)

    order_status = "TIMEOUT" if order_timeout else ("ERROR" if payment_error else "OK")
    pay_status = "ERROR" if payment_error else "OK"
    fe_status = "TIMEOUT" if order_timeout else ("ERROR" if payment_error else "OK")

    db_dur = max(2.0, rng.gauss(SERVICE_BASELINES["database"]["latency_ms"], 2.0))
    usr_dur = max(3.0, rng.gauss(SERVICE_BASELINES["user"]["latency_ms"], 3.0))
    pay_dur = max(4.0, rng.gauss(SERVICE_BASELINES["payment"]["latency_ms"] * pay_lat_mult, 6.0 * pay_lat_mult))
    ord_dur = max(8.0, rng.gauss(SERVICE_BASELINES["order"]["latency_ms"] * order_lat_mult, 7.0 * order_lat_mult)) + db_dur * 0.4
    fe_dur = max(10.0, (ord_dur + 8.0) * fe_lat_mult)

    ord_span = _det_hex(rng, 16)
    usr_span = _det_hex(rng, 16)
    pay_span = _det_hex(rng, 16)

    add_span_and_log(
        "frontend", root_span_id, None, "POST /orders", base_ts, fe_dur,
        fe_status,
        "ERROR" if fe_status != "OK" else "INFO",
        f"Order request {'timed out' if order_timeout else ('failed downstream' if payment_error else 'completed')} for {user_ref}",
    )
    add_span_and_log(
        "order", ord_span, root_span_id, "POST /orders/create", base_ts + 0.003, ord_dur,
        order_status,
        "ERROR" if order_status != "OK" else "INFO",
        f"Order creation {'exceeded latency threshold' if order_timeout else ('aborted on payment error' if payment_error else 'created order')} for {user_ref}",
    )
    add_span_and_log(
        "user", usr_span, ord_span, "GET /users/profile", base_ts + 0.006, usr_dur,
        "OK", "INFO", f"Verified user details for {user_ref}",
    )
    add_span_and_log(
        "payment", pay_span, ord_span, "POST /payments/authorize", base_ts + 0.010, pay_dur,
        pay_status,
        "ERROR" if payment_error else "INFO",
        f"Payment authorization {'returned synthetic error 503' if payment_error else 'authorized'} for {user_ref}",
    )
    add_span_and_log(
        "database", _det_hex(rng, 16), ord_span, "INSERT order_row", base_ts + 0.014, db_dur,
        "OK", "INFO", f"Persisted order metadata for {user_ref}",
    )


def _inject_data_quality_defects(
    logs: list[dict[str, Any]],
    metrics: list[dict[str, Any]],
    traces: list[dict[str, Any]],
    rng: random.Random,
) -> dict[str, int]:
    """Deterministically inject harmless malformed/dirty records to verify preprocessing."""
    injected = {
        "logs_duplicates": 0,
        "logs_invalid_timestamp": 0,
        "logs_missing_message": 0,
        "logs_service_alias": 0,
        "logs_out_of_order": 0,
        "logs_malformed_json_line": 0,
        "metrics_duplicates": 0,
        "metrics_missing_value": 0,
        "metrics_wrong_dtype": 0,
        "metrics_invalid_timestamp": 0,
        "metrics_service_alias": 0,
        "metrics_out_of_order": 0,
        "traces_duplicates": 0,
        "traces_invalid_duration": 0,
        "traces_missing_trace_id": 0,
        "traces_service_alias": 0,
        "traces_out_of_order": 0,
    }

    if len(logs) >= 12:
        # Service alias normalization test
        logs[0]["service_name"] = _ALIAS_VARIANTS[logs[0]["service_name"]]
        injected["logs_service_alias"] += 1
        logs[3]["service_name"] = _ALIAS_VARIANTS[logs[3]["service_name"]]
        injected["logs_service_alias"] += 1
        # Exact duplicate
        logs.append(dict(logs[1]))
        injected["logs_duplicates"] += 1
        # Invalid timestamp
        logs.append({
            "timestamp": "not-a-timestamp",
            "service_name": "frontend",
            "severity": "INFO",
            "message": "Synthetic row with bad timestamp",
            "trace_id": None,
            "scenario_id": logs[1]["scenario_id"],
            "incident_id": None,
        })
        injected["logs_invalid_timestamp"] += 1
        # Missing message
        logs.append({
            "timestamp": logs[2]["timestamp"],
            "service_name": "order",
            "severity": "ERROR",
            "message": None,
            "trace_id": logs[2]["trace_id"],
            "scenario_id": logs[2]["scenario_id"],
            "incident_id": logs[2]["incident_id"],
        })
        injected["logs_missing_message"] += 1
        # Out-of-order swap
        logs[4], logs[-4] = logs[-4], logs[4]
        injected["logs_out_of_order"] += 1

    if len(metrics) >= 12:
        metrics[0]["service_name"] = _ALIAS_VARIANTS[metrics[0]["service_name"]]
        injected["metrics_service_alias"] += 1
        # Exact duplicate
        metrics.append(dict(metrics[2]))
        injected["metrics_duplicates"] += 1
        # Missing numeric metric
        m_miss = dict(metrics[3])
        m_miss["cpu_usage"] = ""
        metrics.append(m_miss)
        injected["metrics_missing_value"] += 1
        # Wrong dtype string in numeric field
        m_bad_type = dict(metrics[4])
        m_bad_type["response_latency_ms"] = "NaN_BAD_TEXT"
        metrics.append(m_bad_type)
        injected["metrics_wrong_dtype"] += 1
        # Invalid timestamp
        m_bad_ts = dict(metrics[5])
        m_bad_ts["timestamp"] = "2099-99-99T99:99:99Z"
        metrics.append(m_bad_ts)
        injected["metrics_invalid_timestamp"] += 1
        # Out-of-order swap
        metrics[1], metrics[-5] = metrics[-5], metrics[1]
        injected["metrics_out_of_order"] += 1

    if len(traces) >= 12:
        traces[0]["service_name"] = _ALIAS_VARIANTS[traces[0]["service_name"]]
        injected["traces_service_alias"] += 1
        # Exact duplicate span
        traces.append(dict(traces[2]))
        injected["traces_duplicates"] += 1
        # Negative duration
        t_neg = dict(traces[3])
        t_neg["span_id"] = _det_hex(rng, 16)
        t_neg["duration_ms"] = -25.0
        traces.append(t_neg)
        injected["traces_invalid_duration"] += 1
        # Missing trace_id
        t_miss = dict(traces[4])
        t_miss["trace_id"] = ""
        traces.append(t_miss)
        injected["traces_missing_trace_id"] += 1
        # Out-of-order swap
        traces[2], traces[-4] = traces[-4], traces[2]
        injected["traces_out_of_order"] += 1

    injected["logs_malformed_json_line"] = 1
    return injected


def generate_synthetic_dataset(
    run_id: str = "demo_seed42",
    output_root: Path = RAW_SYNTHETIC_DIR,
    seed: int = 42,
    duration_seconds: int = 45,
    requests_per_second: int = 4,
    incident_offset_ratio: float = 0.4,
    scenarios: list[str] | None = None,
    inject_quality_issues: bool = True,
) -> dict[str, Any]:
    """Generate a repeatable raw synthetic dataset isolated under `data/synthetic/raw/<run_id>/`."""
    if duration_seconds < 4:
        raise ValueError("duration_seconds must be >= 4")
    if requests_per_second < 1:
        raise ValueError("requests_per_second must be >= 1")
    if not (0.1 <= incident_offset_ratio <= 0.9):
        raise ValueError("incident_offset_ratio must be in [0.1, 0.9]")

    rng = random.Random(seed)
    specs = _resolve_scenarios(scenarios)
    run_dir = Path(output_root) / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    logs: list[dict[str, Any]] = []
    metrics: list[dict[str, Any]] = []
    traces: list[dict[str, Any]] = []
    scenario_manifest: list[dict[str, Any]] = []

    cursor_epoch = BASE_START_EPOCH_S
    gap_between_scenarios_s = 15

    for idx, spec in enumerate(specs):
        scn_start = cursor_epoch
        scn_end = scn_start + duration_seconds
        incident_offset = max(2, int(duration_seconds * incident_offset_ratio))
        incident_start_epoch = scn_start + incident_offset if spec.is_incident else None
        incident_id = f"SYN-{spec.scenario_id}-{seed}-{idx + 1:02d}" if spec.is_incident else None

        for sec in range(duration_seconds):
            sec_ts = scn_start + sec
            in_incident = bool(spec.is_incident and incident_start_epoch is not None and sec_ts >= incident_start_epoch)
            counters: dict[str, Any] = {
                "request_count": {s: 0 for s in CANONICAL_SERVICES},
                "error_count": {s: 0 for s in CANONICAL_SERVICES},
                "latency_sum": {s: 0.0 for s in CANONICAL_SERVICES},
            }

            req_mult = float(spec.parameters.get("request_multiplier", 1.0)) if in_incident else 1.0
            n_reqs = max(1, int(round(requests_per_second * req_mult)))
            for r_i in range(n_reqs):
                req_ts = sec_ts + (r_i / max(1, n_reqs)) * 0.85
                _generate_request_tree(
                    rng=rng,
                    spec=spec,
                    in_incident=in_incident,
                    incident_id=incident_id,
                    base_ts=req_ts,
                    req_index=sec * 100 + r_i,
                    logs_out=logs,
                    traces_out=traces,
                    counters=counters,
                )

            # Emit per-service metrics row for this second
            for svc in CANONICAL_SERVICES:
                base = SERVICE_BASELINES[svc]
                req_cnt = int(counters["request_count"][svc])
                err_cnt = int(counters["error_count"][svc])
                mean_lat = (
                    counters["latency_sum"][svc] / req_cnt
                    if req_cnt > 0
                    else max(2.0, rng.gauss(base["latency_ms"], 1.5))
                )
                cpu = rng.gauss(base["cpu"], 2.8)
                mem = rng.gauss(base["memory"], 2.0)
                err_rate = (err_cnt / req_cnt) if req_cnt > 0 else base["error_rate"]

                if in_incident and svc == spec.affected_service:
                    p = spec.parameters
                    if "cpu_override" in p:
                        cpu = rng.gauss(p["cpu_override"], 1.5)
                    elif "cpu_delta" in p:
                        cpu += p["cpu_delta"]
                    if "memory_override" in p:
                        mem = rng.gauss(p["memory_override"], 1.2)
                    elif "memory_delta" in p:
                        mem += p["memory_delta"]
                    if "error_rate_override" in p:
                        err_rate = _clamp(rng.gauss(p["error_rate_override"], 0.05), 0.0, 1.0)
                elif in_incident and spec.scenario_name == "abnormal_resource_consumption" and svc == "database":
                    # Subtle sympathetic DB load rise (without claiming root cause)
                    cpu += 6.0

                metrics.append({
                    "timestamp": _iso_utc(sec_ts),
                    "service_name": svc,
                    "cpu_usage": round(_clamp(cpu, 0.5, 100.0), 2),
                    "memory_usage": round(_clamp(mem, 5.0, 100.0), 2),
                    "request_count": req_cnt,
                    "error_rate": round(_clamp(err_rate, 0.0, 1.0), 4),
                    "response_latency_ms": round(max(0.5, mean_lat), 3),
                    "scenario_id": spec.scenario_id,
                    "incident_id": incident_id if in_incident else None,
                })

        scenario_manifest.append({
            "scenario_id": spec.scenario_id,
            "scenario_name": spec.scenario_name,
            "is_incident": spec.is_incident,
            "incident_id": incident_id,
            "affected_service": spec.affected_service,
            "expected_incident_category": spec.expected_incident_category,
            "ground_truth_label": spec.ground_truth_label,
            "description": spec.description,
            "start_time_utc": _iso_utc(scn_start),
            "end_time_utc": _iso_utc(scn_end),
            "incident_start_time_utc": _iso_utc(incident_start_epoch) if incident_start_epoch is not None else None,
            "duration_seconds": duration_seconds,
            "baseline_seconds": incident_offset if spec.is_incident else duration_seconds,
            "incident_seconds": (duration_seconds - incident_offset) if spec.is_incident else 0,
            "parameters": spec.parameters,
        })
        cursor_epoch = scn_end + gap_between_scenarios_s

    defects = _inject_data_quality_defects(logs, metrics, traces, rng) if inject_quality_issues else {}

    # Write raw logs (JSONL)
    logs_path = run_dir / "logs.jsonl"
    with logs_path.open("w", encoding="utf-8", newline="\n") as f:
        for row in logs:
            f.write(json.dumps(row) + "\n")
        if inject_quality_issues:
            f.write("{malformed_json_line: true\n")

    # Write raw metrics (CSV)
    metrics_path = run_dir / "metrics.csv"
    metric_cols = [
        "timestamp", "service_name", "cpu_usage", "memory_usage",
        "request_count", "error_rate", "response_latency_ms",
        "scenario_id", "incident_id",
    ]
    with metrics_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=metric_cols)
        writer.writeheader()
        for row in metrics:
            writer.writerow({k: ("" if row.get(k) is None else row.get(k)) for k in metric_cols})

    # Write raw traces (JSONL)
    traces_path = run_dir / "traces.jsonl"
    with traces_path.open("w", encoding="utf-8", newline="\n") as f:
        for row in traces:
            f.write(json.dumps(row) + "\n")

    def _sha256(p: Path) -> str:
        return hashlib.sha256(p.read_bytes()).hexdigest()

    manifest = {
        "run_id": run_id,
        "generator": "orbitx_synthetic_pipeline_v1",
        "safety_note": "Harmless controlled synthetic simulation; no malware or real exploitation.",
        "seed": seed,
        "duration_seconds_per_scenario": duration_seconds,
        "requests_per_second": requests_per_second,
        "incident_offset_ratio": incident_offset_ratio,
        "inject_quality_issues": inject_quality_issues,
        "injected_quality_defects": defects,
        "services": list(CANONICAL_SERVICES),
        "raw_counts": {
            "logs_lines": len(logs) + (1 if inject_quality_issues else 0),
            "metrics_rows": len(metrics),
            "traces_lines": len(traces),
        },
        "files": {
            "logs_jsonl": str(logs_path),
            "metrics_csv": str(metrics_path),
            "traces_jsonl": str(traces_path),
        },
        "checksums_sha256": {
            "logs.jsonl": _sha256(logs_path),
            "metrics.csv": _sha256(metrics_path),
            "traces.jsonl": _sha256(traces_path),
        },
        "scenarios": scenario_manifest,
    }
    manifest_path = run_dir / "scenario_manifest.json"
    with manifest_path.open("w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    return manifest
