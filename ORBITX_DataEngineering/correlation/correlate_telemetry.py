"""Phase 4: Correlate processed logs, metrics, and traces per RCAEval RE2 case.

Correlation hierarchy (never overstating inferred links as verified facts):
1. `exact_identifier`: Trace-ID / Span-ID match verified in data (e.g., explicit
   `trace_id=...` inside logs matching `traces.parquet`, plus within-trace
   parent-child span links).
2. `time_based_service_window`: Same `case_id`, canonical `service_name`, and
   aligned 1-second UTC bucket (`timestamp_second_utc`).
3. `inferred_temporal_cooccurrence`: Post-injection cross-service events sharing
   the incident fault window without direct identifier links.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from correlation.correlation_utils import (  # noqa: E402
    CORRELATED_SUMMARIES_DIR,
    CORRELATED_WINDOWS_DIR,
    CORRELATION_INDEX_PATH,
    LOG_ERROR_TEXT_REGEX,
    LOG_TRACE_STATS_PATH,
    METRIC_PIVOT_COLS,
    build_source_ref_string,
    classify_window_correlation,
    ensure_correlation_dirs,
    extract_explicit_trace_ids,
    safe_float,
    write_parquet_atomic,
)
from correlation.correlation_validator import (  # noqa: E402
    validate_correlated_window_file,
    validate_correlation_index,
)
from preprocessing.common import (  # noqa: E402
    MANIFEST_CSV_PATH,
    PROCESSED_LOGS_DIR,
    PROCESSED_METRICS_LONG_DIR,
    PROCESSED_TRACES_DIR,
    REPORTS_DIR,
    format_bytes,
)


def _aggregate_logs(
    logs_path: Path,
    valid_trace_ids: set[str],
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Aggregate processed logs to (timestamp_second_utc, service_name) and test ID matching."""
    cols = ["timestamp_utc", "service_name", "log_level", "message", "is_exact_duplicate"]
    df = pd.read_parquet(logs_path, columns=cols)
    df["timestamp_second_utc"] = df["timestamp_utc"].dt.floor("s")

    # Check for explicit trace_id references inside log messages
    explicit_ids = extract_explicit_trace_ids(df["message"])
    explicit_present = explicit_ids.notna()
    matched_trace_mask = explicit_present & explicit_ids.isin(valid_trace_ids) if valid_trace_ids else pd.Series(False, index=df.index)

    level_upper = df["log_level"].astype("string").str.upper()
    has_explicit_error = level_upper.isin(["ERROR", "FATAL"]).fillna(False)
    has_explicit_warn = (level_upper == "WARN").fillna(False)
    has_text_error = df["message"].astype("string").str.contains(LOG_ERROR_TEXT_REGEX, na=False)

    work = pd.DataFrame({
        "timestamp_second_utc": df["timestamp_second_utc"],
        "service_name": df["service_name"].astype("string"),
        "is_dup": df["is_exact_duplicate"].astype("int8"),
        "is_error_explicit": has_explicit_error.astype("int8"),
        "is_warn_explicit": has_explicit_warn.astype("int8"),
        "is_error_text": has_text_error.astype("int8"),
        "has_exact_trace_match": matched_trace_mask.astype("int8"),
    })
    agg = work.groupby(["timestamp_second_utc", "service_name"], as_index=False, observed=True).agg(
        log_count=("is_dup", "size"),
        log_duplicate_count=("is_dup", "sum"),
        log_error_level_count=("is_error_explicit", "sum"),
        log_warn_level_count=("is_warn_explicit", "sum"),
        log_error_keyword_count=("is_error_text", "sum"),
        log_exact_trace_match_count=("has_exact_trace_match", "sum"),
    )

    log_meta = {
        "log_rows_total": int(len(df)),
        "log_explicit_trace_id_candidates": int(explicit_present.sum()),
        "log_exact_trace_id_matches": int(matched_trace_mask.sum()),
        "log_error_level_total": int(has_explicit_error.sum()),
        "log_warn_level_total": int(has_explicit_warn.sum()),
        "log_error_keyword_total": int(has_text_error.sum()),
        "log_services": sorted(df["service_name"].dropna().astype(str).unique().tolist()),
    }
    return agg, log_meta


