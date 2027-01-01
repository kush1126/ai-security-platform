"""Reusable Python data loader for ORBIT-X backend & ML consumers (Docker-ready)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd

try:
    from .data_config import DataPaths, get_data_paths
except ImportError:  # pragma: no cover - direct script execution support
    from data_config import DataPaths, get_data_paths


class OrbitXDataLoader:
    """Read-only loader for ORBIT-X manifests, telemetry Parquet, incidents, and dependency graph."""

    def __init__(self, data_dir: str | Path | None = None) -> None:
        self.paths: DataPaths = get_data_paths(data_dir)

    def _require(self, path: Path) -> Path:
        if not path.exists():
            raise FileNotFoundError(
                f"Expected ORBIT-X dataset file not found: {path}. "
                f"Check ORBITX_DATA_DIR (currently '{self.paths.base_dir}')."
            )
        return path

    def load_manifest(self) -> pd.DataFrame:
        return pd.read_csv(self._require(self.paths.manifest_csv))

    def list_available_cases(self) -> list[str]:
        return sorted(self.load_manifest()["case_id"].astype(str).tolist())

    def load_logs(self, case_id: str, columns: list[str] | None = None) -> pd.DataFrame:
        return pd.read_parquet(
            self._require(self.paths.processed_logs_dir / f"{case_id}.parquet"),
            columns=columns,
        )

    def load_metrics_wide(self, case_id: str, columns: list[str] | None = None) -> pd.DataFrame:
        return pd.read_parquet(
            self._require(self.paths.processed_metrics_wide_dir / f"{case_id}.parquet"),
            columns=columns,
        )

    def load_metrics_long(self, case_id: str, columns: list[str] | None = None) -> pd.DataFrame:
        return pd.read_parquet(
            self._require(self.paths.processed_metrics_long_dir / f"{case_id}.parquet"),
            columns=columns,
        )

    def load_traces(self, case_id: str, columns: list[str] | None = None) -> pd.DataFrame:
        return pd.read_parquet(
            self._require(self.paths.processed_traces_dir / f"{case_id}.parquet"),
            columns=columns,
        )

    def load_correlated_windows(self, case_id: str, columns: list[str] | None = None) -> pd.DataFrame:
        return pd.read_parquet(
            self._require(self.paths.correlated_windows_dir / f"{case_id}.parquet"),
            columns=columns,
        )

    def load_incidents_parquet(self) -> pd.DataFrame:
        return pd.read_parquet(self._require(self.paths.incidents_parquet))

    def load_incidents_json(self) -> list[dict[str, Any]]:
        with self._require(self.paths.incidents_json).open("r", encoding="utf-8") as f:
            return json.load(f)

    def load_dependency_graph(self) -> dict[str, Any]:
        with self._require(self.paths.dependency_graph_json).open("r", encoding="utf-8") as f:
            return json.load(f)

    def load_service_reference(self) -> pd.DataFrame:
        return pd.read_csv(self._require(self.paths.service_reference_csv))

    def load_split_assignments(self) -> pd.DataFrame:
        return pd.read_csv(self._require(self.paths.split_assignments_csv))

    def load_final_split(self, category: str, split: str) -> pd.DataFrame:
        """Load train/val/test Parquet for `normal_operations`, `anomalies`, or `root_causes`."""
        if split not in {"train", "val", "test"}:
            raise ValueError(f"split must be train, val, or test; got '{split}'")
        file_map = {
            "normal_operations": self.paths.final_dir / "normal_operations" / f"service_windows_normal_{split}.parquet",
            "anomalies": self.paths.final_dir / "anomalies" / f"service_windows_anomaly_{split}.parquet",
            "root_causes": self.paths.final_dir / "root_causes" / f"incidents_{split}.parquet",
        }
        if category not in file_map:
            raise ValueError(f"Unsupported category '{category}'. Choose from {list(file_map)}")
        return pd.read_parquet(self._require(file_map[category]))

    def health_check(self) -> dict[str, Any]:
        """Return availability status of all standard ORBIT-X dataset artifacts."""
        return {
            "base_dir": str(self.paths.base_dir),
            "manifest_exists": self.paths.manifest_csv.exists(),
            "processed_logs_count": len(list(self.paths.processed_logs_dir.glob("*.parquet"))) if self.paths.processed_logs_dir.exists() else 0,
            "processed_metrics_wide_count": len(list(self.paths.processed_metrics_wide_dir.glob("*.parquet"))) if self.paths.processed_metrics_wide_dir.exists() else 0,
            "processed_metrics_long_count": len(list(self.paths.processed_metrics_long_dir.glob("*.parquet"))) if self.paths.processed_metrics_long_dir.exists() else 0,
            "processed_traces_count": len(list(self.paths.processed_traces_dir.glob("*.parquet"))) if self.paths.processed_traces_dir.exists() else 0,
            "correlated_windows_count": len(list(self.paths.correlated_windows_dir.glob("*.parquet"))) if self.paths.correlated_windows_dir.exists() else 0,
            "incidents_json_exists": self.paths.incidents_json.exists(),
            "incidents_parquet_exists": self.paths.incidents_parquet.exists(),
            "dependency_graph_json_exists": self.paths.dependency_graph_json.exists(),
            "split_assignments_exists": self.paths.split_assignments_csv.exists(),
        }


if __name__ == "__main__":
    loader = OrbitXDataLoader()
    print(json.dumps(loader.health_check(), indent=2))
