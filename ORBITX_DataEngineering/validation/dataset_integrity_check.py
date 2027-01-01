"""Dataset integrity, lineage, and schema consistency checks across Phases 2–7."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow.parquet as pq

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from correlation.correlation_utils import CORRELATED_WINDOWS_DIR, CORRELATION_INDEX_PATH  # noqa: E402
from dependency_graph.graph_exporter import GRAPH_DIR  # noqa: E402
from incident_dataset.build_incident_dataset import INCIDENTS_JSON_PATH, INCIDENTS_PARQUET_PATH  # noqa: E402
from incident_dataset.incident_validator import validate_incident_records  # noqa: E402
from preprocessing.common import (  # noqa: E402
    MANIFEST_CSV_PATH,
    PROCESSED_LOGS_DIR,
    PROCESSED_METRICS_LONG_DIR,
    PROCESSED_METRICS_WIDE_DIR,
    PROCESSED_TRACES_DIR,
    PROJECT_ROOT,
)


def _check_parquet_dir(directory: Path) -> dict[str, Any]:
    files = sorted(directory.glob("*.parquet"))
    unreadable: list[str] = []
    schemas: set[tuple[tuple[str, str], ...]] = set()
    total_rows = 0
    total_bytes = 0
    for f in files:
        total_bytes += f.stat().st_size
        try:
            meta = pq.read_metadata(f)
            sc = pq.read_schema(f)
            total_rows += int(meta.num_rows)
            schemas.add(tuple((field.name, str(field.type)) for field in sc))
        except Exception as exc:
            unreadable.append(f"{f.name}:{exc}")
    return {
        "file_count": len(files),
        "total_rows": total_rows,
        "total_bytes": total_bytes,
        "unreadable_count": len(unreadable),
        "unreadable_files": unreadable[:10],
        "unique_schema_count": len(schemas),
    }


def run_integrity_checks() -> dict[str, Any]:
    """Verify raw-to-processed-to-final lineage, Parquet readability, incidents, and graph."""
    errors: list[str] = []
    manifest = pd.read_csv(MANIFEST_CSV_PATH)
    expected_cases = int(len(manifest))

    # 1. Raw-to-processed lineage
    raw_dirs = [p for p in (PROJECT_ROOT / "data" / "raw" / "rcaeval").iterdir() if p.is_dir() and p.name.startswith("re2")]
    logs_chk = _check_parquet_dir(PROCESSED_LOGS_DIR)
    metrics_w_chk = _check_parquet_dir(PROCESSED_METRICS_WIDE_DIR)
    metrics_l_chk = _check_parquet_dir(PROCESSED_METRICS_LONG_DIR)
    traces_chk = _check_parquet_dir(PROCESSED_TRACES_DIR)
    corr_chk = _check_parquet_dir(CORRELATED_WINDOWS_DIR)

    exp_logs = int(manifest["has_logs_file"].sum())
    exp_metrics = int(manifest["has_metrics_file"].sum())
    exp_traces = int(manifest["has_traces_file"].sum())

    if len(raw_dirs) != expected_cases:
        errors.append(f"raw_dir_count_mismatch:{len(raw_dirs)}!={expected_cases}")
    if logs_chk["file_count"] != exp_logs or logs_chk["unreadable_count"] > 0:
        errors.append("processed_logs_lineage_or_readability_fail")
    if metrics_w_chk["file_count"] != exp_metrics or metrics_w_chk["unreadable_count"] > 0:
        errors.append("processed_metrics_wide_fail")
    if metrics_l_chk["file_count"] != exp_metrics or metrics_l_chk["unreadable_count"] > 0:
        errors.append("processed_metrics_long_fail")
    if traces_chk["file_count"] != exp_traces or traces_chk["unreadable_count"] > 0:
        errors.append("processed_traces_fail")
    if corr_chk["file_count"] != expected_cases or corr_chk["unreadable_count"] > 0:
        errors.append("correlated_windows_fail")

    # 2. Correlation index check
    corr_idx = pd.read_parquet(CORRELATION_INDEX_PATH)
    corr_errors = int((corr_idx["status"] == "error").sum())
    if corr_errors > 0 or len(corr_idx) != expected_cases:
        errors.append(f"correlation_index_invalid:rows={len(corr_idx)},errors={corr_errors}")

    # 3. Incidents check + telemetry reference check
    with INCIDENTS_JSON_PATH.open("r", encoding="utf-8") as f:
        incidents = json.load(f)
    inc_val = validate_incident_records(incidents, expected_count=expected_cases)
    if not inc_val["valid"]:
        errors.append("incident_dataset_schema_validation_fail")

    broken_refs = 0
    for inc in incidents:
        proc_refs = inc["source_references"]["processed"]
        for key, rel in proc_refs.items():
            if rel is None:
                continue
            if not (PROJECT_ROOT / rel).exists():
                broken_refs += 1
    if broken_refs > 0:
        errors.append(f"broken_incident_telemetry_refs:{broken_refs}")

    inc_pq_meta = pq.read_metadata(INCIDENTS_PARQUET_PATH)
    if inc_pq_meta.num_rows != expected_cases:
        errors.append("incidents_parquet_row_count_mismatch")

    # 4. Dependency graph integrity check
    graph_json_path = GRAPH_DIR / "service_dependency_graph.json"
    graphml_path = GRAPH_DIR / "service_dependency_graph.graphml"
    graph_ok = graph_json_path.exists() and graphml_path.exists()
    graph_summary: dict[str, Any] = {}
    if graph_ok:
        with graph_json_path.open("r", encoding="utf-8") as f:
            gdata = json.load(f)
        graph_summary = gdata.get("validation", {})
        if not graph_summary.get("valid", False):
            errors.append("dependency_graph_validation_fail")
    else:
        errors.append("missing_dependency_graph_exports")

    # 5. Quick timestamp & duplicate sanity check on root_causes & correlated index
    inc_df = pd.read_parquet(INCIDENTS_PARQUET_PATH)
    invalid_inc_ts = int(inc_df["injection_timestamp_utc"].isna().sum())
    dup_incidents = int(inc_df["incident_id"].duplicated().sum())
    if invalid_inc_ts > 0 or dup_incidents > 0:
        errors.append(f"incident_ts_or_dup_fail:ts={invalid_inc_ts},dup={dup_incidents}")

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "raw_case_dirs": len(raw_dirs),
        "expected_cases": expected_cases,
        "processed_logs": logs_chk,
        "processed_metrics_wide": metrics_w_chk,
        "processed_metrics_long": metrics_l_chk,
        "processed_traces": traces_chk,
        "correlated_windows": corr_chk,
        "incident_validation": inc_val,
        "broken_incident_telemetry_refs": broken_refs,
        "duplicate_incident_ids": dup_incidents,
        "invalid_incident_timestamps": invalid_inc_ts,
        "dependency_graph_validation": graph_summary,
    }
