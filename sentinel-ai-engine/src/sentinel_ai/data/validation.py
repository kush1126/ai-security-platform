"""Dataset loading and integrity validation for PhiUSIIL.

All reported outputs are strictly aggregate counts and summaries; raw dataset
URLs are never printed, logged, visited, or resolved.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd


def load_raw_dataset(
    csv_path: str | Path,
    encoding: str = "utf-8-sig",
) -> pd.DataFrame:
    """Load the raw dataset CSV without modifying it, stripping any UTF-8 BOM."""
    path = Path(csv_path)
    if not path.is_file():
        raise FileNotFoundError(f"Dataset CSV not found: {path}")
    return pd.read_csv(path, encoding=encoding, low_memory=False)


def build_target_series(
    df: pd.DataFrame,
    raw_label_column: str = "label",
    invert_label: bool = True,
) -> pd.Series:
    """Validate binary raw labels and map to target (phishing=1, legitimate=0)."""
    if raw_label_column not in df.columns:
        raise ValueError(f"Missing label column: {raw_label_column}")
    raw = df[raw_label_column]
    if raw.isna().any():
        raise ValueError(f"Label column '{raw_label_column}' contains missing values")
    unique_vals = set(raw.unique().tolist())
    if unique_vals != {0, 1}:
        raise ValueError(f"Expected binary raw labels {{0, 1}}, found {sorted(unique_vals)}")
    return (1 - raw).astype(np.int64) if invert_label else raw.astype(np.int64)


def validate_dataset(
    df: pd.DataFrame,
    expected_columns: int = 56,
    url_column: str = "URL",
    raw_label_column: str = "label",
    invert_label: bool = True,
    leakage_candidates: list[str] | None = None,
    webpage_excluded: list[str] | None = None,
) -> dict[str, Any]:
    """Run read-only integrity checks and return an aggregate-only report."""
    errors: list[str] = []
    if len(df.columns) != expected_columns:
        errors.append(f"Expected {expected_columns} columns, found {len(df.columns)}")
    bom_columns = [col for col in df.columns if col.startswith("\ufeff")]
    if bom_columns:
        errors.append(f"Columns still contain UTF-8 BOM residue: {bom_columns}")
    if url_column not in df.columns:
        errors.append(f"Missing URL column: {url_column}")
    if raw_label_column not in df.columns:
        errors.append(f"Missing label column: {raw_label_column}")

    if errors:
        raise ValueError("Dataset validation failed: " + "; ".join(errors))

    target = build_target_series(df, raw_label_column=raw_label_column, invert_label=invert_label)

    null_counts = df.isna().sum()
    cols_with_nulls = {col: int(cnt) for col, cnt in null_counts.items() if cnt > 0}

    numeric_cols = df.select_dtypes(include=[np.number]).columns
    inf_counts: dict[str, int] = {}
    for col in numeric_cols:
        cnt = int(np.isinf(df[col].to_numpy(dtype=np.float64, copy=False)).sum())
        if cnt > 0:
            inf_counts[col] = cnt

    urls_raw = df[url_column]
    empty_or_nonstring_urls = int(
        (~urls_raw.apply(lambda v: isinstance(v, str) and bool(v.strip()))).sum()
    )

    urls_trimmed = urls_raw.fillna("").astype(str).str.strip()
    urls_lower = urls_trimmed.str.lower()

    exact_duplicate_rows = int(df.duplicated().sum())
    exact_duplicate_urls = int(urls_trimmed.duplicated().sum())
    case_insensitive_duplicate_urls = int(urls_lower.duplicated().sum())

    # Check whether any exact URL appears with BOTH phishing and legitimate labels.
    label_nunique_exact = target.groupby(urls_trimmed, sort=False).nunique()
    conflicting_exact_urls = int((label_nunique_exact > 1).sum())
    label_nunique_lower = target.groupby(urls_lower, sort=False).nunique()
    conflicting_lower_urls = int((label_nunique_lower > 1).sum())

    raw_counts = df[raw_label_column].value_counts().sort_index().to_dict()
    target_counts = target.value_counts().sort_index().to_dict()
    total_rows = int(len(df))

    missing_leakage_cols = [c for c in (leakage_candidates or []) if c not in df.columns]
    missing_webpage_cols = [c for c in (webpage_excluded or []) if c not in df.columns]

    return {
        "rows": total_rows,
        "columns": int(len(df.columns)),
        "column_names": list(df.columns),
        "bom_columns_present": bom_columns,
        "total_missing_cells": int(null_counts.sum()),
        "columns_with_missing_values": cols_with_nulls,
        "columns_with_infinite_values": inf_counts,
        "empty_or_nonstring_urls": empty_or_nonstring_urls,
        "exact_duplicate_rows": exact_duplicate_rows,
        "exact_duplicate_urls": exact_duplicate_urls,
        "case_insensitive_duplicate_urls": case_insensitive_duplicate_urls,
        "unique_urls_exact": int(urls_trimmed.nunique()),
        "unique_urls_case_insensitive": int(urls_lower.nunique()),
        "conflicting_label_urls_exact": conflicting_exact_urls,
        "conflicting_label_urls_case_insensitive": conflicting_lower_urls,
        "raw_label_counts": {str(k): int(v) for k, v in raw_counts.items()},
        "target_counts": {
            "legitimate_0": int(target_counts.get(0, 0)),
            "phishing_1": int(target_counts.get(1, 0)),
        },
        "target_rates": {
            "legitimate_0": round(float(target_counts.get(0, 0) / total_rows), 6),
            "phishing_1": round(float(target_counts.get(1, 0) / total_rows), 6),
        },
        "missing_expected_leakage_columns": missing_leakage_cols,
        "missing_expected_webpage_columns": missing_webpage_cols,
        "status": "passed",
    }
