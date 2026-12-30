"""Offline registered-domain grouping and domain-aware dataset splitting."""

from __future__ import annotations

import hashlib
from typing import Any, Iterable

import numpy as np
import pandas as pd
from sklearn.model_selection import StratifiedGroupKFold

from sentinel_ai.data.features import _extract_domain_parts, parse_url_offline

# Public multi-tenant hosting/shortener suffixes checked strictly in aggregate
# to evaluate whether registered-domain grouping over-merges unrelated owners.
KNOWN_SHARED_HOSTING_DOMAINS: tuple[str, ...] = (
    "blogspot.com",
    "github.io",
    "gitlab.io",
    "google.com",
    "wordpress.com",
    "wixsite.com",
    "weebly.com",
    "firebaseapp.com",
    "web.app",
    "pages.dev",
    "netlify.app",
    "vercel.app",
    "herokuapp.com",
    "azurewebsites.net",
    "amazonaws.com",
    "googleapis.com",
    "forms.gle",
    "bit.ly",
    "tinyurl.com",
    "t.co",
    "duckdns.org",
    "ngrok.io",
    "replit.app",
    "glitch.me",
    "notion.site",
    "webflow.io",
    "squarespace.com",
    "myshopify.com",
    "linktr.ee",
    "carrd.co",
    "surge.sh",
    "ipfs.io",
    "cloudflare-ipfs.com",
    "godaddysites.com",
    "mystrikingly.com",
    "webnode.page",
    "ucoz.com",
    "000webhostapp.com",
    "ddns.net",
    "rf.gd",
    "epizy.com",
    "infinityfreeapp.com",
    "glitch.com",
    "onrender.com",
    "railway.app",
    "workers.dev",
    "r2.dev",
    "windows.net",
    "sharepoint.com",
    "onedrive.live.com",
    "canva.com",
    "adobe.com",
    "notion.so",
    "hubspotpagebuilder.com",
)


def extract_registered_domain(url: str) -> str:
    """Return offline registered domain (eTLD+1) or IP literal for group splitting."""
    parsed = parse_url_offline(url, strip_scheme_and_www=False)
    if parsed.is_host_ip and parsed.canonical_ip is not None:
        return parsed.canonical_ip
    host = parsed.hostname
    if not host:
        return "__missing_host__"
    _subdomain, _domain, _suffix, top_domain = _extract_domain_parts(host)
    return top_domain if top_domain else host


def extract_registered_domains_batch(urls: Iterable[str]) -> list[str]:
    """Compute registered domain group keys offline for an iterable of URLs."""
    return [extract_registered_domain(url) for url in urls]


def hash_domain_group(domain: str) -> str:
    """Hash a domain group key with SHA-256 (first 16 hex chars) for safe storage."""
    return hashlib.sha256(domain.encode("utf-8")).hexdigest()[:16]


def summarize_domain_groups(
    domains: Iterable[str],
    targets: np.ndarray,
) -> dict[str, Any]:
    """Compute safe aggregate domain-grouping statistics (no random domains printed)."""
    domain_series = pd.Series(list(domains), name="domain")
    target_series = pd.Series(targets, name="target")
    grouped = target_series.groupby(domain_series, sort=False).agg(
        count="count",
        phishing_count="sum",
        nunique_labels="nunique",
    )
    sizes = grouped["count"]
    multi_url_groups = int((sizes > 1).sum())
    mixed_label_groups = int((grouped["nunique_labels"] > 1).sum())

    # Report only counts matching our public allowlist of multi-tenant platforms.
    shared_hits: dict[str, dict[str, int]] = {}
    for platform in KNOWN_SHARED_HOSTING_DOMAINS:
        if platform in grouped.index:
            row = grouped.loc[platform]
            shared_hits[platform] = {
                "rows": int(row["count"]),
                "phishing": int(row["phishing_count"]),
                "legitimate": int(row["count"] - row["phishing_count"]),
            }
    shared_hits_sorted = dict(
        sorted(shared_hits.items(), key=lambda kv: kv[1]["rows"], reverse=True)
    )

    return {
        "total_rows": int(len(domain_series)),
        "unique_registered_domains": int(len(grouped)),
        "single_url_domains": int((sizes == 1).sum()),
        "multi_url_domains": multi_url_groups,
        "mixed_label_domains": mixed_label_groups,
        "max_rows_in_single_domain": int(sizes.max()) if len(sizes) else 0,
        "p99_rows_per_domain": float(np.percentile(sizes, 99)) if len(sizes) else 0.0,
        "top_10_domain_sizes": [int(x) for x in sizes.nlargest(10).tolist()],
        "top_10_domain_share_of_rows": round(
            float(sizes.nlargest(10).sum() / max(len(domain_series), 1)), 6
        ),
        "domains_with_ge_100_rows": int((sizes >= 100).sum()),
        "rows_in_domains_with_ge_100_rows": int(sizes[sizes >= 100].sum()),
        "known_shared_hosting_matches": shared_hits_sorted,
        "known_shared_hosting_total_rows": int(
            sum(info["rows"] for info in shared_hits_sorted.values())
        ),
    }


