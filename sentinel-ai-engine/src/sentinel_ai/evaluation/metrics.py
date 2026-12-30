"""Shared binary classification metrics, threshold selection, and slice analysis.

Positive class is phishing (1); negative class is legitimate (0).
"""

from __future__ import annotations

from typing import Any

import numpy as np
from sklearn.metrics import average_precision_score, confusion_matrix, roc_auc_score, roc_curve


def _safe_div(num: float, den: float) -> float:
    return float(num / den) if den > 0 else 0.0


def compute_binary_metrics(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    threshold: float = 0.5,
) -> dict[str, Any]:
    """Compute the full required evaluation suite for one binary probability vector."""
    y = np.asarray(y_true, dtype=np.int64)
    p = np.asarray(y_prob, dtype=np.float64)
    if y.shape != p.shape:
        raise ValueError(f"Shape mismatch: y_true {y.shape} vs y_prob {p.shape}")
    if not np.isfinite(p).all():
        raise ValueError("y_prob contains non-finite values")
    if not (0.0 <= threshold <= 1.0):
        raise ValueError(f"threshold must be in [0, 1], got {threshold}")

    y_pred = (p >= threshold).astype(np.int64)
    tn, fp, fn, tp = (int(x) for x in confusion_matrix(y, y_pred, labels=[0, 1]).ravel())

    accuracy = _safe_div(tp + tn, tp + tn + fp + fn)
    precision = _safe_div(tp, tp + fp)
    recall = _safe_div(tp, tp + fn)
    f1 = _safe_div(2.0 * precision * recall, precision + recall)
    specificity = _safe_div(tn, tn + fp)
    fpr = _safe_div(fp, fp + tn)
    fnr = _safe_div(fn, fn + tp)

    has_both_classes = np.unique(y).size == 2
    roc_auc = float(roc_auc_score(y, p)) if has_both_classes else 0.0
    pr_auc = float(average_precision_score(y, p)) if has_both_classes else 0.0

    return {
        "threshold": round(float(threshold), 6),
        "n_samples": int(len(y)),
        "confusion_matrix": {"tn": tn, "fp": fp, "fn": fn, "tp": tp},
        "accuracy": round(accuracy, 6),
        "precision": round(precision, 6),
        "recall": round(recall, 6),
        "f1": round(f1, 6),
        "specificity": round(specificity, 6),
        "fpr": round(fpr, 6),
        "fnr": round(fnr, 6),
        "roc_auc": round(roc_auc, 6),
        "pr_auc": round(pr_auc, 6),
    }


def select_threshold_max_f1(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    grid_steps: int = 199,
) -> tuple[float, dict[str, Any]]:
    """Choose the threshold maximizing F1 on the validation split only."""
    y = np.asarray(y_true, dtype=np.int64)
    p = np.asarray(y_prob, dtype=np.float64)
    thresholds = np.linspace(0.01, 0.99, grid_steps)

    best_t = 0.5
    best_f1 = -1.0
    for t in thresholds:
        pred = p >= t
        tp = int(np.sum((y == 1) & pred))
        fp = int(np.sum((y == 0) & pred))
        fn = int(np.sum((y == 1) & (~pred)))
        prec = _safe_div(tp, tp + fp)
        rec = _safe_div(tp, tp + fn)
        f1 = _safe_div(2.0 * prec * rec, prec + rec)
        if f1 > best_f1 + 1e-12 or (
            abs(f1 - best_f1) <= 1e-12 and abs(t - 0.5) < abs(best_t - 0.5)
        ):
            best_f1 = f1
            best_t = float(t)

    return best_t, compute_binary_metrics(y, p, threshold=best_t)


def select_threshold_max_recall_at_fpr(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    max_fpr: float = 0.01,
) -> tuple[float, dict[str, Any]]:
    """Choose the lowest threshold with FPR <= max_fpr (maximizes recall)."""
    y = np.asarray(y_true, dtype=np.int64)
    p = np.asarray(y_prob, dtype=np.float64)
    fprs, tprs, thresholds = roc_curve(y, p)

    feasible = np.where((fprs <= max_fpr) & np.isfinite(thresholds))[0]
    if feasible.size == 0:
        best_t = 1.0
    else:
        # Pick maximum TPR among feasible thresholds; tie-break by lowest FPR.
        best_idx = feasible[
            np.lexsort((-fprs[feasible], tprs[feasible]))[-1]
        ]
        best_t = float(np.clip(thresholds[best_idx], 0.0, 1.0))

    return best_t, compute_binary_metrics(y, p, threshold=best_t)


def build_error_slice_analysis(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    threshold: float,
    slice_masks: dict[str, np.ndarray],
) -> dict[str, dict[str, Any]]:
    """Compute aggregate error rates (FP/FN/FPR/FNR) for named boolean slices."""
    y = np.asarray(y_true, dtype=np.int64)
    pred = (np.asarray(y_prob, dtype=np.float64) >= threshold).astype(np.int64)

    out: dict[str, dict[str, Any]] = {}
    for name, mask in slice_masks.items():
        m = np.asarray(mask, dtype=bool)
        n = int(m.sum())
        if n == 0:
            continue
        ys = y[m]
        ps = pred[m]
        tn = int(np.sum((ys == 0) & (ps == 0)))
        fp = int(np.sum((ys == 0) & (ps == 1)))
        fn = int(np.sum((ys == 1) & (ps == 0)))
        tp = int(np.sum((ys == 1) & (ps == 1)))
        out[name] = {
            "n_rows": n,
            "legitimate_0": tn + fp,
            "phishing_1": tp + fn,
            "tn": tn,
            "fp": fp,
            "fn": fn,
            "tp": tp,
            "error_rate": round(_safe_div(fp + fn, n), 6),
            "fpr": round(_safe_div(fp, fp + tn), 6) if (fp + tn) > 0 else None,
            "fnr": round(_safe_div(fn, fn + tp), 6) if (fn + tp) > 0 else None,
        }
    return out
