"""Phase 3: train, tune (on val), and compare Logistic Regression, Random Forest, and XGBoost.

Compares three feature sets on the exact saved domain-aware split:
- full      (38 features): URL-only features including scheme and leading www. flags
- stripped  (35 features): leading scheme:// and www. stripped BEFORE extraction
- host_only ( 9 features): pure stripped hostname only (quantifies bare-homepage bias)

Holdout discipline:
- Preprocessing (StandardScaler for LR) is fit on train only.
- Thresholds (max-F1 and FPR <= 1%) and best-model selection use validation only.
- Test split is evaluated once strictly for reporting.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import joblib
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import seaborn as sns
from sklearn.inspection import permutation_importance
from sklearn.metrics import precision_recall_curve, roc_curve
from sklearn.model_selection import StratifiedShuffleSplit

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from sentinel_ai.data import FEATURE_SCHEMA_VERSION  # noqa: E402
from sentinel_ai.evaluation import (  # noqa: E402
    build_error_slice_analysis,
    compute_binary_metrics,
    select_threshold_max_f1,
    select_threshold_max_recall_at_fpr,
)
from sentinel_ai.models import (  # noqa: E402
    BASELINE_MODELS,
    build_baseline_model,
    detect_xgboost_device,
    extract_feature_importance,
)
from sentinel_ai.training import (  # noqa: E402
    FEATURE_MODES,
    ensure_feature_caches,
    get_feature_mode_spec,
    load_prepared_split,
)
from sentinel_ai.utils import load_config, resolve_path  # noqa: E402


MODEL_LABELS = {
    "logistic_regression": "Logistic Regression",
    "random_forest": "Random Forest",
    "xgboost": "XGBoost",
}
MODEL_COLORS = {
    "logistic_regression": "#4a5568",
    "random_forest": "#2f855a",
    "xgboost": "#2b6cb0",
}


def _compute_val_permutation_importance(
    model: Any,
    X_val: np.ndarray,
    y_val: np.ndarray,
    feature_names: list[str],
    seed: int = 42,
    max_samples: int = 10_000,
) -> list[dict[str, Any]]:
    """Compute validation-only permutation importance (PR-AUC drop) on a fixed subsample."""
    if len(y_val) > max_samples:
        sss = StratifiedShuffleSplit(n_splits=1, train_size=max_samples, random_state=seed)
        sub_idx, _ = next(sss.split(X_val, y_val))
        X_sub = X_val[sub_idx]
        y_sub = y_val[sub_idx]
    else:
        X_sub = X_val
        y_sub = y_val

    res = permutation_importance(
        model,
        X_sub,
        y_sub,
        scoring="average_precision",
        n_repeats=3,
        random_state=seed,
        n_jobs=1,
    )
    records = [
        {
            "feature": name,
            "importance_mean": round(float(mean), 6),
            "importance_std": round(float(std), 6),
        }
        for name, mean, std in zip(feature_names, res.importances_mean, res.importances_std)
    ]
    records.sort(key=lambda r: r["importance_mean"], reverse=True)
    return records


def _plot_ablation_bars(results: dict[str, Any], out_path: Path) -> None:
    modes = list(FEATURE_MODES)
    metrics_to_plot = [("pr_auc", "PR-AUC (Test, reported)"), ("roc_auc", "ROC-AUC (Test, reported)"), ("f1", "F1 (Test @ val-tuned threshold)")]
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.8), sharey=True)

    x = np.arange(len(modes))
    width = 0.25
    for ax, (mkey, title) in zip(axes, metrics_to_plot):
        for i, mname in enumerate(BASELINE_MODELS):
            vals = [results["experiments"][mode][mname]["test_metrics_val_f1_threshold"][mkey] for mode in modes]
            bars = ax.bar(x + (i - 1) * width, vals, width=width, label=MODEL_LABELS[mname], color=MODEL_COLORS[mname])
            for bar, v in zip(bars, vals):
                ax.text(bar.get_x() + bar.get_width() / 2, v + 0.012, f"{v:.3f}", ha="center", va="bottom", fontsize=7.5, rotation=90)
        ax.set_xticks(x)
        ax.set_xticklabels(["full (38)", "stripped (35)", "host_only (9)"])
        ax.set_title(title, fontsize=10.5, fontweight="bold")
        ax.set_ylim(0.0, 1.14)
        ax.grid(axis="y", alpha=0.25)
    axes[0].set_ylabel("Score")
    axes[0].legend(loc="lower left", fontsize=8.5)
    fig.suptitle("Baseline Feature-Set Ablation: Full vs. Stripped vs. Host-Only (Domain-Aware Split)", fontsize=12.5, fontweight="bold")
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def _plot_roc_pr_curves(
    y_test: np.ndarray,
    probs_stripped: dict[str, np.ndarray],
    results_stripped: dict[str, Any],
    out_path: Path,
) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(12, 5.0))
    for mname in BASELINE_MODELS:
        p = probs_stripped[mname]
        fpr, tpr, _ = roc_curve(y_test, p)
        roc_auc = results_stripped[mname]["test_metrics_val_f1_threshold"]["roc_auc"]
        axes[0].plot(fpr, tpr, lw=2, color=MODEL_COLORS[mname], label=f"{MODEL_LABELS[mname]} (AUC={roc_auc:.4f})")

        prec, rec, _ = precision_recall_curve(y_test, p)
        pr_auc = results_stripped[mname]["test_metrics_val_f1_threshold"]["pr_auc"]
        axes[1].plot(rec, prec, lw=2, color=MODEL_COLORS[mname], label=f"{MODEL_LABELS[mname]} (AP={pr_auc:.4f})")

    axes[0].plot([0, 1], [0, 1], "k--", lw=1, alpha=0.5)
    axes[0].set_xlabel("False Positive Rate (FPR)")
    axes[0].set_ylabel("True Positive Rate (Recall)")
    axes[0].set_title("ROC Curves — Stripped Mode (35 feats, Test)")
    axes[0].legend(loc="lower right", fontsize=9)
    axes[0].grid(alpha=0.25)

    base_rate = float(np.mean(y_test))
    axes[1].axhline(base_rate, color="k", ls="--", lw=1, alpha=0.5, label=f"No-skill ({base_rate:.3f})")
    axes[1].set_xlabel("Recall")
    axes[1].set_ylabel("Precision")
    axes[1].set_title("Precision-Recall Curves — Stripped Mode (35 feats, Test)")
    axes[1].legend(loc="lower left", fontsize=9)
    axes[1].grid(alpha=0.25)

    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def _plot_confusion_matrices(results_stripped: dict[str, Any], out_path: Path) -> None:
    fig, axes = plt.subplots(1, 3, figsize=(13.5, 4.1))
    for ax, mname in zip(axes, BASELINE_MODELS):
        m = results_stripped[mname]["test_metrics_val_f1_threshold"]
        cm = m["confusion_matrix"]
        mat = np.array([[cm["tn"], cm["fp"]], [cm["fn"], cm["tp"]]], dtype=np.float64)
        row_sums = mat.sum(axis=1, keepdims=True)
        norm = np.divide(mat, row_sums, out=np.zeros_like(mat), where=row_sums > 0)
        labels = np.array(
            [
                [f"{cm['tn']:,}\n({100*norm[0,0]:.2f}%)", f"{cm['fp']:,}\n({100*norm[0,1]:.2f}%)"],
                [f"{cm['fn']:,}\n({100*norm[1,0]:.2f}%)", f"{cm['tp']:,}\n({100*norm[1,1]:.2f}%)"],
            ]
        )
        sns.heatmap(
            norm,
            annot=labels,
            fmt="",
            cmap="Blues",
            vmin=0.0,
            vmax=1.0,
            cbar=False,
            xticklabels=["Pred Legit (0)", "Pred Phish (1)"],
            yticklabels=["True Legit (0)", "True Phish (1)"],
            ax=ax,
        )
        ax.set_title(f"{MODEL_LABELS[mname]}\n(thr={m['threshold']:.3f}, F1={m['f1']:.4f})", fontsize=10.5, fontweight="bold")
    fig.suptitle("Confusion Matrices — Stripped Mode (35 feats, Test @ val-tuned F1 threshold)", fontsize=12.5, fontweight="bold")
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def _plot_threshold_tradeoff(
    y_val: np.ndarray,
    p_val: np.ndarray,
    best_model_name: str,
    thr_f1: float,
    thr_fpr1: float,
    out_path: Path,
) -> None:
    grid = np.linspace(0.01, 0.99, 199)
    f1s, precs, recs, fprs = [], [], [], []
    for t in grid:
        m = compute_binary_metrics(y_val, p_val, threshold=float(t))
        f1s.append(m["f1"])
        precs.append(m["precision"])
        recs.append(m["recall"])
        fprs.append(m["fpr"])

    fig, ax = plt.subplots(figsize=(9, 4.8))
    ax.plot(grid, f1s, lw=2, label="F1")
    ax.plot(grid, precs, lw=1.8, label="Precision")
    ax.plot(grid, recs, lw=1.8, label="Recall")
    ax.plot(grid, fprs, lw=1.8, ls="--", color="#c53030", label="FPR")
    ax.axvline(thr_f1, color="#2f855a", ls=":", lw=1.8, label=f"Val max-F1 thr={thr_f1:.3f}")
    ax.axvline(thr_fpr1, color="#805ad5", ls=":", lw=1.8, label=f"Val FPR<=1% thr={thr_fpr1:.3f}")
    ax.set_xlabel("Decision Threshold (P(phishing) >= thr)")
    ax.set_ylabel("Metric value")
    ax.set_title(f"Validation Threshold Tradeoff — {MODEL_LABELS[best_model_name]} (Stripped Mode)", fontsize=12, fontweight="bold")
    ax.set_ylim(-0.02, 1.04)
    ax.legend(loc="best", fontsize=8.5)
    ax.grid(alpha=0.25)
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def _plot_feature_importance(results_stripped: dict[str, Any], out_path: Path) -> None:
    fig, axes = plt.subplots(1, 3, figsize=(16, 6.0))
    for ax, mname in zip(axes, BASELINE_MODELS):
        top12 = results_stripped[mname]["native_feature_importance"][:12][::-1]
        names = [r["feature"] for r in top12]
        vals = [r["importance"] for r in top12]
        ax.barh(names, vals, color=MODEL_COLORS[mname])
        kind = top12[0]["kind"] if top12 else ""
        ax.set_title(f"{MODEL_LABELS[mname]}\n({kind})", fontsize=10.5, fontweight="bold")
        ax.tick_params(axis="y", labelsize=8.5)
        ax.grid(axis="x", alpha=0.25)
    fig.suptitle("Top 12 Native Feature Importances — Stripped Mode (35 feats)", fontsize=12.5, fontweight="bold")
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def _plot_error_slices(slices: dict[str, dict[str, Any]], best_model_name: str, out_path: Path) -> None:
    keys = [
        "scheme_http",
        "scheme_https",
        "has_www",
        "no_www",
        "bare_no_path",
        "has_path",
        "has_query",
        "has_non_www_subdomain",
        "url_len_le_30",
        "url_len_gt_30_le_50",
        "url_len_gt_50",
    ]
    present = [k for k in keys if k in slices]
    fprs = [0.0 if slices[k]["fpr"] is None else 100.0 * slices[k]["fpr"] for k in present]
    fnrs = [0.0 if slices[k]["fnr"] is None else 100.0 * slices[k]["fnr"] for k in present]
    labels = [f"{k}\n(n={slices[k]['n_rows']:,})" for k in present]

    x = np.arange(len(present))
    w = 0.38
    fig, ax = plt.subplots(figsize=(13.5, 5.2))
    ax.bar(x - w / 2, fprs, width=w, color="#d69e2e", label="FPR (%) — legit flagged as phishing")
    ax.bar(x + w / 2, fnrs, width=w, color="#c53030", label="FNR (%) — phishing missed")
    ax.set_xticks(x)
    ax.set_xticklabels(labels, rotation=28, ha="right", fontsize=8.3)
    ax.set_ylabel("Error rate (%)")
    ax.set_title(f"Error Slice Analysis (Test) — {MODEL_LABELS[best_model_name]} (Stripped Mode, Zero Raw URLs)", fontsize=12, fontweight="bold")
    ax.legend(fontsize=9)
    ax.grid(axis="y", alpha=0.25)
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def main() -> None:
    t0 = time.perf_counter()
    cfg = load_config()
    seed = int(cfg["project"]["seed"])
    sns.set_theme(style="whitegrid")

    artifacts_dir = resolve_path(cfg["paths"]["artifacts_dir"]) / "baselines"
    plots_dir = artifacts_dir / "plots"
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    plots_dir.mkdir(parents=True, exist_ok=True)

    print("[1/4] Loading or building cached URL-only feature matrices...")
    t_cache = time.perf_counter()
    cache = ensure_feature_caches(cfg)
    print(f"      from_cache={cache['from_cache']} ({time.perf_counter() - t_cache:.1f}s)")

    xgb_device = detect_xgboost_device()
    print(f"      XGBoost compute device: {xgb_device}")

    all_experiments: dict[str, dict[str, Any]] = {}
    best_per_mode: dict[str, dict[str, Any]] = {}
    stripped_test_probs: dict[str, np.ndarray] = {}
    stripped_val_probs: dict[str, np.ndarray] = {}
    stripped_y_val: np.ndarray | None = None
    stripped_y_test: np.ndarray | None = None
    dataset_counts: dict[str, Any] = {}

    for mode in FEATURE_MODES:
        spec = get_feature_mode_spec(mode)
        data = load_prepared_split(cache, mode=mode, deduplicate_train=True)
        dataset_counts[mode] = {
            "n_features": len(data.feature_names),
            "feature_names": data.feature_names,
            "train_rows": int(len(data.y_train)),
            "train_exact_dup_urls_removed": data.train_dedup_removed,
            "val_rows": int(len(data.y_val)),
            "val_exact_dup_urls_kept": data.val_duplicate_urls,
            "test_rows": int(len(data.y_test)),
            "test_exact_dup_urls_kept": data.test_duplicate_urls,
        }
        print(f"\n[2/4] Mode '{mode}' ({len(data.feature_names)} features): train={len(data.y_train):,} (dedup -{data.train_dedup_removed}), val={len(data.y_val):,}, test={len(data.y_test):,}")

        mode_results: dict[str, Any] = {}
        best_name = ""
        best_val_pr_auc = -1.0

        for mname in BASELINE_MODELS:
            model, hyperparams = build_baseline_model(mname, seed=seed, xgb_device=xgb_device)
            t_fit = time.perf_counter()
            model.fit(data.X_train, data.y_train)
            fit_seconds = time.perf_counter() - t_fit

            p_val = model.predict_proba(data.X_val)[:, 1]
            p_test = model.predict_proba(data.X_test)[:, 1]

            # Threshold tuning strictly on VALIDATION split only.
            val_metrics_05 = compute_binary_metrics(data.y_val, p_val, threshold=0.5)
            thr_f1, val_metrics_f1 = select_threshold_max_f1(data.y_val, p_val)
            thr_fpr1, val_metrics_fpr1 = select_threshold_max_recall_at_fpr(data.y_val, p_val, max_fpr=0.01)

            # One-shot evaluation on TEST split using validation-selected thresholds.
            test_metrics_05 = compute_binary_metrics(data.y_test, p_test, threshold=0.5)
            test_metrics_f1 = compute_binary_metrics(data.y_test, p_test, threshold=thr_f1)
            test_metrics_fpr1 = compute_binary_metrics(data.y_test, p_test, threshold=thr_fpr1)

            native_imp = extract_feature_importance(mname, model, data.feature_names)
            perm_imp = _compute_val_permutation_importance(
                model, data.X_val, data.y_val, data.feature_names, seed=seed
            )
            error_slices_test = build_error_slice_analysis(
                data.y_test, p_test, thr_f1, data.slice_masks_test
            )

            # Save model bundle with exact feature schema & order.
            out_dir = artifacts_dir / mode / mname
            out_dir.mkdir(parents=True, exist_ok=True)
            model_path = out_dir / "model.joblib"
            joblib.dump(model, model_path)

            bundle_meta = {
                "model_name": mname,
                "model_family": MODEL_LABELS[mname],
                "feature_mode": mode,
                "feature_mode_description": spec.description,
                "include_scheme_and_www": spec.include_scheme_and_www,
                "feature_schema_version": FEATURE_SCHEMA_VERSION,
                "feature_names": data.feature_names,
                "seed": seed,
                "hyperparameters": hyperparams,
                "training_seconds": round(fit_seconds, 3),
                "model_file": str(model_path.name),
                "model_size_bytes": int(model_path.stat().st_size),
                "selected_threshold": round(float(thr_f1), 6),
                "selected_threshold_strategy": "max_f1_on_val",
                "alt_threshold_fpr_le_1pct": round(float(thr_fpr1), 6),
                "val_metrics_05": val_metrics_05,
                "val_metrics_val_f1_threshold": val_metrics_f1,
                "val_metrics_fpr_le_1pct": val_metrics_fpr1,
                "test_metrics_05": test_metrics_05,
                "test_metrics_val_f1_threshold": test_metrics_f1,
                "test_metrics_fpr_le_1pct": test_metrics_fpr1,
                "native_feature_importance": native_imp,
                "val_permutation_importance_top15": perm_imp[:15],
                "test_error_slices_at_val_f1_thr": error_slices_test,
            }
            (out_dir / "metadata.json").write_text(json.dumps(bundle_meta, indent=2), encoding="utf-8")
            mode_results[mname] = bundle_meta

            if mode == "stripped":
                stripped_val_probs[mname] = p_val
                stripped_test_probs[mname] = p_test
                stripped_y_val = data.y_val
                stripped_y_test = data.y_test

            # Model selection strictly on VALIDATION PR-AUC (never test!).
            if val_metrics_f1["pr_auc"] > best_val_pr_auc:
                best_val_pr_auc = val_metrics_f1["pr_auc"]
                best_name = mname

            print(
                f"      {mname:20s} fit={fit_seconds:5.2f}s | "
                f"VAL PR-AUC={val_metrics_f1['pr_auc']:.4f} F1={val_metrics_f1['f1']:.4f} (thr={thr_f1:.3f}) | "
                f"TEST PR-AUC={test_metrics_f1['pr_auc']:.4f} ROC-AUC={test_metrics_f1['roc_auc']:.4f} "
                f"F1={test_metrics_f1['f1']:.4f} FPR={test_metrics_f1['fpr']:.4f} FNR={test_metrics_f1['fnr']:.4f}"
            )

        all_experiments[mode] = mode_results
        best_per_mode[mode] = {
            "selected_by": "val_pr_auc",
            "model_name": best_name,
            "val_pr_auc": mode_results[best_name]["val_metrics_val_f1_threshold"]["pr_auc"],
            "val_f1": mode_results[best_name]["val_metrics_val_f1_threshold"]["f1"],
            "test_pr_auc": mode_results[best_name]["test_metrics_val_f1_threshold"]["pr_auc"],
            "test_f1": mode_results[best_name]["test_metrics_val_f1_threshold"]["f1"],
        }

    print("\n[3/4] Generating Phase 3 comparison plots...")
    summary_payload = {
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "seed": seed,
        "xgb_device": xgb_device,
        "dataset_counts": dataset_counts,
        "selection_rule": "Best model and thresholds selected on validation split only; test split used solely for final reporting.",
        "best_per_mode": best_per_mode,
        "experiments": all_experiments,
        "total_runtime_seconds": round(time.perf_counter() - t0, 2),
    }
    _plot_ablation_bars(summary_payload, plots_dir / "01_ablation_roc_pr_auc.png")

    best_stripped = best_per_mode["stripped"]["model_name"]
    assert stripped_y_test is not None and stripped_y_val is not None
    _plot_roc_pr_curves(stripped_y_test, stripped_test_probs, all_experiments["stripped"], plots_dir / "02_roc_and_pr_curves_stripped.png")
    _plot_confusion_matrices(all_experiments["stripped"], plots_dir / "03_confusion_matrices_stripped.png")
    _plot_threshold_tradeoff(
        stripped_y_val,
        stripped_val_probs[best_stripped],
        best_stripped,
        all_experiments["stripped"][best_stripped]["selected_threshold"],
        all_experiments["stripped"][best_stripped]["alt_threshold_fpr_le_1pct"],
        plots_dir / "04_threshold_tradeoff_val.png",
    )
    _plot_feature_importance(all_experiments["stripped"], plots_dir / "05_feature_importance_stripped.png")
    _plot_error_slices(
        all_experiments["stripped"][best_stripped]["test_error_slices_at_val_f1_thr"],
        best_stripped,
        plots_dir / "06_error_analysis_fp_fn.png",
    )

    print("[4/4] Saving Phase 3 results summary JSON...")
    results_path = artifacts_dir / "phase3_results.json"
    results_path.write_text(json.dumps(summary_payload, indent=2), encoding="utf-8")

    print("\n=== PHASE 3 COMPLETE ===")
    print(f"Results JSON: {results_path}")
    print(f"Plots dir:    {plots_dir}")
    print(f"Total runtime: {summary_payload['total_runtime_seconds']:.1f}s")
    print("Best model per mode (selected on VAL PR-AUC):")
    for mode, info in best_per_mode.items():
        print(
            f"  {mode:10s} -> {info['model_name']:20s} "
            f"VAL PR-AUC={info['val_pr_auc']:.4f}, VAL F1={info['val_f1']:.4f} | "
            f"TEST PR-AUC={info['test_pr_auc']:.4f}, TEST F1={info['test_f1']:.4f}"
        )


if __name__ == "__main__":
    main()
