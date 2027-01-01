"""Preprocessing, validation, normalization, and quarantine for synthetic/live telemetry.

Strictly separate from the RCAEval RE2 preprocessors in `preprocessing/`.
Reuses only read-only utility `atomic_write_parquet` from `preprocessing.common`.
"""

from __future__ import annotations

import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from preprocessing.common import atomic_write_parquet  # noqa: E402
from synthetic_pipeline.config import (  # noqa: E402
    CANONICAL_SERVICES,
    PROCESSED_SYNTHETIC_DIR,
    QUARANTINE_SYNTHETIC_DIR,
    SERVICE_ALIAS_MAP,
    VALID_SEVERITIES,
    VALID_TRACE_STATUSES,
)

MIN_YEAR = 2000
MAX_YEAR = 2100


def _normalize_service(raw_name: Any) -> tuple[str | None, bool, bool]:
    """Return (canonical_name, alias_applied, is_known)."""
    if raw_name is None or (isinstance(raw_name, float) and np.isnan(raw_name)):
        return None, False, False
    cleaned = str(raw_name).strip()
    if not cleaned:
        return None, False, False
    lowered = cleaned.lower()
    if lowered in SERVICE_ALIAS_MAP:
        canonical = SERVICE_ALIAS_MAP[lowered]
        return canonical, (cleaned != canonical), True
    return lowered, (cleaned != lowered), (lowered in CANONICAL_SERVICES)


def _parse_iso_utc(value: Any) -> datetime | None:
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
        if not (MIN_YEAR <= dt.year <= MAX_YEAR):
            return None
        return dt
    except Exception:
        return None


def _count_out_of_order(timestamps: list[datetime]) -> int:
    count = 0
    for i in range(1, len(timestamps)):
        if timestamps[i] < timestamps[i - 1]:
            count += 1
    return count


