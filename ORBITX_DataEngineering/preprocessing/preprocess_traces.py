"""Phase 3: Distributed traces preprocessor for RCAEval RE2 Parquet files."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from preprocessing.common import (
    PROCESSED_TRACES_DIR,
    QUARANTINE_TRACES_DIR,
    atomic_write_parquet,
    build_case_metadata,
    compute_fault_window_flag,
    make_quarantine_reason_series,
    normalize_service_series,
    parse_unix_timestamps_utc,
    relative_source_path,
)
from preprocessing.validation import (
    validate_parquet_readable,
    validate_processed_parquet,
    validate_required_columns,
    validate_trace_relationships,
    write_quarantine_parquet,
)

REQUIRED_RAW_TRACE_COLS = [
    "traceID",
    "spanID",
    "serviceName",
    "operationName",
    "parentSpanID",
    "startTimeMillis",
    "startTime",
    "duration",
]
REQUIRED_PROCESSED_TRACE_COLS = [
    "case_id",
    "dataset",
    "system",
    "trace_id",
    "span_id",
    "parent_span_id",
    "service_name",
    "original_service_name",
    "service_alias_applied",
    "method_name",
    "operation_name",
    "time_raw",
    "start_time_utc",
    "timestamp_source",
    "start_time_us_raw",
    "start_time_millis_raw",
    "duration_us_raw",
    "duration_ms",
    "status_code",
    "is_error_status",
    "is_root_span",
    "has_missing_parent",
    "has_self_parent",
    "is_incomplete_trace",
    "is_duplicate_span_id",
    "is_fault_window",
    "source_file",
]
EXPECTED_PROCESSED_TRACE_KINDS = {
    "case_id": "string",
    "trace_id": "string",
    "span_id": "string",
    "service_name": "string",
    "start_time_utc": "datetime_utc",
    "duration_us_raw": "numeric",
    "duration_ms": "numeric",
    "is_root_span": "boolean",
    "has_missing_parent": "boolean",
    "is_incomplete_trace": "boolean",
    "source_file": "string",
}

_DEDUP_COLS = [
    "traceID",
    "spanID",
    "parentSpanID",
    "serviceName",
    "operationName",
    "startTime",
    "duration",
    "statusCode",
]


def preprocess_traces_file(
    raw_path: Path,
    case_meta: dict[str, Any],
    output_dir: Path = PROCESSED_TRACES_DIR,
    quarantine_dir: Path = QUARANTINE_TRACES_DIR,
) -> dict[str, Any]:
    """Validate, standardize, analyze span relationships, and export traces Parquet."""
    meta = build_case_metadata(case_meta)
    case_id = meta["case_id"]
    source_ref = relative_source_path(raw_path)

    stats: dict[str, Any] = {
        "case_id": case_id,
        "dataset": meta["dataset"],
        "system": meta["system"],
        "source_file": source_ref,
        "status": "ok",
        "records_read": 0,
        "valid_records": 0,
        "invalid_records": 0,
        "exact_duplicate_spans": 0,
        "quarantined_records": 0,
        "missing_trace_id": 0,
        "missing_span_id": 0,
        "missing_service_name": 0,
        "invalid_start_timestamp": 0,
        "timestamp_fallback_to_ms": 0,
        "invalid_duration": 0,
        "null_method_name": 0,
        "null_status_code": 0,
        "error_status_spans": 0,
        "unique_traces": 0,
        "root_spans": 0,
        "missing_parent_spans": 0,
        "self_parent_spans": 0,
        "duplicate_span_ids_after_dedup": 0,
        "incomplete_traces": 0,
        "service_alias_applied_count": 0,
        "output_file": None,
        "quarantine_file": None,
        "validation_passed": False,
        "errors": [],
        "warnings": [],
    }

    readable, read_info = validate_parquet_readable(raw_path)
    if not readable:
        stats["status"] = "error"
        stats["errors"].append(f"unreadable_parquet:{read_info['error']}")
        return stats

    df = pd.read_parquet(raw_path)
    stats["records_read"] = int(len(df))
    if len(df) == 0:
        stats["status"] = "warning_empty"
        stats["warnings"].append("empty_raw_traces_file")
        return stats

    cols_ok, missing_cols = validate_required_columns(df, REQUIRED_RAW_TRACE_COLS)
    if not cols_ok:
        stats["status"] = "error"
        stats["errors"].append(f"missing_required_columns:{missing_cols}")
        return stats

    trace_id = df["traceID"].astype("string").str.strip()
    span_id = df["spanID"].astype("string").str.strip()
    parent_span_id = df["parentSpanID"].astype("string").str.strip()
    raw_service = df["serviceName"].astype("string")

    missing_trace_mask = trace_id.isna() | (trace_id == "")
    missing_span_mask = span_id.isna() | (span_id == "")
    service_name, alias_applied = normalize_service_series(raw_service, meta["system"])
    missing_svc_mask = service_name.isna() | (service_name == "")

    stats["missing_trace_id"] = int(missing_trace_mask.sum())
    stats["missing_span_id"] = int(missing_span_mask.sum())
    stats["missing_service_name"] = int(missing_svc_mask.sum())

    # Timestamp normalization: prefer startTime (Unix us), fall back to startTimeMillis (Unix ms)
    ts_us, valid_us_mask = parse_unix_timestamps_utc(df["startTime"], unit="us")
    need_fallback = ~valid_us_mask
    if need_fallback.any():
        ts_ms, valid_ms_mask = parse_unix_timestamps_utc(
            df.loc[need_fallback, "startTimeMillis"], unit="ms"
        )
        start_time_utc = ts_us.copy()
        start_time_utc.loc[need_fallback] = ts_ms
        ts_source = pd.Series("startTime_us", index=df.index, dtype="string")
        ts_source.loc[need_fallback & valid_ms_mask] = "startTimeMillis_ms"
        ts_source.loc[need_fallback & ~valid_ms_mask] = "invalid"
        valid_ts_mask = start_time_utc.notna()
        stats["timestamp_fallback_to_ms"] = int((need_fallback & valid_ms_mask).sum())
    else:
        start_time_utc = ts_us
        ts_source = pd.Series("startTime_us", index=df.index, dtype="string")
        valid_ts_mask = valid_us_mask

    invalid_ts_mask = ~valid_ts_mask
    stats["invalid_start_timestamp"] = int(invalid_ts_mask.sum())

    # Duration validation (microseconds): reject null, non-finite, or negative durations
    dur_numeric = pd.to_numeric(df["duration"], errors="coerce")
    dur_arr = dur_numeric.to_numpy(dtype="float64", na_value=np.nan)
    invalid_dur_mask = pd.Series(
        (~np.isfinite(dur_arr)) | (dur_arr < 0),
        index=df.index,
        dtype=bool,
    )
    stats["invalid_duration"] = int(invalid_dur_mask.sum())

    # Exact duplicate span detection (keep first valid copy; quarantine exact duplicate copies)
    dedup_subset = [c for c in _DEDUP_COLS if c in df.columns]
    exact_dup_mask = df.duplicated(subset=dedup_subset, keep="first").astype(bool)

    invalid_core_mask = (
        missing_trace_mask | missing_span_mask | missing_svc_mask | invalid_ts_mask | invalid_dur_mask
    )
    # Only tag exact_duplicate_span on rows that are otherwise structurally valid
    dup_to_quarantine = exact_dup_mask & ~invalid_core_mask
    stats["invalid_records"] = int(invalid_core_mask.sum())
    stats["exact_duplicate_spans"] = int(exact_dup_mask.sum())

    quarantine_mask = invalid_core_mask | dup_to_quarantine
    quarantine_path = quarantine_dir / f"{case_id}.parquet"
    if quarantine_mask.any():
        q_df = df.loc[quarantine_mask].copy()
        q_df["case_id"] = case_id
        q_df["source_file"] = source_ref
        q_df["quarantine_reason"] = make_quarantine_reason_series(
            q_df.index,
            {
                "missing_trace_id": missing_trace_mask.loc[quarantine_mask],
                "missing_span_id": missing_span_mask.loc[quarantine_mask],
                "missing_service_name": missing_svc_mask.loc[quarantine_mask],
                "invalid_start_timestamp": invalid_ts_mask.loc[quarantine_mask],
                "invalid_duration": invalid_dur_mask.loc[quarantine_mask],
                "exact_duplicate_span": dup_to_quarantine.loc[quarantine_mask],
            },
        )
        stats["quarantined_records"] = write_quarantine_parquet(q_df, quarantine_path)
        stats["quarantine_file"] = relative_source_path(quarantine_path)
    else:
        write_quarantine_parquet(df.iloc[0:0], quarantine_path)

    # Assemble clean DataFrame
    valid_mask = ~quarantine_mask
    out = pd.DataFrame(index=df.index[valid_mask])
    out["case_id"] = case_id
    out["dataset"] = meta["dataset"]
    out["system"] = meta["system"]
    out["trace_id"] = trace_id.loc[valid_mask].astype("string")
    out["span_id"] = span_id.loc[valid_mask].astype("string")
    # Preserve empty/null parentSpanID as pd.NA
    clean_parent = parent_span_id.loc[valid_mask].replace({"": pd.NA})
    out["parent_span_id"] = clean_parent.astype("string")
    out["service_name"] = service_name.loc[valid_mask].astype("string")
    out["original_service_name"] = raw_service.loc[valid_mask].astype("string")
    out["service_alias_applied"] = alias_applied.loc[valid_mask].astype(bool)

    if "methodName" in df.columns:
        out["method_name"] = df.loc[valid_mask, "methodName"].astype("string")
    else:
        out["method_name"] = pd.Series(pd.NA, index=out.index, dtype="string")
    out["operation_name"] = df.loc[valid_mask, "operationName"].astype("string")

    if "time" in df.columns:
        out["time_raw"] = df.loc[valid_mask, "time"].astype("string")
    else:
        out["time_raw"] = pd.Series(pd.NA, index=out.index, dtype="string")

    out["start_time_utc"] = start_time_utc.loc[valid_mask]
    out["timestamp_source"] = ts_source.loc[valid_mask].astype("string")
    out["start_time_us_raw"] = pd.to_numeric(df.loc[valid_mask, "startTime"], errors="coerce").astype("Int64")
    out["start_time_millis_raw"] = pd.to_numeric(
        df.loc[valid_mask, "startTimeMillis"], errors="coerce"
    ).astype("Int64")
    out["duration_us_raw"] = dur_numeric.loc[valid_mask].astype("Int64")
    out["duration_ms"] = (dur_numeric.loc[valid_mask] / 1000.0).astype("float64")

    if "statusCode" in df.columns:
        status_code = pd.to_numeric(df.loc[valid_mask, "statusCode"], errors="coerce").astype("Int64")
    else:
        status_code = pd.Series(pd.NA, index=out.index, dtype="Int64")
    out["status_code"] = status_code

    is_error = pd.Series(pd.NA, index=out.index, dtype="boolean")
    sc_present = status_code.notna()
    is_error.loc[sc_present] = (status_code.loc[sc_present] != 0).to_numpy()
    out["is_error_status"] = is_error

    # Relationship analysis on valid deduplicated spans
    rel = validate_trace_relationships(out)
    out["is_root_span"] = rel["is_root_mask"].astype(bool)
    out["has_missing_parent"] = rel["missing_parent_mask"].astype(bool)
    out["has_self_parent"] = (
        (~out["is_root_span"]) & (out["parent_span_id"] == out["span_id"])
    ).astype(bool)
    out["is_incomplete_trace"] = out["trace_id"].isin(rel["incomplete_trace_ids"]).astype(bool)
    out["is_duplicate_span_id"] = out["span_id"].duplicated(keep="first").astype(bool)

    out["is_fault_window"] = compute_fault_window_flag(out["start_time_utc"], meta["inject_time"])
    out["source_file"] = source_ref

    out = out.sort_values("start_time_utc", kind="mergesort").reset_index(drop=True)
    out = out[REQUIRED_PROCESSED_TRACE_COLS]

    # Collect stats
    stats["valid_records"] = int(len(out))
    stats["null_method_name"] = int(out["method_name"].isna().sum())
    stats["null_status_code"] = int(out["status_code"].isna().sum())
    stats["error_status_spans"] = int(out["is_error_status"].fillna(False).sum())
    stats["unique_traces"] = rel["unique_traces"]
    stats["root_spans"] = rel["root_spans"]
    stats["missing_parent_spans"] = rel["missing_parent_span_count"]
    stats["self_parent_spans"] = rel["self_parent_span_count"]
    stats["duplicate_span_ids_after_dedup"] = rel["duplicate_span_id_count"]
    stats["incomplete_traces"] = rel["incomplete_trace_count"]
    stats["service_alias_applied_count"] = int(out["service_alias_applied"].sum())

    out_path = output_dir / f"{case_id}.parquet"
    atomic_write_parquet(out, out_path, compression="zstd")
    stats["output_file"] = relative_source_path(out_path)

    val_res = validate_processed_parquet(
        out_path,
        required_columns=REQUIRED_PROCESSED_TRACE_COLS,
        expected_kinds=EXPECTED_PROCESSED_TRACE_KINDS,
        allow_empty=(len(out) == 0),
    )
    stats["validation_passed"] = bool(val_res["valid"])
    if not val_res["valid"]:
        stats["status"] = "error"
        stats["errors"].append(f"output_validation_failed:{val_res['reason']}")

    if stats["missing_parent_spans"] > 0:
        stats["warnings"].append(f"missing_parent_spans:{stats['missing_parent_spans']}")
    if stats["quarantined_records"] > 0:
        stats["warnings"].append(f"quarantined_{stats['quarantined_records']}_trace_rows")

    return stats
