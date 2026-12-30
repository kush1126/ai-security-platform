"""Standalone FastAPI service for Sentinel AI Engine (offline URL scoring)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from sentinel_ai.api.schemas import (
    BatchPredictRequest,
    BatchPredictResponse,
    FeatureImportanceResponse,
    FeatureMode,
    HealthResponse,
    MetricsResponse,
    ModelInfoResponse,
    ModelName,
    PredictionResponse,
    PredictRequest,
)
from sentinel_ai.data import FEATURE_SCHEMA_VERSION
from sentinel_ai.inference import (
    VALID_MODELS,
    VALID_MODES,
    PhishingPredictor,
    load_all_model_comparison,
)
from sentinel_ai.utils import load_config

DEFAULT_CORS_ORIGINS: tuple[str, ...] = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
)


class PredictorRegistry:
    """Lazy thread-safe cache of validated offline PhishingPredictor instances."""

    def __init__(
        self,
        *,
        default_model: str,
        default_mode: str,
        artifacts_dir: str | Path | None = None,
        config_path: str | Path | None = None,
    ) -> None:
        self.default_model = default_model
        self.default_mode = default_mode
        self.artifacts_dir = artifacts_dir
        self.config_path = config_path
        self._cache: dict[tuple[str, str], PhishingPredictor] = {}

    def get(
        self,
        model_name: str | None = None,
        feature_mode: str | None = None,
    ) -> PhishingPredictor:
        mname = model_name or self.default_model
        fmode = feature_mode or self.default_mode
        key = (mname, fmode)
        if key not in self._cache:
            try:
                predictor = PhishingPredictor.from_artifacts(
                    model_name=mname,
                    feature_mode=fmode,
                    artifacts_dir=self.artifacts_dir,
                    device="cpu",
                    config_path=self.config_path,
                )
            except FileNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            self._cache[key] = predictor
        return self._cache[key]

    def loaded_keys(self) -> list[str]:
        return [f"{m}:{mode}" for m, mode in sorted(self._cache.keys())]


def create_app(
    *,
    artifacts_dir: str | Path | None = None,
    config_path: str | Path | None = None,
    preload_default: bool = True,
    cors_origins: tuple[str, ...] = DEFAULT_CORS_ORIGINS,
) -> FastAPI:
    """Construct the standalone FastAPI application for Sentinel AI Engine."""
    cfg = load_config(config_path)
    inf_cfg = cfg.get("inference", {})
    default_model = str(inf_cfg.get("default_model", "pytorch_mlp"))
    default_mode = str(inf_cfg.get("default_mode", "stripped"))

    registry = PredictorRegistry(
        default_model=default_model,
        default_mode=default_mode,
        artifacts_dir=artifacts_dir,
        config_path=config_path,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if preload_default:
            try:
                registry.get(default_model, default_mode)
            except HTTPException:
                # Allow /health to report cleanly even if artifacts aren't present yet.
                pass
        yield

    app = FastAPI(
        title="Sentinel AI Engine API",
        version="0.1.0",
        description=(
            "Offline URL-only phishing detection service. "
            "Submitted URLs are never visited, resolved, or fetched."
        ),
        lifespan=lifespan,
    )
    app.state.registry = registry

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(cors_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type"],
    )

    @app.get("/health", response_model=HealthResponse, tags=["system"])
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "sentinel-ai-engine",
            "default_model": default_model,
            "default_feature_mode": default_mode,
            "loaded_models": registry.loaded_keys(),
            "offline_only": True,
            "feature_schema_version": FEATURE_SCHEMA_VERSION,
        }

    @app.get("/model-info", response_model=ModelInfoResponse, tags=["model"])
    def model_info(
        model_name: ModelName | None = Query(default=None),
        feature_mode: FeatureMode | None = Query(default=None),
    ) -> dict[str, Any]:
        predictor = registry.get(model_name, feature_mode)
        info = predictor.get_model_info()
        info["available_models"] = list(VALID_MODELS)
        info["available_modes"] = list(VALID_MODES)
        return info

    @app.get("/metrics", response_model=MetricsResponse, tags=["model"])
    def metrics(
        model_name: ModelName | None = Query(default=None),
        feature_mode: FeatureMode | None = Query(default=None),
        include_comparison: bool = Query(default=False),
    ) -> dict[str, Any]:
        predictor = registry.get(model_name, feature_mode)
        payload = predictor.get_metrics()
        if include_comparison:
            payload["comparison"] = load_all_model_comparison(artifacts_dir=artifacts_dir)["comparison"]
        return payload

    @app.get("/feature-importance", response_model=FeatureImportanceResponse, tags=["model"])
    def feature_importance(
        model_name: ModelName | None = Query(default=None),
        feature_mode: FeatureMode | None = Query(default=None),
    ) -> dict[str, Any]:
        predictor = registry.get(model_name, feature_mode)
        return predictor.get_feature_importance()

    @app.post("/predict", response_model=PredictionResponse, tags=["inference"])
    def predict(request: PredictRequest) -> dict[str, Any]:
        predictor = registry.get(request.model_name, request.feature_mode)
        try:
            return predictor.predict_one(
                url=request.url,
                top_k=request.top_k,
                threshold=request.threshold,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/batch-predict", response_model=BatchPredictResponse, tags=["inference"])
    def batch_predict(request: BatchPredictRequest) -> dict[str, Any]:
        predictor = registry.get(request.model_name, request.feature_mode)
        try:
            preds = predictor.predict_batch(
                urls=request.urls,
                top_k=request.top_k,
                threshold=request.threshold,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        phish_count = sum(1 for p in preds if p["is_phishing"])
        return {
            "count": len(preds),
            "phishing_count": phish_count,
            "legitimate_count": len(preds) - phish_count,
            "model_name": predictor.model_name,
            "feature_mode": predictor.feature_mode,
            "threshold_used": preds[0]["threshold_used"],
            "predictions": preds,
        }

    return app


app = create_app()
