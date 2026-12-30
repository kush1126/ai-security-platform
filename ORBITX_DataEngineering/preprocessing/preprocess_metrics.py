"""Phase 3: Infrastructure metrics preprocessor (wide & long formats) for RCAEval RE2."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from preprocessing.common import (
    PROCESSED_METRICS_LONG_DIR,
    PROCESSED_METRICS_WIDE_DIR,
    QUARANTINE_METRICS_DIR,
    atomic_write_parquet,
    build_case_metadata,
    compute_fault_window_flag,
    make_quarantine_reason_series,
    normalize_metric_name,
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

REQUIRED_WIDE_META_COLS = [
    "case_id",
    "dataset",
    "system",
    "timestamp_utc",
    "original_time",
    "is_duplicate_timestamp",
    "is_fault_window",
    "source_file",
]
REQUIRED_LONG_COLS = [
    "case_id",
    "dataset",
    "system",
    "timestamp_utc",
    "original_time",
    "service_name",
    "original_service_name",
    "service_alias_applied",
    "metric_name",
    "original_metric_name",
    "original_column_name",
    "metric_value",
    "is_missing",
    "is_infinite",
    "is_duplicate_measurement",
    "is_fault_window",
    "source_file",
]
EXPECTED_LONG_KINDS = {
    "case_id": "string",
    "timestamp_utc": "datetime_utc",
    "original_time": "numeric",
    "service_name": "string",
    "metric_name": "string",
    "original_column_name": "string",
    "metric_value": "numeric",
    "is_missing": "boolean",
    "is_infinite": "boolean",
    "is_duplicate_measurement": "boolean",
    "source_file": "string",
}


def _parse_metric_column(raw_col: str, system: str) -> dict[str, Any]:
    """Split `{service}_{metric}` cleanly while preserving exact original names."""
    if "_" in raw_col:
        raw_svc, raw_metric = raw_col.split("_", 1)
    else:
        raw_svc, raw_metric = "unknown", raw_col

    svc_series, alias_series = normalize_service_series(pd.Series([raw_svc]), system)
    canonical_svc = str(svc_series.iloc[0])
    alias_applied = bool(alias_series.iloc[0])
    canonical_metric = normalize_metric_name(raw_metric)
    return {
        "original_column_name": raw_col,
        "original_service_name": raw_svc,
        "service_name": canonical_svc,
        "service_alias_applied": alias_applied,
        "original_metric_name": raw_metric,
        "metric_name": canonical_metric,
        "standardized_column_name": f"{canonical_svc}__{canonical_metric}",
    }


def preprocess_metrics_file(
    raw_path: Path,
    case_meta: dict[str, Any],
    wide_output_dir: Path = PROCESSED_METRICS_WIDE_DIR,
    long_output_dir: Path = PROCESSED_METRICS_LONG_DIR,
    quarantine_dir: Path = QUARANTINE_METRICS_DIR,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Clean, validate, and export both wide- and long-format metrics Parquet files.

    Unusual numerical values / spikes are intentionally preserved because they may
    represent genuine failure symptoms. Unobserved NaN values remain marked as
    `is_missing=True` (no forward-fill or fabrication). Non-numeric, infinite, and
    invalid-timestamp records are quarantined with explicit reasons.
    """
    meta = build_case_metadata(case_meta)
    case_id = meta["case_id"]
    source_ref = relative_source_path(raw_path)

    stats: dict[str, Any] = {
        "case_id": case_id,
        "dataset": meta["dataset"],
        "system": meta["system"],
        "source_file": source_ref,
        "status": "ok",
        "records_read_rows": 0,
        "metric_columns_count": 0,
        "valid_wide_rows": 0,
        "valid_long_measurements": 0,
        "invalid_timestamp_rows": 0,
        "duplicate_timestamp_rows": 0,
        "duplicate_long_measurements": 0,
        "missing_metric_cells": 0,
        "total_metric_cells": 0,
        "infinite_metric_cells": 0,
        "non_numeric_metric_cells": 0,
        "quarantined_records": 0,
        "column_collisions": 0,
        "wide_output_file": None,
        "long_output_file": None,
        "quarantine_file": None,
        "wide_validation_passed": False,
        "long_validation_passed": False,
        "errors": [],
        "warnings": [],
    }
    col_mappings: list[dict[str, Any]] = []

    readable, read_info = validate_parquet_readable(raw_path)
    if not readable:
        stats["status"] = "error"
        stats["errors"].append(f"unreadable_parquet:{read_info['error']}")
        return stats, col_mappings

    df = pd.read_parquet(raw_path)
    stats["records_read_rows"] = int(len(df))
    if len(df) == 0:
        stats["status"] = "warning_empty"
        stats["warnings"].append("empty_raw_metrics_file")
        return stats, col_mappings

    cols_ok, missing_cols = validate_required_columns(df, ["time"])
    if not cols_ok:
        stats["status"] = "error"
        stats["errors"].append(f"missing_required_columns:{missing_cols}")
        return stats, col_mappings

    metric_cols = [c for c in df.columns if c != "time"]
    stats["metric_columns_count"] = int(len(metric_cols))

    # Build column mapping table and detect any standardized name collisions
    seen_std: dict[str, int] = {}
    rename_map: dict[str, str] = {}
    for raw_col in metric_cols:
        parsed = _parse_metric_column(raw_col, meta["system"])
        std_col = parsed["standardized_column_name"]
        if std_col in seen_std:
            seen_std[std_col] += 1
            stats["column_collisions"] += 1
            std_col = f"{std_col}__dup{seen_std[std_col]}"
            parsed["standardized_column_name"] = std_col
        else:
            seen_std[std_col] = 0
        parsed["case_id"] = case_id
        parsed["system"] = meta["system"]
        col_mappings.append(parsed)
        rename_map[raw_col] = std_col

    # Validate timestamps
    timestamp_utc, valid_ts_mask = parse_unix_timestamps_utc(df["time"], unit="s")
    invalid_ts_mask = ~valid_ts_mask
    stats["invalid_timestamp_rows"] = int(invalid_ts_mask.sum())

    quarantine_frames: list[pd.DataFrame] = []
    if invalid_ts_mask.any():
        bad_ts_df = df.loc[invalid_ts_mask, ["time"]].copy()
        bad_ts_df.rename(columns={"time": "original_time"}, inplace=True)
        bad_ts_df["case_id"] = case_id
        bad_ts_df["record_type"] = "row"
        bad_ts_df["original_column_name"] = pd.Series(pd.NA, index=bad_ts_df.index, dtype="string")
        bad_ts_df["raw_value"] = pd.Series(pd.NA, index=bad_ts_df.index, dtype="string")
        bad_ts_df["source_file"] = source_ref
        bad_ts_df["quarantine_reason"] = "invalid_timestamp"
        quarantine_frames.append(bad_ts_df)

    # Keep valid-timestamp rows
    valid_df = df.loc[valid_ts_mask].copy()
    valid_ts_utc = timestamp_utc.loc[valid_ts_mask]
    valid_orig_time = pd.to_numeric(valid_df["time"], errors="coerce").astype("Int64")

    # Sort chronologically (stable sort)
    sort_order = valid_ts_utc.argsort(kind="mergesort")
    valid_df = valid_df.iloc[sort_order].reset_index(drop=True)
    valid_ts_utc = valid_ts_utc.iloc[sort_order].reset_index(drop=True)
    valid_orig_time = valid_orig_time.iloc[sort_order].reset_index(drop=True)

    is_dup_ts = valid_ts_utc.duplicated(keep="first").astype(bool)
    stats["duplicate_timestamp_rows"] = int(is_dup_ts.sum())
    fault_flag = compute_fault_window_flag(valid_ts_utc, meta["inject_time"])

    # Convert metric columns safely to float64, detecting non-numeric & infinite values
    wide_metrics_dict: dict[str, pd.Series] = {}
    missing_total = 0
    inf_total = 0
    non_num_total = 0

    for mapping in col_mappings:
        raw_col = mapping["original_column_name"]
        std_col = mapping["standardized_column_name"]
        raw_series = valid_df[raw_col]
        numeric = pd.to_numeric(raw_series, errors="coerce")
        arr = numeric.to_numpy(dtype="float64", na_value=np.nan)

        non_num_mask = raw_series.notna() & numeric.isna()
        inf_mask = pd.Series(np.isinf(arr), index=valid_df.index, dtype=bool)
        missing_mask = raw_series.isna()

        non_num_count = int(non_num_mask.sum())
        inf_count = int(inf_mask.sum())
        missing_total += int(missing_mask.sum())
        non_num_total += non_num_count
        inf_total += inf_count

        bad_cell_mask = non_num_mask | inf_mask
        if bad_cell_mask.any():
            bad_cells = pd.DataFrame({
                "original_time": valid_orig_time.loc[bad_cell_mask].to_numpy(),
                "case_id": case_id,
                "record_type": "metric_cell",
                "original_column_name": raw_col,
                "raw_value": raw_series.loc[bad_cell_mask].astype("string").to_numpy(),
                "source_file": source_ref,
            })
            bad_cells["quarantine_reason"] = make_quarantine_reason_series(
                bad_cells.index,
                {
                    "non_numeric_value": non_num_mask.loc[bad_cell_mask].reset_index(drop=True),
                    "infinite_value": inf_mask.loc[bad_cell_mask].reset_index(drop=True),
                },
            )
            quarantine_frames.append(bad_cells)

        # Preserve valid values; replace non-finite with NaN in wide table (original quarantined)
        cleaned = numeric.astype("float64")
        if inf_count > 0:
            cleaned = cleaned.mask(inf_mask, np.nan)
        wide_metrics_dict[std_col] = cleaned

    wide_metrics = pd.DataFrame(wide_metrics_dict, index=valid_df.index)

    stats["missing_metric_cells"] = missing_total
    stats["infinite_metric_cells"] = inf_total
    stats["non_numeric_metric_cells"] = non_num_total
    stats["total_metric_cells"] = int(len(valid_df) * len(metric_cols))

    # Write quarantine Parquet if any invalid rows/cells exist
    quarantine_path = quarantine_dir / f"{case_id}.parquet"
    if quarantine_frames:
        q_df = pd.concat(quarantine_frames, ignore_index=True)
        q_df["original_time"] = pd.to_numeric(q_df["original_time"], errors="coerce").astype("Int64")
        stats["quarantined_records"] = write_quarantine_parquet(q_df, quarantine_path)
        stats["quarantine_file"] = relative_source_path(quarantine_path)
    else:
        write_quarantine_parquet(pd.DataFrame(), quarantine_path)

    # Assemble & write WIDE processed Parquet
    wide_meta = pd.DataFrame({
        "case_id": case_id,
        "dataset": meta["dataset"],
        "system": meta["system"],
        "timestamp_utc": valid_ts_utc,
        "original_time": valid_orig_time,
        "is_duplicate_timestamp": is_dup_ts,
        "is_fault_window": fault_flag,
        "source_file": source_ref,
    })
    wide_out = pd.concat([wide_meta, wide_metrics], axis=1)
    wide_path = wide_output_dir / f"{case_id}.parquet"
    atomic_write_parquet(wide_out, wide_path, compression="zstd")
    stats["wide_output_file"] = relative_source_path(wide_path)
    stats["valid_wide_rows"] = int(len(wide_out))

    # Build & write LONG processed Parquet (fast vectorized melt via numpy)
    n_rows = len(valid_df)
    n_cols = len(col_mappings)
    if n_rows > 0 and n_cols > 0:
        col_names_std = [m["standardized_column_name"] for m in col_mappings]
        values_2d = wide_metrics[col_names_std].to_numpy(dtype="float64", copy=False)
        flat_values = values_2d.ravel(order="F")  # column-major matches np.repeat(cols, n_rows)

        long_out = pd.DataFrame({
            "case_id": pd.Categorical([case_id] * (n_rows * n_cols)),
            "dataset": pd.Categorical([meta["dataset"]] * (n_rows * n_cols)),
            "system": pd.Categorical([meta["system"]] * (n_rows * n_cols)),
            "timestamp_utc": np.tile(valid_ts_utc.to_numpy(), n_cols),
            "original_time": np.tile(valid_orig_time.to_numpy(dtype="int64"), n_cols),
            "service_name": pd.Categorical(
                np.repeat([m["service_name"] for m in col_mappings], n_rows)
            ),
            "original_service_name": pd.Categorical(
                np.repeat([m["original_service_name"] for m in col_mappings], n_rows)
            ),
            "service_alias_applied": np.repeat(
                [m["service_alias_applied"] for m in col_mappings], n_rows
            ),
            "metric_name": pd.Categorical(
                np.repeat([m["metric_name"] for m in col_mappings], n_rows)
            ),
            "original_metric_name": pd.Categorical(
                np.repeat([m["original_metric_name"] for m in col_mappings], n_rows)
            ),
            "original_column_name": pd.Categorical(
                np.repeat([m["original_column_name"] for m in col_mappings], n_rows)
            ),
            "metric_value": flat_values,
            "is_missing": np.isnan(flat_values),
            "is_infinite": np.isinf(flat_values),
            "is_duplicate_measurement": np.tile(is_dup_ts.to_numpy(), n_cols),
            "is_fault_window": pd.Series(
                np.tile(fault_flag.to_numpy(), n_cols), dtype="boolean"
            ),
            "source_file": pd.Categorical([source_ref] * (n_rows * n_cols)),
        })
        ts_series = pd.Series(long_out["timestamp_utc"])
        if ts_series.dt.tz is None:
            long_out["timestamp_utc"] = ts_series.dt.tz_localize("UTC")
        else:
            long_out["timestamp_utc"] = ts_series.dt.tz_convert("UTC")
        if stats["column_collisions"] > 0:
            dup_meas = long_out.duplicated(
                subset=["timestamp_utc", "service_name", "metric_name"], keep="first"
            )
            long_out["is_duplicate_measurement"] = (
                long_out["is_duplicate_measurement"] | dup_meas
            ).astype(bool)
    else:
        long_out = pd.DataFrame(columns=REQUIRED_LONG_COLS)

    stats["duplicate_long_measurements"] = int(long_out["is_duplicate_measurement"].sum())
    stats["valid_long_measurements"] = int(len(long_out))

    long_path = long_output_dir / f"{case_id}.parquet"
    atomic_write_parquet(long_out, long_path, compression="zstd")
    stats["long_output_file"] = relative_source_path(long_path)

    wide_val = validate_processed_parquet(
        wide_path,
        required_columns=REQUIRED_WIDE_META_COLS,
        expected_kinds={
            "case_id": "string",
            "timestamp_utc": "datetime_utc",
            "original_time": "numeric",
            "is_duplicate_timestamp": "boolean",
            "source_file": "string",
        },
        allow_empty=(len(wide_out) == 0),
    )
    long_val = validate_processed_parquet(
        long_path,
        required_columns=REQUIRED_LONG_COLS,
        expected_kinds=EXPECTED_LONG_KINDS,
        allow_empty=(len(long_out) == 0),
    )
    stats["wide_validation_passed"] = bool(wide_val["valid"])
    stats["long_validation_passed"] = bool(long_val["valid"])
    if not wide_val["valid"] or not long_val["valid"]:
        stats["status"] = "error"
        stats["errors"].append(
            f"output_validation_failed:wide={wide_val['reason']},long={long_val['reason']}"
        )

    if stats["quarantined_records"] > 0:
        stats["warnings"].append(f"quarantined_{stats['quarantined_records']}_invalid_metric_items")
    if stats["column_collisions"] > 0:
        stats["warnings"].append(f"standardized_column_collisions:{stats['column_collisions']}")

    return stats, col_mappings
