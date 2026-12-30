"""Integration tests for all 6 Sentinel AI Engine FastAPI endpoints."""

from __future__ import annotations

import math
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sentinel_ai.api import create_app

PROJECT_ROOT = Path(__file__).resolve().parents[1]
HAS_ARTIFACTS = (PROJECT_ROOT / "artifacts" / "neural_network" / "stripped" / "metadata.json").is_file()


@pytest.fixture(scope="module")
def client() -> TestClient:
    if not HAS_ARTIFACTS:
        pytest.skip("Local trained artifacts not present")
    with TestClient(create_app()) as test_client:
        yield test_client


def test_health_endpoint(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["service"] == "sentinel-ai-engine"
    assert body["default_model"] == "pytorch_mlp"
    assert body["default_feature_mode"] == "stripped"
    assert body["offline_only"] is True
    assert "pytorch_mlp:stripped" in body["loaded_models"]


def test_model_info_metrics_and_feature_importance(client: TestClient) -> None:
    info = client.get("/model-info")
    assert info.status_code == 200
    i_body = info.json()
    assert i_body["n_features"] == 35
    assert i_body["total_params"] == 14977
    assert "xgboost" in i_body["available_models"]
    assert "stripped" in i_body["available_modes"]

    metrics = client.get("/metrics?include_comparison=true")
    assert metrics.status_code == 200
    m_body = metrics.json()
    assert m_body["model_name"] == "pytorch_mlp"
    assert "val_metrics_val_f1_threshold" in m_body
    assert "test_metrics_val_f1_threshold" in m_body
    # 3 baseline models + 1 MLP across 3 modes = 12 comparison rows.
    assert len(m_body["comparison"]) == 12

    fi = client.get("/feature-importance?model_name=xgboost&feature_mode=stripped")
    assert fi.status_code == 200
    fi_body = fi.json()
    assert fi_body["model_name"] == "xgboost"
    assert len(fi_body["val_permutation_importance_top15"]) > 0
    assert len(fi_body["native_feature_importance"]) == 35


def test_predict_and_batch_predict_endpoints(client: TestClient) -> None:
    r1 = client.post("/predict", json={"url": "https://www.example.com", "top_k": 5})
    assert r1.status_code == 200
    b1 = r1.json()
    assert b1["label"] == "legitimate"
    assert b1["model_name"] == "pytorch_mlp"
    assert b1["feature_mode"] == "stripped"
    assert len(b1["explanation"]["top_contributors"]) == 5

    # Stripped invariance over HTTP.
    r2 = client.post("/predict", json={"url": "http://example.com", "top_k": 5})
    assert r2.status_code == 200
    assert math.isclose(b1["probability"], r2.json()["probability"], abs_tol=1e-6)

    # Switch to XGBoost TreeSHAP and check deep-link bias warning.
    r3 = client.post(
        "/predict",
        json={
            "url": "https://example.com/docs/getting-started",
            "model_name": "xgboost",
            "feature_mode": "stripped",
            "top_k": 4,
        },
    )
    assert r3.status_code == 200
    b3 = r3.json()
    assert b3["explanation"]["method"] == "xgboost_treeshap"
    assert len(b3["warnings"]) >= 1

    # Batch prediction endpoint.
    rb = client.post(
        "/batch-predict",
        json={
            "urls": [
                "https://www.example.com",
                "http://192.0.2.1:8080/login/verify%20account",
            ],
            "model_name": "logistic_regression",
            "feature_mode": "host_only",
            "top_k": 3,
        },
    )
    assert rb.status_code == 200
    bb = rb.json()
    assert bb["count"] == 2
    assert bb["phishing_count"] + bb["legitimate_count"] == 2
    assert bb["model_name"] == "logistic_regression"
    assert bb["feature_mode"] == "host_only"


def test_validation_errors_return_422(client: TestClient) -> None:
    assert client.post("/predict", json={"url": "   "}).status_code == 422
    assert client.post("/predict", json={"url": "https://example.com\r\nbad"}).status_code == 422
    assert client.post("/predict", json={"url": "https://example.com", "model_name": "fake_model"}).status_code == 422
    assert client.post("/predict", json={"url": "https://example.com", "threshold": 1.5}).status_code == 422
    assert client.post("/predict", json={"url": "https://example.com", "extra_field": 1}).status_code == 422
    assert client.post("/batch-predict", json={"urls": []}).status_code == 422
    assert client.post("/batch-predict", json={"urls": ["https://example.com"] * 501}).status_code == 422


def test_missing_artifacts_returns_404_and_health_stays_ok(tmp_path) -> None:
    empty_app = create_app(artifacts_dir=tmp_path, preload_default=True)
    with TestClient(empty_app) as c:
        h = c.get("/health")
        assert h.status_code == 200
        assert h.json()["loaded_models"] == []
        assert c.get("/model-info").status_code == 404
        assert c.post("/predict", json={"url": "https://example.com"}).status_code == 404


def test_cors_allows_localhost_vite_dev_origin(client: TestClient) -> None:
    resp = client.options(
        "/predict",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "http://localhost:5173"
