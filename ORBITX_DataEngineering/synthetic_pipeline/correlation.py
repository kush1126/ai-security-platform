"""Telemetry correlation and structured incident-record builder for synthetic/live data.

Correlates logs, metrics, and distributed traces using:
- Exact identifiers (`trace_id`, `span_id`, `parent_span_id`, `incident_id`, `scenario_id`)
- Aligned UTC time windows (`timestamp_second_utc`, `service_name`)
- Scenario injection timestamps (`incident_start_time_utc`) separating baseline vs incident

Important caveat: Correlation associates co-occurring telemetry and surfaces
observed shifts; it does NOT establish actual root cause. Downstream AI/ML
analysis performs causal inference / root-cause classification.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from preprocessing.common import atomic_write_parquet  # noqa: E402
from synthetic_pipeline.config import (  # noqa: E402
    CORRELATED_SYNTHETIC_DIR,
    EXPECTED_SERVICE_EDGES,
)

NON_CAUSAL_DISCLAIMER = (
    "Correlation alone associates co-occurring telemetry across logs, metrics, and traces "
    "and does not establish root cause. Root-cause determination is delegated to the AI/ML component."
)


def _detect_unexpected_edges(traces_df: pd.DataFrame) -> pd.DataFrame:
    """Identify parent->child cross-service trace edges absent from EXPECTED_SERVICE_EDGES."""
    if len(traces_df) == 0:
        return pd.DataFrame(columns=["trace_id", "caller_service", "callee_service", "scenario_id", "incident_id", "start_timestamp_utc"])

    span_to_service = traces_df.set_index("span_id")["service_name"].to_dict()
    children = traces_df.loc[~traces_df["is_root_span"]].copy()
    children["caller_service"] = children["parent_span_id"].map(span_to_service)
    children = children.loc[children["caller_service"].notna()].copy()
    children["callee_service"] = children["service_name"]
    cross = children.loc[children["caller_service"] != children["callee_service"]].copy()
    expected_set = set(EXPECTED_SERVICE_EDGES)
    is_unexpected = [
        (str(u), str(v)) not in expected_set
        for u, v in zip(cross["caller_service"], cross["callee_service"])
    ]
    unexpected = cross.loc[is_unexpected, [
        "trace_id", "span_id", "parent_span_id", "caller_service", "callee_service",
        "operation_name", "scenario_id", "incident_id", "start_timestamp_utc",
    ]].reset_index(drop=True)
    return unexpected


def _json_safe_records(df: pd.DataFrame, max_rows: int = 25) -> list[dict[str, Any]]:
    sub = df.head(max_rows).copy()
    for col in sub.columns:
        if pd.api.types.is_datetime64_any_dtype(sub[col]):
            sub[col] = sub[col].dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    records = sub.astype(object).where(pd.notna(sub), None).to_dict(orient="records")
    return records


def correlate_synthetic_run(
    processed_run_dir: Path,
    scenario_manifest_path: Path,
    correlated_root: Path = CORRELATED_SYNTHETIC_DIR,
    max_inline_records: int = 25,
) -> dict[str, Any]:
    """Correlate logs, metrics, and traces for a preprocessed synthetic run."""
    run_id = processed_run_dir.name
    out_dir = Path(correlated_root) / run_id
    out_dir.mkdir(parents=True, exist_ok=True)

    with scenario_manifest_path.open("r", encoding="utf-8") as f:
        manifest = json.load(f)

    scenarios = manifest["scenarios"]
    scn_lookup = {s["scenario_id"]: s for s in scenarios}

    logs_df = pd.read_parquet(processed_run_dir / "logs.parquet")
    metrics_df = pd.read_parquet(processed_run_dir / "metrics.parquet")
    traces_df = pd.read_parquet(processed_run_dir / "traces.parquet")

    # 1. Exact ID-based log <-> trace linkage on trace_id
    valid_trace_ids = set(traces_df["trace_id"].dropna().astype(str).unique().tolist())
    logs_df["exact_trace_match"] = logs_df["trace_id"].notna() & logs_df["trace_id"].astype(str).isin(valid_trace_ids)
    exact_log_trace_matches = int(logs_df["exact_trace_match"].sum())

    # 2. Cross-service unexpected call detection from exact parent->child spans
    unexpected_edges_df = _detect_unexpected_edges(traces_df)

    # 3. Aggregate logs, metrics, and traces per (timestamp_second_utc, service_name, scenario_id)
    logs_df["timestamp_second_utc"] = logs_df["timestamp_utc"].dt.floor("s")
    logs_df["is_error_log"] = logs_df["severity"].isin(["ERROR", "FATAL"]).astype("int64")
    logs_df["is_warn_log"] = (logs_df["severity"] == "WARN").astype("int64")
    log_agg = logs_df.groupby(["timestamp_second_utc", "service_name", "scenario_id"], as_index=False, observed=True).agg(
        log_count=("message", "size"),
        log_error_count=("is_error_log", "sum"),
        log_warn_count=("is_warn_log", "sum"),
        log_exact_trace_matches=("exact_trace_match", "sum"),
    )

    metrics_df["timestamp_second_utc"] = metrics_df["timestamp_utc"].dt.floor("s")
    metric_agg = metrics_df.groupby(["timestamp_second_utc", "service_name", "scenario_id"], as_index=False, observed=True).agg(
        cpu_usage=("cpu_usage", "mean"),
        memory_usage=("memory_usage", "mean"),
        request_count=("request_count", "sum"),
        error_rate=("error_rate", "mean"),
        response_latency_ms=("response_latency_ms", "mean"),
    )

    traces_df["timestamp_second_utc"] = traces_df["start_timestamp_utc"].dt.floor("s")
    traces_df["is_err_int"] = traces_df["is_error_status"].astype("int64")
    trace_agg = traces_df.groupby(["timestamp_second_utc", "service_name", "scenario_id"], as_index=False, observed=True).agg(
        trace_span_count=("span_id", "size"),
        trace_unique_count=("trace_id", "nunique"),
        trace_error_span_count=("is_err_int", "sum"),
        trace_mean_duration_ms=("duration_ms", "mean"),
        trace_max_duration_ms=("duration_ms", "max"),
    )

    windows = metric_agg.merge(log_agg, on=["timestamp_second_utc", "service_name", "scenario_id"], how="outer")
    windows = windows.merge(trace_agg, on=["timestamp_second_utc", "service_name", "scenario_id"], how="outer")

    # Add unexpected edge counts per (second, caller_service, scenario_id)
    if len(unexpected_edges_df) > 0:
        unexpected_edges_df["timestamp_second_utc"] = unexpected_edges_df["start_timestamp_utc"].dt.floor("s")
        unexp_agg = unexpected_edges_df.groupby(
            ["timestamp_second_utc", "caller_service", "scenario_id"], as_index=False, observed=True
        ).agg(unexpected_outbound_calls=("span_id", "size"))
        unexp_agg = unexp_agg.rename(columns={"caller_service": "service_name"})
        windows = windows.merge(unexp_agg, on=["timestamp_second_utc", "service_name", "scenario_id"], how="left")
        windows["unexpected_outbound_calls"] = windows["unexpected_outbound_calls"].fillna(0).astype("int64")
    else:
        windows["unexpected_outbound_calls"] = 0

    windows["has_logs"] = windows["log_count"].notna()
    windows["has_metrics"] = windows["cpu_usage"].notna() | windows["request_count"].notna()
    windows["has_traces"] = windows["trace_span_count"].notna()
    windows["modalities_present_count"] = (
        windows["has_logs"].astype("int8")
        + windows["has_metrics"].astype("int8")
        + windows["has_traces"].astype("int8")
    )

    exact_col = windows["log_exact_trace_matches"].fillna(0).astype("int64")
    windows["correlation_method"] = np.where(
        exact_col > 0,
        "exact_trace_id_and_time_window",
        np.where(windows["modalities_present_count"] >= 2, "time_based_service_window", "single_modality_only"),
    )

    # Map scenario ground-truth metadata & baseline-vs-incident separation
    windows["scenario_name"] = windows["scenario_id"].map(lambda sid: scn_lookup.get(sid, {}).get("scenario_name", "unknown"))
    windows["incident_id"] = pd.Series(pd.NA, index=windows.index, dtype="string")
    windows["is_incident_window"] = False
    windows["seconds_from_incident_start"] = pd.Series(pd.NA, index=windows.index, dtype="Int64")
    windows["ground_truth_label"] = "normal"
    windows["expected_incident_category"] = "normal_operation"

    for scn in scenarios:
        mask = windows["scenario_id"] == scn["scenario_id"]
        if not mask.any():
            continue
        if scn["is_incident"] and scn["incident_start_time_utc"]:
            inc_ts = pd.to_datetime(scn["incident_start_time_utc"], utc=True)
            sec_delta = (windows.loc[mask, "timestamp_second_utc"] - inc_ts).dt.total_seconds().astype("int64")
            windows.loc[mask, "seconds_from_incident_start"] = sec_delta
            in_inc = mask & (windows["timestamp_second_utc"] >= inc_ts)
            windows.loc[in_inc, "is_incident_window"] = True
            windows.loc[in_inc, "incident_id"] = scn["incident_id"]
            windows.loc[in_inc, "ground_truth_label"] = scn["ground_truth_label"]
            windows.loc[in_inc, "expected_incident_category"] = scn["expected_incident_category"]

    windows = windows.sort_values(["timestamp_second_utc", "scenario_id", "service_name"], kind="mergesort").reset_index(drop=True)
    windows_path = out_dir / "correlated_windows.parquet"
    atomic_write_parquet(windows, windows_path, compression="zstd")

    # 4. Build structured incident records
    incident_records: list[dict[str, Any]] = []
    for scn in scenarios:
        if not scn["is_incident"]:
            continue
        inc_id = scn["incident_id"]
        inc_start_str = scn["incident_start_time_utc"]
        inc_start_ts = pd.to_datetime(inc_start_str, utc=True)
        affected_svc = scn["affected_service"]

        inc_logs = logs_df.loc[logs_df["incident_id"] == inc_id]
        inc_metrics = metrics_df.loc[metrics_df["incident_id"] == inc_id]
        inc_traces = traces_df.loc[traces_df["incident_id"] == inc_id]
        inc_unexp = unexpected_edges_df.loc[unexpected_edges_df["incident_id"] == inc_id] if len(unexpected_edges_df) > 0 else pd.DataFrame()

        # Baseline vs incident metrics comparison on affected service (descriptive only!)
        base_m = metrics_df.loc[(metrics_df["scenario_id"] == scn["scenario_id"]) & (metrics_df["timestamp_utc"] < inc_start_ts) & (metrics_df["service_name"] == affected_svc)]
        post_m = inc_metrics.loc[inc_metrics["service_name"] == affected_svc]
        metric_shifts: dict[str, dict[str, float | None]] = {}
        for col in ("cpu_usage", "memory_usage", "request_count", "error_rate", "response_latency_ms"):
            pre_v = float(base_m[col].mean()) if len(base_m) > 0 and base_m[col].notna().any() else None
            post_v = float(post_m[col].mean()) if len(post_m) > 0 and post_m[col].notna().any() else None
            delta = round(post_v - pre_v, 4) if (pre_v is not None and post_v is not None) else None
            metric_shifts[col] = {
                "baseline_mean": round(pre_v, 4) if pre_v is not None else None,
                "incident_mean": round(post_v, 4) if post_v is not None else None,
                "delta": delta,
            }

        incident_records.append({
            "incident_id": inc_id,
            "scenario_id": scn["scenario_id"],
            "scenario_name": scn["scenario_name"],
            "affected_service": affected_svc,
            "incident_start_time": inc_start_str,
            "incident_end_time": scn["end_time_utc"],
            "expected_incident_category": scn["expected_incident_category"],
            "ground_truth_label": scn["ground_truth_label"],
            "description": scn["description"],
            "label_source": "synthetic_scenario_manifest",
            "correlation_note": NON_CAUSAL_DISCLAIMER,
            "correlation_summary": {
                "services_observed_in_incident": sorted(set(inc_logs["service_name"].dropna().astype(str)) | set(inc_metrics["service_name"].dropna().astype(str)) | set(inc_traces["service_name"].dropna().astype(str))),
                "total_incident_logs": int(len(inc_logs)),
                "total_incident_metrics": int(len(inc_metrics)),
                "total_incident_traces": int(len(inc_traces)),
                "exact_log_trace_matches": int(inc_logs["exact_trace_match"].sum()),
                "unexpected_service_edges_observed": int(len(inc_unexp)),
                "affected_service_metric_shifts": metric_shifts,
            },
            "relevant_logs": _json_safe_records(
                inc_logs[["timestamp_utc", "service_name", "severity", "message", "trace_id", "scenario_id", "incident_id"]],
                max_rows=max_inline_records,
            ),
            "relevant_metrics": _json_safe_records(
                post_m[["timestamp_utc", "service_name", "cpu_usage", "memory_usage", "request_count", "error_rate", "response_latency_ms", "scenario_id", "incident_id"]],
                max_rows=max_inline_records,
            ),
            "relevant_traces": _json_safe_records(
                inc_traces[["trace_id", "span_id", "parent_span_id", "service_name", "operation_name", "start_timestamp_utc", "duration_ms", "status", "scenario_id", "incident_id"]],
                max_rows=max_inline_records,
            ),
            "source_references": {
                "processed_logs": str(processed_run_dir / "logs.parquet"),
                "processed_metrics": str(processed_run_dir / "metrics.parquet"),
                "processed_traces": str(processed_run_dir / "traces.parquet"),
                "correlated_windows": str(windows_path),
            },
        })

    incidents_path = out_dir / "incidents.json"
    with incidents_path.open("w", encoding="utf-8") as f:
        json.dump(incident_records, f, indent=2)

    unexpected_path = out_dir / "unexpected_edges.parquet"
    atomic_write_parquet(unexpected_edges_df, unexpected_path, compression="zstd")

    summary = {
        "run_id": run_id,
        "correlated_at_utc": datetime.now(timezone.utc).isoformat(),
        "total_correlated_windows": int(len(windows)),
        "baseline_windows": int((~windows["is_incident_window"]).sum()),
        "incident_windows": int(windows["is_incident_window"].sum()),
        "three_modal_windows": int((windows["modalities_present_count"] == 3).sum()),
        "exact_log_trace_matches_total": exact_log_trace_matches,
        "unexpected_service_edges_total": int(len(unexpected_edges_df)),
        "incidents_built": len(incident_records),
        "files": {
            "correlated_windows_parquet": str(windows_path),
            "incidents_json": str(incidents_path),
            "unexpected_edges_parquet": str(unexpected_path),
        },
        "correlation_note": NON_CAUSAL_DISCLAIMER,
    }
    with (out_dir / "correlation_summary.json").open("w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    return summary
