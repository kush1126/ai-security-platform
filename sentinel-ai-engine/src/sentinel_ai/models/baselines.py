"""Baseline model factories: Logistic Regression, Random Forest, and XGBoost."""

from __future__ import annotations

from typing import Any

import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from xgboost import XGBClassifier

BASELINE_MODELS: tuple[str, ...] = (
    "logistic_regression",
    "random_forest",
    "xgboost",
)


def detect_xgboost_device() -> str:
    """Return 'cuda' if XGBoost can fit a tiny matrix on GPU, else 'cpu'."""
    try:
        probe_X = np.array([[0.0], [1.0], [2.0], [3.0]], dtype=np.float32)
        probe_y = np.array([0, 0, 1, 1], dtype=np.int32)
        clf = XGBClassifier(
            n_estimators=1,
            max_depth=1,
            tree_method="hist",
            device="cuda",
            eval_metric="logloss",
        )
        clf.fit(probe_X, probe_y)
        return "cuda"
    except Exception:
        return "cpu"


def build_baseline_model(
    model_name: str,
    seed: int = 42,
    xgb_device: str = "cpu",
) -> tuple[Any, dict[str, Any]]:
    """Construct an unfitted baseline estimator and return (estimator, hyperparams)."""
    if model_name == "logistic_regression":
        params = {
            "scaler": "StandardScaler",
            "C": 1.0,
            "max_iter": 1000,
            "solver": "lbfgs",
            "random_state": seed,
        }
        est = Pipeline(
            steps=[
                ("scaler", StandardScaler()),
                (
                    "clf",
                    LogisticRegression(
                        C=params["C"],
                        max_iter=params["max_iter"],
                        solver=params["solver"],
                        random_state=seed,
                    ),
                ),
            ]
        )
        return est, params

    if model_name == "random_forest":
        params = {
            "n_estimators": 300,
            "max_depth": 24,
            "min_samples_leaf": 2,
            "n_jobs": -1,
            "random_state": seed,
        }
        est = RandomForestClassifier(
            n_estimators=params["n_estimators"],
            max_depth=params["max_depth"],
            min_samples_leaf=params["min_samples_leaf"],
            n_jobs=params["n_jobs"],
            random_state=seed,
        )
        return est, params

    if model_name == "xgboost":
        params = {
            "n_estimators": 400,
            "max_depth": 6,
            "learning_rate": 0.08,
            "subsample": 0.8,
            "colsample_bytree": 0.8,
            "reg_lambda": 1.0,
            "tree_method": "hist",
            "eval_metric": "logloss",
            "device": xgb_device,
            "random_state": seed,
        }
        est = XGBClassifier(
            n_estimators=params["n_estimators"],
            max_depth=params["max_depth"],
            learning_rate=params["learning_rate"],
            subsample=params["subsample"],
            colsample_bytree=params["colsample_bytree"],
            reg_lambda=params["reg_lambda"],
            tree_method=params["tree_method"],
            eval_metric=params["eval_metric"],
            device=params["device"],
            random_state=seed,
        )
        return est, params

    raise ValueError(f"Unknown baseline model '{model_name}'. Expected one of {BASELINE_MODELS}")


def extract_feature_importance(
    model_name: str,
    fitted_model: Any,
    feature_names: list[str],
) -> list[dict[str, Any]]:
    """Return sorted native importance records for a fitted baseline model."""
    if model_name == "logistic_regression":
        coefs = fitted_model.named_steps["clf"].coef_.ravel()
        records = [
            {
                "feature": name,
                "importance": round(float(abs(c)), 6),
                "signed_coef": round(float(c), 6),
                "kind": "abs_standardized_coef",
            }
            for name, c in zip(feature_names, coefs)
        ]
    elif model_name == "random_forest":
        imps = fitted_model.feature_importances_
        records = [
            {
                "feature": name,
                "importance": round(float(v), 6),
                "kind": "gini_impurity_decrease",
            }
            for name, v in zip(feature_names, imps)
        ]
    elif model_name == "xgboost":
        booster = fitted_model.get_booster()
        gain_map = booster.get_score(importance_type="gain")
        # Map f0, f1, ... back to real feature names; normalize sum to 1.0.
        raw_vals = [float(gain_map.get(f"f{i}", 0.0)) for i in range(len(feature_names))]
        total = sum(raw_vals)
        norm_vals = [v / total if total > 0 else 0.0 for v in raw_vals]
        records = [
            {
                "feature": name,
                "importance": round(float(nv), 6),
                "raw_gain": round(float(rv), 6),
                "kind": "normalized_gain",
            }
            for name, nv, rv in zip(feature_names, norm_vals, raw_vals)
        ]
    else:
        raise ValueError(f"Unknown baseline model '{model_name}'")

    records.sort(key=lambda r: r["importance"], reverse=True)
    return records
