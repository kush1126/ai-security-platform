"""Unit tests for baseline model factories, feature modes, and schema checks."""

from __future__ import annotations

import joblib
import numpy as np
from sklearn.pipeline import Pipeline

from sentinel_ai.models import (
    BASELINE_MODELS,
    build_baseline_model,
    extract_feature_importance,
)
from sentinel_ai.training import HOST_ONLY_FEATURES, get_feature_mode_spec


def test_feature_mode_specs_prevent_shortcut_and_path_leakage() -> None:
    full = get_feature_mode_spec("full")
    stripped = get_feature_mode_spec("stripped")
    host_only = get_feature_mode_spec("host_only")

    assert len(full.feature_names) == 38
    assert len(stripped.feature_names) == 35
    assert len(host_only.feature_names) == len(HOST_ONLY_FEATURES) == 9

    for forbidden in ("is_https", "is_http", "has_www", "url_length", "path_length", "query_length", "slash_count"):
        assert forbidden not in host_only.feature_names


def test_all_baseline_factories_fit_predict_importance_and_roundtrip(tmp_path) -> None:
    rng = np.random.default_rng(42)
    X_train = rng.normal(size=(80, 5))
    y_train = (X_train[:, 0] + 0.5 * X_train[:, 1] > 0).astype(np.int64)
    X_val = rng.normal(size=(30, 5))
    feature_names = [f"f_{i}" for i in range(5)]

    for mname in BASELINE_MODELS:
        model, params = build_baseline_model(mname, seed=42, xgb_device="cpu")
        assert isinstance(params, dict)
        if mname == "logistic_regression":
            assert isinstance(model, Pipeline)
            assert "scaler" in model.named_steps

        model.fit(X_train, y_train)
        probs = model.predict_proba(X_val)[:, 1]
        assert probs.shape == (30,)
        assert np.isfinite(probs).all()
        assert ((probs >= 0.0) & (probs <= 1.0)).all()

        imp = extract_feature_importance(mname, model, feature_names)
        assert len(imp) == 5
        assert {r["feature"] for r in imp} == set(feature_names)
        vals = [r["importance"] for r in imp]
        assert vals == sorted(vals, reverse=True)

        # Round-trip save/load preserves identical predictions.
        path = tmp_path / f"{mname}.joblib"
        joblib.dump(model, path)
        loaded = joblib.load(path)
        probs_loaded = loaded.predict_proba(X_val)[:, 1]
        assert np.allclose(probs, probs_loaded)
