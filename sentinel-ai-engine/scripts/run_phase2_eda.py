"""Phase 2: dataset validation, leakage & shortcut audit, domain-aware split, and EDA.

Safety guarantees:
- Read-only on the raw CSV (never modifies it).
- Strictly offline (no DNS, HTTP, socket, or online PSL requests).
- Never prints or saves any raw dataset URL or clickable domain string.
- Test split is held out even from univariate feature exploration.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns
from sklearn.metrics import roc_auc_score

# Allow running directly as `python scripts/run_phase2_eda.py` without editable install.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from sentinel_ai.data import (  # noqa: E402
    FEATURE_SCHEMA_VERSION,
    build_target_series,
    create_domain_aware_split,
    extract_registered_domains_batch,
    extract_url_features_batch,
    get_feature_names,
    hash_domain_group,
    load_raw_dataset,
    parse_url_offline,
    summarize_domain_groups,
    validate_dataset,
)
from sentinel_ai.utils import load_config, resolve_path  # noqa: E402


def _univariate_stats(values: np.ndarray, y: np.ndarray) -> dict[str, Any]:
    """Compute safe distribution summary and univariate ROC-AUC for one feature."""
    arr = np.asarray(values, dtype=np.float64)
    finite_mask = np.isfinite(arr)
    arr_f = arr[finite_mask]
    y_f = y[finite_mask]
    phish = arr_f[y_f == 1]
    legit = arr_f[y_f == 0]

    is_constant = bool(np.unique(arr_f).size <= 1)
    if is_constant or np.unique(y_f).size < 2:
        raw_auc = 0.5
    else:
        raw_auc = float(roc_auc_score(y_f, arr_f))
    sep_auc = float(max(raw_auc, 1.0 - raw_auc))
    direction = "higher_means_phishing" if raw_auc >= 0.5 else "lower_means_phishing"

    def _desc(v: np.ndarray) -> dict[str, float]:
        if v.size == 0:
            return {"mean": 0.0, "std": 0.0, "median": 0.0, "min": 0.0, "max": 0.0, "p25": 0.0, "p75": 0.0}
        return {
            "mean": round(float(np.mean(v)), 6),
            "std": round(float(np.std(v)), 6),
            "median": round(float(np.median(v)), 6),
            "min": round(float(np.min(v)), 6),
            "max": round(float(np.max(v)), 6),
            "p25": round(float(np.percentile(v, 25)), 6),
            "p75": round(float(np.percentile(v, 75)), 6),
        }

    return {
        "n_valid": int(arr_f.size),
        "n_missing_or_inf": int(arr.size - arr_f.size),
        "is_constant": is_constant,
        "raw_roc_auc": round(raw_auc, 6),
        "separation_auc": round(sep_auc, 6),
        "direction": direction,
        "legitimate_0": _desc(legit),
        "phishing_1": _desc(phish),
    }


def _shortcut_crosstab(
    urls: list[str],
    y: np.ndarray,
) -> dict[str, Any]:
    """Cross-tabulate explicit scheme and leading 'www.' against target (train or full)."""
    schemes: list[str] = []
    www_flags: list[bool] = []
    for u in urls:
        p = parse_url_offline(u, strip_scheme_and_www=False)
        if not p.has_explicit_scheme:
            schemes.append("missing")
        elif p.scheme in ("https", "http"):
            schemes.append(p.scheme)
        else:
            schemes.append("other")
        www_flags.append(p.has_www)

    tmp = pd.DataFrame({"scheme": schemes, "has_www": www_flags, "target": y})

    def _agg(cols: list[str]) -> list[dict[str, Any]]:
        grp = tmp.groupby(cols, sort=True)["target"].agg(
            rows="count",
            phishing_1="sum",
        )
        grp["legitimate_0"] = grp["rows"] - grp["phishing_1"]
        grp["phishing_rate"] = grp["phishing_1"] / grp["rows"]
        records: list[dict[str, Any]] = []
        for idx, row in grp.iterrows():
            keys = idx if isinstance(idx, tuple) else (idx,)
            rec = {cols[i]: (bool(keys[i]) if isinstance(keys[i], (bool, np.bool_)) else str(keys[i])) for i in range(len(cols))}
            rec.update(
                {
                    "rows": int(row["rows"]),
                    "phishing_1": int(row["phishing_1"]),
                    "legitimate_0": int(row["legitimate_0"]),
                    "phishing_rate": round(float(row["phishing_rate"]), 6),
                }
            )
            records.append(rec)
        return records

    return {
        "by_scheme": _agg(["scheme"]),
        "by_has_www": _agg(["has_www"]),
        "by_scheme_and_www": _agg(["scheme", "has_www"]),
    }


def _cross_check_csv_reference(
    df: pd.DataFrame,
    feats_full: pd.DataFrame,
) -> dict[str, dict[str, float]]:
    """Compare selected self-computed URL features with CSV reference columns."""
    pairs = [
        ("url_length", "URLLength"),
        ("is_https", "IsHTTPS"),
        ("digit_count", "NoOfDegitsInURL"),
        ("letter_count", "NoOfLettersInURL"),
        ("subdomain_count", "NoOfSubDomain"),
        ("char_continuation_rate", "CharContinuationRate"),
        ("equals_count", "NoOfEqualsInURL"),
        ("question_mark_count", "NoOfQMarkInURL"),
        ("ampersand_count", "NoOfAmpersandInURL"),
        ("is_host_ip", "IsDomainIP"),
        ("tld_length", "TLDLength"),
    ]
    out: dict[str, dict[str, float]] = {}
    for ours, theirs in pairs:
        if theirs not in df.columns:
            continue
        a = feats_full[ours].to_numpy(dtype=np.float64)
        b = pd.to_numeric(df[theirs], errors="coerce").to_numpy(dtype=np.float64)
        mask = np.isfinite(a) & np.isfinite(b)
        diff = a[mask] - b[mask]
        corr = float(np.corrcoef(a[mask], b[mask])[0, 1]) if (np.std(a[mask]) > 0 and np.std(b[mask]) > 0) else 0.0
        out[f"{ours}_vs_{theirs}"] = {
            "pearson_r": round(corr, 6),
            "exact_match_rate": round(float(np.mean(np.abs(diff) < 1e-6)), 6),
            "mean_abs_diff": round(float(np.mean(np.abs(diff))), 6),
            "median_diff": round(float(np.median(diff)), 6),
        }
    return out


def _plot_class_balance(validation: dict[str, Any], out_path: Path) -> None:
    counts = validation["target_counts"]
    labels = ["Legitimate (0)", "Phishing (1)"]
    values = [counts["legitimate_0"], counts["phishing_1"]]
    colors = ["#2b6cb0", "#c53030"]

    fig, ax = plt.subplots(figsize=(7, 4.5))
    bars = ax.bar(labels, values, color=colors, width=0.55)
    total = sum(values)
    for bar, val in zip(bars, values):
        pct = 100.0 * val / total
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            val + total * 0.015,
            f"{val:,}\n({pct:.2f}%)",
            ha="center",
            va="bottom",
            fontsize=10,
            fontweight="bold",
        )
    ax.set_title("PhiUSIIL Class Balance (target = 1 - raw label)", fontsize=12, fontweight="bold")
    ax.set_ylabel("Row count")
    ax.set_ylim(0, max(values) * 1.18)
    ax.grid(axis="y", alpha=0.25)
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def _plot_shortcuts(shortcuts: dict[str, Any], out_path: Path) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(11.5, 4.6))

    scheme_df = pd.DataFrame(shortcuts["by_scheme"])
    x = np.arange(len(scheme_df))
    w = 0.36
    axes[0].bar(x - w / 2, scheme_df["legitimate_0"], width=w, color="#2b6cb0", label="Legitimate (0)")
    axes[0].bar(x + w / 2, scheme_df["phishing_1"], width=w, color="#c53030", label="Phishing (1)")
    axes[0].set_xticks(x)
    axes[0].set_xticklabels(scheme_df["scheme"])
    axes[0].set_title("Class Counts by URL Scheme (Train Split)")
    axes[0].set_ylabel("Row count")
    axes[0].legend()
    axes[0].grid(axis="y", alpha=0.25)

    www_df = pd.DataFrame(shortcuts["by_has_www"])
    www_labels = ["No leading www." if not v else "Has leading www." for v in www_df["has_www"]]
    x2 = np.arange(len(www_df))
    axes[1].bar(x2 - w / 2, www_df["legitimate_0"], width=w, color="#2b6cb0", label="Legitimate (0)")
    axes[1].bar(x2 + w / 2, www_df["phishing_1"], width=w, color="#c53030", label="Phishing (1)")
    axes[1].set_xticks(x2)
    axes[1].set_xticklabels(www_labels)
    axes[1].set_title("Class Counts by Leading 'www.' (Train Split)")
    axes[1].set_ylabel("Row count")
    axes[1].legend()
    axes[1].grid(axis="y", alpha=0.25)

    fig.suptitle("Collection-Shortcut Audit (Train Split)", fontsize=13, fontweight="bold")
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def _plot_leakage_candidates(
    df_train: pd.DataFrame,
    y_train: np.ndarray,
    leakage_cols: list[str],
    leakage_stats: dict[str, Any],
    out_path: Path,
) -> None:
    fig, axes = plt.subplots(1, len(leakage_cols), figsize=(5.0 * len(leakage_cols), 4.5))
    if len(leakage_cols) == 1:
        axes = [axes]

    for ax, col in zip(axes, leakage_cols):
        vals = pd.to_numeric(df_train[col], errors="coerce").to_numpy(dtype=np.float64)
        legit = vals[(y_train == 0) & np.isfinite(vals)]
        phish = vals[(y_train == 1) & np.isfinite(vals)]
        finite_all = vals[np.isfinite(vals)]
        vmin = float(finite_all.min()) if finite_all.size else 0.0
        vmax = float(finite_all.max()) if finite_all.size else 1.0
        if vmax <= vmin:
            vmax = vmin + 1.0
        bins = np.linspace(min(vmin, 0.0), vmax, 40)
        ax.hist(legit, bins=bins, alpha=0.55, color="#2b6cb0", density=True, label="Legitimate (0)")
        ax.hist(phish, bins=bins, alpha=0.55, color="#c53030", density=True, label="Phishing (1)")
        sep_auc = leakage_stats[col]["separation_auc"]
        ax.set_title(f"{col}\n(Train sep. AUC = {sep_auc:.4f})", fontsize=10.5, fontweight="bold")
        ax.set_xlabel(col)
        ax.set_ylabel("Density")
        ax.legend(fontsize=8.5)
        ax.grid(alpha=0.2)

    fig.suptitle("Excluded Leakage-Candidate Distributions (Train Split)", fontsize=13, fontweight="bold")
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def _plot_url_features(
    feats_train: pd.DataFrame,
    y_train: np.ndarray,
    feature_stats: dict[str, Any],
    out_path: Path,
) -> None:
    # Choose top 6 non-flag continuous/count features by train separation AUC.
    candidates = [
        name for name in feats_train.columns
        if name not in ("is_https", "is_http", "has_www")
    ]
    top6 = sorted(candidates, key=lambda c: feature_stats[c]["separation_auc"], reverse=True)[:6]

    fig, axes = plt.subplots(2, 3, figsize=(14, 7.8))
    for ax, col in zip(axes.flat, top6):
        vals = feats_train[col].to_numpy(dtype=np.float64)
        hi = float(np.percentile(vals, 99))
        lo = float(np.percentile(vals, 0))
        if hi <= lo:
            hi = lo + 1.0
        legit = np.clip(vals[y_train == 0], lo, hi)
        phish = np.clip(vals[y_train == 1], lo, hi)
        bins = np.linspace(lo, hi, 35)
        ax.hist(legit, bins=bins, alpha=0.55, color="#2b6cb0", density=True, label="Legitimate (0)")
        ax.hist(phish, bins=bins, alpha=0.55, color="#c53030", density=True, label="Phishing (1)")
        ax.set_title(f"{col}\n(Train sep. AUC = {feature_stats[col]['separation_auc']:.4f})", fontsize=10)
        ax.set_ylabel("Density")
        ax.grid(alpha=0.2)
        ax.legend(fontsize=8)

    fig.suptitle("Top 6 Self-Computed URL-Only Features (No Prefix Flags, Clipped at p99, Train Split)", fontsize=12.5, fontweight="bold")
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def _plot_correlation_heatmap(feats_train: pd.DataFrame, y_train: np.ndarray, out_path: Path) -> None:
    tmp = feats_train.copy()
    tmp["target"] = y_train.astype(np.float64)
    # Drop constant columns so correlation matrix has no NaN stripes.
    non_const = [c for c in tmp.columns if tmp[c].nunique(dropna=True) > 1]
    corr = tmp[non_const].corr()

    fig, ax = plt.subplots(figsize=(13.5, 11.5))
    sns.heatmap(
        corr,
        cmap="coolwarm",
        center=0.0,
        vmin=-1.0,
        vmax=1.0,
        square=True,
        linewidths=0.2,
        cbar_kws={"shrink": 0.75},
        ax=ax,
    )
    ax.set_title("Correlation Heatmap: Self-Computed URL-Only Features + Target (Train Split)", fontsize=12.5, fontweight="bold")
    plt.xticks(rotation=90, fontsize=7.5)
    plt.yticks(rotation=0, fontsize=7.5)
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def _plot_split_balance(split_summary: dict[str, Any], out_path: Path) -> None:
    splits = ["train", "val", "test"]
    rows = [split_summary["splits"][s]["rows"] for s in splits]
    fracs = [100.0 * split_summary["splits"][s]["row_fraction"] for s in splits]
    phish_rates = [100.0 * split_summary["splits"][s]["phishing_rate"] for s in splits]
    domains = [split_summary["splits"][s]["unique_domains"] for s in splits]

    fig, axes = plt.subplots(1, 2, figsize=(10.5, 4.3))
    colors = ["#2f855a", "#d69e2e", "#2b6cb0"]
    bars = axes[0].bar(splits, rows, color=colors, width=0.55)
    for bar, r, f, d in zip(bars, rows, fracs, domains):
        axes[0].text(
            bar.get_x() + bar.get_width() / 2,
            r + max(rows) * 0.02,
            f"{r:,} ({f:.1f}%)\n{d:,} domains",
            ha="center",
            va="bottom",
            fontsize=8.8,
        )
    axes[0].set_title("Split Sizes (Zero Domain Overlap)")
    axes[0].set_ylabel("Row count")
    axes[0].set_ylim(0, max(rows) * 1.22)
    axes[0].grid(axis="y", alpha=0.25)

    bars2 = axes[1].bar(splits, phish_rates, color=colors, width=0.55)
    for bar, pr in zip(bars2, phish_rates):
        axes[1].text(
            bar.get_x() + bar.get_width() / 2,
            pr + 1.2,
            f"{pr:.2f}%",
            ha="center",
            va="bottom",
            fontsize=9.5,
            fontweight="bold",
        )
    axes[1].set_title("Phishing Class Rate per Split")
    axes[1].set_ylabel("Phishing (%)")
    axes[1].set_ylim(0, max(phish_rates) * 1.25)
    axes[1].grid(axis="y", alpha=0.25)

    fig.suptitle("Domain-Aware StratifiedGroupKFold Split Verification", fontsize=12.5, fontweight="bold")
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def main() -> None:
    t0 = time.perf_counter()
    cfg = load_config()
    sns.set_theme(style="whitegrid")

    csv_path = resolve_path(cfg["dataset"]["path"])
    encoding = cfg["dataset"]["encoding"]
    url_col = cfg["dataset"]["url_column"]
    raw_label_col = cfg["dataset"]["raw_label_column"]
    invert_label = bool(cfg["dataset"]["invert_label"])
    expected_cols = int(cfg["dataset"]["expected_columns"])
    leakage_cols = list(cfg["columns"]["leakage_candidates"])
    webpage_cols = list(cfg["columns"]["webpage_excluded"])

    splits_dir = resolve_path(cfg["paths"]["splits_dir"])
    eda_dir = resolve_path(cfg["paths"]["eda_dir"])
    splits_dir.mkdir(parents=True, exist_ok=True)
    eda_dir.mkdir(parents=True, exist_ok=True)

    print("[1/6] Loading and validating raw dataset (read-only)...")
    df = load_raw_dataset(csv_path, encoding=encoding)
    validation = validate_dataset(
        df,
        expected_columns=expected_cols,
        url_column=url_col,
        raw_label_column=raw_label_col,
        invert_label=invert_label,
        leakage_candidates=leakage_cols,
        webpage_excluded=webpage_cols,
    )
    target = build_target_series(df, raw_label_column=raw_label_col, invert_label=invert_label).to_numpy(dtype=np.int64)
    urls = df[url_col].astype(str).tolist()
    print(f"      rows={validation['rows']:,}, cols={validation['columns']}, missing_cells={validation['total_missing_cells']}")
    print(f"      exact_dup_rows={validation['exact_duplicate_rows']:,}, exact_dup_urls={validation['exact_duplicate_urls']:,}, conflicting_exact={validation['conflicting_label_urls_exact']:,}")

    print("[2/6] Extracting offline registered domains and creating domain-aware split...")
    t_dom = time.perf_counter()
    domains = extract_registered_domains_batch(urls)
    domain_summary = summarize_domain_groups(domains, target)
    split_cfg = cfg["split"]
    split_labels, split_summary = create_domain_aware_split(
        targets=target,
        domains=domains,
        n_splits=int(split_cfg["n_folds"]),
        train_folds=int(split_cfg["train_folds"]),
        val_folds=int(split_cfg["val_folds"]),
        test_folds=int(split_cfg["test_folds"]),
        seed=int(split_cfg["seed"]),
    )
    print(f"      unique_domains={domain_summary['unique_registered_domains']:,}, mixed_label_domains={domain_summary['mixed_label_domains']:,}, time={time.perf_counter() - t_dom:.1f}s")
    print(f"      domain_overlaps={split_summary['domain_overlaps']}")

    # Save reproducible split assignments (hashed domain groups, NO raw URLs).
    split_df = pd.DataFrame(
        {
            "row_index": np.arange(len(df), dtype=np.int64),
            "split": split_labels,
            "target": target,
            "domain_group_hash": [hash_domain_group(d) for d in domains],
        }
    )
    split_csv_path = splits_dir / "domain_split_v1.csv"
    split_df.to_csv(split_csv_path, index=False)
    split_summary_path = splits_dir / "split_summary.json"
    split_summary_path.write_text(json.dumps(split_summary, indent=2), encoding="utf-8")

    # Strict holdout discipline: EDA feature/leakage/shortcut stats use TRAIN split only!
    train_mask = split_labels == "train"
    y_train = target[train_mask]
    df_train = df.loc[train_mask]
    urls_train = [u for u, m in zip(urls, train_mask) if m]

    print("[3/6] Auditing collection shortcuts (scheme & 'www.') and leakage candidates on TRAIN split...")
    shortcuts_train = _shortcut_crosstab(urls_train, y_train)
    leakage_stats_train: dict[str, Any] = {}
    for col in leakage_cols:
        leakage_stats_train[col] = _univariate_stats(pd.to_numeric(df_train[col], errors="coerce").to_numpy(), y_train)

    sim_vals = pd.to_numeric(df_train["URLSimilarityIndex"], errors="coerce").to_numpy()
    sim_eq_100 = sim_vals == 100.0
    leakage_extra = {
        "URLSimilarityIndex_eq_100_rows": int(sim_eq_100.sum()),
        "URLSimilarityIndex_eq_100_phishing_1": int((y_train[sim_eq_100] == 1).sum()),
        "URLSimilarityIndex_eq_100_legitimate_0": int((y_train[sim_eq_100] == 0).sum()),
        "URLSimilarityIndex_lt_100_rows": int((~sim_eq_100).sum()),
        "URLSimilarityIndex_lt_100_phishing_1": int((y_train[~sim_eq_100] == 1).sum()),
        "URLSimilarityIndex_lt_100_legitimate_0": int((y_train[~sim_eq_100] == 0).sum()),
    }

    print("[4/6] Extracting self-computed URL-only features (full & stripped modes)...")
    t_feat = time.perf_counter()
    feats_full_all = extract_url_features_batch(urls, include_scheme_and_www=True)
    full_time = time.perf_counter() - t_feat

    t_feat2 = time.perf_counter()
    feats_stripped_all = extract_url_features_batch(urls, include_scheme_and_www=False)
    stripped_time = time.perf_counter() - t_feat2

    full_nans = int(feats_full_all.isna().sum().sum())
    full_infs = int(np.isinf(feats_full_all.to_numpy()).sum())
    stripped_nans = int(feats_stripped_all.isna().sum().sum())
    stripped_infs = int(np.isinf(feats_stripped_all.to_numpy()).sum())
    if full_nans or full_infs or stripped_nans or stripped_infs:
        raise RuntimeError(
            f"Non-finite extracted features detected: full=({full_nans},{full_infs}), stripped=({stripped_nans},{stripped_infs})"
        )

    feats_full_train = feats_full_all.loc[train_mask]
    feats_stripped_train = feats_stripped_all.loc[train_mask]

    feature_stats_full = {
        col: _univariate_stats(feats_full_train[col].to_numpy(), y_train)
        for col in feats_full_train.columns
    }
    feature_stats_stripped = {
        col: _univariate_stats(feats_stripped_train[col].to_numpy(), y_train)
        for col in feats_stripped_train.columns
    }

    # Verify stripped mode genuinely changed scheme/www-sensitive signals.
    url_len_delta_mean = float((feats_full_train["url_length"] - feats_stripped_train["url_length"]).mean())
    csv_cross_check = _cross_check_csv_reference(df_train, feats_full_train)

    print(f"      full={feats_full_all.shape[1]} feats ({full_time:.1f}s), stripped={feats_stripped_all.shape[1]} feats ({stripped_time:.1f}s), NaN/Inf=0")

    print("[5/6] Generating EDA plots...")
    _plot_class_balance(validation, eda_dir / "01_class_balance.png")
    _plot_shortcuts(shortcuts_train, eda_dir / "02_scheme_and_www_shortcuts.png")
    _plot_leakage_candidates(df_train, y_train, leakage_cols, leakage_stats_train, eda_dir / "03_leakage_candidates.png")
    _plot_url_features(feats_full_train, y_train, feature_stats_full, eda_dir / "04_url_features_by_class.png")
    _plot_correlation_heatmap(feats_full_train, y_train, eda_dir / "05_correlation_heatmap.png")
    _plot_split_balance(split_summary, eda_dir / "06_domain_split_balance.png")

    print("[6/6] Saving aggregate Phase 2 report JSON (zero raw URLs)...")
    # Also compute overall full-dataset scheme/www breakdown? Stick to train-only for modeling decisions,
    # and report exact missing/invalid/duplicate counts across the full CSV for data quality transparency.
    report = {
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "dataset_path": str(csv_path),
        "encoding": encoding,
        "validation": validation,
        "domain_grouping": domain_summary,
        "split": split_summary,
        "eda_scope": "train_split_only_for_feature_leakage_and_shortcut_stats",
        "collection_shortcuts_train": shortcuts_train,
        "leakage_candidates_train": leakage_stats_train,
        "leakage_extra_train": leakage_extra,
        "feature_extraction": {
            "full_feature_count": len(get_feature_names(True)),
            "stripped_feature_count": len(get_feature_names(False)),
            "full_feature_names": get_feature_names(True),
            "stripped_feature_names": get_feature_names(False),
            "full_extraction_seconds": round(full_time, 2),
            "stripped_extraction_seconds": round(stripped_time, 2),
            "mean_url_length_removed_by_stripping": round(url_len_delta_mean, 4),
            "non_finite_values": 0,
        },
        "feature_stats_full_train": feature_stats_full,
        "feature_stats_stripped_train": feature_stats_stripped,
        "csv_reference_crosscheck_train": csv_cross_check,
        "total_runtime_seconds": round(time.perf_counter() - t0, 2),
    }
    report_path = eda_dir / "phase2_report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    # Save concise top-10 rankings to stdout only (no URLs).
    print("\n=== PHASE 2 SUMMARY (AGGREGATE ONLY) ===")
    print(f"Report saved: {report_path}")
    print(f"Split saved:  {split_csv_path}")
    print(f"Total runtime: {report['total_runtime_seconds']:.1f}s")
    print("\nTop leakage candidates (train separation AUC):")
    for c in leakage_cols:
        print(f"  {c:22s} sep_auc={leakage_stats_train[c]['separation_auc']:.6f} ({leakage_stats_train[c]['direction']})")
    print(f"  URLSimilarityIndex==100: legit={leakage_extra['URLSimilarityIndex_eq_100_legitimate_0']:,}, phishing={leakage_extra['URLSimilarityIndex_eq_100_phishing_1']:,}")
    print(f"  URLSimilarityIndex<100:  legit={leakage_extra['URLSimilarityIndex_lt_100_legitimate_0']:,}, phishing={leakage_extra['URLSimilarityIndex_lt_100_phishing_1']:,}")

    print("\nCollection shortcuts (train split):")
    for row in shortcuts_train["by_scheme"]:
        print(f"  scheme={row['scheme']:8s} rows={row['rows']:7,d} legit={row['legitimate_0']:7,d} phish={row['phishing_1']:7,d} phish_rate={row['phishing_rate']:.4f}")
    for row in shortcuts_train["by_has_www"]:
        print(f"  has_www={str(row['has_www']):6s} rows={row['rows']:7,d} legit={row['legitimate_0']:7,d} phish={row['phishing_1']:7,d} phish_rate={row['phishing_rate']:.4f}")

    print("\nTop 10 computed URL features (stripped mode, train separation AUC):")
    top_s = sorted(feature_stats_stripped.items(), key=lambda kv: kv[1]["separation_auc"], reverse=True)[:10]
    for name, st in top_s:
        print(f"  {name:28s} sep_auc={st['separation_auc']:.4f} ({st['direction']})")

    print("\nTop 5 computed URL features (full mode, train separation AUC):")
    top_f = sorted(feature_stats_full.items(), key=lambda kv: kv[1]["separation_auc"], reverse=True)[:5]
    for name, st in top_f:
        print(f"  {name:28s} sep_auc={st['separation_auc']:.4f} ({st['direction']})")


if __name__ == "__main__":
    main()
