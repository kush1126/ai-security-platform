"""Unit tests for the PyTorch PhishingMLP architecture, param counting, and trainer."""

from __future__ import annotations

import numpy as np
import torch

from sentinel_ai.models import PhishingMLP, count_parameters, expected_mlp_param_count
from sentinel_ai.training import NNTrainConfig, train_phishing_mlp


def test_mlp_exact_parameter_counts_match_formula() -> None:
    # full=38, stripped=35, host_only=9
    expected_map = {
        38: 15361,  # 38*128+128 + 128*64+64 + 64*32+32 + 32*1+1
        35: 14977,  # 35*128+128 + 128*64+64 + 64*32+32 + 32*1+1
        9: 11649,   #  9*128+128 + 128*64+64 + 64*32+32 + 32*1+1
    }
    for in_dim, expected_total in expected_map.items():
        model = PhishingMLP(input_dim=in_dim)
        summary = count_parameters(model)
        assert expected_mlp_param_count(in_dim) == expected_total
        assert summary["total_params"] == expected_total
        assert summary["trainable_params"] == expected_total
        assert summary["non_trainable_params"] == 0


def test_forward_outputs_raw_logits_and_predict_proba_applies_sigmoid() -> None:
    torch.manual_seed(0)
    model = PhishingMLP(input_dim=4)
    # Push final bias far positive so raw logit clearly exceeds 1.0 (proves no sigmoid in forward).
    with torch.no_grad():
        model.network[-1].bias.fill_(5.0)
    x = np.zeros((10, 4), dtype=np.float32)
    logits = model.predict_logits(x, device="cpu")
    probs = model.predict_proba(x, device="cpu")

    assert logits.shape == (10,)
    assert np.all(logits > 1.5)
    assert probs.shape == (10,)
    assert np.all((probs > 0.8) & (probs <= 1.0))
    assert np.allclose(probs, 1.0 / (1.0 + np.exp(-logits)), atol=1e-6)


def test_train_mlp_learns_nonlinear_xor_and_reloads_identically(tmp_path) -> None:
    rng = np.random.default_rng(42)
    X_tr = rng.normal(size=(400, 2))
    y_tr = ((X_tr[:, 0] > 0) ^ (X_tr[:, 1] > 0)).astype(np.int64)
    X_va = rng.normal(size=(150, 2))
    y_va = ((X_va[:, 0] > 0) ^ (X_va[:, 1] > 0)).astype(np.int64)

    cfg = NNTrainConfig(batch_size=64, learning_rate=1e-2, max_epochs=30, patience=8, seed=42)
    res = train_phishing_mlp(X_tr, y_tr, X_va, y_va, device=torch.device("cpu"), config=cfg)

    assert res.history[-1]["train_loss"] < res.history[0]["train_loss"]
    assert 1 <= res.best_epoch <= len(res.history)

    X_va_sc = res.scaler.transform(X_va).astype(np.float32)
    probs = res.model.predict_proba(X_va_sc, device="cpu")
    acc = float(np.mean((probs >= 0.5).astype(np.int64) == y_va))
    assert acc > 0.85

    ckpt = tmp_path / "model.pt"
    torch.save(res.model.state_dict(), ckpt)
    reloaded = PhishingMLP(input_dim=2)
    reloaded.load_state_dict(torch.load(ckpt, map_location="cpu", weights_only=True))
    assert np.allclose(probs, reloaded.predict_proba(X_va_sc, device="cpu"))
