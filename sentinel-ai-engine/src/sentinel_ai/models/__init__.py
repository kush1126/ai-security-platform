"""Model definitions for Sentinel AI Engine."""

from sentinel_ai.models.baselines import (
    BASELINE_MODELS,
    build_baseline_model,
    detect_xgboost_device,
    extract_feature_importance,
)
from sentinel_ai.models.mlp import (
    DEFAULT_HIDDEN_DIMS,
    PhishingMLP,
    count_parameters,
    expected_mlp_param_count,
)

__all__ = [
    "BASELINE_MODELS",
    "DEFAULT_HIDDEN_DIMS",
    "PhishingMLP",
    "build_baseline_model",
    "count_parameters",
    "detect_xgboost_device",
    "expected_mlp_param_count",
    "extract_feature_importance",
]
