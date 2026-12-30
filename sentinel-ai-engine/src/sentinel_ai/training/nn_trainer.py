"""Training loop for PhishingMLP with train-only scaling and early stopping."""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
import torch
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.preprocessing import StandardScaler
from torch import nn

from sentinel_ai.models.mlp import (
    DEFAULT_HIDDEN_DIMS,
    PhishingMLP,
    count_parameters,
    expected_mlp_param_count,
)
from sentinel_ai.utils.device import set_global_seed


@dataclass(frozen=True)
class NNTrainConfig:
    hidden_dims: tuple[int, ...] = DEFAULT_HIDDEN_DIMS
    batch_size: int = 1024
    learning_rate: float = 1e-3
    weight_decay: float = 1e-4
    max_epochs: int = 40
    patience: int = 6
    seed: int = 42


@dataclass
class NNTrainResult:
    model: PhishingMLP
    scaler: StandardScaler
    history: list[dict[str, float]]
    best_epoch: int
    best_val_loss: float
    param_summary: dict[str, Any]
    training_seconds: float
    device_used: str
    config: dict[str, Any]


def train_phishing_mlp(
    X_train: np.ndarray,
    y_train: np.ndarray,
    X_val: np.ndarray,
    y_val: np.ndarray,
    device: torch.device,
    config: NNTrainConfig | None = None,
) -> NNTrainResult:
    """Fit StandardScaler on train only, train PhishingMLP with BCEWithLogitsLoss, restore best val checkpoint."""
    cfg = config if config is not None else NNTrainConfig()
    set_global_seed(cfg.seed)

    # Fit preprocessing strictly on training split only.
    scaler = StandardScaler()
    X_tr_sc = scaler.fit_transform(np.asarray(X_train, dtype=np.float64)).astype(np.float32)
    X_va_sc = scaler.transform(np.asarray(X_val, dtype=np.float64)).astype(np.float32)
    y_tr_f = np.asarray(y_train, dtype=np.float32)
    y_va_f = np.asarray(y_val, dtype=np.float32)
    y_va_i = np.asarray(y_val, dtype=np.int64)

    input_dim = int(X_tr_sc.shape[1])
    model = PhishingMLP(input_dim=input_dim, hidden_dims=cfg.hidden_dims).to(device)
    param_summary = count_parameters(model)
    expected = expected_mlp_param_count(input_dim, cfg.hidden_dims)
    if param_summary["total_params"] != expected:
        raise RuntimeError(
            f"Parameter count mismatch: got {param_summary['total_params']}, expected {expected}"
        )

    criterion = nn.BCEWithLogitsLoss()
    optimizer = torch.optim.AdamW(
        model.parameters(),
        lr=cfg.learning_rate,
        weight_decay=cfg.weight_decay,
    )

    # Dataset is ~23 MB in float32, so keeping tensors on device eliminates CPU->GPU copy overhead.
    X_tr_t = torch.from_numpy(X_tr_sc).to(device)
    y_tr_t = torch.from_numpy(y_tr_f).to(device)
    X_va_t = torch.from_numpy(X_va_sc).to(device)
    y_va_t = torch.from_numpy(y_va_f).to(device)

    n_train = int(len(y_tr_f))
    gen = torch.Generator(device="cpu").manual_seed(cfg.seed)

    best_val_loss = float("inf")
    best_epoch = 0
    best_state: dict[str, torch.Tensor] | None = None
    epochs_without_improve = 0
    history: list[dict[str, float]] = []
    has_both_val_classes = np.unique(y_va_i).size == 2

    t_start = time.perf_counter()
    for epoch in range(1, cfg.max_epochs + 1):
        t_ep = time.perf_counter()
        model.train()

        # Deterministic permutation generated on CPU then moved to device for CUDA compatibility.
        perm = torch.randperm(n_train, generator=gen).to(device)
        running_loss_sum = 0.0
        for start in range(0, n_train, cfg.batch_size):
            idx = perm[start : start + cfg.batch_size]
            xb = X_tr_t[idx]
            yb = y_tr_t[idx]

            optimizer.zero_grad(set_to_none=True)
            logits = model(xb)
            loss = criterion(logits, yb)
            loss.backward()
            optimizer.step()
            running_loss_sum += float(loss.item()) * int(yb.numel())

        train_loss = running_loss_sum / max(n_train, 1)

        model.eval()
        with torch.inference_mode():
            val_logits = model(X_va_t)
            val_loss = float(criterion(val_logits, y_va_t).item())
            val_probs = torch.sigmoid(val_logits).detach().cpu().numpy().astype(np.float64)

        val_roc = float(roc_auc_score(y_va_i, val_probs)) if has_both_val_classes else 0.0
        val_pr = float(average_precision_score(y_va_i, val_probs)) if has_both_val_classes else 0.0
        ep_sec = time.perf_counter() - t_ep

        history.append(
            {
                "epoch": epoch,
                "train_loss": round(train_loss, 6),
                "val_loss": round(val_loss, 6),
                "val_roc_auc": round(val_roc, 6),
                "val_pr_auc": round(val_pr, 6),
                "epoch_seconds": round(ep_sec, 4),
            }
        )

        if val_loss < best_val_loss - 1e-6:
            best_val_loss = val_loss
            best_epoch = epoch
            best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
            epochs_without_improve = 0
        else:
            epochs_without_improve += 1
            if epochs_without_improve >= cfg.patience:
                break

    if device.type == "cuda":
        torch.cuda.synchronize(device)
    total_seconds = time.perf_counter() - t_start

    if best_state is None:
        raise RuntimeError("No validation checkpoint captured during training")
    model.load_state_dict({k: v.to(device) for k, v in best_state.items()})
    model.eval()

    return NNTrainResult(
        model=model,
        scaler=scaler,
        history=history,
        best_epoch=best_epoch,
        best_val_loss=best_val_loss,
        param_summary=param_summary,
        training_seconds=total_seconds,
        device_used=str(device),
        config={**asdict(cfg), "hidden_dims": list(cfg.hidden_dims)},
    )
