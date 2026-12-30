"""Unit tests for offline PhishingPredictor, schema guards, and explanations."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest
import torch
from sklearn.preprocessing import StandardScaler

from sentinel_ai.data import FEATURE_SCHEMA_VERSION
from sentinel_ai.inference import (
    VALID_MODELS,
    PhishingPredictor,
    validate_url_input,
)
from sentinel_ai.models import PhishingMLP
from sentinel_ai.training import get_feature_mode_spec

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS_DIR = PROJECT_ROOT / "artifacts"


def test_validate_url_input_rejects_bad_inputs() -> None:
    assert validate_url_input("  https://example.com  ") == "https://example.com"
    with pytest.raises(ValueError):
        validate_url_input("")
    with pytest.raises(ValueError):
        validate_url_input("   ")
    with pytest.raises(ValueError):
        validate_url_input(123)
    with pytest.raises(ValueError):
        validate_url_input("https://example.com\r\ninjected")
    with pytest.raises(ValueError):
        validate_url_input("https://example.com/" + "a" * 5000)


def test_schema_mismatch_is_rejected_on_load(tmp_path) -> None:
    spec = get_feature_mode_spec("stripped")
    bundle_dir = tmp_path / "neural_network" / "stripped"
    bundle_dir.mkdir(parents=True)

    model = PhishingMLP(input_dim=len(spec.feature_names))
    scaler = StandardScaler().fit(np.zeros((10, len(spec.feature_names))))
    import joblib

    joblib.dump(scaler, bundle_dir / "scaler.joblib")
    # Deliberately reverse feature order to trigger schema guard.
    bad_names = list(reversed(spec.feature_names))
    torch.save(
        {
            "state_dict": model.state_dict(),
            "input_dim": len(spec.feature_names),
            "hidden_dims": [128, 64, 32],
            "feature_names": bad_names,
            "include_scheme_and_www": spec.include_scheme_and_www,
            "feature_schema_version": FEATURE_SCHEMA_VERSION,
        },
        bundle_dir / "model.pt",
    )
    (bundle_dir / "metadata.json").write_text(
        json.dumps(
            {
                "model_name": "pytorch_mlp",
                "feature_mode": "stripped",
                "feature_names": bad_names,
                "include_scheme_and_www": spec.include_scheme_and_www,
                "feature_schema_version": FEATURE_SCHEMA_VERSION,
                "selected_threshold": 0.5,
                "model_file": "model.pt",
                "scaler_file": "scaler.joblib",
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Feature names/order mismatch"):
        PhishingPredictor.from_artifacts(
            model_name="pytorch_mlp",
            feature_mode="stripped",
            artifacts_dir=tmp_path,
        )


@pytest.mark.parametrize("model_name", VALID_MODELS)
def test_saved_stripped_models_predict_parity_invariance_and_explain(model_name: str) -> None:
    if not (ARTIFACTS_DIR / "neural_network" / "stripped" / "metadata.json").is_file():
        pytest.skip("Local trained artifacts not present")

    pred = PhishingPredictor.from_artifacts(
        model_name=model_name,
        feature_mode="stripped",
        device="cpu",
    )
    urls = [
        "https://www.example.com",
        "http://example.com",
        "https://example.com/docs/getting-started",
        "http://192.0.2.1:8080/login/verify%20account",
    ]
    batch = pred.predict_batch(urls, top_k=35)
    single_0 = pred.predict_one(urls[0], top_k=35)

    # Single vs batch exact parity.
    assert math.isclose(single_0["probability"], batch[0]["probability"], abs_tol=1e-6)
    assert single_0["is_phishing"] == batch[0]["is_phishing"]

    # Stripped mode MUST be completely invariant to https:// and leading www.
    assert math.isclose(batch[0]["probability"], batch[1]["probability"], abs_tol=1e-6)

    # Honest bias warning MUST fire on deep path URL.
    assert any("bare homepages" in w for w in batch[2]["warnings"])

    # Validate mathematical exactness of additive explanations where supported.
    if model_name == "logistic_regression":
        expl = batch[3]["explanation"]
        assert expl["method"] == "coef_x_standardized_input"
        total = expl["base_value"] + sum(c["contribution"] for c in expl["top_contributors"])
        assert math.isclose(total, batch[3]["logit"], abs_tol=1e-4)
    elif model_name == "xgboost":
        expl = batch[3]["explanation"]
        assert expl["method"] == "xgboost_treeshap"
        total = expl["base_value"] + sum(c["contribution"] for c in expl["top_contributors"])
        assert math.isclose(total, batch[3]["logit"], abs_tol=1e-3)
    elif model_name == "pytorch_mlp":
        expl = batch[3]["explanation"]
        assert expl["method"] == "gradient_x_standardized_input"
        assert all(np.isfinite(c["contribution"]) for c in expl["top_contributors"])
    else:
        expl = batch[3]["explanation"]
        assert expl["method"] == "global_importance_context"
        assert all(c["contribution"] is None for c in expl["top_contributors"])


def test_batch_size_limit_enforced() -> None:
    if not (ARTIFACTS_DIR / "neural_network" / "stripped" / "metadata.json").is_file():
        pytest.skip("Local trained artifacts not present")
    pred = PhishingPredictor.from_artifacts("pytorch_mlp", "stripped", device="cpu")
    with pytest.raises(ValueError, match="Batch size"):
        pred.predict_batch(["https://example.com"] * (pred.max_batch_size + 1))
