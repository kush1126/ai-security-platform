"""Feature-matrix caching and split loading shared across Phase 3 & Phase 4."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from sentinel_ai.data import (
    FEATURE_SCHEMA_VERSION,
    extract_url_features_batch,
    get_feature_names,
    load_raw_dataset,
)
from sentinel_ai.utils import resolve_path

# Strictly hostname-only features derived from the scheme/www-stripped host.
# Zero scheme, zero 'www.', zero path, zero query, zero fragment signal.
HOST_ONLY_FEATURES: tuple[str, ...] = (
    "host_length",
    "tld_length",
    "subdomain_count",
    "is_host_ip",
    "has_non_standard_port",
    "has_punycode",
    "hyphen_count_host",
    "host_digit_ratio",
    "host_shannon_entropy",
)

FEATURE_MODES: tuple[str, ...] = ("full", "stripped", "host_only")


@dataclass(frozen=True)
class FeatureModeSpec:
    mode: str
    include_scheme_and_www: bool
    feature_names: tuple[str, ...]
    description: str


def get_feature_mode_spec(mode: str) -> FeatureModeSpec:
    """Return canonical schema definition for 'full', 'stripped', or 'host_only'."""
    if mode == "full":
        return FeatureModeSpec(
            mode="full",
            include_scheme_and_www=True,
            feature_names=tuple(get_feature_names(True)),
            description="All 38 URL-only features including scheme & leading www. flags.",
        )
    if mode == "stripped":
        return FeatureModeSpec(
            mode="stripped",
            include_scheme_and_www=False,
            feature_names=tuple(get_feature_names(False)),
            description="35 URL-only features after stripping leading scheme:// and www. prefix.",
        )
    if mode == "host_only":
        return FeatureModeSpec(
            mode="host_only",
            include_scheme_and_www=False,
            feature_names=HOST_ONLY_FEATURES,
            description="9 pure stripped-hostname features (no scheme, www., path, query, or fragment).",
        )
    raise ValueError(f"Unknown feature mode '{mode}'. Expected one of {FEATURE_MODES}")


@dataclass
class PreparedSplitData:
    """Ready-to-train numpy matrices aligned to the saved domain-aware split."""

    X_train: np.ndarray
    y_train: np.ndarray
    X_val: np.ndarray
    y_val: np.ndarray
    X_test: np.ndarray
    y_test: np.ndarray
    feature_names: list[str]
    train_dedup_removed: int
    val_duplicate_urls: int
    test_duplicate_urls: int
    slice_masks_val: dict[str, np.ndarray]
    slice_masks_test: dict[str, np.ndarray]


def _cache_file(processed_dir: Path, variant: str) -> Path:
    return processed_dir / f"url_features_{variant}_v{FEATURE_SCHEMA_VERSION}.npz"


def ensure_feature_caches(cfg: dict[str, Any]) -> dict[str, Any]:
    """Load cached full & stripped feature matrices or compute and save them once."""
    processed_dir = resolve_path(cfg["paths"]["processed_dir"])
    splits_dir = resolve_path(cfg["paths"]["splits_dir"])
    processed_dir.mkdir(parents=True, exist_ok=True)

    full_path = _cache_file(processed_dir, "full")
    stripped_path = _cache_file(processed_dir, "stripped")
    split_csv = splits_dir / "domain_split_v1.csv"
    if not split_csv.is_file():
        raise FileNotFoundError(
            f"Saved split not found at {split_csv}. Run scripts/run_phase2_eda.py first."
        )

    split_df = pd.read_csv(split_csv)
    split_labels = split_df["split"].to_numpy(dtype=object)
    targets = split_df["target"].to_numpy(dtype=np.int64)

    need_rebuild = not (full_path.is_file() and stripped_path.is_file())
    if not need_rebuild:
        with np.load(full_path, allow_pickle=False) as f_npz, np.load(stripped_path, allow_pickle=False) as s_npz:
            full_names_ok = f_npz["feature_names"].tolist() == get_feature_names(True)
            stripped_names_ok = s_npz["feature_names"].tolist() == get_feature_names(False)
            rows_ok = len(f_npz["X"]) == len(split_df) and len(s_npz["X"]) == len(split_df)
            has_dup_flag = "is_train_dup" in f_npz.files
            if full_names_ok and stripped_names_ok and rows_ok and has_dup_flag:
                return {
                    "X_full": f_npz["X"],
                    "full_names": f_npz["feature_names"].tolist(),
                    "X_stripped": s_npz["X"],
                    "stripped_names": s_npz["feature_names"].tolist(),
                    "is_exact_url_dup_within_split": f_npz["is_train_dup"],
                    "split_labels": split_labels,
                    "targets": targets,
                    "from_cache": True,
                }

    csv_path = resolve_path(cfg["dataset"]["path"])
    df = load_raw_dataset(csv_path, encoding=cfg["dataset"]["encoding"])
    if len(df) != len(split_df):
        raise ValueError(f"Row count mismatch: raw CSV {len(df)} != split {len(split_df)}")

    urls_series = df[cfg["dataset"]["url_column"]].astype(str).str.strip()
    urls = urls_series.tolist()

    # Mark exact duplicate URLs within each split (first occurrence kept).
    is_dup_within_split = np.zeros(len(df), dtype=bool)
    for part in ("train", "val", "test"):
        idx = np.where(split_labels == part)[0]
        part_urls = urls_series.iloc[idx]
        is_dup_within_split[idx] = part_urls.duplicated(keep="first").to_numpy()

    full_df = extract_url_features_batch(urls, include_scheme_and_www=True)
    stripped_df = extract_url_features_batch(urls, include_scheme_and_www=False)

    X_full = full_df.to_numpy(dtype=np.float64)
    X_stripped = stripped_df.to_numpy(dtype=np.float64)
    full_names = list(full_df.columns)
    stripped_names = list(stripped_df.columns)

    np.savez_compressed(
        full_path,
        X=X_full,
        feature_names=np.array(full_names, dtype=str),
        is_train_dup=is_dup_within_split,
        schema_version=np.array([FEATURE_SCHEMA_VERSION], dtype=str),
    )
    np.savez_compressed(
        stripped_path,
        X=X_stripped,
        feature_names=np.array(stripped_names, dtype=str),
        schema_version=np.array([FEATURE_SCHEMA_VERSION], dtype=str),
    )
    return {
        "X_full": X_full,
        "full_names": full_names,
        "X_stripped": X_stripped,
        "stripped_names": stripped_names,
        "is_exact_url_dup_within_split": is_dup_within_split,
        "split_labels": split_labels,
        "targets": targets,
        "from_cache": False,
    }


def _build_slice_masks(X_full_part: np.ndarray, full_names: list[str]) -> dict[str, np.ndarray]:
    """Derive interpretable error-analysis boolean masks without exposing URLs."""
    idx = {name: i for i, name in enumerate(full_names)}
    is_https = X_full_part[:, idx["is_https"]] == 1.0
    has_www = X_full_part[:, idx["has_www"]] == 1.0
    has_path = X_full_part[:, idx["path_length"]] > 0.0
    has_query = X_full_part[:, idx["query_length"]] > 0.0
    is_ip = X_full_part[:, idx["is_host_ip"]] == 1.0
    has_non_www_sub = (X_full_part[:, idx["subdomain_count"]] - has_www.astype(float)) > 0.0
    url_len = X_full_part[:, idx["url_length"]]

    return {
        "scheme_https": is_https,
        "scheme_http": ~is_https,
        "has_www": has_www,
        "no_www": ~has_www,
        "https_and_www": is_https & has_www,
        "https_and_no_www": is_https & (~has_www),
        "has_path": has_path,
        "bare_no_path": ~has_path,
        "has_query": has_query,
        "is_host_ip": is_ip,
        "has_non_www_subdomain": has_non_www_sub,
        "url_len_le_30": url_len <= 30.0,
        "url_len_gt_30_le_50": (url_len > 30.0) & (url_len <= 50.0),
        "url_len_gt_50": url_len > 50.0,
    }


def load_prepared_split(
    cache: dict[str, Any],
    mode: str,
    deduplicate_train: bool = True,
) -> PreparedSplitData:
    """Slice cached matrices into train/val/test for the requested feature mode."""
    spec = get_feature_mode_spec(mode)
    split_labels = cache["split_labels"]
    targets = cache["targets"]
    is_dup = cache["is_exact_url_dup_within_split"]
    X_full = cache["X_full"]
    full_names = cache["full_names"]

    if mode == "full":
        X_src = X_full
        src_names = full_names
    else:
        X_src = cache["X_stripped"]
        src_names = cache["stripped_names"]

    col_idx = [src_names.index(name) for name in spec.feature_names]
    X_mode = X_src[:, col_idx]

    train_mask = split_labels == "train"
    train_dup_removed = 0
    if deduplicate_train:
        train_dup_removed = int(np.sum(train_mask & is_dup))
        train_mask = train_mask & (~is_dup)

    val_mask = split_labels == "val"
    test_mask = split_labels == "test"

    return PreparedSplitData(
        X_train=X_mode[train_mask],
        y_train=targets[train_mask],
        X_val=X_mode[val_mask],
        y_val=targets[val_mask],
        X_test=X_mode[test_mask],
        y_test=targets[test_mask],
        feature_names=list(spec.feature_names),
        train_dedup_removed=train_dup_removed,
        val_duplicate_urls=int(np.sum(val_mask & is_dup)),
        test_duplicate_urls=int(np.sum(test_mask & is_dup)),
        slice_masks_val=_build_slice_masks(X_full[val_mask], full_names),
        slice_masks_test=_build_slice_masks(X_full[test_mask], full_names),
    )
