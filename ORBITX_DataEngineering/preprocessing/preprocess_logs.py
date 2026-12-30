"""Phase 3: Application logs preprocessor for RCAEval RE2 Parquet files."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from preprocessing.common import (
    PROCESSED_LOGS_DIR,
    QUARANTINE_LOGS_DIR,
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
    write_quarantine_parquet,
)

REQUIRED_RAW_LOG_COLS = ["timestamp", "container_name", "message"]
REQUIRED_PROCESSED_LOG_COLS = [
    "case_id",
    "dataset",
    "system",
    "timestamp_utc",
    "original_timestamp",
    "service_name",
    "original_container_name",
    "service_alias_applied",
    "log_level",
    "message",
    "embedded_timestamp_raw",
    "is_exact_duplicate",
    "duplicate_group_size",
    "is_fault_window",
    "source_file",
]
EXPECTED_PROCESSED_LOG_KINDS = {
    "case_id": "string",
    "timestamp_utc": "datetime_utc",
    "original_timestamp": "numeric",
    "service_name": "string",
    "original_container_name": "string",
    "service_alias_applied": "boolean",
    "message": "string",
    "is_exact_duplicate": "boolean",
    "duplicate_group_size": "numeric",
    "source_file": "string",
}

# Vectorized regexes covering observed RE2 formats without fabricating missing levels:
# - Spring Boot (RE2-TT): "2024-01-24 02:09:39.999  INFO 1 --- ..."
# - Go logfmt (RE2-SS):   "ts=2024-01-18T22:09:00.189209394Z caller=... level=error ..."
# - Explicit prefix/tag:  "[ERROR]", "ERROR:", etc.
_LOG_LEVEL_PATTERN = (
    r"(?:^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}(?:\.\d+)?\s+(TRACE|DEBUG|INFO|WARN|WARNING|ERROR|FATAL)\b)"
    r"|(?:(?:^|\s)level=(trace|debug|info|warn|warning|error|fatal)\b)"
    r"|(?:\[(TRACE|DEBUG|INFO|WARN|WARNING|ERROR|FATAL)\])"
)
_EMBEDDED_TS_PATTERN = (
    r"(?:^(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}(?:\.\d+)?))"
    r"|(?:(?:^|\s)ts=(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?))"
)


def _extract_log_level(messages: pd.Series) -> pd.Series:
    extracted = messages.str.extract(_LOG_LEVEL_PATTERN, expand=True)
    combined = extracted[0].fillna(extracted[1]).fillna(extracted[2])
    normalized = combined.str.upper().replace({"WARNING": "WARN"})
    return normalized.astype("string")


def _extract_embedded_timestamp(messages: pd.Series) -> pd.Series:
    extracted = messages.str.extract(_EMBEDDED_TS_PATTERN, expand=True)
    combined = extracted[0].fillna(extracted[1])
    return combined.astype("string")


def preprocess_logs_file(
    raw_path: Path,
    case_meta: dict[str, Any],
    output_dir: Path = PROCESSED_LOGS_DIR,
    quarantine_dir: Path = QUARANTINE_LOGS_DIR,
) -> dict[str, Any]:
    """Clean, validate, enrich, and atomically export a single case's logs.parquet."""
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
        "quarantined_records": 0,
        "duplicate_records": 0,
        "duplicate_groups": 0,
        "missing_timestamp_raw": 0,
        "invalid_timestamp": 0,
        "missing_service": 0,
        "missing_message": 0,
        "blank_message": 0,
        "missing_log_level_after_parse": 0,
        "embedded_timestamp_extracted": 0,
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
        stats["warnings"].append("empty_raw_logs_file")
        return stats

    cols_ok, missing_cols = validate_required_columns(df, REQUIRED_RAW_LOG_COLS)
    if not cols_ok:
        stats["status"] = "error"
        stats["errors"].append(f"missing_required_columns:{missing_cols}")
        return stats

    # Raw missingness metrics
    raw_msg = df["message"].astype("string")
    raw_container = df["container_name"].astype("string")
    stats["missing_timestamp_raw"] = int(df["timestamp"].isna().sum())
    stats["missing_message"] = int(raw_msg.isna().sum())
    blank_msg_mask = raw_msg.notna() & (raw_msg.str.strip() == "")
    stats["blank_message"] = int(blank_msg_mask.sum())

    # Timestamp normalization
    timestamp_utc, valid_ts_mask = parse_unix_timestamps_utc(df["timestamp"], unit="s")
    invalid_ts_mask = ~valid_ts_mask
    stats["invalid_timestamp"] = int(invalid_ts_mask.sum())

    # Service normalization
    service_name, alias_applied = normalize_service_series(raw_container, meta["system"])
    missing_svc_mask = service_name.isna() | (service_name == "")
    stats["missing_service"] = int(missing_svc_mask.sum())

    # Message validation (reject null or whitespace-only messages into quarantine)
    invalid_msg_mask = raw_msg.isna() | blank_msg_mask

    # Identify rows to quarantine (never silently drop!)
    reason_masks = {
        "invalid_timestamp": invalid_ts_mask,
        "missing_service": missing_svc_mask,
        "missing_message": raw_msg.isna(),
        "blank_message": blank_msg_mask,
    }
    invalid_mask = invalid_ts_mask | missing_svc_mask | invalid_msg_mask
    invalid_count = int(invalid_mask.sum())
    stats["invalid_records"] = invalid_count

    quarantine_path = quarantine_dir / f"{case_id}.parquet"
    if invalid_count > 0:
        q_df = df.loc[invalid_mask].copy()
        q_df["case_id"] = case_id
        q_df["source_file"] = source_ref
        q_df["quarantine_reason"] = make_quarantine_reason_series(q_df.index, {
            k: v.loc[invalid_mask] for k, v in reason_masks.items()
        })
        stats["quarantined_records"] = write_quarantine_parquet(q_df, quarantine_path)
        stats["quarantine_file"] = relative_source_path(quarantine_path)
    else:
        write_quarantine_parquet(df.iloc[0:0], quarantine_path)

    # Keep valid rows and preserve ALL meaningful repeated events (flagged, not dropped!)
    valid_mask = ~invalid_mask
    out = pd.DataFrame(index=df.index[valid_mask])
    out["case_id"] = case_id
    out["dataset"] = meta["dataset"]
    out["system"] = meta["system"]
    out["timestamp_utc"] = timestamp_utc.loc[valid_mask]
    out["original_timestamp"] = pd.to_numeric(df.loc[valid_mask, "timestamp"], errors="coerce").astype("Int64")
    out["service_name"] = service_name.loc[valid_mask].astype("string")
    out["original_container_name"] = raw_container.loc[valid_mask].astype("string")
    out["service_alias_applied"] = alias_applied.loc[valid_mask].astype(bool)

    clean_msg = raw_msg.loc[valid_mask]
    out["message"] = clean_msg.astype("string")

    # Vectorized parsing only on valid non-empty messages
    out["log_level"] = _extract_log_level(clean_msg)
    out["embedded_timestamp_raw"] = _extract_embedded_timestamp(clean_msg)

    stats["missing_log_level_after_parse"] = int(out["log_level"].isna().sum())
    stats["embedded_timestamp_extracted"] = int(out["embedded_timestamp_raw"].notna().sum())
    stats["service_alias_applied_count"] = int(out["service_alias_applied"].sum())

    # Chronological ordering (stable sort preserves within-second arrival order)
    out = out.sort_values("timestamp_utc", kind="mergesort").reset_index(drop=True)

    # Exact duplicate detection on (timestamp_utc, service_name, message)
    dup_cols = ["timestamp_utc", "service_name", "message"]
    out["is_exact_duplicate"] = out.duplicated(subset=dup_cols, keep="first").astype(bool)
    group_sizes = out.groupby(dup_cols, sort=False, observed=True)["case_id"].transform("size")
    out["duplicate_group_size"] = group_sizes.astype("int32")

    stats["duplicate_records"] = int(out["is_exact_duplicate"].sum())
    stats["duplicate_groups"] = int(
        (out.loc[out["duplicate_group_size"] > 1, "is_exact_duplicate"] == False).sum()
    )

    out["is_fault_window"] = compute_fault_window_flag(out["timestamp_utc"], meta["inject_time"])
    out["source_file"] = source_ref

    # Reorder columns cleanly
    out = out[REQUIRED_PROCESSED_LOG_COLS]
    stats["valid_records"] = int(len(out))

    # Atomic write (safe on repeated execution)
    out_path = output_dir / f"{case_id}.parquet"
    atomic_write_parquet(out, out_path, compression="zstd")
    stats["output_file"] = relative_source_path(out_path)

    val_res = validate_processed_parquet(
        out_path,
        required_columns=REQUIRED_PROCESSED_LOG_COLS,
        expected_kinds=EXPECTED_PROCESSED_LOG_KINDS,
        allow_empty=(len(out) == 0),
    )
    stats["validation_passed"] = bool(val_res["valid"])
    if not val_res["valid"]:
        stats["status"] = "error"
        stats["errors"].append(f"output_validation_failed:{val_res['reason']}")

    if stats["duplicate_records"] > 0:
        stats["warnings"].append(
            f"preserved_{stats['duplicate_records']}_exact_duplicate_log_rows_same_second"
        )
    if stats["quarantined_records"] > 0:
        stats["warnings"].append(
            f"quarantined_{stats['quarantined_records']}_invalid_log_rows"
        )

    return stats
