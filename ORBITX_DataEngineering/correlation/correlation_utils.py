"""Shared helpers and paths for Phase 4 telemetry correlation."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from preprocessing.common import (
    PROCESSED_LOGS_DIR,
    PROCESSED_METRICS_LONG_DIR,
    PROCESSED_METRICS_WIDE_DIR,
    PROCESSED_TRACES_DIR,
    PROJECT_ROOT,
    REPORTS_DIR,
    atomic_write_parquet,
    relative_source_path,
)

CORRELATED_DIR = PROJECT_ROOT / "data" / "correlated"
CORRELATED_WINDOWS_DIR = CORRELATED_DIR / "service_windows"
CORRELATED_SUMMARIES_DIR = CORRELATED_DIR / "case_summaries"
CORRELATION_INDEX_PATH = CORRELATED_DIR / "correlation_index.parquet"
LOG_TRACE_STATS_PATH = CORRELATED_DIR / "log_trace_correlation_stats.parquet"

# Conservative regex for 32-char lowercase hex W3C/Jaeger trace IDs inside log text.
# Only matches when explicitly labelled (e.g. traceId=..., trace_id: ...) to avoid false positives on UUIDs/hashes.
EXPLICIT_TRACE_ID_REGEX = re.compile(
    r"(?:trace[_-]?id[\"']?\s*[:=]\s*[\"']?)([0-9a-f]{16,32})\b",
    re.IGNORECASE,
)

# Conservative keyword indicator for error/timeout-like log messages when explicit log_level is null.
LOG_ERROR_TEXT_REGEX = re.compile(
    r"\b(?:error|exception|timeout|timed out|refused|failed|failure|unavailable|50[0-9]|429)\b",
    re.IGNORECASE,
)

METRIC_PIVOT_COLS = [
    "cpu",
    "memory",
    "disk_io",
    "socket",
    "latency_p50",
    "latency_p90",
    "error",
    "workload",
]


def ensure_correlation_dirs() -> None:
    """Create Phase 4 output directories."""
    for d in (CORRELATED_DIR, CORRELATED_WINDOWS_DIR, CORRELATED_SUMMARIES_DIR, REPORTS_DIR):
        d.mkdir(parents=True, exist_ok=True)


def extract_explicit_trace_ids(messages: pd.Series) -> pd.Series:
    """Extract explicitly labelled trace IDs from log text (vectorized)."""
    return messages.astype("string").str.extract(EXPLICIT_TRACE_ID_REGEX, expand=False)


def safe_p95(values: pd.Series) -> float:
    """Compute 95th percentile safely on non-empty numeric series."""
    if len(values) == 0:
        return float("nan")
    return float(np.percentile(values.to_numpy(dtype="float64"), 95))


def classify_window_correlation(
    has_logs: bool,
    has_metrics: bool,
    has_traces: bool,
    exact_trace_matches: int = 0,
) -> str:
    """Classify correlation strength transparently (never overstating inferred links)."""
    n_mods = int(has_logs) + int(has_metrics) + int(has_traces)
    if exact_trace_matches > 0:
        return "exact_identifier_and_time_window"
    if n_mods >= 2:
        return "time_based_service_window"
    return "single_modality_case_only"


def build_source_ref_string(
    case_id: str,
    has_logs: bool,
    has_metrics: bool,
    has_traces: bool,
) -> str:
    """Return semicolon-separated references to processed Parquet inputs."""
    refs: list[str] = []
    if has_logs:
        refs.append(relative_source_path(PROCESSED_LOGS_DIR / f"{case_id}.parquet"))
    if has_metrics:
        refs.append(relative_source_path(PROCESSED_METRICS_LONG_DIR / f"{case_id}.parquet"))
        refs.append(relative_source_path(PROCESSED_METRICS_WIDE_DIR / f"{case_id}.parquet"))
    if has_traces:
        refs.append(relative_source_path(PROCESSED_TRACES_DIR / f"{case_id}.parquet"))
    return ";".join(refs)


def write_parquet_atomic(df: pd.DataFrame, path: Path) -> None:
    """Reuse Phase 3 atomic Parquet writer."""
    atomic_write_parquet(df, path, compression="zstd")


def safe_float(val: Any) -> float | None:
    """Convert numpy/pandas scalar to JSON-safe Python float or None."""
    if val is None or pd.isna(val):
        return None
    f = float(val)
    if not np.isfinite(f):
        return None
    return round(f, 6)
