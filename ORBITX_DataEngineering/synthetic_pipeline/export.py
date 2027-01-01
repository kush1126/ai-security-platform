"""Model-ready dataset exporter supporting CSV, JSON, and Parquet formats.

Exports clean, correlated, labeled outputs for Kush's AI/ML component under
`data/synthetic/model_ready/<run_id>/` without modifying Kush's model code or
inventing model-specific input requirements.
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from preprocessing.common import atomic_write_parquet  # noqa: E402
from synthetic_pipeline.config import MODEL_READY_SYNTHETIC_DIR  # noqa: E402


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def export_model_ready_outputs(
    correlated_run_dir: Path,
    model_ready_root: Path = MODEL_READY_SYNTHETIC_DIR,
    include_json_windows: bool = True,
) -> dict[str, Any]:
    """Export correlated windows and incident summaries in CSV, JSON, and Parquet."""
    run_id = correlated_run_dir.name
    out_dir = Path(model_ready_root) / run_id
    out_dir.mkdir(parents=True, exist_ok=True)

    windows_df = pd.read_parquet(correlated_run_dir / "correlated_windows.parquet")
    with (correlated_run_dir / "incidents.json").open("r", encoding="utf-8") as f:
        incidents = json.load(f)

    # 1. Correlated telemetry windows (Parquet, CSV, and optional JSON)
    win_parquet = out_dir / "correlated_windows.parquet"
    win_csv = out_dir / "correlated_windows.csv"
    atomic_write_parquet(windows_df, win_parquet, compression="zstd")

    win_export_df = windows_df.copy()
    win_export_df["timestamp_second_utc"] = win_export_df["timestamp_second_utc"].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    win_export_df.to_csv(win_csv, index=False)

    exported_files: dict[str, str] = {
        "correlated_windows_parquet": str(win_parquet),
        "correlated_windows_csv": str(win_csv),
    }
    if include_json_windows:
        win_json = out_dir / "correlated_windows.json"
        records = win_export_df.astype(object).where(pd.notna(win_export_df), None).to_dict(orient="records")
        with win_json.open("w", encoding="utf-8") as f:
            json.dump(records, f, indent=2)
        exported_files["correlated_windows_json"] = str(win_json)

    # 2. Incident records (full nested JSON + flattened CSV/Parquet summary table)
    inc_json = out_dir / "incidents.json"
    with inc_json.open("w", encoding="utf-8") as f:
        json.dump(incidents, f, indent=2)

    flat_rows = [
        {
            "incident_id": r["incident_id"],
            "scenario_id": r["scenario_id"],
            "scenario_name": r["scenario_name"],
            "affected_service": r["affected_service"],
            "incident_start_time": r["incident_start_time"],
            "incident_end_time": r["incident_end_time"],
            "expected_incident_category": r["expected_incident_category"],
            "ground_truth_label": r["ground_truth_label"],
            "label_source": r["label_source"],
            "total_incident_logs": r["correlation_summary"]["total_incident_logs"],
            "total_incident_metrics": r["correlation_summary"]["total_incident_metrics"],
            "total_incident_traces": r["correlation_summary"]["total_incident_traces"],
            "exact_log_trace_matches": r["correlation_summary"]["exact_log_trace_matches"],
            "unexpected_service_edges_observed": r["correlation_summary"]["unexpected_service_edges_observed"],
            "services_observed_count": len(r["correlation_summary"]["services_observed_in_incident"]),
            "services_observed": ";".join(r["correlation_summary"]["services_observed_in_incident"]),
        }
        for r in incidents
    ]
    inc_df = pd.DataFrame(flat_rows)
    inc_csv = out_dir / "incidents.csv"
    inc_parquet = out_dir / "incidents.parquet"
    inc_df.to_csv(inc_csv, index=False)
    atomic_write_parquet(inc_df, inc_parquet, compression="zstd")

    exported_files.update({
        "incidents_json": str(inc_json),
        "incidents_csv": str(inc_csv),
        "incidents_parquet": str(inc_parquet),
    })

    # 3. Manifest with schemas, label distribution, and checksums
    label_dist = {str(k): int(v) for k, v in windows_df["ground_truth_label"].value_counts().sort_index().items()}
    checksums = {name: _sha256(Path(path)) for name, path in exported_files.items()}

    manifest = {
        "run_id": run_id,
        "exported_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_type": "controlled_synthetic_simulation",
        "formats": ["parquet", "csv", "json"] if include_json_windows else ["parquet", "csv"],
        "row_counts": {
            "correlated_windows": int(len(windows_df)),
            "incidents": int(len(incidents)),
        },
        "window_columns": list(windows_df.columns),
        "incident_summary_columns": list(inc_df.columns),
        "ground_truth_label_distribution": label_dist,
        "files": exported_files,
        "checksums_sha256": checksums,
        "consumption_note": (
            "Independent dataset produced for AI/ML evaluation alongside RCAEval RE2 (`data/final/`). "
            "No existing AI/ML model code was modified and no model-specific tensor format was assumed."
        ),
    }
    manifest_path = out_dir / "dataset_manifest.json"
    with manifest_path.open("w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    return manifest
