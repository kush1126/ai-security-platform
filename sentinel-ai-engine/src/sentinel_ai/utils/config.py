"""Configuration loading and path resolution helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

# src/sentinel_ai/utils/config.py -> parents[3] == sentinel-ai-engine/
PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "configs" / "default.yaml"


def load_config(config_path: str | Path | None = None) -> dict[str, Any]:
    """Load a YAML configuration file and validate it is a mapping."""
    path = Path(config_path) if config_path is not None else DEFAULT_CONFIG_PATH
    if not path.is_file():
        raise FileNotFoundError(f"Configuration file not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"Expected YAML mapping in {path}, got {type(data).__name__}")
    return data


def resolve_path(raw_path: str | Path, base_dir: Path = PROJECT_ROOT) -> Path:
    """Resolve absolute paths unchanged and relative paths against base_dir."""
    path = Path(raw_path)
    return path if path.is_absolute() else (base_dir / path).resolve()