def _write_quarantine(records: list[dict[str, Any]], path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not records:
        if path.exists():
            path.unlink(missing_ok=True)
        return 0
    with path.open("w", encoding="utf-8", newline="\n") as f:
        for rec in records:
            f.write(json.dumps(rec, default=str) + "\n")
    return len(records)


def preprocess_logs(
    raw_path: Path,
    processed_path: Path,
    quarantine_path: Path,
) -> dict[str, Any]:
    """Validate, normalize, deduplicate, sort, and quarantine synthetic raw logs (JSONL)."""
    total_lines = 0
    malformed_lines = 0
    missing_timestamp = 0
    invalid_timestamp = 0
    missing_service = 0
    missing_message = 0
    invalid_severity = 0
    alias_normalized = 0
    duplicates_quarantined = 0

    valid_rows: list[dict[str, Any]] = []
    quarantine: list[dict[str, Any]] = []
    seen_keys: set[tuple[Any, ...]] = set()
    parsed_ts_order: list[datetime] = []

    with raw_path.open("r", encoding="utf-8") as f:
        for line_no, raw_line in enumerate(f, start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            total_lines += 1
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError as exc:
                malformed_lines += 1
                quarantine.append({"line_no": line_no, "reason": f"malformed_json:{exc.msg}", "raw": stripped})
                continue

            if not isinstance(obj, dict):
                malformed_lines += 1
                quarantine.append({"line_no": line_no, "reason": "non_object_json_record", "raw": obj})
                continue

            reasons: list[str] = []
            raw_ts = obj.get("timestamp")
            ts = _parse_iso_utc(raw_ts)
            if raw_ts is None or str(raw_ts).strip() == "":
                missing_timestamp += 1
                reasons.append("missing_timestamp")
            elif ts is None:
                invalid_timestamp += 1
                reasons.append("invalid_timestamp")

            orig_svc = obj.get("service_name")
            svc, alias_applied, _ = _normalize_service(orig_svc)
            if svc is None:
                missing_service += 1
                reasons.append("missing_service_name")

            raw_msg = obj.get("message")
            msg = None if raw_msg is None else str(raw_msg).strip()
            if not msg:
                missing_message += 1
                reasons.append("missing_or_blank_message")

            raw_sev = obj.get("severity")
            sev = str(raw_sev).strip().upper() if raw_sev is not None and str(raw_sev).strip() else "UNKNOWN"
            if sev == "WARNING":
                sev = "WARN"
            if sev not in VALID_SEVERITIES:
                invalid_severity += 1
                sev = "UNKNOWN"

            if reasons:
                quarantine.append({"line_no": line_no, "reason": ";".join(reasons), "raw": obj})
                continue

            trace_id = obj.get("trace_id")
            trace_id = str(trace_id).strip() if trace_id not in (None, "") else None
            scenario_id = str(obj.get("scenario_id") or "UNKNOWN").strip()
            incident_id = obj.get("incident_id")
            incident_id = str(incident_id).strip() if incident_id not in (None, "") else None

            dedup_key = (ts.isoformat(), svc, sev, msg, trace_id, scenario_id, incident_id)
            if dedup_key in seen_keys:
                duplicates_quarantined += 1
                quarantine.append({"line_no": line_no, "reason": "exact_duplicate", "raw": obj})
                continue
            seen_keys.add(dedup_key)

            if alias_applied:
                alias_normalized += 1
            parsed_ts_order.append(ts)
            valid_rows.append({
                "timestamp_utc": ts,
                "service_name": svc,
                "original_service_name": str(orig_svc),
                "service_alias_applied": bool(alias_applied),
                "severity": sev,
                "message": msg,
                "trace_id": trace_id,
                "scenario_id": scenario_id,
                "incident_id": incident_id,
                "source_file": raw_path.name,
            })

    out_of_order = _count_out_of_order(parsed_ts_order)
    if valid_rows:
        df = pd.DataFrame(valid_rows)
        df["timestamp_utc"] = pd.to_datetime(df["timestamp_utc"], utc=True)
        df["service_name"] = df["service_name"].astype("string")
        df["original_service_name"] = df["original_service_name"].astype("string")
        df["severity"] = df["severity"].astype("string")
        df["message"] = df["message"].astype("string")
        df["trace_id"] = df["trace_id"].astype("string")
        df["scenario_id"] = df["scenario_id"].astype("string")
        df["incident_id"] = df["incident_id"].astype("string")
        df["source_file"] = df["source_file"].astype("string")
        df = df.sort_values(["timestamp_utc", "service_name", "trace_id"], kind="mergesort", na_position="last").reset_index(drop=True)
    else:
        df = pd.DataFrame(columns=[
            "timestamp_utc", "service_name", "original_service_name", "service_alias_applied",
            "severity", "message", "trace_id", "scenario_id", "incident_id", "source_file",
        ])

    atomic_write_parquet(df, processed_path, compression="zstd")
    q_count = _write_quarantine(quarantine, quarantine_path)

    return {
        "modality": "logs",
        "records_read": total_lines,
        "valid_records": int(len(df)),
        "quarantined_records": q_count,
        "malformed_records": malformed_lines,
        "missing_timestamp": missing_timestamp,
        "invalid_timestamp": invalid_timestamp,
        "missing_service_name": missing_service,
        "missing_message": missing_message,
        "invalid_severity_mapped_unknown": invalid_severity,
        "service_aliases_normalized": alias_normalized,
        "duplicates_quarantined": duplicates_quarantined,
        "out_of_order_input_rows": out_of_order,
        "reconciled": (len(df) + q_count == total_lines),
        "processed_file": str(processed_path),
        "quarantine_file": str(quarantine_path) if q_count > 0 else None,
    }


def preprocess_metrics(
    raw_path: Path,
    processed_path: Path,
    quarantine_path: Path,
) -> dict[str, Any]:
    """Validate, normalize, cast types, sort, and quarantine synthetic raw metrics (CSV)."""
    numeric_cols = ("cpu_usage", "memory_usage", "request_count", "error_rate", "response_latency_ms")
    required_cols = {"timestamp", "service_name", *numeric_cols}

    total_rows = 0
    malformed_rows = 0
    invalid_timestamp = 0
    missing_service = 0
    alias_normalized = 0
    wrong_dtype_rows = 0
    missing_numeric_cells = 0
    out_of_range_cells = 0
    duplicates_quarantined = 0

    valid_rows: list[dict[str, Any]] = []
    quarantine: list[dict[str, Any]] = []
    seen_keys: set[tuple[Any, ...]] = set()
    parsed_ts_order: list[datetime] = []

    with raw_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = set(reader.fieldnames or [])
        missing_schema = sorted(required_cols - fieldnames)
        if missing_schema:
            raise ValueError(f"Metrics CSV missing required columns: {missing_schema}")

        for row_no, row in enumerate(reader, start=2):
            total_rows += 1
            if None in row:
                malformed_rows += 1
                quarantine.append({"row_no": row_no, "reason": "malformed_csv_extra_columns", "raw": row})
                continue

            reasons: list[str] = []
            ts = _parse_iso_utc(row.get("timestamp"))
            if ts is None:
                invalid_timestamp += 1
                reasons.append("invalid_timestamp")

            orig_svc = row.get("service_name")
            svc, alias_applied, _ = _normalize_service(orig_svc)
            if svc is None:
                missing_service += 1
                reasons.append("missing_service_name")

            parsed_nums: dict[str, float | None] = {}
            has_bad_dtype = False
            row_missing_num = False
            for col in numeric_cols:
                raw_val = row.get(col)
                if raw_val is None or str(raw_val).strip() == "":
                    parsed_nums[col] = None
                    missing_numeric_cells += 1
                    row_missing_num = True
                    continue
                try:
                    num = float(str(raw_val).strip())
                    if not np.isfinite(num):
                        has_bad_dtype = True
                        reasons.append(f"infinite_value:{col}")
                    else:
                        if col in ("cpu_usage", "memory_usage") and not (0.0 <= num <= 100.0):
                            out_of_range_cells += 1
                            reasons.append(f"out_of_range:{col}")
                        elif col == "error_rate" and not (0.0 <= num <= 1.0):
                            out_of_range_cells += 1
                            reasons.append(f"out_of_range:{col}")
                        elif col in ("request_count", "response_latency_ms") and num < 0.0:
                            out_of_range_cells += 1
                            reasons.append(f"negative_value:{col}")
                        parsed_nums[col] = num
                except ValueError:
                    has_bad_dtype = True
                    reasons.append(f"invalid_dtype:{col}")

            if has_bad_dtype:
                wrong_dtype_rows += 1

            if reasons:
                quarantine.append({"row_no": row_no, "reason": ";".join(reasons), "raw": row})
                continue

            scenario_id = str(row.get("scenario_id") or "UNKNOWN").strip()
            incident_id = row.get("incident_id")
            incident_id = str(incident_id).strip() if incident_id not in (None, "") else None

            dedup_key = (
                ts.isoformat(), svc, scenario_id, incident_id,
                parsed_nums["cpu_usage"], parsed_nums["memory_usage"],
                parsed_nums["request_count"], parsed_nums["error_rate"],
                parsed_nums["response_latency_ms"],
            )
            if dedup_key in seen_keys:
                duplicates_quarantined += 1
                quarantine.append({"row_no": row_no, "reason": "exact_duplicate", "raw": row})
                continue
            seen_keys.add(dedup_key)

            if alias_applied:
                alias_normalized += 1
            parsed_ts_order.append(ts)
            valid_rows.append({
                "timestamp_utc": ts,
                "service_name": svc,
                "original_service_name": str(orig_svc),
                "service_alias_applied": bool(alias_applied),
                "cpu_usage": parsed_nums["cpu_usage"],
                "memory_usage": parsed_nums["memory_usage"],
                "request_count": parsed_nums["request_count"],
                "error_rate": parsed_nums["error_rate"],
                "response_latency_ms": parsed_nums["response_latency_ms"],
                "has_missing_metric": row_missing_num,
                "scenario_id": scenario_id,
                "incident_id": incident_id,
                "source_file": raw_path.name,
            })

    out_of_order = _count_out_of_order(parsed_ts_order)
    if valid_rows:
        df = pd.DataFrame(valid_rows)
        df["timestamp_utc"] = pd.to_datetime(df["timestamp_utc"], utc=True)
        for col in ("service_name", "original_service_name", "scenario_id", "incident_id", "source_file"):
            df[col] = df[col].astype("string")
        for col in ("cpu_usage", "memory_usage", "error_rate", "response_latency_ms"):
            df[col] = pd.to_numeric(df[col], errors="coerce").astype("float64")
        df["request_count"] = pd.to_numeric(df["request_count"], errors="coerce").astype("Int64")
        df = df.sort_values(["timestamp_utc", "service_name", "scenario_id"], kind="mergesort").reset_index(drop=True)
    else:
        df = pd.DataFrame(columns=[
            "timestamp_utc", "service_name", "original_service_name", "service_alias_applied",
            "cpu_usage", "memory_usage", "request_count", "error_rate", "response_latency_ms",
            "has_missing_metric", "scenario_id", "incident_id", "source_file",
        ])

    atomic_write_parquet(df, processed_path, compression="zstd")
    q_count = _write_quarantine(quarantine, quarantine_path)

    return {
        "modality": "metrics",
        "records_read": total_rows,
        "valid_records": int(len(df)),
        "quarantined_records": q_count,
        "malformed_rows": malformed_rows,
        "invalid_timestamp": invalid_timestamp,
        "missing_service_name": missing_service,
        "wrong_dtype_rows": wrong_dtype_rows,
        "missing_numeric_cells_preserved": missing_numeric_cells,
        "out_of_range_cells": out_of_range_cells,
        "service_aliases_normalized": alias_normalized,
        "duplicates_quarantined": duplicates_quarantined,
        "out_of_order_input_rows": out_of_order,
        "reconciled": (len(df) + q_count == total_rows),
        "processed_file": str(processed_path),
        "quarantine_file": str(quarantine_path) if q_count > 0 else None,
    }


def preprocess_traces(
    raw_path: Path,
    processed_path: Path,
    quarantine_path: Path,
) -> dict[str, Any]:
    """Validate, normalize, deduplicate, check relationships, sort, and quarantine synthetic traces."""
    total_lines = 0
    malformed_lines = 0
    missing_ids = 0
    invalid_timestamp = 0
    missing_service = 0
    invalid_duration = 0
    alias_normalized = 0
    duplicates_quarantined = 0
    unknown_status = 0

    valid_rows: list[dict[str, Any]] = []
    quarantine: list[dict[str, Any]] = []
    seen_keys: set[tuple[Any, ...]] = set()
    parsed_ts_order: list[datetime] = []

    with raw_path.open("r", encoding="utf-8") as f:
        for line_no, raw_line in enumerate(f, start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            total_lines += 1
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError as exc:
                malformed_lines += 1
                quarantine.append({"line_no": line_no, "reason": f"malformed_json:{exc.msg}", "raw": stripped})
                continue

            if not isinstance(obj, dict):
                malformed_lines += 1
                quarantine.append({"line_no": line_no, "reason": "non_object_json_record", "raw": obj})
                continue

            reasons: list[str] = []
            trace_id = obj.get("trace_id")
            trace_id = str(trace_id).strip() if trace_id not in (None, "") else None
            span_id = obj.get("span_id")
            span_id = str(span_id).strip() if span_id not in (None, "") else None
            if not trace_id or not span_id:
                missing_ids += 1
                reasons.append("missing_trace_or_span_id")

            ts = _parse_iso_utc(obj.get("start_timestamp"))
            if ts is None:
                invalid_timestamp += 1
                reasons.append("invalid_start_timestamp")

            orig_svc = obj.get("service_name")
            svc, alias_applied, _ = _normalize_service(orig_svc)
            if svc is None:
                missing_service += 1
                reasons.append("missing_service_name")

            raw_dur = obj.get("duration_ms")
            dur_ms: float | None = None
            try:
                dur_ms = float(raw_dur)
                if not np.isfinite(dur_ms) or dur_ms < 0.0:
                    invalid_duration += 1
                    reasons.append("invalid_duration_ms")
            except (TypeError, ValueError):
                invalid_duration += 1
                reasons.append("invalid_duration_dtype")

            if reasons:
                quarantine.append({"line_no": line_no, "reason": ";".join(reasons), "raw": obj})
                continue

            parent_span_id = obj.get("parent_span_id")
            parent_span_id = str(parent_span_id).strip() if parent_span_id not in (None, "") else None
            op_name = str(obj.get("operation_name") or "UNKNOWN").strip()
            raw_status = str(obj.get("status") or "UNKNOWN").strip().upper()
            if raw_status not in VALID_TRACE_STATUSES:
                unknown_status += 1
                raw_status = "UNKNOWN"
            scenario_id = str(obj.get("scenario_id") or "UNKNOWN").strip()
            incident_id = obj.get("incident_id")
            incident_id = str(incident_id).strip() if incident_id not in (None, "") else None

            dedup_key = (trace_id, span_id, parent_span_id, svc, op_name, ts.isoformat(), dur_ms, raw_status)
            if dedup_key in seen_keys:
                duplicates_quarantined += 1
                quarantine.append({"line_no": line_no, "reason": "exact_duplicate_span", "raw": obj})
                continue
            seen_keys.add(dedup_key)

            if alias_applied:
                alias_normalized += 1
            parsed_ts_order.append(ts)
            valid_rows.append({
                "trace_id": trace_id,
                "span_id": span_id,
                "parent_span_id": parent_span_id,
                "service_name": svc,
                "original_service_name": str(orig_svc),
                "service_alias_applied": bool(alias_applied),
                "operation_name": op_name,
                "start_timestamp_utc": ts,
                "duration_ms": float(dur_ms),
                "status": raw_status,
                "is_error_status": raw_status != "OK",
                "is_root_span": parent_span_id is None,
                "scenario_id": scenario_id,
                "incident_id": incident_id,
                "source_file": raw_path.name,
            })

    out_of_order = _count_out_of_order(parsed_ts_order)
    if valid_rows:
        df = pd.DataFrame(valid_rows)
        df["start_timestamp_utc"] = pd.to_datetime(df["start_timestamp_utc"], utc=True)
        for col in ("trace_id", "span_id", "parent_span_id", "service_name", "original_service_name", "operation_name", "status", "scenario_id", "incident_id", "source_file"):
            df[col] = df[col].astype("string")
        span_set = set(df["span_id"].dropna().astype(str).tolist())
        df["has_missing_parent"] = (~df["is_root_span"]) & (~df["parent_span_id"].isin(span_set))
        df = df.sort_values(["start_timestamp_utc", "trace_id", "span_id"], kind="mergesort").reset_index(drop=True)
    else:
        df = pd.DataFrame(columns=[
            "trace_id", "span_id", "parent_span_id", "service_name", "original_service_name",
            "service_alias_applied", "operation_name", "start_timestamp_utc", "duration_ms",
            "status", "is_error_status", "is_root_span", "has_missing_parent",
            "scenario_id", "incident_id", "source_file",
        ])

    atomic_write_parquet(df, processed_path, compression="zstd")
    q_count = _write_quarantine(quarantine, quarantine_path)

    return {
        "modality": "traces",
        "records_read": total_lines,
        "valid_records": int(len(df)),
        "quarantined_records": q_count,
        "malformed_records": malformed_lines,
        "missing_trace_or_span_id": missing_ids,
        "invalid_timestamp": invalid_timestamp,
        "missing_service_name": missing_service,
        "invalid_duration": invalid_duration,
        "unknown_status_mapped": unknown_status,
        "service_aliases_normalized": alias_normalized,
        "duplicates_quarantined": duplicates_quarantined,
        "orphan_spans_flagged": int(df["has_missing_parent"].sum()) if len(df) > 0 else 0,
        "out_of_order_input_rows": out_of_order,
        "reconciled": (len(df) + q_count == total_lines),
        "processed_file": str(processed_path),
        "quarantine_file": str(quarantine_path) if q_count > 0 else None,
    }


def preprocess_synthetic_run(
    raw_run_dir: Path,
    processed_root: Path = PROCESSED_SYNTHETIC_DIR,
    quarantine_root: Path = QUARANTINE_SYNTHETIC_DIR,
) -> dict[str, Any]:
    """Preprocess all three modalities for a single synthetic run ID."""
    run_id = raw_run_dir.name
    proc_dir = Path(processed_root) / run_id
    quar_dir = Path(quarantine_root) / run_id
    proc_dir.mkdir(parents=True, exist_ok=True)
    quar_dir.mkdir(parents=True, exist_ok=True)

    log_stats = preprocess_logs(raw_run_dir / "logs.jsonl", proc_dir / "logs.parquet", quar_dir / "logs_quarantine.jsonl")
    metric_stats = preprocess_metrics(raw_run_dir / "metrics.csv", proc_dir / "metrics.parquet", quar_dir / "metrics_quarantine.jsonl")
    trace_stats = preprocess_traces(raw_run_dir / "traces.jsonl", proc_dir / "traces.parquet", quar_dir / "traces_quarantine.jsonl")

    summary = {
        "run_id": run_id,
        "processed_at_utc": datetime.now(timezone.utc).isoformat(),
        "raw_dir": str(raw_run_dir),
        "processed_dir": str(proc_dir),
        "quarantine_dir": str(quar_dir),
        "all_reconciled": bool(log_stats["reconciled"] and metric_stats["reconciled"] and trace_stats["reconciled"]),
        "modalities": {
            "logs": log_stats,
            "metrics": metric_stats,
            "traces": trace_stats,
        },
        "totals": {
            "records_read": log_stats["records_read"] + metric_stats["records_read"] + trace_stats["records_read"],
            "valid_records": log_stats["valid_records"] + metric_stats["valid_records"] + trace_stats["valid_records"],
            "quarantined_records": log_stats["quarantined_records"] + metric_stats["quarantined_records"] + trace_stats["quarantined_records"],
        },
    }
    stats_path = proc_dir / "preprocessing_stats.json"
    with stats_path.open("w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    return summary