def _aggregate_metrics(metrics_long_path: Path) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Pivot processed long metrics to (timestamp_second_utc, service_name) wide-by-metric table."""
    cols = ["timestamp_utc", "service_name", "metric_name", "metric_value", "is_missing"]
    df = pd.read_parquet(metrics_long_path, columns=cols)
    df["timestamp_second_utc"] = df["timestamp_utc"].dt.floor("s")

    non_missing = df.loc[~df["is_missing"]].copy()
    if len(non_missing) > 0:
        piv = (
            non_missing.pivot_table(
                index=["timestamp_second_utc", "service_name"],
                columns="metric_name",
                values="metric_value",
                aggfunc="mean",
                observed=True,
            )
            .reset_index()
        )
        piv.columns.name = None
    else:
        piv = pd.DataFrame(columns=["timestamp_second_utc", "service_name"])

    # Rename metric columns cleanly with `metric_` prefix
    rename_map = {}
    for mcol in METRIC_PIVOT_COLS:
        if mcol in piv.columns:
            rename_map[mcol] = f"metric_{mcol}"
    piv.rename(columns=rename_map, inplace=True)

    counts = (
        df.groupby(["timestamp_second_utc", "service_name"], as_index=False, observed=True)
        .agg(
            metric_cell_count=("is_missing", "size"),
            metric_observed_count=("is_missing", lambda s: int((~s).sum())),
        )
    )
    merged = counts.merge(piv, on=["timestamp_second_utc", "service_name"], how="left")

    metric_meta = {
        "metric_long_rows_total": int(len(df)),
        "metric_observed_rows": int((~df["is_missing"]).sum()),
        "metric_services": sorted(df["service_name"].dropna().astype(str).unique().tolist()),
    }
    return merged, metric_meta


def _aggregate_traces(traces_path: Path) -> tuple[pd.DataFrame, set[str], dict[str, Any]]:
    """Aggregate processed spans to (timestamp_second_utc, service_name) and collect trace IDs."""
    cols = [
        "trace_id",
        "span_id",
        "parent_span_id",
        "service_name",
        "start_time_utc",
        "duration_ms",
        "is_error_status",
        "is_root_span",
        "has_missing_parent",
        "is_incomplete_trace",
    ]
    df = pd.read_parquet(traces_path, columns=cols)
    df["timestamp_second_utc"] = df["start_time_utc"].dt.floor("s")
    valid_trace_ids = set(df["trace_id"].dropna().astype(str).unique().tolist())

    work = pd.DataFrame({
        "timestamp_second_utc": df["timestamp_second_utc"],
        "service_name": df["service_name"].astype("string"),
        "trace_id": df["trace_id"],
        "duration_ms": df["duration_ms"].astype("float64"),
        "is_err": df["is_error_status"].fillna(False).astype("int8"),
        "is_root": df["is_root_span"].astype("int8"),
        "is_orphan": df["has_missing_parent"].astype("int8"),
        "is_incomp": df["is_incomplete_trace"].astype("int8"),
    })
    agg = work.groupby(["timestamp_second_utc", "service_name"], as_index=False, observed=True).agg(
        trace_span_count=("duration_ms", "size"),
        trace_unique_count=("trace_id", "nunique"),
        trace_error_span_count=("is_err", "sum"),
        trace_root_span_count=("is_root", "sum"),
        trace_orphan_span_count=("is_orphan", "sum"),
        trace_incomplete_span_count=("is_incomp", "sum"),
        trace_mean_duration_ms=("duration_ms", "mean"),
        trace_max_duration_ms=("duration_ms", "max"),
    )

    # Exact identifier-based within-trace parent->child link count
    parent_linked = df["parent_span_id"].notna() & (~df["has_missing_parent"])
    trace_meta = {
        "trace_spans_total": int(len(df)),
        "trace_unique_total": int(len(valid_trace_ids)),
        "trace_exact_parent_child_links": int(parent_linked.sum()),
        "trace_orphan_spans_total": int(df["has_missing_parent"].sum()),
        "trace_error_spans_total": int(df["is_error_status"].fillna(False).sum()),
        "trace_services": sorted(df["service_name"].dropna().astype(str).unique().tolist()),
    }
    return agg, valid_trace_ids, trace_meta


def correlate_single_case(row: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Correlate all available modalities for one RE2 failure case."""
    case_id = str(row["case_id"])
    dataset = str(row["dataset"])
    system = str(row["system"]).lower()
    root_cause_svc = str(row["root_cause_service"]).strip().lower()
    inject_time = int(row["inject_time_file"]) if pd.notna(row.get("inject_time_file")) else int(row["inject_time_index"])
    inject_ts_utc = pd.Timestamp(inject_time, unit="s", tz="UTC")

    logs_path = PROCESSED_LOGS_DIR / f"{case_id}.parquet"
    metrics_long_path = PROCESSED_METRICS_LONG_DIR / f"{case_id}.parquet"
    traces_path = PROCESSED_TRACES_DIR / f"{case_id}.parquet"

    has_logs_file = logs_path.exists()
    has_metrics_file = metrics_long_path.exists()
    has_traces_file = traces_path.exists()

    # Load traces first so log messages can be tested for exact trace_id matches
    valid_trace_ids: set[str] = set()
    trace_agg: pd.DataFrame | None = None
    trace_meta: dict[str, Any] = {
        "trace_spans_total": 0,
        "trace_unique_total": 0,
        "trace_exact_parent_child_links": 0,
        "trace_orphan_spans_total": 0,
        "trace_error_spans_total": 0,
        "trace_services": [],
    }
    if has_traces_file:
        trace_agg, valid_trace_ids, trace_meta = _aggregate_traces(traces_path)

    log_agg: pd.DataFrame | None = None
    log_meta: dict[str, Any] = {
        "log_rows_total": 0,
        "log_explicit_trace_id_candidates": 0,
        "log_exact_trace_id_matches": 0,
        "log_error_level_total": 0,
        "log_warn_level_total": 0,
        "log_error_keyword_total": 0,
        "log_services": [],
    }
    if has_logs_file:
        log_agg, log_meta = _aggregate_logs(logs_path, valid_trace_ids)

    metric_agg: pd.DataFrame | None = None
    metric_meta: dict[str, Any] = {
        "metric_long_rows_total": 0,
        "metric_observed_rows": 0,
        "metric_services": [],
    }
    if has_metrics_file:
        metric_agg, metric_meta = _aggregate_metrics(metrics_long_path)

    # Outer-join aligned (timestamp_second_utc, service_name) frames without forcing matches
    frames = [f for f in (metric_agg, log_agg, trace_agg) if f is not None and len(f) > 0]
    if not frames:
        raise ValueError(f"No processed telemetry available for case {case_id}")

    merged = frames[0]
    for nxt in frames[1:]:
        merged = merged.merge(nxt, on=["timestamp_second_utc", "service_name"], how="outer")

    merged["timestamp_second_utc"] = pd.to_datetime(merged["timestamp_second_utc"], utc=True)
    merged["service_name"] = merged["service_name"].astype("string")

    # Fill presence flags cleanly (missing modality != zero events when file absent)
    merged["has_logs"] = merged["log_count"].notna() if "log_count" in merged.columns else False
    merged["has_metrics"] = (
        (merged["metric_observed_count"].fillna(0) > 0) if "metric_observed_count" in merged.columns else False
    )
    merged["has_traces"] = (
        merged["trace_span_count"].notna() if "trace_span_count" in merged.columns else False
    )
    merged["modalities_present_count"] = (
        merged["has_logs"].astype("int8")
        + merged["has_metrics"].astype("int8")
        + merged["has_traces"].astype("int8")
    )

    # Ensure consistent metric & count columns exist even when a modality is absent for a system
    for col in (
        "log_count", "log_duplicate_count", "log_error_level_count", "log_warn_level_count",
        "log_error_keyword_count", "log_exact_trace_match_count",
        "metric_cell_count", "metric_observed_count",
        "trace_span_count", "trace_unique_count", "trace_error_span_count",
        "trace_root_span_count", "trace_orphan_span_count", "trace_incomplete_span_count",
    ):
        if col not in merged.columns:
            merged[col] = pd.Series(pd.NA, index=merged.index, dtype="Int64")
        else:
            merged[col] = merged[col].astype("Int64")

    for col in ("trace_mean_duration_ms", "trace_max_duration_ms"):
        if col not in merged.columns:
            merged[col] = np.nan

    for mcol in METRIC_PIVOT_COLS:
        cname = f"metric_{mcol}"
        if cname not in merged.columns:
            merged[cname] = np.nan

    # Add case context & transparent correlation method tags
    merged["case_id"] = case_id
    merged["dataset"] = dataset
    merged["system"] = system
    merged["is_fault_window"] = (merged["timestamp_second_utc"] >= inject_ts_utc).astype(bool)
    merged["seconds_from_injection"] = (
        (merged["timestamp_second_utc"] - inject_ts_utc).dt.total_seconds().astype("int64")
    )
    merged["is_root_cause_service"] = (merged["service_name"] == root_cause_svc).astype(bool)

    exact_match_col = merged["log_exact_trace_match_count"].fillna(0).astype("int64")
    method_series = np.where(
        exact_match_col > 0,
        "exact_identifier_and_time_window",
        np.where(
            merged["modalities_present_count"] >= 2,
            "time_based_service_window",
            "single_modality_case_only",
        ),
    )
    merged["correlation_method"] = pd.Series(method_series, index=merged.index, dtype="string")
    merged["correlation_confidence"] = pd.Series(
        np.where(
            exact_match_col > 0,
            "exact_id_verified",
            np.where(
                merged["modalities_present_count"] >= 2,
                "time_window_aligned",
                "case_level_only",
            ),
        ),
        index=merged.index,
        dtype="string",
    )
    # Flag post-injection non-root-cause service windows as inferred temporal co-occurrence
    merged["is_inferred_cooccurrence_window"] = (
        merged["is_fault_window"] & (~merged["is_root_cause_service"])
    ).astype(bool)
    merged["source_references"] = build_source_ref_string(
        case_id, has_logs_file, has_metrics_file, has_traces_file
    )

    merged = merged.sort_values(
        ["timestamp_second_utc", "service_name"], kind="mergesort"
    ).reset_index(drop=True)

    # Canonical column order
    front_cols = [
        "case_id", "dataset", "system", "timestamp_second_utc", "seconds_from_injection",
        "service_name", "is_fault_window", "is_root_cause_service",
        "has_logs", "has_metrics", "has_traces", "modalities_present_count",
        "correlation_method", "correlation_confidence", "is_inferred_cooccurrence_window",
    ]
    ordered_cols = front_cols + [c for c in merged.columns if c not in front_cols]
    merged = merged[ordered_cols]

    window_path = CORRELATED_WINDOWS_DIR / f"{case_id}.parquet"
    write_parquet_atomic(merged, window_path)
    val = validate_correlated_window_file(window_path, case_id)

    # Build concise per-case summary JSON (feeds Phase 5 directly!)
    rc_pre = merged[(merged["is_root_cause_service"]) & (~merged["is_fault_window"])]
    rc_post = merged[(merged["is_root_cause_service"]) & (merged["is_fault_window"])]

    metric_shifts: dict[str, dict[str, float | None]] = {}
    for mcol in METRIC_PIVOT_COLS:
        cname = f"metric_{mcol}"
        pre_mean = safe_float(rc_pre[cname].mean()) if len(rc_pre) > 0 else None
        post_mean = safe_float(rc_post[cname].mean()) if len(rc_post) > 0 else None
        delta = (
            round(post_mean - pre_mean, 6)
            if (pre_mean is not None and post_mean is not None)
            else None
        )
        pct_change = (
            round(100.0 * (post_mean - pre_mean) / abs(pre_mean), 2)
            if (pre_mean is not None and post_mean is not None and abs(pre_mean) > 1e-9)
            else None
        )
        if pre_mean is not None or post_mean is not None:
            metric_shifts[mcol] = {
                "pre_mean": pre_mean,
                "post_mean": post_mean,
                "delta": delta,
                "pct_change": pct_change,
            }

    all_services = sorted(
        set(log_meta["log_services"])
        | set(metric_meta["metric_services"])
        | set(trace_meta["trace_services"])
    )
    missing_modalities = [
        name for name, present in [
            ("logs", has_logs_file),
            ("metrics", has_metrics_file),
            ("traces", has_traces_file),
        ] if not present
    ]
    n_multi = int((merged["modalities_present_count"] >= 2).sum())
    n_three = int((merged["modalities_present_count"] == 3).sum())
    n_exact_id = int((exact_match_col > 0).sum())

    summary_json = {
        "case_id": case_id,
        "dataset": dataset,
        "system": system,
        "root_cause_service": root_cause_svc,
        "fault": str(row["fault"]),
        "injection_timestamp_utc": inject_ts_utc.isoformat(),
        "time_start_utc": merged["timestamp_second_utc"].min().isoformat(),
        "time_end_utc": merged["timestamp_second_utc"].max().isoformat(),
        "has_logs": has_logs_file,
        "has_metrics": has_metrics_file,
        "has_traces": has_traces_file,
        "missing_modalities": missing_modalities,
        "correlated_window_rows": int(len(merged)),
        "multi_modal_window_rows": n_multi,
        "three_modal_window_rows": n_three,
        "exact_id_window_rows": n_exact_id,
        "inferred_cooccurrence_rows": int(merged["is_inferred_cooccurrence_window"].sum()),
        "unique_services_observed": len(all_services),
        "services_observed": all_services,
        "logs_summary": log_meta,
        "metrics_summary": metric_meta,
        "traces_summary": trace_meta,
        "root_cause_service_telemetry_shifts": {
            "pre_injection_windows": int(len(rc_pre)),
            "post_injection_windows": int(len(rc_post)),
            "metrics": metric_shifts,
            "trace_mean_duration_ms_pre": safe_float(rc_pre["trace_mean_duration_ms"].mean()) if len(rc_pre) > 0 else None,
            "trace_mean_duration_ms_post": safe_float(rc_post["trace_mean_duration_ms"].mean()) if len(rc_post) > 0 else None,
            "trace_error_spans_pre": int(rc_pre["trace_error_span_count"].fillna(0).sum()),
            "trace_error_spans_post": int(rc_post["trace_error_span_count"].fillna(0).sum()),
            "log_error_level_pre": int(rc_pre["log_error_level_count"].fillna(0).sum()),
            "log_error_level_post": int(rc_post["log_error_level_count"].fillna(0).sum()),
            "log_error_keyword_pre": int(rc_pre["log_error_keyword_count"].fillna(0).sum()),
            "log_error_keyword_post": int(rc_post["log_error_keyword_count"].fillna(0).sum()),
        },
        "correlation_window_file": f"data/correlated/service_windows/{case_id}.parquet",
        "source_references": build_source_ref_string(
            case_id, has_logs_file, has_metrics_file, has_traces_file
        ),
        "validation_passed": bool(val["valid"]),
        "validation_errors": val["errors"],
    }
    summary_path = CORRELATED_SUMMARIES_DIR / f"{case_id}.json"
    with summary_path.open("w", encoding="utf-8") as f:
        json.dump(summary_json, f, indent=2)

    index_row = {
        "case_id": case_id,
        "dataset": dataset,
        "system": system,
        "fault": str(row["fault"]),
        "root_cause_service": root_cause_svc,
        "status": "ok" if val["valid"] else "error",
        "has_logs": has_logs_file,
        "has_metrics": has_metrics_file,
        "has_traces": has_traces_file,
        "modalities_available_count": int(has_logs_file) + int(has_metrics_file) + int(has_traces_file),
        "missing_modalities": ";".join(missing_modalities),
        "correlated_window_rows": int(len(merged)),
        "multi_modal_window_rows": n_multi,
        "three_modal_window_rows": n_three,
        "exact_id_log_trace_matches": log_meta["log_exact_trace_id_matches"],
        "exact_parent_child_span_links": trace_meta["trace_exact_parent_child_links"],
        "inferred_cooccurrence_rows": int(merged["is_inferred_cooccurrence_window"].sum()),
        "log_rows_total": log_meta["log_rows_total"],
        "metric_observed_rows": metric_meta["metric_observed_rows"],
        "trace_spans_total": trace_meta["trace_spans_total"],
        "primary_correlation_method": classify_window_correlation(
            has_logs_file, has_metrics_file, has_traces_file, log_meta["log_exact_trace_id_matches"]
        ),
        "window_file": f"data/correlated/service_windows/{case_id}.parquet",
        "summary_file": f"data/correlated/case_summaries/{case_id}.json",
        "validation_passed": bool(val["valid"]),
        "errors": ";".join(val["errors"]),
    }
    log_trace_row = {
        "case_id": case_id,
        "dataset": dataset,
        "system": system,
        "has_logs": has_logs_file,
        "has_traces": has_traces_file,
        "log_rows_total": log_meta["log_rows_total"],
        "log_explicit_trace_id_candidates": log_meta["log_explicit_trace_id_candidates"],
        "log_exact_trace_id_matches": log_meta["log_exact_trace_id_matches"],
        "trace_unique_total": trace_meta["trace_unique_total"],
        "trace_exact_parent_child_links": trace_meta["trace_exact_parent_child_links"],
        "trace_orphan_spans_total": trace_meta["trace_orphan_spans_total"],
    }
    return index_row, log_trace_row


