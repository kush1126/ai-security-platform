"""Phase 4: Validation checks for correlated telemetry outputs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow.parquet as pq

REQUIRED_WINDOW_COLS = [
    "case_id",
    "dataset",
    "system",
    "timestamp_second_utc",
    "service_name",
    "is_fault_window",
    "is_root_cause_service",
    "has_logs",
    "has_metrics",
    "has_traces",
    "modalities_present_count",
    "correlation_method",
    "source_references",
]


def validate_correlated_window_file(path: Path, expected_case_id: str) -> dict[str, Any]:
    """Validate schema, timestamp tz, row count, and case identity for one window Parquet."""
    result: dict[str, Any] = {
        "case_id": expected_case_id,
        "path": str(path),
        "valid": False,
        "num_rows": 0,
        "errors": [],
    }
    if not path.exists() or path.stat().st_size == 0:
        result["errors"].append("missing_or_empty_file")
        return result

    try:
        schema = pq.read_schema(path)
        meta = pq.read_metadata(path)
    except Exception as exc:
        result["errors"].append(f"unreadable_parquet:{exc}")
        return result

    result["num_rows"] = int(meta.num_rows)
    if meta.num_rows == 0:
        result["errors"].append("zero_rows")
        return result

    missing = [c for c in REQUIRED_WINDOW_COLS if c not in schema.names]
    if missing:
        result["errors"].append(f"missing_columns:{missing}")
        return result

    df = pd.read_parquet(
        path,
        columns=["case_id", "timestamp_second_utc", "service_name", "correlation_method"],
    )
    if not (df["case_id"].astype(str) == expected_case_id).all():
        result["errors"].append("case_id_mismatch")
    if df["timestamp_second_utc"].isna().any():
        result["errors"].append("null_timestamp_second_utc")
    if str(df["timestamp_second_utc"].dt.tz) != "UTC":
        result["errors"].append("timestamp_not_utc")
    if df["service_name"].isna().any():
        result["errors"].append("null_service_name")

    result["valid"] = len(result["errors"]) == 0
    return result


def validate_correlation_index(index_df: pd.DataFrame, expected_cases: int) -> dict[str, Any]:
    """Validate the consolidated 270-case correlation index."""
    errors: list[str] = []
    if len(index_df) != expected_cases:
        errors.append(f"expected_{expected_cases}_cases_got_{len(index_df)}")
    if index_df["case_id"].duplicated().any():
        errors.append("duplicate_case_ids")
    if (index_df["status"] == "error").any():
        errors.append(f"error_cases:{int((index_df['status'] == 'error').sum())}")

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "total_cases": int(len(index_df)),
        "multi_modal_cases": int((index_df["modalities_available_count"] >= 2).sum()),
        "three_modal_cases": int((index_df["modalities_available_count"] == 3).sum()),
        "total_correlated_service_seconds": int(index_df["correlated_window_rows"].sum()),
    }
