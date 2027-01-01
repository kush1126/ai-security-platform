"""Data validation and quarantine helpers for ORBIT-X Phase 3 preprocessing."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from preprocessing.common import atomic_write_parquet, parse_unix_timestamps_utc


def validate_parquet_readable(path: Path) -> tuple[bool, dict[str, Any]]:
    """Verify a Parquet file exists, is non-empty, and has a readable footer."""
    result: dict[str, Any] = {
        "path": str(path),
        "exists": path.exists(),
        "size_bytes": path.stat().st_size if path.exists() else 0,
        "readable": False,
        "num_rows": 0,
        "num_columns": 0,
        "error": None,
    }
    if not path.exists():
        result["error"] = "file_not_found"
        return False, result
    if result["size_bytes"] == 0:
        result["error"] = "empty_file_zero_bytes"
        return False, result
    try:
        meta = pq.read_metadata(path)
        result["readable"] = True
        result["num_rows"] = int(meta.num_rows)
        result["num_columns"] = int(meta.num_columns)
        return True, result
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        return False, result


def validate_required_columns(
    df: pd.DataFrame,
    required_columns: list[str],
) -> tuple[bool, list[str]]:
    """Check whether all required columns are present in a DataFrame."""
    missing = [col for col in required_columns if col not in df.columns]
    return len(missing) == 0, missing


def validate_empty_dataset(df: pd.DataFrame) -> bool:
    """Return True if dataset contains at least one row."""
    return len(df) > 0


def validate_dtypes(
    df: pd.DataFrame,
    expected_kinds: dict[str, str],
) -> dict[str, Any]:
    """Check column dtypes against broad expected kinds.

    Supported kinds: 'numeric', 'string', 'datetime_utc', 'boolean'.
    """
    mismatches: dict[str, dict[str, str]] = {}
    for col, kind in expected_kinds.items():
        if col not in df.columns:
            mismatches[col] = {"expected": kind, "actual": "MISSING"}
            continue
        dtype = df[col].dtype
        ok = True
        if kind == "numeric":
            ok = pd.api.types.is_numeric_dtype(dtype)
        elif kind == "string":
            ok = pd.api.types.is_string_dtype(dtype) or pd.api.types.is_object_dtype(dtype)
        elif kind == "datetime_utc":
            ok = isinstance(dtype, pd.DatetimeTZDtype) and str(dtype.tz) == "UTC"
        elif kind == "boolean":
            ok = pd.api.types.is_bool_dtype(dtype)
        else:
            raise ValueError(f"Unsupported expected kind: {kind}")

        if not ok:
            mismatches[col] = {"expected": kind, "actual": str(dtype)}

    return {"valid": len(mismatches) == 0, "mismatches": mismatches}


def validate_timestamps(series: pd.Series, unit: str = "s") -> dict[str, Any]:
    """Validate Unix timestamps and return invalid count + boolean validity mask."""
    _, valid_mask = parse_unix_timestamps_utc(series, unit=unit)
    invalid_count = int((~valid_mask).sum())
    return {
        "total": int(len(series)),
        "valid_count": int(valid_mask.sum()),
        "invalid_count": invalid_count,
        "valid_mask": valid_mask,
    }


def validate_metric_values(series: pd.Series) -> dict[str, Any]:
    """Separate missing (unobserved NaN) values from invalid (non-numeric or infinite) values."""
    numeric = pd.to_numeric(series, errors="coerce")
    arr = numeric.to_numpy(dtype="float64", na_value=np.nan)
    non_numeric_mask = series.notna() & numeric.isna()
    infinite_mask = np.isinf(arr)
    missing_mask = series.isna()
    return {
        "total": int(len(series)),
        "missing_count": int(missing_mask.sum()),
        "non_numeric_count": int(non_numeric_mask.sum()),
        "infinite_count": int(infinite_mask.sum()),
        "invalid_count": int((non_numeric_mask | pd.Series(infinite_mask, index=series.index)).sum()),
    }


def validate_trace_relationships(df: pd.DataFrame) -> dict[str, Any]:
    """Check trace/span IDs, duplicates, self-parenting, orphans, and incomplete traces."""
    trace_ids = df["trace_id"].astype("string").str.strip()
    span_ids = df["span_id"].astype("string").str.strip()
    parent_ids = df["parent_span_id"].astype("string").str.strip()

    missing_trace = trace_ids.isna() | (trace_ids == "")
    missing_span = span_ids.isna() | (span_ids == "")
    is_root = parent_ids.isna() | (parent_ids == "")
    self_parent = (~is_root) & (parent_ids == span_ids)

    valid_span_set = set(span_ids[~missing_span].tolist())
    missing_parent = (~is_root) & (~parent_ids.isin(valid_span_set))
    dup_span_id = (~missing_span) & span_ids.duplicated(keep="first")

    # A trace is incomplete if it has at least one orphan span OR zero root spans.
    trace_has_root = (~missing_trace & is_root)
    roots_per_trace = trace_ids[trace_has_root].value_counts()
    traces_with_orphan = set(trace_ids[missing_parent & ~missing_trace].tolist())
    all_valid_traces = set(trace_ids[~missing_trace].tolist())
    traces_without_root = all_valid_traces - set(roots_per_trace.index.tolist())
    incomplete_traces = traces_with_orphan | traces_without_root

    return {
        "total_spans": int(len(df)),
        "unique_traces": int(len(all_valid_traces)),
        "root_spans": int(is_root.sum()),
        "missing_trace_id_count": int(missing_trace.sum()),
        "missing_span_id_count": int(missing_span.sum()),
        "duplicate_span_id_count": int(dup_span_id.sum()),
        "self_parent_span_count": int(self_parent.sum()),
        "missing_parent_span_count": int(missing_parent.sum()),
        "traces_without_root_count": int(len(traces_without_root)),
        "traces_with_orphan_count": int(len(traces_with_orphan)),
        "incomplete_trace_count": int(len(incomplete_traces)),
        "is_root_mask": is_root,
        "missing_parent_mask": missing_parent,
        "incomplete_trace_ids": incomplete_traces,
    }


def write_quarantine_parquet(df: pd.DataFrame, target_path: Path) -> int:
    """Persist rejected records with reasons; remove stale file if none on re-run."""
    if len(df) == 0:
        if target_path.exists():
            target_path.unlink(missing_ok=True)
        return 0
    atomic_write_parquet(df, target_path, compression="zstd")
    return int(len(df))


def validate_processed_parquet(
    path: Path,
    required_columns: list[str],
    expected_kinds: dict[str, str],
    allow_empty: bool = False,
) -> dict[str, Any]:
    """Validate an exported processed Parquet file without loading unnecessary columns."""
    ok, meta = validate_parquet_readable(path)
    if not ok:
        return {"valid": False, "reason": meta["error"], "meta": meta}

    schema = pq.read_schema(path)
    cols = list(schema.names)
    missing_cols = [c for c in required_columns if c not in cols]
    if missing_cols:
        return {
            "valid": False,
            "reason": f"missing_columns:{missing_cols}",
            "meta": meta,
        }

    if not allow_empty and meta["num_rows"] == 0:
        return {"valid": False, "reason": "empty_processed_dataset", "meta": meta}

    # Verify types straight from Arrow schema (fast even for 100M+ rows)
    dtype_mismatches: dict[str, dict[str, str]] = {}
    for col, kind in expected_kinds.items():
        if col not in cols:
            dtype_mismatches[col] = {"expected": kind, "actual": "MISSING"}
            continue
        arrow_type = schema.field(col).type
        type_ok = True
        if kind == "numeric":
            type_ok = pa.types.is_integer(arrow_type) or pa.types.is_floating(arrow_type)
        elif kind == "string":
            type_ok = (
                pa.types.is_string(arrow_type)
                or pa.types.is_large_string(arrow_type)
                or (pa.types.is_dictionary(arrow_type) and (
                    pa.types.is_string(arrow_type.value_type)
                    or pa.types.is_large_string(arrow_type.value_type)
                ))
            )
        elif kind == "datetime_utc":
            type_ok = pa.types.is_timestamp(arrow_type) and str(arrow_type.tz) == "UTC"
        elif kind == "boolean":
            type_ok = pa.types.is_boolean(arrow_type)
        if not type_ok:
            dtype_mismatches[col] = {"expected": kind, "actual": str(arrow_type)}

    return {
        "valid": len(dtype_mismatches) == 0,
        "reason": None if len(dtype_mismatches) == 0 else "dtype_mismatch",
        "dtype_mismatches": dtype_mismatches,
        "meta": meta,
    }