def write_phase4_report(index_df: pd.DataFrame, elapsed_s: float, generated_at: str) -> None:
    """Write human-readable Markdown and JSON Phase 4 reports."""
    val_summary = validate_correlation_index(index_df, expected_cases=len(index_df))
    total_size = sum(p.stat().st_size for p in CORRELATED_WINDOWS_DIR.glob("*.parquet"))

    lines = [
        "# Phase 4: Telemetry Correlation Report",
        "",
        f"- **Generated (UTC)**: `{generated_at}`",
        f"- **Elapsed Time**: `{elapsed_s:.2f} s`",
        f"- **Cases Processed**: `{len(index_df)}`",
        f"- **Correlated Windows Storage**: `{format_bytes(total_size)}` (`data/correlated/service_windows/`)",
        f"- **Validation Status**: **{'PASS' if val_summary['valid'] else 'FAIL'}**",
        "",
        "## 1. Overall Correlation Coverage",
        "",
        "| Metric | Value |",
        "|---|---:|",
        f"| Cases processed | {len(index_df)} |",
        f"| Cases with >= 2 correlated modalities | {int((index_df['modalities_available_count'] >= 2).sum())} |",
        f"| Cases with all 3 modalities (logs + metrics + traces) | {int((index_df['modalities_available_count'] == 3).sum())} |",
        f"| Total correlated `(case, service, second)` windows | {int(index_df['correlated_window_rows'].sum()):,} |",
        f"| Multi-modal windows (`>= 2` modalities aligned) | {int(index_df['multi_modal_window_rows'].sum()):,} |",
        f"| Three-modal windows (logs + metrics + traces aligned) | {int(index_df['three_modal_window_rows'].sum()):,} |",
        f"| Exact identifier links: log -> trace (`trace_id` match) | {int(index_df['exact_id_log_trace_matches'].sum()):,} |",
        f"| Exact identifier links: trace parent -> child spans | {int(index_df['exact_parent_child_span_links'].sum()):,} |",
        f"| Inferred post-injection cross-service co-occurrence windows | {int(index_df['inferred_cooccurrence_rows'].sum()):,} |",
        f"| Failed / error cases | {int((index_df['status'] == 'error').sum())} |",
        "",
        "## 2. Breakdown by System",
        "",
        "| Dataset | Cases | Windows | Multi-Modal Windows | 3-Modal Windows | Log->Trace Exact IDs | Trace Parent->Child Links | Missing Modalities |",
        "|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for ds, grp in index_df.groupby("dataset"):
        miss = grp["missing_modalities"].replace("", "none").value_counts().to_dict()
        lines.append(
            f"| {ds} | {len(grp)} | {int(grp['correlated_window_rows'].sum()):,} | "
            f"{int(grp['multi_modal_window_rows'].sum()):,} | "
            f"{int(grp['three_modal_window_rows'].sum()):,} | "
            f"{int(grp['exact_id_log_trace_matches'].sum()):,} | "
            f"{int(grp['exact_parent_child_span_links'].sum()):,} | {miss} |"
        )

    lines.extend([
        "",
        "## 3. Correlation Methods Used (Strictly Distinguished)",
        "",
        "1. **Exact identifier correlation (`exact_id_verified`)**:",
        "   - Verified parent-child span links (`parent_span_id -> span_id`) within traces.",
        "   - Explicit `trace_id` references extracted from log messages and matched to `traces.parquet` (0 matches where apps do not log trace IDs — never fabricated!).",
        "2. **Time-based correlation (`time_window_aligned`)**:",
        "   - Aligns logs, metrics, and traces on exact `(case_id, canonical service_name, timestamp_second_utc)` with explicit `seconds_from_injection` and `is_fault_window`.",
        "3. **Inferred temporal co-occurrence (`is_inferred_cooccurrence_window=True`)**:",
        "   - Marks non-root-cause service windows occurring after fault injection; explicitly separated from exact verified links.",
        "",
        "## 4. Missing Telemetry & Limitations",
        "",
        f"- **Missing traces**: {int((~index_df['has_traces']).sum())} case(s) (all 90 `RE2-SS` Sock Shop cases).",
        f"- **Missing logs**: {index_df.loc[~index_df['has_logs'], 'case_id'].tolist()}.",
        "- **Lack of trace IDs in logs**: Logs in RCAEval generally do not embed OpenTelemetry `trace_id`/`span_id` fields, so log-to-trace linkage relies primarily on `time_based_service_window` alignment rather than exact identifier joins.",
        "- **No forced links**: Single-modality windows are honestly tagged `single_modality_case_only` rather than padded with fabricated cross-modality rows.",
        "",
    ])
    (REPORTS_DIR / "phase4_correlation_report.md").write_text("\n".join(lines), encoding="utf-8")

    with (REPORTS_DIR / "phase4_correlation_stats.json").open("w", encoding="utf-8") as f:
        json.dump(
            {
                "generated_at_utc": generated_at,
                "elapsed_seconds": elapsed_s,
                "validation": val_summary,
                "total_storage_bytes": int(total_size),
            },
            f,
            indent=2,
        )


def run_correlation(limit: int | None = None, case_ids: list[str] | None = None) -> pd.DataFrame:
    """Execute Phase 4 telemetry correlation across processed RE2 cases."""
    ensure_correlation_dirs()
    start = time.monotonic()

    manifest_df = pd.read_csv(MANIFEST_CSV_PATH)
    if case_ids:
        manifest_df = manifest_df[manifest_df["case_id"].isin(set(case_ids))].copy()
    if limit is not None:
        manifest_df = manifest_df.head(limit).copy()

    index_rows: list[dict[str, Any]] = []
    lt_rows: list[dict[str, Any]] = []
    total = len(manifest_df)
    print(f"[Phase 4] Correlating telemetry for {total} case(s)...")

    for idx, row in enumerate(manifest_df.to_dict(orient="records"), start=1):
        cid = str(row["case_id"])
        if idx == 1 or idx % 30 == 0 or idx == total:
            print(f"  [{idx}/{total}] Correlating {cid}...")
        try:
            idx_row, lt_row = correlate_single_case(row)
        except Exception as exc:
            idx_row = {
                "case_id": cid,
                "dataset": str(row.get("dataset", "unknown")),
                "system": str(row.get("system", "unknown")),
                "fault": str(row.get("fault", "unknown")),
                "root_cause_service": str(row.get("root_cause_service", "unknown")),
                "status": "error",
                "has_logs": False,
                "has_metrics": False,
                "has_traces": False,
                "modalities_available_count": 0,
                "missing_modalities": "error",
                "correlated_window_rows": 0,
                "multi_modal_window_rows": 0,
                "three_modal_window_rows": 0,
                "exact_id_log_trace_matches": 0,
                "exact_parent_child_span_links": 0,
                "inferred_cooccurrence_rows": 0,
                "log_rows_total": 0,
                "metric_observed_rows": 0,
                "trace_spans_total": 0,
                "primary_correlation_method": "error",
                "window_file": None,
                "summary_file": None,
                "validation_passed": False,
                "errors": f"{type(exc).__name__}: {exc}",
            }
            lt_row = {
                "case_id": cid,
                "dataset": str(row.get("dataset", "unknown")),
                "system": str(row.get("system", "unknown")),
                "has_logs": False,
                "has_traces": False,
                "log_rows_total": 0,
                "log_explicit_trace_id_candidates": 0,
                "log_exact_trace_id_matches": 0,
                "trace_unique_total": 0,
                "trace_exact_parent_child_links": 0,
                "trace_orphan_spans_total": 0,
            }
        index_rows.append(idx_row)
        lt_rows.append(lt_row)

    index_df = pd.DataFrame(index_rows)
    lt_df = pd.DataFrame(lt_rows)
    write_parquet_atomic(index_df, CORRELATION_INDEX_PATH)
    write_parquet_atomic(lt_df, LOG_TRACE_STATS_PATH)

    elapsed_s = round(time.monotonic() - start, 2)
    generated_at = datetime.now(timezone.utc).isoformat()
    if limit is None and case_ids is None:
        write_phase4_report(index_df, elapsed_s, generated_at)

    print(
        f"[Phase 4 DONE] cases={len(index_df)} | "
        f"windows={int(index_df['correlated_window_rows'].sum()):,} | "
        f"multi_modal={int(index_df['multi_modal_window_rows'].sum()):,} | "
        f"exact_log_trace_ids={int(index_df['exact_id_log_trace_matches'].sum()):,} | "
        f"exact_span_links={int(index_df['exact_parent_child_span_links'].sum()):,} | "
        f"errors={int((index_df['status'] == 'error').sum())} | elapsed={elapsed_s:.2f}s"
    )
    return index_df


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run Phase 4 telemetry correlation.")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--cases", nargs="*", default=None)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    df = run_correlation(limit=args.limit, case_ids=args.cases)
    return 0 if (df["status"] == "ok").all() else 1


if __name__ == "__main__":
    sys.exit(main())
