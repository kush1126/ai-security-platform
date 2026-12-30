"""PyTorch MLP architecture for URL-only phishing detection.

Architecture:
    input_dim -> 128 (ReLU) -> 64 (ReLU) -> 32 (ReLU) -> 1 raw logit

Training uses nn.BCEWithLogitsLoss() directly on the raw logit for numerical
stability. Sigmoid is applied ONLY during inference / evaluation.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import torch
from torch import nn

DEFAULT_HIDDEN_DIMS: tuple[int, ...] = (128, 64, 32)


class PhishingMLP(nn.Module):
    """Feed-forward neural network outputting a single raw logit per URL."""

    def __init__(
        self,
        input_dim: int,
        hidden_dims: tuple[int, ...] = DEFAULT_HIDDEN_DIMS,
    ) -> None:
        super().__init__()
        if input_dim <= 0:
            raise ValueError(f"input_dim must be positive, got {input_dim}")
        if not hidden_dims or any(h <= 0 for h in hidden_dims):
            raise ValueError(f"hidden_dims must contain positive integers, got {hidden_dims}")

        self.input_dim = int(input_dim)
        self.hidden_dims = tuple(int(h) for h in hidden_dims)

        layers: list[nn.Module] = []
        in_features = self.input_dim
        for h_dim in self.hidden_dims:
            layers.append(nn.Linear(in_features, h_dim))
            layers.append(nn.ReLU())
            in_features = h_dim
        layers.append(nn.Linear(in_features, 1))
        self.network = nn.Sequential(*layers)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """Return raw unbounded logits of shape (batch_size,) — NO sigmoid here."""
        return self.network(x).squeeze(-1)

    def predict_logits(
        self,
        X_scaled: np.ndarray,
        device: torch.device | str = "cpu",
        batch_size: int = 8192,
    ) -> np.ndarray:
        """Run batched inference under eval + inference_mode and return raw logits."""
        dev = torch.device(device)
        self.eval()
        X_arr = np.asarray(X_scaled, dtype=np.float32)
        if X_arr.ndim != 2 or X_arr.shape[1] != self.input_dim:
            raise ValueError(
                f"Expected 2D array with {self.input_dim} features, got shape {X_arr.shape}"
            )
        outputs: list[np.ndarray] = []
        with torch.inference_mode():
            for start in range(0, len(X_arr), batch_size):
                batch = torch.from_numpy(X_arr[start : start + batch_size]).to(dev)
                logits = self.forward(batch)
                outputs.append(logits.detach().cpu().numpy())
        return np.concatenate(outputs, axis=0) if outputs else np.empty(0, dtype=np.float32)

    def predict_proba(
        self,
        X_scaled: np.ndarray,
        device: torch.device | str = "cpu",
        batch_size: int = 8192,
    ) -> np.ndarray:
        """Apply sigmoid to raw logits ONLY at inference/evaluation time."""
        logits = self.predict_logits(X_scaled, device=device, batch_size=batch_size)
        probs = torch.sigmoid(torch.from_numpy(logits)).numpy().astype(np.float64)
        return probs


def count_parameters(model: nn.Module) -> dict[str, Any]:
    """Count total, trainable, and per-layer parameters explicitly in code."""
    layers: list[dict[str, Any]] = []
    total = 0
    trainable = 0
    for name, param in model.named_parameters():
        n = int(param.numel())
        is_tr = bool(param.requires_grad)
        total += n
        if is_tr:
            trainable += n
        layers.append(
            {
                "name": name,
                "shape": list(param.shape),
                "num_params": n,
                "trainable": is_tr,
            }
        )
    return {
        "total_params": total,
        "trainable_params": trainable,
        "non_trainable_params": total - trainable,
        "layers": layers,
    }


def expected_mlp_param_count(
    input_dim: int,
    hidden_dims: tuple[int, ...] = DEFAULT_HIDDEN_DIMS,
) -> int:
    """Analytical parameter count: sum(in*out + out) across all Linear layers."""
    dims = (input_dim, *hidden_dims, 1)
    return sum(dims[i] * dims[i + 1] + dims[i + 1] for i in range(len(dims) - 1))
