"""Phase 3: Orchestrate RE2 logs, metrics, and traces preprocessing end-to-end.

Reads the Phase 2 collection manifest, runs each modality preprocessor safely
per case, handles missing files without stopping, validates outputs, saves
reference tables, and generates the four required Markdown reports.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

# Allow running directly as `python preprocessing/run_preprocessing.py`
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from preprocessing.common import (  # noqa: E402
    MANIFEST_CSV_PATH,
    PROCESSED_DIR,
    PROCESSED_LOGS_DIR,
    PROCESSED_METRICS_DIR,
    PROCESSED_METRICS_LONG_DIR,
    PROCESSED_METRICS_WIDE_DIR,
    PROCESSED_TRACES_DIR,
    PROJECT_ROOT,
    QUARANTINE_LOGS_DIR,
    QUARANTINE_METRICS_DIR,
    QUARANTINE_TRACES_DIR,
    REPORTS_DIR,
    SERVICE_ALIAS_MAP,
    ensure_output_dirs,
    format_bytes,
)
from preprocessing.preprocess_logs import preprocess_logs_file  # noqa: E402
from preprocessing.preprocess_metrics import preprocess_metrics_file  # noqa: E402
from preprocessing.preprocess_traces import preprocess_traces_file  # noqa: E402


def _dir_size_bytes(directory: Path) -> int:
    if not directory.exists():
        return 0
    return sum(p.stat().st_size for p in directory.glob("*.parquet") if p.is_file())


def _write_service_reference_table(col_mappings_df: pd.DataFrame) -> Path:
    """Save an evidence-backed service reference table derived from observed telemetry."""
    rows: list[dict[str, Any]] = []
    if len(col_mappings_df) > 0:
        metric_svcs = (
            col_mappings_df[["system", "original_service_name", "service_name", "service_alias_applied"]]
            .drop_duplicates()
            .copy()
        )
        metric_svcs["source_modality"] = "metrics"
        rows.extend(metric_svcs.to_dict(orient="records"))

    for (sys_code, alias), canonical in sorted(SERVICE_ALIAS_MAP.items()):
        rows.append({
            "system": sys_code,
            "original_service_name": alias,
            "service_name": canonical,
            "service_alias_applied": True,
            "source_modality": "traces_alias_rule",
        })

    ref_df = pd.DataFrame(rows).drop_duplicates().sort_values(
        ["system", "service_name", "original_service_name", "source_modality"]
    )
    out_path = PROCESSED_DIR / "service_reference_table.csv"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ref_df.to_csv(out_path, index=False)
    return out_path


def _agg_logs(log_stats: list[dict[str, Any]], missing_cases: list[str]) -> dict[str, Any]:
    return {
        "files_processed": len(log_stats),
        "files_missing_skipped": len(missing_cases),
        "missing_cases": missing_cases,
        "records_read": sum(x["records_read"] for x in log_stats),
        "valid_records": sum(x["valid_records"] for x in log_stats),
        "invalid_records": sum(x["invalid_records"] for x in log_stats),
        "quarantined_records": sum(x["quarantined_records"] for x in log_stats),
        "duplicate_records_preserved": sum(x["duplicate_records"] for x in log_stats),
        "duplicate_groups": sum(x["duplicate_groups"] for x in log_stats),
        "missing_timestamp_raw": sum(x["missing_timestamp_raw"] for x in log_stats),
        "invalid_timestamp": sum(x["invalid_timestamp"] for x in log_stats),
        "missing_service": sum(x["missing_service"] for x in log_stats),
        "missing_message": sum(x["missing_message"] for x in log_stats),
        "blank_message": sum(x["blank_message"] for x in log_stats),
        "missing_log_level_after_parse": sum(x["missing_log_level_after_parse"] for x in log_stats),
        "embedded_timestamp_extracted": sum(x["embedded_timestamp_extracted"] for x in log_stats),
        "service_alias_applied_count": sum(x["service_alias_applied_count"] for x in log_stats),
        "validation_passed_files": sum(1 for x in log_stats if x["validation_passed"]),
        "error_files": sum(1 for x in log_stats if x["status"] == "error"),
        "errors": [
            {"case_id": x["case_id"], "errors": x["errors"]}
            for x in log_stats
            if x["errors"]
        ],
        "output_size_bytes": _dir_size_bytes(PROCESSED_LOGS_DIR),
        "quarantine_size_bytes": _dir_size_bytes(QUARANTINE_LOGS_DIR),
    }


def _agg_metrics(metric_stats: list[dict[str, Any]], missing_cases: list[str]) -> dict[str, Any]:
    return {
        "files_processed": len(metric_stats),
        "files_missing_skipped": len(missing_cases),
        "missing_cases": missing_cases,
        "records_read_rows": sum(x["records_read_rows"] for x in metric_stats),
        "valid_wide_rows": sum(x["valid_wide_rows"] for x in metric_stats),
        "valid_long_measurements": sum(x["valid_long_measurements"] for x in metric_stats),
        "invalid_timestamp_rows": sum(x["invalid_timestamp_rows"] for x in metric_stats),
        "duplicate_timestamp_rows": sum(x["duplicate_timestamp_rows"] for x in metric_stats),
        "duplicate_long_measurements": sum(x["duplicate_long_measurements"] for x in metric_stats),
        "missing_metric_cells": sum(x["missing_metric_cells"] for x in metric_stats),
        "total_metric_cells": sum(x["total_metric_cells"] for x in metric_stats),
        "infinite_metric_cells": sum(x["infinite_metric_cells"] for x in metric_stats),
        "non_numeric_metric_cells": sum(x["non_numeric_metric_cells"] for x in metric_stats),
        "quarantined_records": sum(x["quarantined_records"] for x in metric_stats),
        "column_collisions": sum(x["column_collisions"] for x in metric_stats),
        "wide_validation_passed_files": sum(1 for x in metric_stats if x["wide_validation_passed"]),
        "long_validation_passed_files": sum(1 for x in metric_stats if x["long_validation_passed"]),
        "error_files": sum(1 for x in metric_stats if x["status"] == "error"),
        "errors": [
            {"case_id": x["case_id"], "errors": x["errors"]}
            for x in metric_stats
            if x["errors"]
        ],
        "wide_output_size_bytes": _dir_size_bytes(PROCESSED_METRICS_WIDE_DIR),
        "long_output_size_bytes": _dir_size_bytes(PROCESSED_METRICS_LONG_DIR),
        "quarantine_size_bytes": _dir_size_bytes(QUARANTINE_METRICS_DIR),
    }


def _agg_traces(trace_stats: list[dict[str, Any]], missing_cases: list[str]) -> dict[str, Any]:
    return {
        "files_processed": len(trace_stats),
        "files_missing_skipped": len(missing_cases),
        "missing_cases_count": len(missing_cases),
        "records_read": sum(x["records_read"] for x in trace_stats),
        "valid_records": sum(x["valid_records"] for x in trace_stats),
        "invalid_records": sum(x["invalid_records"] for x in trace_stats),
        "exact_duplicate_spans": sum(x["exact_duplicate_spans"] for x in trace_stats),
        "quarantined_records": sum(x["quarantined_records"] for x in trace_stats),
        "missing_trace_id": sum(x["missing_trace_id"] for x in trace_stats),
        "missing_span_id": sum(x["missing_span_id"] for x in trace_stats),
        "missing_service_name": sum(x["missing_service_name"] for x in trace_stats),
        "invalid_start_timestamp": sum(x["invalid_start_timestamp"] for x in trace_stats),
        "timestamp_fallback_to_ms": sum(x["timestamp_fallback_to_ms"] for x in trace_stats),
        "invalid_duration": sum(x["invalid_duration"] for x in trace_stats),
        "null_method_name": sum(x["null_method_name"] for x in trace_stats),
        "null_status_code": sum(x["null_status_code"] for x in trace_stats),
        "error_status_spans": sum(x["error_status_spans"] for x in trace_stats),
        "unique_traces": sum(x["unique_traces"] for x in trace_stats),
        "root_spans": sum(x["root_spans"] for x in trace_stats),
        "missing_parent_spans": sum(x["missing_parent_spans"] for x in trace_stats),
        "self_parent_spans": sum(x["self_parent_spans"] for x in trace_stats),
        "duplicate_span_ids_after_dedup": sum(x["duplicate_span_ids_after_dedup"] for x in trace_stats),
        "incomplete_traces": sum(x["incomplete_traces"] for x in trace_stats),
        "service_alias_applied_count": sum(x["service_alias_applied_count"] for x in trace_stats),
        "validation_passed_files": sum(1 for x in trace_stats if x["validation_passed"]),
        "error_files": sum(1 for x in trace_stats if x["status"] == "error"),
        "errors": [
            {"case_id": x["case_id"], "errors": x["errors"]}
            for x in trace_stats
            if x["errors"]
        ],
        "output_size_bytes": _dir_size_bytes(PROCESSED_TRACES_DIR),
        "quarantine_size_bytes": _dir_size_bytes(QUARANTINE_TRACES_DIR),
    }


def _by_dataset_table(items: list[dict[str, Any]], keys: list[str]) -> list[str]:
    if not items:
        return ["_No files processed._"]
    df = pd.DataFrame(items)
    header = "| Dataset | Files | " + " | ".join(keys) + " |"
    sep = "|---|---:|" + "|".join(["---:"] * len(keys)) + "|"
    lines = [header, sep]
    for ds, grp in df.groupby("dataset"):
        vals = [f"{int(grp[k].sum()):,}" for k in keys]
        lines.append(f"| {ds} | {len(grp)} | " + " | ".join(vals) + " |")
    return lines


def _write_reports(
    generated_at: str,
    elapsed_s: float,
    log_stats: list[dict[str, Any]],
    metric_stats: list[dict[str, Any]],
    trace_stats: list[dict[str, Any]],
    log_agg: dict[str, Any],
    metric_agg: dict[str, Any],
    trace_agg: dict[str, Any],
    cases_count: int,
) -> None:
    # 1. Logs report
    logs_md = [
        "# Phase 3: Logs Preprocessing Report",
        "",
        f"- **Generated (UTC)**: `{generated_at}`",
        f"- **Output Directory**: `data/processed/logs/` ({format_bytes(log_agg['output_size_bytes'])})",
        f"- **Quarantine Directory**: `data/quarantine/logs/` ({format_bytes(log_agg['quarantine_size_bytes'])})",
        "",
        "## Summary Metrics",
        "",
        "| Metric | Value |",
        "|---|---:|",
        f"| Files processed | {log_agg['files_processed']} |",
        f"| Files missing / skipped | {log_agg['files_missing_skipped']} |",
        f"| Records read | {log_agg['records_read']:,} |",
        f"| Valid records exported | {log_agg['valid_records']:,} |",
        f"| Invalid records | {log_agg['invalid_records']:,} |",
        f"| Quarantined records | {log_agg['quarantined_records']:,} |",
        f"| Exact duplicate rows (preserved & flagged) | {log_agg['duplicate_records_preserved']:,} |",
        f"| Duplicate groups | {log_agg['duplicate_groups']:,} |",
        f"| Missing raw timestamps | {log_agg['missing_timestamp_raw']:,} |",
        f"| Invalid timestamps | {log_agg['invalid_timestamp']:,} |",
        f"| Missing service/container names | {log_agg['missing_service']:,} |",
        f"| Missing (`null`) messages | {log_agg['missing_message']:,} |",
        f"| Blank/whitespace-only messages | {log_agg['blank_message']:,} |",
        f"| Log rows with no explicit log level | {log_agg['missing_log_level_after_parse']:,} |",
        f"| Embedded timestamps extracted | {log_agg['embedded_timestamp_extracted']:,} |",
        f"| Validation passed | {log_agg['validation_passed_files']} / {log_agg['files_processed']} |",
        f"| Processing errors | {log_agg['error_files']} |",
        "",
        "## Breakdown by System",
        "",
        *_by_dataset_table(
            log_stats,
            ["records_read", "valid_records", "quarantined_records", "duplicate_records", "missing_message"],
        ),
        "",
        "## Missing Cases & Handling Notes",
        "",
        f"- **Missing `logs.parquet` files**: `{log_agg['missing_cases']}`",
        "- **Duplicate policy**: Because RCAEval log timestamps are truncated to integer seconds, identical `(timestamp_utc, service_name, message)` rows can represent legitimate repeated requests in the same second. They are **flagged** (`is_exact_duplicate`, `duplicate_group_size`) and **preserved** in `data/processed/logs/`.",
        "- **Missing/blank message policy**: Rows with `null` or whitespace-only `message`, invalid `timestamp`, or missing `container_name` are **quarantined** (never silently dropped) with explicit `quarantine_reason`.",
        "- **Log levels**: Extracted only when genuinely present in the message text (e.g., Spring Boot `INFO`/`WARN`/`ERROR`, Go logfmt `level=...`). Left as `null` when absent (no fabricated levels).",
        "",
    ]
    (REPORTS_DIR / "logs_preprocessing_report.md").write_text("\n".join(logs_md), encoding="utf-8")

    # 2. Metrics report
    miss_pct = (
        100.0 * metric_agg["missing_metric_cells"] / metric_agg["total_metric_cells"]
        if metric_agg["total_metric_cells"] > 0
        else 0.0
    )
    metrics_md = [
        "# Phase 3: Metrics Preprocessing Report",
        "",
        f"- **Generated (UTC)**: `{generated_at}`",
        f"- **Wide Output Directory**: `data/processed/metrics/wide/` ({format_bytes(metric_agg['wide_output_size_bytes'])})",
        f"- **Long Output Directory**: `data/processed/metrics/long/` ({format_bytes(metric_agg['long_output_size_bytes'])})",
        f"- **Quarantine Directory**: `data/quarantine/metrics/` ({format_bytes(metric_agg['quarantine_size_bytes'])})",
        "",
        "## Summary Metrics",
        "",
        "| Metric | Value |",
        "|---|---:|",
        f"| Files processed | {metric_agg['files_processed']} |",
        f"| Files missing / skipped | {metric_agg['files_missing_skipped']} |",
        f"| Rows read (wide) | {metric_agg['records_read_rows']:,} |",
        f"| Valid rows exported (wide) | {metric_agg['valid_wide_rows']:,} |",
        f"| Valid measurements exported (long) | {metric_agg['valid_long_measurements']:,} |",
        f"| Total metric cells | {metric_agg['total_metric_cells']:,} |",
        f"| Missing (`NaN`) unobserved cells (preserved) | {metric_agg['missing_metric_cells']:,} ({miss_pct:.2f}%) |",
        f"| Invalid timestamp rows | {metric_agg['invalid_timestamp_rows']:,} |",
        f"| Infinite (`inf`/`-inf`) cells | {metric_agg['infinite_metric_cells']:,} |",
        f"| Non-numeric cells | {metric_agg['non_numeric_metric_cells']:,} |",
        f"| Quarantined invalid items | {metric_agg['quarantined_records']:,} |",
        f"| Duplicate timestamp rows | {metric_agg['duplicate_timestamp_rows']:,} |",
        f"| Duplicate long measurements | {metric_agg['duplicate_long_measurements']:,} |",
        f"| Column name collisions after normalization | {metric_agg['column_collisions']:,} |",
        f"| Wide validation passed | {metric_agg['wide_validation_passed_files']} / {metric_agg['files_processed']} |",
        f"| Long validation passed | {metric_agg['long_validation_passed_files']} / {metric_agg['files_processed']} |",
        f"| Processing errors | {metric_agg['error_files']} |",
        "",
        "## Breakdown by System",
        "",
        *_by_dataset_table(
            metric_stats,
            ["records_read_rows", "valid_long_measurements", "missing_metric_cells", "infinite_metric_cells", "quarantined_records"],
        ),
        "",
        "## Notes & Policies",
        "",
        "- **Missing values (`NaN`)**: Retained as `null` (`is_missing=True`) because RCAEval records unioned timestamps where unobserved metrics are naturally `null` (no forward-fill or fabrication).",
        "- **Unusual values / spikes**: Intentionally **never removed** because anomalies may represent genuine fault symptoms.",
        "- **Wide & long preservation**: Wide format standardizes columns to `{service_name}__{metric_name}` and the complete reversible mapping is saved in `data/processed/metrics/column_mapping.parquet`.",
        "",
    ]
    (REPORTS_DIR / "metrics_preprocessing_report.md").write_text("\n".join(metrics_md), encoding="utf-8")

    # 3. Traces report
    traces_md = [
        "# Phase 3: Distributed Traces Preprocessing Report",
        "",
        f"- **Generated (UTC)**: `{generated_at}`",
        f"- **Output Directory**: `data/processed/traces/` ({format_bytes(trace_agg['output_size_bytes'])})",
        f"- **Quarantine Directory**: `data/quarantine/traces/` ({format_bytes(trace_agg['quarantine_size_bytes'])})",
        "",
        "## Summary Metrics",
        "",
        "| Metric | Value |",
        "|---|---:|",
        f"| Files processed | {trace_agg['files_processed']} |",
        f"| Files missing / skipped (e.g., RE2-SS) | {trace_agg['files_missing_skipped']} |",
        f"| Records read (spans) | {trace_agg['records_read']:,} |",
        f"| Valid spans exported | {trace_agg['valid_records']:,} |",
        f"| Structurally invalid spans | {trace_agg['invalid_records']:,} |",
        f"| Exact duplicate spans (quarantined copies) | {trace_agg['exact_duplicate_spans']:,} |",
        f"| Quarantined records total | {trace_agg['quarantined_records']:,} |",
        f"| Missing `traceID` | {trace_agg['missing_trace_id']:,} |",
        f"| Missing `spanID` | {trace_agg['missing_span_id']:,} |",
        f"| Missing `serviceName` | {trace_agg['missing_service_name']:,} |",
        f"| Invalid start timestamps | {trace_agg['invalid_start_timestamp']:,} |",
        f"| Timestamp fallback (`startTime` -> `startTimeMillis`) | {trace_agg['timestamp_fallback_to_ms']:,} |",
        f"| Invalid durations (null/negative/non-finite) | {trace_agg['invalid_duration']:,} |",
        f"| Null `methodName` attributes | {trace_agg['null_method_name']:,} |",
        f"| Null `statusCode` attributes | {trace_agg['null_status_code']:,} |",
        f"| Non-zero (`is_error_status=True`) spans | {trace_agg['error_status_spans']:,} |",
        f"| Unique traces | {trace_agg['unique_traces']:,} |",
        f"| Root spans (`parentSpanID` empty/null) | {trace_agg['root_spans']:,} |",
        f"| Orphan spans (missing parent in same case) | {trace_agg['missing_parent_spans']:,} |",
        f"| Self-parent spans | {trace_agg['self_parent_spans']:,} |",
        f"| Incomplete traces (orphan span or no root) | {trace_agg['incomplete_traces']:,} |",
        f"| Duplicate `span_id` remaining after exact dedup | {trace_agg['duplicate_span_ids_after_dedup']:,} |",
        f"| Service aliases applied (`frontendservice` -> `frontend`) | {trace_agg['service_alias_applied_count']:,} |",
        f"| Validation passed | {trace_agg['validation_passed_files']} / {trace_agg['files_processed']} |",
        f"| Processing errors | {trace_agg['error_files']} |",
        "",
        "## Breakdown by System",
        "",
        *_by_dataset_table(
            trace_stats,
            ["records_read", "valid_records", "quarantined_records", "missing_parent_spans", "incomplete_traces"],
        ),
        "",
        "## Notes & Policies",
        "",
        "- **Timestamp normalization**: Uses `startTime` (Unix microseconds) as primary UTC timestamp, falling back to `startTimeMillis` (Unix ms) only when needed. Original `time` (`HH:MM` string) is retained as `time_raw`.",
        "- **Duration**: Preserved as `duration_us_raw` (microseconds, matching Jaeger `startTime` convention) and also provided as `duration_ms`.",
        "- **Missing parent spans & incomplete traces**: Preserved (not deleted) and explicitly flagged via `has_missing_parent` and `is_incomplete_trace`.",
        "- **System-level nulls**: `methodName` and `statusCode` are 100% null in Train Ticket (`RE2-TT`); preserved honestly as `null` (`is_error_status` is `null` when `status_code` is missing).",
        "",
    ]
    (REPORTS_DIR / "traces_preprocessing_report.md").write_text("\n".join(traces_md), encoding="utf-8")

    # 4. Overall summary report
    summary_md = [
        "# Phase 3: RE2 Data Preprocessing Summary",
        "",
        f"- **Generated (UTC)**: `{generated_at}`",
        f"- **Manifest Cases Evaluated**: `{cases_count}`",
        f"- **Total Elapsed Time**: `{elapsed_s:.2f} s`",
        f"- **Raw Data Untouched**: `data/raw/rcaeval/` (strictly read-only)",
        "",
        "## Modality Overview",
        "",
        "| Modality | Files Processed | Missing / Skipped | Input Records | Valid Exported | Quarantined | Validation Passed | Errors | Processed Size |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        f"| **Logs** | {log_agg['files_processed']} | {log_agg['files_missing_skipped']} | {log_agg['records_read']:,} | {log_agg['valid_records']:,} | {log_agg['quarantined_records']:,} | {log_agg['validation_passed_files']}/{log_agg['files_processed']} | {log_agg['error_files']} | {format_bytes(log_agg['output_size_bytes'])} |",
        f"| **Metrics (wide + long)** | {metric_agg['files_processed']} | {metric_agg['files_missing_skipped']} | {metric_agg['records_read_rows']:,} rows ({metric_agg['total_metric_cells']:,} cells) | {metric_agg['valid_wide_rows']:,} wide / {metric_agg['valid_long_measurements']:,} long | {metric_agg['quarantined_records']:,} | {metric_agg['wide_validation_passed_files']}/{metric_agg['files_processed']} (wide), {metric_agg['long_validation_passed_files']}/{metric_agg['files_processed']} (long) | {metric_agg['error_files']} | {format_bytes(metric_agg['wide_output_size_bytes'] + metric_agg['long_output_size_bytes'])} |",
        f"| **Traces** | {trace_agg['files_processed']} | {trace_agg['files_missing_skipped']} | {trace_agg['records_read']:,} | {trace_agg['valid_records']:,} | {trace_agg['quarantined_records']:,} | {trace_agg['validation_passed_files']}/{trace_agg['files_processed']} | {trace_agg['error_files']} | {format_bytes(trace_agg['output_size_bytes'])} |",
        "",
        "## Key Artifacts",
        "",
        "- Processed logs: `data/processed/logs/`",
        "- Processed metrics (wide): `data/processed/metrics/wide/`",
        "- Processed metrics (long): `data/processed/metrics/long/`",
        "- Metric column mapping: `data/processed/metrics/column_mapping.parquet`",
        "- Service reference table: `data/processed/service_reference_table.csv`",
        "- Processed traces: `data/processed/traces/`",
        "- Quarantine storage: `data/quarantine/{logs,metrics,traces}/`",
        "- Detailed stats JSON: `reports/phase3_processing_stats.json`",
        "- Per-modality reports: `reports/logs_preprocessing_report.md`, `reports/metrics_preprocessing_report.md`, `reports/traces_preprocessing_report.md`",
        "",
        "## Remaining Limitations (Honest Documentation)",
        "",
        "- **RE2-SS traces unavailable**: All 90 Sock Shop cases have no `traces.parquet` in RCAEval.",
        "- **Missing RE2-TT logs**: `re2tt_ts-auth-service_cpu_1` has no `logs.parquet` in RCAEval.",
        "- **Train Ticket trace attributes**: `methodName` and `statusCode` are null across Train Ticket traces.",
        "- **Online Boutique log formats**: Plain text messages lack embedded timestamps and explicit log levels.",
        "- **Deployment & remediation records**: Not present in RCAEval (0 files).",
        "- **Phase boundary**: Telemetry correlation (Phase 4) has **not** been started.",
        "",
    ]
    (REPORTS_DIR / "phase3_preprocessing_summary.md").write_text("\n".join(summary_md), encoding="utf-8")


def run_pipeline(
    manifest_path: Path = MANIFEST_CSV_PATH,
    modalities: tuple[str, ...] = ("logs", "metrics", "traces"),
    limit: int | None = None,
    case_ids: list[str] | None = None,
    write_reports: bool = True,
) -> dict[str, Any]:
    """Execute the Phase 3 preprocessing pipeline driven by the Phase 2 manifest."""
    ensure_output_dirs()
    start = time.monotonic()

    manifest_df = pd.read_csv(manifest_path)
    if case_ids:
        wanted = set(case_ids)
        manifest_df = manifest_df[manifest_df["case_id"].isin(wanted)].copy()
    if limit is not None:
        manifest_df = manifest_df.head(limit).copy()

    total_cases = len(manifest_df)
    print(f"[Phase 3] Processing {total_cases} case(s) | modalities={list(modalities)}")

    log_stats: list[dict[str, Any]] = []
    metric_stats: list[dict[str, Any]] = []
    trace_stats: list[dict[str, Any]] = []
    all_col_mappings: list[dict[str, Any]] = []

    missing_logs: list[str] = []
    missing_metrics: list[str] = []
    missing_traces: list[str] = []

    for idx, row_dict in enumerate(manifest_df.to_dict(orient="records"), start=1):
        cid = str(row_dict["case_id"])
        case_dir = PROJECT_ROOT / str(row_dict["raw_case_path"])
        if idx == 1 or idx % 25 == 0 or idx == total_cases:
            print(f"  [{idx}/{total_cases}] Processing {cid}...")

        if "logs" in modalities:
            log_path = case_dir / "logs.parquet"
            if log_path.exists():
                try:
                    log_stats.append(preprocess_logs_file(log_path, row_dict))
                except Exception as exc:
                    log_stats.append({
                        "case_id": cid,
                        "dataset": str(row_dict.get("dataset", "unknown")),
                        "system": str(row_dict.get("system", "unknown")),
                        "status": "error",
                        "records_read": 0,
                        "valid_records": 0,
                        "invalid_records": 0,
                        "quarantined_records": 0,
                        "duplicate_records": 0,
                        "duplicate_groups": 0,
                        "missing_timestamp_raw": 0,
                        "invalid_timestamp": 0,
                        "missing_service": 0,
                        "missing_message": 0,
                        "blank_message": 0,
                        "missing_log_level_after_parse": 0,
                        "embedded_timestamp_extracted": 0,
                        "service_alias_applied_count": 0,
                        "validation_passed": False,
                        "errors": [f"{type(exc).__name__}: {exc}"],
                        "warnings": [],
                    })
            else:
                missing_logs.append(cid)

        if "metrics" in modalities:
            metric_path = case_dir / "metrics.parquet"
            if metric_path.exists():
                try:
                    m_stat, m_map = preprocess_metrics_file(metric_path, row_dict)
                    metric_stats.append(m_stat)
                    all_col_mappings.extend(m_map)
                except Exception as exc:
                    metric_stats.append({
                        "case_id": cid,
                        "dataset": str(row_dict.get("dataset", "unknown")),
                        "system": str(row_dict.get("system", "unknown")),
                        "status": "error",
                        "records_read_rows": 0,
                        "valid_wide_rows": 0,
                        "valid_long_measurements": 0,
                        "invalid_timestamp_rows": 0,
                        "duplicate_timestamp_rows": 0,
                        "duplicate_long_measurements": 0,
                        "missing_metric_cells": 0,
                        "total_metric_cells": 0,
                        "infinite_metric_cells": 0,
                        "non_numeric_metric_cells": 0,
                        "quarantined_records": 0,
                        "column_collisions": 0,
                        "wide_validation_passed": False,
                        "long_validation_passed": False,
                        "errors": [f"{type(exc).__name__}: {exc}"],
                        "warnings": [],
                    })
            else:
                missing_metrics.append(cid)

        if "traces" in modalities:
            trace_path = case_dir / "traces.parquet"
            if trace_path.exists():
                try:
                    trace_stats.append(preprocess_traces_file(trace_path, row_dict))
                except Exception as exc:
                    trace_stats.append({
                        "case_id": cid,
                        "dataset": str(row_dict.get("dataset", "unknown")),
                        "system": str(row_dict.get("system", "unknown")),
                        "status": "error",
                        "records_read": 0,
                        "valid_records": 0,
                        "invalid_records": 0,
                        "exact_duplicate_spans": 0,
                        "quarantined_records": 0,
                        "missing_trace_id": 0,
                        "missing_span_id": 0,
                        "missing_service_name": 0,
                        "invalid_start_timestamp": 0,
                        "timestamp_fallback_to_ms": 0,
                        "invalid_duration": 0,
                        "null_method_name": 0,
                        "null_status_code": 0,
                        "error_status_spans": 0,
                        "unique_traces": 0,
                        "root_spans": 0,
                        "missing_parent_spans": 0,
                        "self_parent_spans": 0,
                        "duplicate_span_ids_after_dedup": 0,
                        "incomplete_traces": 0,
                        "service_alias_applied_count": 0,
                        "validation_passed": False,
                        "errors": [f"{type(exc).__name__}: {exc}"],
                        "warnings": [],
                    })
            else:
                missing_traces.append(cid)

    # Save deduplicated metric column mapping and service reference table
    col_mappings_df = pd.DataFrame(all_col_mappings)
    if len(col_mappings_df) > 0:
        unique_map_df = col_mappings_df.drop_duplicates(
            subset=["system", "original_column_name", "standardized_column_name"]
        ).sort_values(["system", "service_name", "metric_name"])
        unique_map_df.to_parquet(
            PROCESSED_METRICS_DIR / "column_mapping.parquet", index=False, compression="zstd"
        )
        _write_service_reference_table(unique_map_df)

    elapsed_s = round(time.monotonic() - start, 2)
    generated_at = datetime.now(timezone.utc).isoformat()

    log_agg = _agg_logs(log_stats, missing_logs)
    metric_agg = _agg_metrics(metric_stats, missing_metrics)
    trace_agg = _agg_traces(trace_stats, missing_traces)

    summary = {
        "generated_at_utc": generated_at,
        "elapsed_seconds": elapsed_s,
        "cases_evaluated": total_cases,
        "modalities": list(modalities),
        "logs": log_agg,
        "metrics": metric_agg,
        "traces": trace_agg,
        "per_case": {
            "logs": log_stats,
            "metrics": metric_stats,
            "traces": trace_stats,
        },
    }

    if write_reports:
        stats_json_path = REPORTS_DIR / "phase3_processing_stats.json"
        with stats_json_path.open("w", encoding="utf-8") as f:
            json.dump(summary, f, indent=2)
        _write_reports(
            generated_at=generated_at,
            elapsed_s=elapsed_s,
            log_stats=log_stats,
            metric_stats=metric_stats,
            trace_stats=trace_stats,
            log_agg=log_agg,
            metric_agg=metric_agg,
            trace_agg=trace_agg,
            cases_count=total_cases,
        )

    print("\n" + "=" * 76)
    print("PHASE 3 PREPROCESSING SUMMARY")
    print("=" * 76)
    print(f"Elapsed: {elapsed_s:.2f} s | Cases evaluated: {total_cases}")
    print(
        f"Logs:    processed={log_agg['files_processed']} | read={log_agg['records_read']:,} | "
        f"valid={log_agg['valid_records']:,} | quarantined={log_agg['quarantined_records']:,} | "
        f"errors={log_agg['error_files']}"
    )
    print(
        f"Metrics: processed={metric_agg['files_processed']} | wide_rows={metric_agg['valid_wide_rows']:,} | "
        f"long_rows={metric_agg['valid_long_measurements']:,} | "
        f"quarantined={metric_agg['quarantined_records']:,} | errors={metric_agg['error_files']}"
    )
    print(
        f"Traces:  processed={trace_agg['files_processed']} | read={trace_agg['records_read']:,} | "
        f"valid={trace_agg['valid_records']:,} | quarantined={trace_agg['quarantined_records']:,} | "
        f"errors={trace_agg['error_files']}"
    )
    return summary


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run ORBIT-X Phase 3 RE2 preprocessing pipeline.")
    parser.add_argument(
        "--modalities",
        type=str,
        default="logs,metrics,traces",
        help="Comma-separated modalities to process (default: logs,metrics,traces).",
    )
    parser.add_argument("--limit", type=int, default=None, help="Process only first N manifest cases.")
    parser.add_argument("--cases", nargs="*", default=None, help="Explicit case IDs to process.")
    parser.add_argument("--no-reports", action="store_true", help="Skip overwriting summary reports.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    mods = tuple(m.strip().lower() for m in args.modalities.split(",") if m.strip())
    summary = run_pipeline(
        modalities=mods,
        limit=args.limit,
        case_ids=args.cases,
        write_reports=not args.no_reports,
    )
    total_errors = (
        summary["logs"]["error_files"]
        + summary["metrics"]["error_files"]
        + summary["traces"]["error_files"]
    )
    return 0 if total_errors == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
