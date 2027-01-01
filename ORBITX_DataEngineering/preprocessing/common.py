"""Shared constants, service normalization, timestamp helpers, and atomic Parquet I/O."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
RAW_RCAEVAL_DIR = RAW_DIR / "rcaeval"
MANIFEST_CSV_PATH = RAW_DIR / "re2_collection_manifest.csv"

PROCESSED_DIR = DATA_DIR / "processed"
PROCESSED_LOGS_DIR = PROCESSED_DIR / "logs"
PROCESSED_METRICS_DIR = PROCESSED_DIR / "metrics"
PROCESSED_METRICS_WIDE_DIR = PROCESSED_METRICS_DIR / "wide"
PROCESSED_METRICS_LONG_DIR = PROCESSED_METRICS_DIR / "long"
PROCESSED_TRACES_DIR = PROCESSED_DIR / "traces"

QUARANTINE_DIR = DATA_DIR / "quarantine"
QUARANTINE_LOGS_DIR = QUARANTINE_DIR / "logs"
QUARANTINE_METRICS_DIR = QUARANTINE_DIR / "metrics"
QUARANTINE_TRACES_DIR = QUARANTINE_DIR / "traces"

REPORTS_DIR = PROJECT_ROOT / "reports"

# Evidence-backed service aliases verified from actual RE2 telemetry files:
# - In RE2-OB, traces.parquet uses "frontendservice" while metrics.parquet and
#   logs.parquet use "frontend". Separate endpoints like "frontend-external"
#   and "frontend-check" are intentionally NOT merged.
SERVICE_ALIAS_MAP: dict[tuple[str, str], str] = {
    ("ob", "frontendservice"): "frontend",
}

# Explicit, lossless metric-name standardization observed across all 270 RE2 cases.
# Semantics of "error" and "workload" are intentionally preserved without guessing units.
METRIC_NAME_MAP: dict[str, str] = {
    "cpu": "cpu",
    "mem": "memory",
    "diskio": "disk_io",
    "socket": "socket",
    "latency-50": "latency_p50",
    "latency-90": "latency_p90",
    "error": "error",
    "workload": "workload",
}

# Reasonable UTC epoch bounds (seconds) to catch corrupt/overflow timestamps.
MIN_VALID_EPOCH_SECONDS = 946684800.0   # 2000-01-01T00:00:00Z
MAX_VALID_EPOCH_SECONDS = 4102444800.0  # 2100-01-01T00:00:00Z


def ensure_output_dirs() -> None:
    """Create processed, quarantine, and report directories safely."""
    for d in (
        PROCESSED_LOGS_DIR,
        PROCESSED_METRICS_WIDE_DIR,
        PROCESSED_METRICS_LONG_DIR,
        PROCESSED_TRACES_DIR,
        QUARANTINE_LOGS_DIR,
        QUARANTINE_METRICS_DIR,
        QUARANTINE_TRACES_DIR,
        REPORTS_DIR,
    ):
        d.mkdir(parents=True, exist_ok=True)


def normalize_service_series(series: pd.Series, system: str) -> tuple[pd.Series, pd.Series]:
    """Standardize service/container names while preserving exact originals.

    Returns:
        (canonical_service, alias_applied)
    """
    raw_str = series.astype("string").str.strip()
    lowered = raw_str.str.lower()
    sys_key = system.strip().lower()

    system_aliases = {
        alias: canonical
        for (s, alias), canonical in SERVICE_ALIAS_MAP.items()
        if s == sys_key
    }
    if system_aliases:
        canonical = lowered.replace(system_aliases)
        alias_applied = lowered.isin(system_aliases.keys()).fillna(False).astype(bool)
    else:
        canonical = lowered
        alias_applied = pd.Series(False, index=series.index, dtype=bool)

    return canonical, alias_applied


def normalize_metric_name(raw_metric_name: str) -> str:
    """Map raw metric suffix to canonical snake_case name."""
    cleaned = raw_metric_name.strip().lower()
    if cleaned in METRIC_NAME_MAP:
        return METRIC_NAME_MAP[cleaned]
    return cleaned.replace("-", "_").replace(" ", "_")


def parse_unix_timestamps_utc(
    series: pd.Series,
    unit: str = "s",
) -> tuple[pd.Series, pd.Series]:
    """Convert numeric Unix timestamps to timezone-aware UTC datetimes.

    Returns:
        (utc_series, is_valid_mask)
    """
    scale_map = {"s": 1.0, "ms": 1e3, "us": 1e6, "ns": 1e9}
    if unit not in scale_map:
        raise ValueError(f"Unsupported Unix timestamp unit: {unit}")
    scale = scale_map[unit]

    numeric = pd.to_numeric(series, errors="coerce")
    finite = np.isfinite(numeric.to_numpy(dtype="float64", na_value=np.nan))
    in_bounds = (
        finite
        & (numeric.to_numpy(dtype="float64", na_value=np.nan) >= MIN_VALID_EPOCH_SECONDS * scale)
        & (numeric.to_numpy(dtype="float64", na_value=np.nan) <= MAX_VALID_EPOCH_SECONDS * scale)
    )
    valid_mask = pd.Series(in_bounds, index=series.index, dtype=bool)

    # Convert only valid entries to avoid OutOfBoundsDatetime exceptions on corrupt values.
    safe_values = numeric.where(valid_mask, np.nan)
    utc_series = pd.to_datetime(safe_values, unit=unit, utc=True, errors="coerce")
    valid_mask = valid_mask & utc_series.notna()
    return utc_series, valid_mask


def compute_fault_window_flag(
    utc_series: pd.Series,
    inject_time_s: int | float | None,
) -> pd.Series:
    """Label whether each UTC timestamp falls at or after fault injection time."""
    if inject_time_s is None or pd.isna(inject_time_s):
        return pd.Series(pd.NA, index=utc_series.index, dtype="boolean")
    inject_ts = pd.Timestamp(float(inject_time_s), unit="s", tz="UTC")
    result = pd.Series(pd.NA, index=utc_series.index, dtype="boolean")
    valid = utc_series.notna()
    result.loc[valid] = (utc_series.loc[valid] >= inject_ts).to_numpy()
    return result


def atomic_write_parquet(
    df: pd.DataFrame,
    target_path: Path,
    compression: str = "zstd",
) -> None:
    """Atomically write a DataFrame to Parquet so re-runs never leave partial files."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.with_name(f".{target_path.name}.tmp")
    try:
        table = pa.Table.from_pandas(df, preserve_index=False)
        pq.write_table(table, tmp_path, compression=compression)
        os.replace(tmp_path, target_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def relative_source_path(path: Path) -> str:
    """Return concise POSIX-style path relative to PROJECT_ROOT for traceability."""
    try:
        return path.resolve().relative_to(PROJECT_ROOT.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def make_quarantine_reason_series(
    index: pd.Index,
    reason_masks: dict[str, pd.Series],
) -> pd.Series:
    """Combine multiple boolean failure masks into semicolon-separated reason strings."""
    reasons = pd.Series("", index=index, dtype="object")
    for label, mask in reason_masks.items():
        bool_mask = mask.fillna(False).astype(bool)
        if not bool_mask.any():
            continue
        empty_mask = bool_mask & (reasons == "")
        append_mask = bool_mask & (reasons != "")
        reasons.loc[empty_mask] = label
        reasons.loc[append_mask] = reasons.loc[append_mask] + f";{label}"
    return reasons.astype("string")


def format_bytes(num_bytes: int) -> str:
    """Convert raw byte count into human-readable units."""
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.2f} {unit}"
        size /= 1024
    return f"{num_bytes} B"


def build_case_metadata(manifest_row: dict[str, Any]) -> dict[str, Any]:
    """Normalize minimal case metadata passed to each preprocessor."""
    return {
        "case_id": str(manifest_row["case_id"]),
        "dataset": str(manifest_row.get("dataset", "unknown")),
        "system": str(manifest_row.get("system", "unknown")).lower(),
        "inject_time": (
            int(manifest_row["inject_time_file"])
            if pd.notna(manifest_row.get("inject_time_file"))
            else (
                int(manifest_row["inject_time_index"])
                if pd.notna(manifest_row.get("inject_time_index"))
                else None
            )
        ),
    }
