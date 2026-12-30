"""Offline URL phishing inference and per-prediction local explainability.

Safety & integrity guarantees:
- Strictly offline: never visits, resolves, or fetches any submitted URL.
- Single shared extractor: calls sentinel_ai.data.features directly.
- Schema enforcement: verifies saved feature names, order, and version on load.
- Honest explanations: exact gradient*input (MLP), exact coef*input (LR),
  exact TreeSHAP (XGBoost), and global importance context (Random Forest).
- Dataset-bias warnings: flags URLs where known PhiUSIIL training biases apply.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Iterable

import joblib
import numpy as np
import torch
import xgboost as xgb

from sentinel_ai.data import (
    FEATURE_SCHEMA_VERSION,
    extract_url_features_batch,
)
from sentinel_ai.models import PhishingMLP
from sentinel_ai.training import get_feature_mode_spec
from sentinel_ai.utils import load_config, resolve_path, resolve_torch_device

VALID_MODELS: tuple[str, ...] = (
    "pytorch_mlp",
    "xgboost",
    "random_forest",
    "logistic_regression",
)
VALID_MODES: tuple[str, ...] = ("full", "stripped", "host_only")

DEFAULT_MAX_URL_LENGTH = 4096
DEFAULT_MAX_BATCH_SIZE = 500


def validate_url_input(url: Any, max_length: int = DEFAULT_MAX_URL_LENGTH) -> str:
    """Validate a single submitted URL string without touching the network."""
    if not isinstance(url, str):
        raise ValueError(f"URL must be a string, got {type(url).__name__}")
    if any(ch in url for ch in ("\x00", "\r", "\n", "\t")):
        raise ValueError("URL must not contain control characters")
    cleaned = url.strip()
    if not cleaned:
        raise ValueError("URL must be a non-empty string")
    if len(cleaned) > max_length:
        raise ValueError(f"URL length {len(cleaned)} exceeds maximum allowed {max_length}")
    return cleaned


def _risk_band(probability: float, threshold: float) -> str:
    """Transparent display band derived from probability and active threshold."""
    if probability >= max(threshold, 0.80):
        return "high"
    if probability >= threshold:
        return "medium"
    if probability >= 0.5 * threshold:
        return "low"
    return "minimal"


def _compute_bias_warnings(
    raw_url: str,
    feature_mode: str,
    feature_values: dict[str, float],
) -> list[str]:
    """Attach honest caveats when a URL falls into a known PhiUSIIL blind spot."""
    warnings: list[str] = []
    if feature_mode == "full":
        warnings.append(
            "Model 'full' relies heavily on PhiUSIIL's https://www. collection shortcut; prefer 'stripped' for fairer scoring."
        )
    if feature_mode != "host_only":
        if feature_values.get("path_length", 0.0) > 0.0 or feature_values.get("query_length", 0.0) > 0.0:
            warnings.append(
                "Training-data bias: 100% of legitimate PhiUSIIL training URLs are bare homepages (no path/query), so legitimate deep links may be over-flagged."
            )
    if feature_values.get("subdomain_count", 0.0) > 0.0 and not raw_url.lower().lstrip().startswith(("http://www.", "https://www.", "www.")):
        warnings.append(
            "Training-data bias: non-www legitimate subdomains showed elevated false-positive rates in evaluation (~59% in stripped mode)."
        )
    return warnings


def _resolve_bundle_dir(artifacts_root: Path, model_name: str, feature_mode: str) -> Path:
    if model_name not in VALID_MODELS:
        raise ValueError(f"Unknown model '{model_name}'. Expected one of {VALID_MODELS}")
    if feature_mode not in VALID_MODES:
        raise ValueError(f"Unknown feature_mode '{feature_mode}'. Expected one of {VALID_MODES}")
    if model_name == "pytorch_mlp":
        return artifacts_root / "neural_network" / feature_mode
    return artifacts_root / "baselines" / feature_mode / model_name


def _verify_schema(
    metadata: dict[str, Any],
    model_name: str,
    feature_mode: str,
    checkpoint: dict[str, Any] | None = None,
) -> list[str]:
    """Verify artifact metadata and optional PyTorch checkpoint match live extractor schema."""
    spec = get_feature_mode_spec(feature_mode)
    expected_names = list(spec.feature_names)

    meta_ver = metadata.get("feature_schema_version")
    if meta_ver != FEATURE_SCHEMA_VERSION:
        raise ValueError(
            f"Feature schema version mismatch: artifact has '{meta_ver}', code expects '{FEATURE_SCHEMA_VERSION}'"
        )
    meta_names = metadata.get("feature_names")
    if meta_names != expected_names:
        raise ValueError(
            f"Feature names/order mismatch for ({model_name}, {feature_mode}): artifact does not match extractor schema"
        )
    if bool(metadata.get("include_scheme_and_www")) != spec.include_scheme_and_www:
        raise ValueError(
            f"include_scheme_and_www flag mismatch for ({model_name}, {feature_mode})"
        )

    if checkpoint is not None:
        if checkpoint.get("feature_schema_version") != FEATURE_SCHEMA_VERSION:
            raise ValueError("PyTorch checkpoint feature_schema_version mismatch")
        if checkpoint.get("feature_names") != expected_names:
            raise ValueError("PyTorch checkpoint feature_names/order mismatch")
        if int(checkpoint.get("input_dim", -1)) != len(expected_names):
            raise ValueError("PyTorch checkpoint input_dim does not match feature count")

    return expected_names


class PhishingPredictor:
    """Self-contained offline predictor supporting all 4 trained model families."""

    def __init__(
        self,
        *,
        model_name: str,
        feature_mode: str,
        model: Any,
        metadata: dict[str, Any],
        feature_names: list[str],
        include_scheme_and_www: bool,
        scaler: Any | None = None,
        device: torch.device | None = None,
        max_url_length: int = DEFAULT_MAX_URL_LENGTH,
        max_batch_size: int = DEFAULT_MAX_BATCH_SIZE,
    ) -> None:
        self.model_name = model_name
        self.feature_mode = feature_mode
        self.model = model
        self.metadata = metadata
        self.feature_names = list(feature_names)
        self.include_scheme_and_www = bool(include_scheme_and_www)
        self.scaler = scaler
        self.device = device if device is not None else torch.device("cpu")
        self.max_url_length = int(max_url_length)
        self.max_batch_size = int(max_batch_size)
        self.default_threshold = float(metadata["selected_threshold"])

    @classmethod
    def from_artifacts(
        cls,
        model_name: str | None = None,
        feature_mode: str | None = None,
        artifacts_dir: str | Path | None = None,
        device: str = "cpu",
        config_path: str | Path | None = None,
    ) -> "PhishingPredictor":
        """Load a validated model bundle from disk."""
        cfg = load_config(config_path)
        inf_cfg = cfg.get("inference", {})
        chosen_model = model_name or inf_cfg.get("default_model", "pytorch_mlp")
        chosen_mode = feature_mode or inf_cfg.get("default_mode", "stripped")
        artifacts_root = (
            Path(artifacts_dir).resolve()
            if artifacts_dir is not None
            else resolve_path(cfg["paths"]["artifacts_dir"])
        )
        bundle_dir = _resolve_bundle_dir(artifacts_root, chosen_model, chosen_mode)
        meta_path = bundle_dir / "metadata.json"
        if not meta_path.is_file():
            raise FileNotFoundError(
                f"Model metadata not found at {meta_path}. Train Phase 3/4 artifacts first."
            )
        metadata = json.loads(meta_path.read_text(encoding="utf-8"))
        spec = get_feature_mode_spec(chosen_mode)

        if chosen_model == "pytorch_mlp":
            ckpt_path = bundle_dir / metadata["model_file"]
            scaler_path = bundle_dir / metadata["scaler_file"]
            if not ckpt_path.is_file() or not scaler_path.is_file():
                raise FileNotFoundError(f"Missing MLP artifacts in {bundle_dir}")
            torch_dev = resolve_torch_device(device)
            checkpoint = torch.load(ckpt_path, map_location="cpu", weights_only=True)
            feature_names = _verify_schema(metadata, chosen_model, chosen_mode, checkpoint=checkpoint)
            model = PhishingMLP(
                input_dim=int(checkpoint["input_dim"]),
                hidden_dims=tuple(int(h) for h in checkpoint["hidden_dims"]),
            )
            model.load_state_dict(checkpoint["state_dict"])
            model.to(torch_dev)
            model.eval()
            scaler = joblib.load(scaler_path)
            return cls(
                model_name=chosen_model,
                feature_mode=chosen_mode,
                model=model,
                metadata=metadata,
                feature_names=feature_names,
                include_scheme_and_www=spec.include_scheme_and_www,
                scaler=scaler,
                device=torch_dev,
                max_url_length=int(inf_cfg.get("max_url_length", DEFAULT_MAX_URL_LENGTH)),
                max_batch_size=int(inf_cfg.get("max_batch_size", DEFAULT_MAX_BATCH_SIZE)),
            )

        feature_names = _verify_schema(metadata, chosen_model, chosen_mode)
        model_path = bundle_dir / metadata["model_file"]
        if not model_path.is_file():
            raise FileNotFoundError(f"Model file not found at {model_path}")
        model = joblib.load(model_path)
        if chosen_model == "xgboost":
            # Force clean CPU prediction to avoid mismatched-device warnings on numpy inputs.
            model.set_params(device="cpu")
        return cls(
            model_name=chosen_model,
            feature_mode=chosen_mode,
            model=model,
            metadata=metadata,
            feature_names=feature_names,
            include_scheme_and_www=spec.include_scheme_and_www,
            scaler=None,
            device=torch.device("cpu"),
            max_url_length=int(inf_cfg.get("max_url_length", DEFAULT_MAX_URL_LENGTH)),
            max_batch_size=int(inf_cfg.get("max_batch_size", DEFAULT_MAX_BATCH_SIZE)),
        )

    def _extract_matrix(self, cleaned_urls: list[str]) -> np.ndarray:
        """Extract exact ordered feature matrix matching artifact schema."""
        df = extract_url_features_batch(
            cleaned_urls,
            include_scheme_and_www=self.include_scheme_and_www,
        )
        return df[self.feature_names].to_numpy(dtype=np.float64)

    def _predict_scores_and_explanations(
        self,
        X_raw: np.ndarray,
        top_k: int,
    ) -> tuple[np.ndarray, list[float | None], list[dict[str, Any]]]:
        """Return (probabilities, logits_or_none, explanation_dicts) for a batch."""
        n_rows = int(X_raw.shape[0])
        k = max(0, min(int(top_k), len(self.feature_names)))

        if self.model_name == "pytorch_mlp":
            assert self.scaler is not None
            X_sc = self.scaler.transform(X_raw).astype(np.float32)
            x_t = torch.from_numpy(X_sc).to(self.device)
            x_t.requires_grad_(True)
            self.model.eval()
            with torch.enable_grad():
                logits_t = self.model(x_t)
                grads_t = torch.autograd.grad(
                    outputs=logits_t.sum(),
                    inputs=x_t,
                    create_graph=False,
                    retain_graph=False,
                )[0]
            logits_np = logits_t.detach().cpu().numpy().astype(np.float64)
            probs = (1.0 / (1.0 + np.exp(-np.clip(logits_np, -80.0, 80.0)))).astype(np.float64)
            contribs = (grads_t.detach().cpu().numpy() * X_sc).astype(np.float64)

            explanations: list[dict[str, Any]] = []
            for i in range(n_rows):
                explanations.append(
                    self._format_additive_explanation(
                        row_raw=X_raw[i],
                        row_contrib=contribs[i],
                        top_k=k,
                        method="gradient_x_standardized_input",
                        note="First-order local sensitivity (d logit / d x_scaled) * x_scaled relative to the training mean. Positive values push toward phishing.",
                    )
                )
            return probs, [round(float(v), 6) for v in logits_np], explanations

        if self.model_name == "logistic_regression":
            scaler = self.model.named_steps["scaler"]
            clf = self.model.named_steps["clf"]
            X_sc = scaler.transform(X_raw)
            logits_np = self.model.decision_function(X_raw).astype(np.float64)
            probs = self.model.predict_proba(X_raw)[:, 1].astype(np.float64)
            coefs = clf.coef_.ravel().astype(np.float64)
            contribs = X_sc * coefs[None, :]

            explanations = []
            for i in range(n_rows):
                explanations.append(
                    self._format_additive_explanation(
                        row_raw=X_raw[i],
                        row_contrib=contribs[i],
                        top_k=k,
                        method="coef_x_standardized_input",
                        note="Exact linear contribution coef_i * x_scaled_i in log-odds space (plus intercept = logit). Positive values push toward phishing.",
                        base_value=float(clf.intercept_.ravel()[0]),
                    )
                )
            return probs, [round(float(v), 6) for v in logits_np], explanations

        if self.model_name == "xgboost":
            probs = self.model.predict_proba(X_raw)[:, 1].astype(np.float64)
            booster = self.model.get_booster()
            dmat = xgb.DMatrix(X_raw.astype(np.float32))
            shap_mat = booster.predict(dmat, pred_contribs=True).astype(np.float64)
            contribs = shap_mat[:, :-1]
            biases = shap_mat[:, -1]
            margins = shap_mat.sum(axis=1)

            explanations = []
            for i in range(n_rows):
                explanations.append(
                    self._format_additive_explanation(
                        row_raw=X_raw[i],
                        row_contrib=contribs[i],
                        top_k=k,
                        method="xgboost_treeshap",
                        note="Exact native XGBoost TreeSHAP contributions in log-odds space (sum of contributions + base_value = margin). Positive values push toward phishing.",
                        base_value=float(biases[i]),
                    )
                )
            return probs, [round(float(v), 6) for v in margins], explanations

        # random_forest: honest global-importance context without inventing local Shapley values.
        probs = self.model.predict_proba(X_raw)[:, 1].astype(np.float64)
        global_imp = self.metadata.get("native_feature_importance", [])
        top_global = global_imp[:k]
        name_to_idx = {name: i for i, name in enumerate(self.feature_names)}
        explanations = []
        for i in range(n_rows):
            items = [
                {
                    "feature": rec["feature"],
                    "value": round(float(X_raw[i, name_to_idx[rec["feature"]]]), 6),
                    "contribution": None,
                    "global_importance": rec["importance"],
                    "direction": "global_context_only",
                }
                for rec in top_global
                if rec["feature"] in name_to_idx
            ]
            explanations.append(
                {
                    "method": "global_importance_context",
                    "base_value": None,
                    "note": "Random Forest returns exact URL feature values alongside global Gini importance; exact per-URL additive attributions are available on pytorch_mlp, xgboost, and logistic_regression.",
                    "top_contributors": items,
                }
            )
        return probs, [None] * n_rows, explanations

    def _format_additive_explanation(
        self,
        row_raw: np.ndarray,
        row_contrib: np.ndarray,
        top_k: int,
        method: str,
        note: str,
        base_value: float | None = None,
    ) -> dict[str, Any]:
        order = np.argsort(np.abs(row_contrib))[::-1][:top_k]
        items: list[dict[str, Any]] = []
        for idx in order:
            c = float(row_contrib[idx])
            items.append(
                {
                    "feature": self.feature_names[int(idx)],
                    "value": round(float(row_raw[int(idx)]), 6),
                    "contribution": round(c, 6),
                    "direction": "towards_phishing" if c > 0 else ("towards_legitimate" if c < 0 else "neutral"),
                }
            )
        return {
            "method": method,
            "base_value": round(base_value, 6) if base_value is not None else None,
            "note": note,
            "top_contributors": items,
        }

    def predict_batch(
        self,
        urls: Iterable[str],
        top_k: int = 8,
        threshold: float | None = None,
    ) -> list[dict[str, Any]]:
        """Score and explain a batch of URLs offline with exact parity to predict_one."""
        url_list = list(urls)
        if not url_list:
            raise ValueError("Batch must contain at least one URL")
        if len(url_list) > self.max_batch_size:
            raise ValueError(
                f"Batch size {len(url_list)} exceeds maximum allowed {self.max_batch_size}"
            )
        cleaned = [validate_url_input(u, max_length=self.max_url_length) for u in url_list]
        thr = self.default_threshold if threshold is None else float(threshold)
        if not (0.0 <= thr <= 1.0):
            raise ValueError(f"threshold must be in [0, 1], got {thr}")

        t0 = time.perf_counter()
        X_raw = self._extract_matrix(cleaned)
        probs, logits, explanations = self._predict_scores_and_explanations(X_raw, top_k=top_k)
        total_ms = (time.perf_counter() - t0) * 1000.0
        per_item_ms = round(total_ms / len(cleaned), 3)

        results: list[dict[str, Any]] = []
        for i, url_str in enumerate(cleaned):
            prob = float(np.clip(probs[i], 0.0, 1.0))
            is_phish = bool(prob >= thr)
            feat_map = {name: round(float(X_raw[i, j]), 6) for j, name in enumerate(self.feature_names)}
            results.append(
                {
                    "url": url_str,
                    "is_phishing": is_phish,
                    "label": "phishing" if is_phish else "legitimate",
                    "probability": round(prob, 6),
                    "logit": logits[i],
                    "threshold_used": round(thr, 6),
                    "risk_band": _risk_band(prob, thr),
                    "model_name": self.model_name,
                    "feature_mode": self.feature_mode,
                    "feature_schema_version": FEATURE_SCHEMA_VERSION,
                    "inference_ms": per_item_ms,
                    "warnings": _compute_bias_warnings(url_str, self.feature_mode, feat_map),
                    "explanation": explanations[i],
                }
            )
        return results

    def predict_one(
        self,
        url: str,
        top_k: int = 8,
        threshold: float | None = None,
    ) -> dict[str, Any]:
        """Score and explain a single URL string offline."""
        return self.predict_batch([url], top_k=top_k, threshold=threshold)[0]

    def get_model_info(self) -> dict[str, Any]:
        """Return safe model metadata for API /model-info."""
        info = {
            "model_name": self.model_name,
            "model_family": self.metadata.get("model_family"),
            "feature_mode": self.feature_mode,
            "feature_mode_description": self.metadata.get("feature_mode_description"),
            "include_scheme_and_www": self.include_scheme_and_www,
            "feature_schema_version": FEATURE_SCHEMA_VERSION,
            "n_features": len(self.feature_names),
            "feature_names": self.feature_names,
            "selected_threshold": self.default_threshold,
            "selected_threshold_strategy": self.metadata.get("selected_threshold_strategy"),
            "alt_threshold_fpr_le_1pct": self.metadata.get("alt_threshold_fpr_le_1pct"),
            "device": str(self.device),
            "model_size_bytes": self.metadata.get("model_size_bytes"),
            "offline_only": True,
        }
        if "param_summary" in self.metadata:
            info["total_params"] = self.metadata["param_summary"]["total_params"]
            info["trainable_params"] = self.metadata["param_summary"]["trainable_params"]
            info["best_epoch"] = self.metadata.get("best_epoch")
            info["epochs_run"] = self.metadata.get("epochs_run")
        return info

    def get_metrics(self) -> dict[str, Any]:
        """Return validation and test evaluation metrics for API /metrics."""
        return {
            "model_name": self.model_name,
            "feature_mode": self.feature_mode,
            "selected_threshold": self.default_threshold,
            "alt_threshold_fpr_le_1pct": self.metadata.get("alt_threshold_fpr_le_1pct"),
            "val_metrics_05": self.metadata.get("val_metrics_05"),
            "val_metrics_val_f1_threshold": self.metadata.get("val_metrics_val_f1_threshold"),
            "val_metrics_fpr_le_1pct": self.metadata.get("val_metrics_fpr_le_1pct"),
            "test_metrics_05": self.metadata.get("test_metrics_05"),
            "test_metrics_val_f1_threshold": self.metadata.get("test_metrics_val_f1_threshold"),
            "test_metrics_fpr_le_1pct": self.metadata.get("test_metrics_fpr_le_1pct"),
        }

    def get_feature_importance(self) -> dict[str, Any]:
        """Return saved feature importances for API /feature-importance."""
        return {
            "model_name": self.model_name,
            "feature_mode": self.feature_mode,
            "val_permutation_importance_top15": self.metadata.get("val_permutation_importance_top15", []),
            "native_feature_importance": self.metadata.get("native_feature_importance", []),
        }


def load_all_model_comparison(artifacts_dir: str | Path | None = None) -> dict[str, Any]:
    """Load concise 4-model comparison table across modes from saved Phase 3/4 JSONs."""
    cfg = load_config()
    root = (
        Path(artifacts_dir).resolve()
        if artifacts_dir is not None
        else resolve_path(cfg["paths"]["artifacts_dir"])
    )
    rows: list[dict[str, Any]] = []
    b_path = root / "baselines" / "phase3_results.json"
    n_path = root / "neural_network" / "phase4_results.json"

    if b_path.is_file():
        b = json.loads(b_path.read_text(encoding="utf-8"))
        for mode, models_map in b.get("experiments", {}).items():
            for mname, meta in models_map.items():
                rows.append(
                    {
                        "feature_mode": mode,
                        "model_name": mname,
                        "n_features": len(meta["feature_names"]),
                        "selected_threshold": meta["selected_threshold"],
                        "val_pr_auc": meta["val_metrics_val_f1_threshold"]["pr_auc"],
                        "val_f1": meta["val_metrics_val_f1_threshold"]["f1"],
                        "test_pr_auc": meta["test_metrics_val_f1_threshold"]["pr_auc"],
                        "test_roc_auc": meta["test_metrics_val_f1_threshold"]["roc_auc"],
                        "test_f1": meta["test_metrics_val_f1_threshold"]["f1"],
                        "test_fpr": meta["test_metrics_val_f1_threshold"]["fpr"],
                        "test_fnr": meta["test_metrics_val_f1_threshold"]["fnr"],
                        "model_size_bytes": meta["model_size_bytes"],
                    }
                )
    if n_path.is_file():
        n = json.loads(n_path.read_text(encoding="utf-8"))
        for mode, meta in n.get("experiments", {}).items():
            rows.append(
                {
                    "feature_mode": mode,
                    "model_name": "pytorch_mlp",
                    "n_features": len(meta["feature_names"]),
                    "selected_threshold": meta["selected_threshold"],
                    "val_pr_auc": meta["val_metrics_val_f1_threshold"]["pr_auc"],
                    "val_f1": meta["val_metrics_val_f1_threshold"]["f1"],
                    "test_pr_auc": meta["test_metrics_val_f1_threshold"]["pr_auc"],
                    "test_roc_auc": meta["test_metrics_val_f1_threshold"]["roc_auc"],
                    "test_f1": meta["test_metrics_val_f1_threshold"]["f1"],
                    "test_fpr": meta["test_metrics_val_f1_threshold"]["fpr"],
                    "test_fnr": meta["test_metrics_val_f1_threshold"]["fnr"],
                    "model_size_bytes": meta["model_size_bytes"],
                }
            )
    return {"comparison": rows}
