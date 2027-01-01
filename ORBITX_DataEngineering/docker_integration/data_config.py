"""Configurable data directory and path layout for ORBIT-X Docker handoff."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"


@dataclass(frozen=True)
class DataPaths:
    """Predictable directory and file paths inside ORBITX_DATA_DIR."""

    base_dir: Path

    @property
    def manifest_csv(self) -> Path:
        return self.base_dir / "raw" / "re2_collection_manifest.csv"

    @property
    def manifest_json(self) -> Path:
        return self.base_dir / "raw" / "re2_collection_manifest.json"

    @property
    def processed_logs_dir(self) -> Path:
        return self.base_dir / "processed" / "logs"

    @property
    def processed_metrics_wide_dir(self) -> Path:
        return self.base_dir / "processed" / "metrics" / "wide"

    @property
    def processed_metrics_long_dir(self) -> Path:
        return self.base_dir / "processed" / "metrics" / "long"

    @property
    def processed_traces_dir(self) -> Path:
        return self.base_dir / "processed" / "traces"

    @property
    def service_reference_csv(self) -> Path:
        return self.base_dir / "processed" / "service_reference_table.csv"

    @property
    def correlated_windows_dir(self) -> Path:
        return self.base_dir / "correlated" / "service_windows"

    @property
    def correlation_index_parquet(self) -> Path:
        return self.base_dir / "correlated" / "correlation_index.parquet"

    @property
    def incidents_json(self) -> Path:
        return self.base_dir / "incidents" / "incidents.json"

    @property
    def incidents_parquet(self) -> Path:
        return self.base_dir / "incidents" / "incidents.parquet"

    @property
    def dependency_graph_json(self) -> Path:
        return self.base_dir / "dependency_graph" / "service_dependency_graph.json"

    @property
    def dependency_graph_graphml(self) -> Path:
        return self.base_dir / "dependency_graph" / "service_dependency_graph.graphml"

    @property
    def final_dir(self) -> Path:
        return self.base_dir / "final"

    @property
    def split_assignments_csv(self) -> Path:
        return self.final_dir / "split_assignments.csv"


def get_data_paths(data_dir: str | Path | None = None) -> DataPaths:
    """Resolve ORBITX_DATA_DIR from explicit argument, environment variable, or default."""
    if data_dir is not None:
        base = Path(data_dir)
    else:
        env_dir = os.environ.get("ORBITX_DATA_DIR")
        base = Path(env_dir) if env_dir else DEFAULT_DATA_DIR
    return DataPaths(base_dir=base.resolve())