def create_domain_aware_split(
    targets: np.ndarray,
    domains: Iterable[str],
    n_splits: int = 20,
    train_folds: int = 14,
    val_folds: int = 3,
    test_folds: int = 3,
    seed: int = 42,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Assign each row to 'train', 'val', or 'test' with zero registered-domain overlap.

    Uses StratifiedGroupKFold(n_splits=20) so 14/3/3 folds approximate a 70/15/15
    split while keeping every registered domain inside a single partition and
    balancing phishing/legitimate ratios as closely as grouping allows.
    """
    if train_folds + val_folds + test_folds != n_splits:
        raise ValueError(
            f"Fold counts ({train_folds} + {val_folds} + {test_folds}) must equal n_splits ({n_splits})"
        )
    y = np.asarray(targets, dtype=np.int64)
    groups = np.asarray(list(domains), dtype=object)
    if len(y) != len(groups):
        raise ValueError(f"targets length ({len(y)}) != domains length ({len(groups)})")

    splitter = StratifiedGroupKFold(n_splits=n_splits, shuffle=True, random_state=seed)
    split_labels = np.empty(len(y), dtype=object)

    for fold_idx, (_train_idx, fold_idx_arr) in enumerate(splitter.split(y, y, groups)):
        if fold_idx < train_folds:
            split_labels[fold_idx_arr] = "train"
        elif fold_idx < train_folds + val_folds:
            split_labels[fold_idx_arr] = "val"
        else:
            split_labels[fold_idx_arr] = "test"

    # Strict invariants: every row assigned, zero cross-split registered-domain overlap.
    if any(lbl is None for lbl in split_labels):
        raise RuntimeError("Some rows were not assigned to any split")

    domain_sets = {
        name: set(groups[split_labels == name].tolist())
        for name in ("train", "val", "test")
    }
    overlaps = {
        "train_val": len(domain_sets["train"] & domain_sets["val"]),
        "train_test": len(domain_sets["train"] & domain_sets["test"]),
        "val_test": len(domain_sets["val"] & domain_sets["test"]),
    }
    if any(v > 0 for v in overlaps.values()):
        raise RuntimeError(f"Registered-domain overlap detected across splits: {overlaps}")

    total_rows = len(y)
    splits_summary: dict[str, dict[str, Any]] = {}
    for name in ("train", "val", "test"):
        mask = split_labels == name
        y_part = y[mask]
        count = int(mask.sum())
        phish = int((y_part == 1).sum())
        legit = int((y_part == 0).sum())
        splits_summary[name] = {
            "rows": count,
            "row_fraction": round(float(count / max(total_rows, 1)), 6),
            "unique_domains": int(len(domain_sets[name])),
            "phishing_1": phish,
            "legitimate_0": legit,
            "phishing_rate": round(float(phish / max(count, 1)), 6),
        }

    summary = {
        "method": "StratifiedGroupKFold",
        "n_splits": int(n_splits),
        "fold_allocation": {
            "train": int(train_folds),
            "val": int(val_folds),
            "test": int(test_folds),
        },
        "seed": int(seed),
        "domain_overlaps": overlaps,
        "splits": splits_summary,
    }
    return split_labels, summary
