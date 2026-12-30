"""Phase 4: train and evaluate the PyTorch MLP across full, stripped, and host_only modes.

Architecture: input -> 128 (ReLU) -> 64 (ReLU) -> 32 (ReLU) -> 1 raw logit
Loss: BCEWithLogitsLoss (sigmoid applied ONLY at inference / evaluation).
Holdout discipline: StandardScaler, early stopping, and thresholds use train/val only;
test split is evaluated once strictly for reporting alongside Phase 3 baselines.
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
import torch
from sklearn.metrics import average_precision_score, precision_recall_curve, roc_curve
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
from sentinel_ai.models import PhishingMLP  # noqa: E402
from sentinel_ai.training import (  # noqa: E402
    FEATURE_MODES,
    NNTrainConfig,
    ensure_feature_caches,
    get_feature_mode_spec,
    load_prepared_split,
    train_phishing_mlp,
)
from sentinel_ai.utils import load_config, resolve_path, resolve_torch_device  # noqa: E402


ALL_MODEL_COLORS = {
    "logistic_regression": "#4a5568",
    "random_forest": "#2f855a",
    "xgboost": "#2b6cb0",
    "pytorch_mlp": "#c05621",
}
ALL_MODEL_LABELS = {
    "logistic_regression": "Logistic Regression",
    "random_forest": "Random Forest",
    "xgboost": "XGBoost",
    "pytorch_mlp": "PyTorch MLP",
}


def _mlp_val_permutation_importance(
    model: PhishingMLP,
    X_val_scaled: np.ndarray,
    y_val: np.ndarray,
    feature_names: list[str],
    device: torch.device,
    seed: int = 42,
    max_samples: int = 10_000,
    n_repeats: int = 3,
) -> list[dict[str, Any]]:
    """Compute validation-only permutation importance (PR-AUC drop) for the MLP."""
    rng = np.random.default_rng(seed)
    if len(y_val) > max_samples:
        sss = StratifiedShuffleSplit(n_splits=1, train_size=max_samples, random_state=seed)
        sub_idx, _ = next(sss.split(X_val_scaled, y_val))
        X_sub = np.array(X_val_scaled[sub_idx], dtype=np.float32, copy=True)
        y_sub = np.asarray(y_val[sub_idx], dtype=np.int64)
    else:
        X_sub = np.array(X_val_scaled, dtype=np.float32, copy=True)
        y_sub = np.asarray(y_val, dtype=np.int64)

    base_prob = model.predict_proba(X_sub, device=device)
    base_ap = float(average_precision_score(y_sub, base_prob))

    records: list[dict[str, Any]] = []
    for col_idx, name in enumerate(feature_names):
        drops: list[float] = []
        original_col = X_sub[:, col_idx].copy()
        for _ in range(n_repeats):
            X_sub[:, col_idx] = rng.permutation(original_col)
            perm_prob = model.predict_proba(X_sub, device=device)
            drops.append(base_ap - float(average_precision_score(y_sub, perm_prob)))
        X_sub[:, col_idx] = original_col
        records.append(
            {
                "feature": name,
                "importance_mean": round(float(np.mean(drops)), 6),
                "importance_std": round(float(np.std(drops)), 6),
            }
        )
    records.sort(key=lambda r: r["importance_mean"], reverse=True)
    return records


def _plot_learning_curves(nn_results: dict[str, Any], out_path: Path) -> None:
    modes = list(FEATURE_MODES)
    fig, axes = plt.subplots(2, 3, figsize=(15.5, 7.8))
    for col, mode in enumerate(modes):
        hist = nn_results[mode]["history"]
        best_ep = nn_results[mode]["best_epoch"]
        epochs = [h["epoch"] for h in hist]
        tr_loss = [h["train_loss"] for h in hist]
        va_loss = [h["val_loss"] for h in hist]
        va_pr = [h["val_pr_auc"] for h in hist]
        va_roc = [h["val_roc_auc"] for h in hist]

        ax_top = axes[0, col]
        ax_top.plot(epochs, tr_loss, lw=2, label="Train BCE loss", color="#2b6cb0")
        ax_top.plot(epochs, va_loss, lw=2, label="Val BCE loss", color="#c53030")
        ax_top.axvline(best_ep, color="#2f855a", ls=":", lw=1.8, label=f"Best epoch ({best_ep})")
        ax_top.set_title(f"{mode} — Loss ({nn_results[mode]['param_summary']['total_params']:,} params)", fontsize=10.5, fontweight="bold")
        ax_top.set_xlabel("Epoch")
        ax_top.set_ylabel("BCEWithLogitsLoss")
        ax_top.legend(fontsize=8)
        ax_top.grid(alpha=0.25)

        ax_bot = axes[1, col]
        ax_bot.plot(epochs, va_pr, lw=2, label="Val PR-AUC", color="#c05621")
        ax_bot.plot(epochs, va_roc, lw=2, label="Val ROC-AUC", color="#6b46c1")
        ax_bot.axvline(best_ep, color="#2f855a", ls=":", lw=1.8, label=f"Best epoch ({best_ep})")
        ax_bot.set_title(f"{mode} — Validation AUC", fontsize=10.5)
        ax_bot.set_xlabel("Epoch")
        ax_bot.set_ylabel("Score")
        ax_bot.legend(fontsize=8)
        ax_bot.grid(alpha=0.25)

    fig.suptitle("PyTorch MLP Training & Early-Stopping Curves (CUDA, BCEWithLogitsLoss)", fontsize=13, fontweight="bold")
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def _plot_4model_bars(
    baseline_results: dict[str, Any],
    nn_results: dict[str, Any],
    out_path: Path,
) -> None:
    modes = list(FEATURE_MODES)
    model_order = ["logistic_regression", "random_forest", "xgboost", "pytorch_mlp"]
    panels = [
        ("val_metrics_val_f1_threshold", "pr_auc", "Val PR-AUC (selection metric)"),
        ("test_metrics_val_f1_threshold", "pr_auc", "Test PR-AUC (reported)"),
        ("test_metrics_val_f1_threshold", "f1", "Test F1 @ val-tuned threshold"),
    ]
    fig, axes = plt.subplots(1, 3, figsize=(16, 5.1), sharey=True)
    x = np.arange(len(modes))
    width = 0.20

    for ax, (split_key, metric_key, title) in zip(axes, panels):
        for i, mname in enumerate(model_order):
            vals = []
            for mode in modes:
                if mname == "pytorch_mlp":
                    vals.append(nn_results[mode][split_key][metric_key])
                else:
                    vals.append(baseline_results["experiments"][mode][mname][split_key][metric_key])
            bars = ax.bar(
                x + (i - 1.5) * width,
                vals,
                width=width,
                color=ALL_MODEL_COLORS[mname],
                label=ALL_MODEL_LABELS[mname],
            )
            for bar, v in zip(bars, vals):
                ax.text(bar.get_x() + bar.get_width() / 2, v + 0.012, f"{v:.3f}", ha="center", va="bottom", fontsize=7.0, rotation=90)
        ax.set_xticks(x)
        ax.set_xticklabels(["full (38)", "stripped (35)", "host_only (9)"])
        ax.set_title(title, fontsize=10.5, fontweight="bold")
        ax.set_ylim(0.0, 1.15)
        ax.grid(axis="y", alpha=0.25)
    axes[0].set_ylabel("Score")
    axes[0].legend(loc="lower left", fontsize=8.2)
    fig.suptitle("4-Model Head-to-Head Comparison Across Feature-Set Ablations", fontsize=12.8, fontweight="bold")
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def _plot_roc_pr_4models_stripped(
    y_test: np.ndarray,
    probs_by_model: dict[str, np.ndarray],
    baseline_stripped: dict[str, Any],
    nn_stripped: dict[str, Any],
    out_path: Path,
) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(12.2, 5.0))
    for mname in ("logistic_regression", "random_forest", "xgboost", "pytorch_mlp"):
        p = probs_by_model[mname]
        meta = nn_stripped if mname == "pytorch_mlp" else baseline_stripped[mname]
        roc_auc = meta["test_metrics_val_f1_threshold"]["roc_auc"]
        pr_auc = meta["test_metrics_val_f1_threshold"]["pr_auc"]

        fpr, tpr, _ = roc_curve(y_test, p)
        axes[0].plot(fpr, tpr, lw=1.9, color=ALL_MODEL_COLORS[mname], label=f"{ALL_MODEL_LABELS[mname]} (AUC={roc_auc:.4f})")

        prec, rec, _ = precision_recall_curve(y_test, p)
        axes[1].plot(rec, prec, lw=1.9, color=ALL_MODEL_COLORS[mname], label=f"{ALL_MODEL_LABELS[mname]} (AP={pr_auc:.4f})")

    axes[0].plot([0, 1], [0, 1], "k--", lw=1, alpha=0.5)
    axes[0].set_xlabel("False Positive Rate (FPR)")
    axes[0].set_ylabel("True Positive Rate (Recall)")
    axes[0].set_title("ROC Curves — All 4 Models (Stripped, Test)")
    axes[0].legend(loc="lower right", fontsize=8.5)
    axes[0].grid(alpha=0.25)

    base_rate = float(np.mean(y_test))
    axes[1].axhline(base_rate, color="k", ls="--", lw=1, alpha=0.5, label=f"No-skill ({base_rate:.3f})")
    axes[1].set_xlabel("Recall")
    axes[1].set_ylabel("Precision")
    axes[1].set_title("PR Curves — All 4 Models (Stripped, Test)")
    axes[1].legend(loc="lower left", fontsize=8.5)
    axes[1].grid(alpha=0.25)

    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def _plot_mlp_confusion_matrix(nn_stripped: dict[str, Any], out_path: Path) -> None:
    m = nn_stripped["test_metrics_val_f1_threshold"]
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
    fig, ax = plt.subplots(figsize=(5.6, 4.6))
    sns.heatmap(
        norm,
        annot=labels,
        fmt="",
        cmap="Oranges",
        vmin=0.0,
        vmax=1.0,
        cbar=False,
        xticklabels=["Pred Legit (0)", "Pred Phish (1)"],
        yticklabels=["True Legit (0)", "True Phish (1)"],
        ax=ax,
    )
    ax.set_title(
        f"PyTorch MLP — Stripped (35 feats, Test)\n(val thr={m['threshold']:.3f}, F1={m['f1']:.4f}, FPR={m['fpr']:.4f}, FNR={m['fnr']:.4f})",
        fontsize=10.5,
        fontweight="bold",
    )
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def _plot_mlp_importance_and_slices(nn_stripped: dict[str, Any], out_path: Path) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(15.5, 5.4))

    top12 = nn_stripped["val_permutation_importance_top15"][:12][::-1]
    axes[0].barh([r["feature"] for r in top12], [r["importance_mean"] for r in top12], color="#c05621")
    axes[0].set_title("Top 12 Val Permutation Importances (PR-AUC Drop)", fontsize=10.8, fontweight="bold")
    axes[0].set_xlabel("Mean PR-AUC drop when shuffled")
    axes[0].grid(axis="x", alpha=0.25)

    slices = nn_stripped["test_error_slices_at_val_f1_thr"]
    keys = [
        "scheme_http", "scheme_https", "has_www", "no_www",
        "bare_no_path", "has_path", "has_query", "has_non_www_subdomain",
        "url_len_le_30", "url_len_gt_30_le_50", "url_len_gt_50",
    ]
    present = [k for k in keys if k in slices]
    fprs = [0.0 if slices[k]["fpr"] is None else 100.0 * slices[k]["fpr"] for k in present]
    fnrs = [0.0 if slices[k]["fnr"] is None else 100.0 * slices[k]["fnr"] for k in present]
    x = np.arange(len(present))
    w = 0.38
    axes[1].bar(x - w / 2, fprs, width=w, color="#d69e2e", label="FPR (%)")
    axes[1].bar(x + w / 2, fnrs, width=w, color="#c53030", label="FNR (%)")
    axes[1].set_xticks(x)
    axes[1].set_xticklabels([f"{k}\n(n={slices[k]['n_rows']:,})" for k in present], rotation=32, ha="right", fontsize=7.8)
    axes[1].set_ylabel("Error rate (%)")
    axes[1].set_title("Test Error Slices — PyTorch MLP (Stripped)", fontsize=10.8, fontweight="bold")
    axes[1].legend(fontsize=8.5)
    axes[1].grid(axis="y", alpha=0.25)

    fig.suptitle("PyTorch MLP Interpretability & Error Analysis (Zero Raw URLs)", fontsize=12.5, fontweight="bold")
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def main() -> None:
    t0 = time.perf_counter()
    cfg = load_config()
    seed = int(cfg["project"]["seed"])
    device = resolve_torch_device(cfg["project"]["device"])
    sns.set_theme(style="whitegrid")

    device_name = torch.cuda.get_device_name(device) if device.type == "cuda" else "CPU"
    print(f"[1/4] Device: {device} ({device_name}) | Seed: {seed}")

    cache = ensure_feature_caches(cfg)
    nn_root = resolve_path(cfg["paths"]["artifacts_dir"]) / "neural_network"
    plots_dir = nn_root / "plots"
    nn_root.mkdir(parents=True, exist_ok=True)
    plots_dir.mkdir(parents=True, exist_ok=True)

    train_cfg = NNTrainConfig(
        hidden_dims=(128, 64, 32),
        batch_size=1024,
        learning_rate=1e-3,
        weight_decay=1e-4,
        max_epochs=40,
        patience=6,
        seed=seed,
    )

    nn_results: dict[str, Any] = {}
    stripped_mlp_test_prob: np.ndarray | None = None
    stripped_y_test: np.ndarray | None = None
    stripped_X_test: np.ndarray | None = None

    print("[2/4] Training PyTorch MLP across full, stripped, and host_only modes...")
    for mode in FEATURE_MODES:
        spec = get_feature_mode_spec(mode)
        data = load_prepared_split(cache, mode=mode, deduplicate_train=True)

        result = train_phishing_mlp(
            X_train=data.X_train,
            y_train=data.y_train,
            X_val=data.X_val,
            y_val=data.y_val,
            device=device,
            config=train_cfg,
        )

        # Transform val & test using train-only scaler.
        X_val_sc = result.scaler.transform(data.X_val).astype(np.float32)
        X_test_sc = result.scaler.transform(data.X_test).astype(np.float32)

        # Sigmoid applied ONLY here at inference/evaluation.
        p_val = result.model.predict_proba(X_val_sc, device=device)
        p_test = result.model.predict_proba(X_test_sc, device=device)

        val_metrics_05 = compute_binary_metrics(data.y_val, p_val, threshold=0.5)
        thr_f1, val_metrics_f1 = select_threshold_max_f1(data.y_val, p_val)
        thr_fpr1, val_metrics_fpr1 = select_threshold_max_recall_at_fpr(data.y_val, p_val, max_fpr=0.01)

        test_metrics_05 = compute_binary_metrics(data.y_test, p_test, threshold=0.5)
        test_metrics_f1 = compute_binary_metrics(data.y_test, p_test, threshold=thr_f1)
        test_metrics_fpr1 = compute_binary_metrics(data.y_test, p_test, threshold=thr_fpr1)

        perm_imp = _mlp_val_permutation_importance(
            result.model, X_val_sc, data.y_val, data.feature_names, device=device, seed=seed
        )
        error_slices_test = build_error_slice_analysis(
            data.y_test, p_test, thr_f1, data.slice_masks_test
        )

        out_dir = nn_root / mode
        out_dir.mkdir(parents=True, exist_ok=True)
        model_path = out_dir / "model.pt"
        scaler_path = out_dir / "scaler.joblib"

        torch.save(
            {
                "state_dict": {k: v.detach().cpu() for k, v in result.model.state_dict().items()},
                "input_dim": len(data.feature_names),
                "hidden_dims": list(train_cfg.hidden_dims),
                "feature_names": data.feature_names,
                "include_scheme_and_www": spec.include_scheme_and_www,
                "feature_schema_version": FEATURE_SCHEMA_VERSION,
                "selected_threshold": float(thr_f1),
            },
            model_path,
        )
        joblib.dump(result.scaler, scaler_path)

        meta = {
            "model_name": "pytorch_mlp",
            "model_family": "PyTorch MLP (input-128-64-32-1 logit)",
            "feature_mode": mode,
            "feature_mode_description": spec.description,
            "include_scheme_and_www": spec.include_scheme_and_www,
            "feature_schema_version": FEATURE_SCHEMA_VERSION,
            "feature_names": data.feature_names,
            "seed": seed,
            "device_used": result.device_used,
            "device_name": device_name,
            "loss": "BCEWithLogitsLoss",
            "activation": "ReLU",
            "output": "raw_logit (sigmoid applied only at inference)",
            "hyperparameters": result.config,
            "param_summary": result.param_summary,
            "epochs_run": len(result.history),
            "best_epoch": result.best_epoch,
            "best_val_loss": round(result.best_val_loss, 6),
            "training_seconds": round(result.training_seconds, 3),
            "model_file": model_path.name,
            "scaler_file": scaler_path.name,
            "model_size_bytes": int(model_path.stat().st_size),
            "scaler_size_bytes": int(scaler_path.stat().st_size),
            "selected_threshold": round(float(thr_f1), 6),
            "selected_threshold_strategy": "max_f1_on_val",
            "alt_threshold_fpr_le_1pct": round(float(thr_fpr1), 6),
            "history": result.history,
            "val_metrics_05": val_metrics_05,
            "val_metrics_val_f1_threshold": val_metrics_f1,
            "val_metrics_fpr_le_1pct": val_metrics_fpr1,
            "test_metrics_05": test_metrics_05,
            "test_metrics_val_f1_threshold": test_metrics_f1,
            "test_metrics_fpr_le_1pct": test_metrics_fpr1,
            "val_permutation_importance_top15": perm_imp[:15],
            "test_error_slices_at_val_f1_thr": error_slices_test,
        }
        (out_dir / "metadata.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        nn_results[mode] = meta

        if mode == "stripped":
            stripped_mlp_test_prob = p_test
            stripped_y_test = data.y_test
            stripped_X_test = data.X_test

        print(
            f"      {mode:10s} params={result.param_summary['total_params']:,} "
            f"best_ep={result.best_epoch:2d}/{len(result.history):2d} ({result.training_seconds:5.2f}s) | "
            f"VAL PR-AUC={val_metrics_f1['pr_auc']:.4f} F1={val_metrics_f1['f1']:.4f} (thr={thr_f1:.3f}) | "
            f"TEST PR-AUC={test_metrics_f1['pr_auc']:.4f} ROC-AUC={test_metrics_f1['roc_auc']:.4f} "
            f"F1={test_metrics_f1['f1']:.4f} FPR={test_metrics_f1['fpr']:.4f} FNR={test_metrics_f1['fnr']:.4f}"
        )

    print("[3/4] Comparing against Phase 3 baselines and generating plots...")
    baseline_results_path = resolve_path(cfg["paths"]["artifacts_dir"]) / "baselines" / "phase3_results.json"
    baseline_results = json.loads(baseline_results_path.read_text(encoding="utf-8"))

    # Recompute baseline stripped test probabilities from saved artifacts (no retraining).
    assert stripped_y_test is not None and stripped_X_test is not None and stripped_mlp_test_prob is not None
    probs_4models: dict[str, np.ndarray] = {"pytorch_mlp": stripped_mlp_test_prob}
    for bname in ("logistic_regression", "random_forest", "xgboost"):
        bpath = resolve_path(cfg["paths"]["artifacts_dir"]) / "baselines" / "stripped" / bname / "model.joblib"
        bmodel = joblib.load(bpath)
        if bname == "xgboost":
            # Avoid device-mismatch warning when evaluating CPU numpy arrays.
            bmodel.set_params(device="cpu")
        probs_4models[bname] = bmodel.predict_proba(stripped_X_test)[:, 1]

    # Overall 4-model winner per mode selected strictly on VAL PR-AUC.
    winner_per_mode: dict[str, dict[str, Any]] = {}
    for mode in FEATURE_MODES:
        candidates: list[tuple[float, str, float, float, float]] = []
        for bname in ("logistic_regression", "random_forest", "xgboost"):
            e = baseline_results["experiments"][mode][bname]
            candidates.append(
                (
                    e["val_metrics_val_f1_threshold"]["pr_auc"],
                    bname,
                    e["val_metrics_val_f1_threshold"]["f1"],
                    e["test_metrics_val_f1_threshold"]["pr_auc"],
                    e["test_metrics_val_f1_threshold"]["f1"],
                )
            )
        e_nn = nn_results[mode]
        candidates.append(
            (
                e_nn["val_metrics_val_f1_threshold"]["pr_auc"],
                "pytorch_mlp",
                e_nn["val_metrics_val_f1_threshold"]["f1"],
                e_nn["test_metrics_val_f1_threshold"]["pr_auc"],
                e_nn["test_metrics_val_f1_threshold"]["f1"],
            )
        )
        candidates.sort(key=lambda t: (t[0], t[2]), reverse=True)
        top = candidates[0]
        winner_per_mode[mode] = {
            "selected_by": "val_pr_auc",
            "model_name": top[1],
            "val_pr_auc": top[0],
            "val_f1": top[2],
            "test_pr_auc": top[3],
            "test_f1": top[4],
        }

    _plot_learning_curves(nn_results, plots_dir / "01_learning_curves_all_modes.png")
    _plot_4model_bars(baseline_results, nn_results, plots_dir / "02_4model_comparison_bars.png")
    _plot_roc_pr_4models_stripped(
        stripped_y_test,
        probs_4models,
        baseline_results["experiments"]["stripped"],
        nn_results["stripped"],
        plots_dir / "03_roc_pr_curves_4models_stripped.png",
    )
    _plot_mlp_confusion_matrix(nn_results["stripped"], plots_dir / "04_confusion_matrix_mlp_stripped.png")
    _plot_mlp_importance_and_slices(nn_results["stripped"], plots_dir / "05_mlp_error_slices_and_importance.png")

    print("[4/4] Saving Phase 4 results JSON...")
    payload = {
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "seed": seed,
        "device": str(device),
        "device_name": device_name,
        "selection_rule": "Best model, early stopping checkpoint, and thresholds selected strictly on validation split; test split used solely for reporting.",
        "winner_per_mode_4models": winner_per_mode,
        "experiments": nn_results,
        "total_runtime_seconds": round(time.perf_counter() - t0, 2),
    }
    out_json = nn_root / "phase4_results.json"
    out_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    print("\n=== PHASE 4 COMPLETE ===")
    print(f"Results JSON: {out_json}")
    print(f"Total runtime: {payload['total_runtime_seconds']:.1f}s")
    print("Overall 4-model winner per mode (VAL PR-AUC):")
    for mode, w in winner_per_mode.items():
        print(
            f"  {mode:10s} -> {w['model_name']:20s} "
            f"VAL PR-AUC={w['val_pr_auc']:.4f}, VAL F1={w['val_f1']:.4f} | "
            f"TEST PR-AUC={w['test_pr_auc']:.4f}, TEST F1={w['test_f1']:.4f}"
        )


if __name__ == "__main__":
    main()
