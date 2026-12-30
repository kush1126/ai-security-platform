"""Unit tests for binary evaluation metrics, threshold tuning, and slice analysis."""

from __future__ import annotations

import math

import numpy as np
import pytest

from sentinel_ai.evaluation import (
    build_error_slice_analysis,
    compute_binary_metrics,
    select_threshold_max_f1,
    select_threshold_max_recall_at_fpr,
)


def test_compute_binary_metrics_exact_hand_calculation() -> None:
    # True:  [0, 0, 0, 1, 1, 1]
    # Prob:  [0.1, 0.2, 0.8, 0.3, 0.7, 0.9]
    # @0.5:  [0,   0,   1,   0,   1,   1] -> TN=2, FP=1, FN=1, TP=2
    y_true = np.array([0, 0, 0, 1, 1, 1])
    y_prob = np.array([0.1, 0.2, 0.8, 0.3, 0.7, 0.9])

    m = compute_binary_metrics(y_true, y_prob, threshold=0.5)
    assert m["confusion_matrix"] == {"tn": 2, "fp": 1, "fn": 1, "tp": 2}
    assert math.isclose(m["accuracy"], 4 / 6, abs_tol=1e-6)
    assert math.isclose(m["precision"], 2 / 3, abs_tol=1e-6)
    assert math.isclose(m["recall"], 2 / 3, abs_tol=1e-6)
    assert math.isclose(m["f1"], 2 / 3, abs_tol=1e-6)
    assert math.isclose(m["specificity"], 2 / 3, abs_tol=1e-6)
    assert math.isclose(m["fpr"], 1 / 3, abs_tol=1e-6)
    assert math.isclose(m["fnr"], 1 / 3, abs_tol=1e-6)
    assert 0.0 <= m["roc_auc"] <= 1.0
    assert 0.0 <= m["pr_auc"] <= 1.0


def test_compute_binary_metrics_rejects_bad_inputs() -> None:
    with pytest.raises(ValueError):
        compute_binary_metrics(np.array([0, 1]), np.array([0.5]))
    with pytest.raises(ValueError):
        compute_binary_metrics(np.array([0, 1]), np.array([0.2, np.nan]))
    with pytest.raises(ValueError):
        compute_binary_metrics(np.array([0, 1]), np.array([0.2, 0.8]), threshold=1.5)


def test_threshold_selection_max_f1_and_fpr_cap() -> None:
    # Perfectly separable scores shifted below 0.5 to verify threshold adapts.
    y_true = np.array([0] * 100 + [1] * 20)
    y_prob = np.array([0.05] * 99 + [0.25] + [0.30] * 15 + [0.90] * 5)

    thr_f1, m_f1 = select_threshold_max_f1(y_true, y_prob)
    assert 0.25 < thr_f1 <= 0.30
    assert m_f1["f1"] == 1.0

    thr_fpr, m_fpr = select_threshold_max_recall_at_fpr(y_true, y_prob, max_fpr=0.01)
    assert m_fpr["fpr"] <= 0.01
    assert m_fpr["recall"] == 1.0
    assert thr_fpr > 0.25


def test_error_slice_analysis_handles_single_class_slice() -> None:
    y_true = np.array([0, 0, 1, 1])
    y_prob = np.array([0.1, 0.9, 0.2, 0.8])
    slices = {
        "only_legit": np.array([True, True, False, False]),
        "only_phish": np.array([False, False, True, True]),
        "empty": np.array([False, False, False, False]),
    }
    out = build_error_slice_analysis(y_true, y_prob, threshold=0.5, slice_masks=slices)
    assert "empty" not in out
    assert out["only_legit"]["fpr"] == 0.5
    assert out["only_legit"]["fnr"] is None
    assert out["only_phish"]["fpr"] is None
    assert out["only_phish"]["fnr"] == 0.5
