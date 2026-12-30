"""Evaluation metrics, threshold selection, and slice error analysis."""

from sentinel_ai.evaluation.metrics import (
    build_error_slice_analysis,
    compute_binary_metrics,
    select_threshold_max_f1,
    select_threshold_max_recall_at_fpr,
)

__all__ = [
    "build_error_slice_analysis",
    "compute_binary_metrics",
    "select_threshold_max_f1",
    "select_threshold_max_recall_at_fpr",
]
