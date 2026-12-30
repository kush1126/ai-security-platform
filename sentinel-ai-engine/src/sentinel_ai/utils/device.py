"""Compute device selection and deterministic seeding utilities."""

from __future__ import annotations

import random

import numpy as np
import torch


def resolve_torch_device(preference: str = "auto") -> torch.device:
    """Resolve 'auto', 'cuda', or 'cpu' into a usable torch.device."""
    pref = preference.strip().lower()
    if pref == "cpu":
        return torch.device("cpu")
    if pref == "cuda":
        if not torch.cuda.is_available():
            raise RuntimeError("CUDA requested but torch.cuda.is_available() is False")
        return torch.device("cuda:0")
    if pref == "auto":
        return torch.device("cuda:0" if torch.cuda.is_available() else "cpu")
    raise ValueError(f"Unknown device preference '{preference}'. Use 'auto', 'cuda', or 'cpu'.")


def set_global_seed(seed: int = 42) -> None:
    """Set Python, NumPy, and PyTorch random seeds for reproducible training."""
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)
    torch.backends.cudnn.deterministic = True
    torch.backends.cudnn.benchmark = False
