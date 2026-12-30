"""Pydantic v2 request and response schemas for the Sentinel AI Engine API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from sentinel_ai.inference import validate_url_input

ModelName = Literal[
    "pytorch_mlp",
    "xgboost",
    "random_forest",
    "logistic_regression",
]
FeatureMode = Literal["full", "stripped", "host_only"]


class PredictRequest(BaseModel):
    """Single-URL offline classification request."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(..., min_length=1, max_length=4096, description="URL string to analyze offline (never fetched).")
    model_name: ModelName | None = Field(default=None, description="Override active model family.")
    feature_mode: FeatureMode | None = Field(default=None, description="Override feature mode.")
    threshold: float | None = Field(default=None, ge=0.0, le=1.0, description="Optional decision threshold override.")
    top_k: int = Field(default=8, ge=1, le=38, description="Number of top contributing features to return.")

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        return validate_url_input(value)


class BatchPredictRequest(BaseModel):
    """Batch offline URL classification request (max 500 URLs)."""

    model_config = ConfigDict(extra="forbid")

    urls: list[str] = Field(..., min_length=1, max_length=500, description="List of URL strings to analyze offline.")
    model_name: ModelName | None = Field(default=None, description="Override active model family.")
    feature_mode: FeatureMode | None = Field(default=None, description="Override feature mode.")
    threshold: float | None = Field(default=None, ge=0.0, le=1.0, description="Optional decision threshold override.")
    top_k: int = Field(default=5, ge=1, le=38, description="Number of top contributing features per URL.")

    @field_validator("urls")
    @classmethod
    def _check_urls(cls, values: list[str]) -> list[str]:
        return [validate_url_input(v) for v in values]


class ContributorItem(BaseModel):
    feature: str
    value: float
    contribution: float | None = None
    global_importance: float | None = None
    direction: str


class ExplanationBlock(BaseModel):
    method: str
    base_value: float | None = None
    note: str
    top_contributors: list[ContributorItem]


class PredictionResponse(BaseModel):
    url: str
    is_phishing: bool
    label: Literal["phishing", "legitimate"]
    probability: float
    logit: float | None = None
    threshold_used: float
    risk_band: Literal["minimal", "low", "medium", "high"]
    model_name: ModelName
    feature_mode: FeatureMode
    feature_schema_version: str
    inference_ms: float
    warnings: list[str]
    explanation: ExplanationBlock


class BatchPredictResponse(BaseModel):
    count: int
    phishing_count: int
    legitimate_count: int
    model_name: ModelName
    feature_mode: FeatureMode
    threshold_used: float
    predictions: list[PredictionResponse]


class HealthResponse(BaseModel):
    status: Literal["ok"]
    service: str
    default_model: ModelName
    default_feature_mode: FeatureMode
    loaded_models: list[str]
    offline_only: bool = True
    feature_schema_version: str


class ModelInfoResponse(BaseModel):
    model_name: ModelName
    model_family: str | None = None
    feature_mode: FeatureMode
    feature_mode_description: str | None = None
    include_scheme_and_www: bool
    feature_schema_version: str
    n_features: int
    feature_names: list[str]
    selected_threshold: float
    selected_threshold_strategy: str | None = None
    alt_threshold_fpr_le_1pct: float | None = None
    device: str
    model_size_bytes: int | None = None
    offline_only: bool = True
    total_params: int | None = None
    trainable_params: int | None = None
    best_epoch: int | None = None
    epochs_run: int | None = None
    available_models: list[str]
    available_modes: list[str]


class MetricsResponse(BaseModel):
    model_name: ModelName
    feature_mode: FeatureMode
    selected_threshold: float
    alt_threshold_fpr_le_1pct: float | None = None
    val_metrics_05: dict[str, Any] | None = None
    val_metrics_val_f1_threshold: dict[str, Any] | None = None
    val_metrics_fpr_le_1pct: dict[str, Any] | None = None
    test_metrics_05: dict[str, Any] | None = None
    test_metrics_val_f1_threshold: dict[str, Any] | None = None
    test_metrics_fpr_le_1pct: dict[str, Any] | None = None
    comparison: list[dict[str, Any]] | None = None


class FeatureImportanceResponse(BaseModel):
    model_name: ModelName
    feature_mode: FeatureMode
    val_permutation_importance_top15: list[dict[str, Any]]
    native_feature_importance: list[dict[str, Any]]
