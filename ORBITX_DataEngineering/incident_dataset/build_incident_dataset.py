"""Phase 5: Build structured incident dataset from RCAEval metadata and Phase 4 correlation."""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from correlation.correlation_utils import CORRELATED_SUMMARIES_DIR  # noqa: E402
from incident_dataset.incident_schema import DerivedSymptom, IncidentRecord  # noqa: E402
from incident_dataset.incident_validator import validate_incident_records  # noqa: E402
from preprocessing.common import (  # noqa: E402
    MANIFEST_CSV_PATH,
    PROJECT_ROOT,
    REPORTS_DIR,
    atomic_write_parquet,
    format_bytes,
)

INCIDENTS_DIR = PROJECT_ROOT / "data" / "incidents"
INCIDENTS_JSON_PATH = INCIDENTS_DIR / "incidents.json"
INCIDENTS_PARQUET_PATH = INCIDENTS_DIR / "incidents.parquet"

# Conservative observed-shift thresholds strictly for surfacing telemetry-derived symptoms.
# Ground-truth labels always remain separate (`label_source="rcaeval_ground_truth"`).
METRIC_PCT_SHIFT_THRESHOLD = 20.0
LATENCY_ABS_DELTA_THRESHOLD = 0.005  # seconds or dataset units; flagged neutrally as relative shift


def _derive_symptoms(summary: dict[str, Any]) -> list[DerivedSymptom]:
    """Extract factual pre-vs-post injection shifts on the labelled root-cause service."""
    rc_svc = str(summary["root_cause_service"])
    shifts = summary.get("root_cause_service_telemetry_shifts", {})
    symptoms: list[DerivedSymptom] = []

    for metric_name, vals in sorted(shifts.get("metrics", {}).items()):
        pre_v = vals.get("pre_mean")
        post_v = vals.get("post_mean")
        delta = vals.get("delta")
        pct = vals.get("pct_change")
        if pre_v is None or post_v is None or delta is None:
            continue
        if pct is not None and abs(pct) >= METRIC_PCT_SHIFT_THRESHOLD and abs(delta) > 1e-6:
            direction = "increase" if delta > 0 else "decrease"
            symptoms.append(
                DerivedSymptom(
                    symptom_type=f"{metric_name}_{direction}",
                    modality="metrics",
                    service_name=rc_svc,
                    description=(
                        f"Observed {metric_name} mean {direction} of {pct:+.1f}% "
                        f"(pre={pre_v:.4g}, post={post_v:.4g}) on root-cause service."
                    ),
                    pre_value=pre_v,
                    post_value=post_v,
                    delta=delta,
                    pct_change=pct,
                )
            )
        elif metric_name == "error" and post_v > pre_v and (post_v - pre_v) > 0:
            symptoms.append(
                DerivedSymptom(
                    symptom_type="error_metric_increase",
                    modality="metrics",
                    service_name=rc_svc,
                    description=f"Observed error metric increase (pre={pre_v:.4g}, post={post_v:.4g}).",
                    pre_value=pre_v,
                    post_value=post_v,
                    delta=delta,
                    pct_change=pct,
                )
            )

    # Trace duration & error-span shift
    tr_pre = shifts.get("trace_mean_duration_ms_pre")
    tr_post = shifts.get("trace_mean_duration_ms_post")
    if tr_pre is not None and tr_post is not None and tr_pre > 0:
        pct = round(100.0 * (tr_post - tr_pre) / tr_pre, 2)
        if pct >= METRIC_PCT_SHIFT_THRESHOLD:
            symptoms.append(
                DerivedSymptom(
                    symptom_type="trace_latency_increase",
                    modality="traces",
                    service_name=rc_svc,
                    description=(
                        f"Observed mean span duration increase of {pct:+.1f}% "
                        f"(pre={tr_pre:.3f} ms, post={tr_post:.3f} ms)."
                    ),
                    pre_value=tr_pre,
                    post_value=tr_post,
                    delta=round(tr_post - tr_pre, 4),
                    pct_change=pct,
                )
            )

    err_sp_pre = int(shifts.get("trace_error_spans_pre", 0))
    err_sp_post = int(shifts.get("trace_error_spans_post", 0))
    if err_sp_post > err_sp_pre:
        symptoms.append(
            DerivedSymptom(
                symptom_type="trace_error_spans_increase",
                modality="traces",
                service_name=rc_svc,
                description=f"Non-zero trace statusCode spans increased (pre={err_sp_pre}, post={err_sp_post}).",
                pre_value=float(err_sp_pre),
                post_value=float(err_sp_post),
                delta=float(err_sp_post - err_sp_pre),
                pct_change=None,
            )
        )

    # Explicit log error-level increase
    log_err_pre = int(shifts.get("log_error_level_pre", 0))
    log_err_post = int(shifts.get("log_error_level_post", 0))
    if log_err_post > log_err_pre:
        symptoms.append(
            DerivedSymptom(
                symptom_type="error_log_level_increase",
                modality="logs",
                service_name=rc_svc,
                description=f"Explicit ERROR/FATAL log lines increased (pre={log_err_pre}, post={log_err_post}).",
                pre_value=float(log_err_pre),
                post_value=float(log_err_post),
                delta=float(log_err_post - log_err_pre),
                pct_change=None,
            )
        )
    return symptoms


def build_incidents() -> tuple[list[dict[str, Any]], pd.DataFrame, dict[str, Any]]:
    """Construct validated incident records for all 270 RE2 cases."""
    INCIDENTS_DIR.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()

    manifest_df = pd.read_csv(MANIFEST_CSV_PATH).sort_values("case_id").reset_index(drop=True)
    records: list[dict[str, Any]] = []
    flat_rows: list[dict[str, Any]] = []

    for idx, row in enumerate(manifest_df.to_dict(orient="records"), start=1):
        case_id = str(row["case_id"])
        incident_id = f"INC-{idx:04d}"
        summary_path = CORRELATED_SUMMARIES_DIR / f"{case_id}.json"
        if not summary_path.exists():
            raise FileNotFoundError(
                f"Missing Phase 4 summary for {case_id}: {summary_path}. Run Phase 4 first."
            )

        with summary_path.open("r", encoding="utf-8") as f:
            summary = json.load(f)

        symptoms = _derive_symptoms(summary)
        missing_fields = ["deployment_events", "remediation_information"]
        if not summary["has_logs"]:
            missing_fields.append("related_logs")
        if not summary["has_traces"]:
            missing_fields.append("related_traces")
        if len(symptoms) == 0:
            missing_fields.append("derived_symptoms_above_threshold")

        logs_info = summary["logs_summary"]
        metrics_info = summary["metrics_summary"]
        traces_info = summary["traces_summary"]
        shifts = summary["root_cause_service_telemetry_shifts"]

        raw_case_rel = str(row["raw_case_path"]).replace("\\", "/")
        raw_refs = {
            "inject_time": f"{raw_case_rel}/inject_time.txt",
            "metrics": f"{raw_case_rel}/metrics.parquet" if row["has_metrics_file"] else None,
            "logs": f"{raw_case_rel}/logs.parquet" if row["has_logs_file"] else None,
            "traces": f"{raw_case_rel}/traces.parquet" if row["has_traces_file"] else None,
        }
        proc_refs = {
            "metrics_wide": f"data/processed/metrics/wide/{case_id}.parquet" if row["has_metrics_file"] else None,
            "metrics_long": f"data/processed/metrics/long/{case_id}.parquet" if row["has_metrics_file"] else None,
            "logs": f"data/processed/logs/{case_id}.parquet" if row["has_logs_file"] else None,
            "traces": f"data/processed/traces/{case_id}.parquet" if row["has_traces_file"] else None,
            "correlated_windows": summary["correlation_window_file"],
            "correlation_summary": f"data/correlated/case_summaries/{case_id}.json",
        }

        inc = IncidentRecord(
            incident_id=incident_id,
            case_id=case_id,
            benchmark=str(row["dataset"]),
            system=str(row["system"]),
            system_name=str(row["system_name"]),
            affected_service=str(row["root_cause_service"]),
            fault_type=str(row["fault"]),
            fault_description=str(row["fault_description"]),
            repetition=int(row["repetition"]),
            injection_timestamp=str(summary["injection_timestamp_utc"]),
            injection_epoch_seconds=int(row["inject_time_file"]),
            time_start_utc=str(summary["time_start_utc"]),
            time_end_utc=str(summary["time_end_utc"]),
            duration_minutes=float(row["duration_minutes"]),
            symptoms=symptoms,
            root_cause={
                "service": str(row["root_cause_service"]),
                "fault_type": str(row["fault"]),
                "description": str(row["fault_description"]),
                "label_origin": "rcaeval_ground_truth_fault_injection",
                "verification_status": "source_labelled",
            },
            supporting_evidence={
                "correlation_window_rows": summary["correlated_window_rows"],
                "multi_modal_window_rows": summary["multi_modal_window_rows"],
                "three_modal_window_rows": summary["three_modal_window_rows"],
                "exact_id_log_trace_matches": summary["exact_id_window_rows"],
                "exact_parent_child_span_links": traces_info["trace_exact_parent_child_links"],
                "services_observed_count": summary["unique_services_observed"],
                "missing_modalities": summary["missing_modalities"],
                "root_cause_metric_shifts": shifts["metrics"],
            },
            related_logs={
                "available": bool(summary["has_logs"]),
                "total_rows": logs_info["log_rows_total"],
                "error_level_total": logs_info["log_error_level_total"],
                "warn_level_total": logs_info["log_warn_level_total"],
                "error_keyword_total": logs_info["log_error_keyword_total"],
                "explicit_trace_id_matches": logs_info["log_exact_trace_id_matches"],
                "root_cause_error_level_pre": shifts["log_error_level_pre"],
                "root_cause_error_level_post": shifts["log_error_level_post"],
                "file_reference": proc_refs["logs"],
            },
            related_metrics={
                "available": bool(summary["has_metrics"]),
                "total_long_rows": metrics_info["metric_long_rows_total"],
                "observed_rows": metrics_info["metric_observed_rows"],
                "root_cause_pre_windows": shifts["pre_injection_windows"],
                "root_cause_post_windows": shifts["post_injection_windows"],
                "wide_file_reference": proc_refs["metrics_wide"],
                "long_file_reference": proc_refs["metrics_long"],
            },
            related_traces={
                "available": bool(summary["has_traces"]),
                "total_spans": traces_info["trace_spans_total"],
                "unique_traces": traces_info["trace_unique_total"],
                "error_spans_total": traces_info["trace_error_spans_total"],
                "orphan_spans_total": traces_info["trace_orphan_spans_total"],
                "root_cause_mean_duration_ms_pre": shifts["trace_mean_duration_ms_pre"],
                "root_cause_mean_duration_ms_post": shifts["trace_mean_duration_ms_post"],
                "file_reference": proc_refs["traces"],
            },
            source_references={
                "dataset_repository": "phamquiluan/RCAEval",
                "source_case_id": case_id,
                "raw": raw_refs,
                "processed": proc_refs,
            },
            missing_fields=missing_fields,
        )
        rec_dict = inc.model_dump()
        records.append(rec_dict)

        flat_rows.append({
            "incident_id": inc.incident_id,
            "case_id": inc.case_id,
            "benchmark": inc.benchmark,
            "system": inc.system,
            "system_name": inc.system_name,
            "affected_service": inc.affected_service,
            "root_cause_service": inc.root_cause["service"],
            "fault_type": inc.fault_type,
            "fault_description": inc.fault_description,
            "repetition": inc.repetition,
            "injection_timestamp": inc.injection_timestamp,
            "injection_epoch_seconds": inc.injection_epoch_seconds,
            "time_start_utc": inc.time_start_utc,
            "time_end_utc": inc.time_end_utc,
            "duration_minutes": inc.duration_minutes,
            "symptom_count": len(symptoms),
            "symptom_types": ";".join(s.symptom_type for s in symptoms),
            "has_logs": inc.related_logs["available"],
            "has_metrics": inc.related_metrics["available"],
            "has_traces": inc.related_traces["available"],
            "log_rows_total": inc.related_logs["total_rows"],
            "metric_observed_rows": inc.related_metrics["observed_rows"],
            "trace_spans_total": inc.related_traces["total_spans"],
            "trace_error_spans_post": shifts["trace_error_spans_post"],
            "log_error_level_post": shifts["log_error_level_post"],
            "has_deployment_events": False,
            "has_remediation_info": False,
            "symptoms_json": json.dumps([s.model_dump() for s in symptoms]),
            "supporting_evidence_json": json.dumps(inc.supporting_evidence),
            "source_references_json": json.dumps(inc.source_references),
            "label_source": inc.label_source,
            "confidence_or_verification_status": inc.confidence_or_verification_status,
            "missing_fields": ";".join(missing_fields),
        })

    validation = validate_incident_records(records, expected_count=len(manifest_df))
    flat_df = pd.DataFrame(flat_rows)
    flat_df["injection_timestamp_utc"] = pd.to_datetime(flat_df["injection_timestamp"], utc=True)

    with INCIDENTS_JSON_PATH.open("w", encoding="utf-8") as f:
        json.dump(records, f, indent=2)
    atomic_write_parquet(flat_df, INCIDENTS_PARQUET_PATH, compression="zstd")

    elapsed_s = round(time.monotonic() - start, 2)
    generated_at = datetime.now(timezone.utc).isoformat()
    report_data = {
        "generated_at_utc": generated_at,
        "elapsed_seconds": elapsed_s,
        "validation": validation,
        "json_size_bytes": int(INCIDENTS_JSON_PATH.stat().st_size),
        "parquet_size_bytes": int(INCIDENTS_PARQUET_PATH.stat().st_size),
        "by_benchmark": {str(k): int(v) for k, v in flat_df["benchmark"].value_counts().sort_index().items()},
        "by_fault": {str(k): int(v) for k, v in flat_df["fault_type"].value_counts().sort_index().items()},
        "by_root_cause_service": {
            str(k): int(v) for k, v in flat_df["root_cause_service"].value_counts().sort_index().items()
        },
        "avg_symptoms_per_incident": round(float(flat_df["symptom_count"].mean()), 2),
        "zero_symptom_incidents": int((flat_df["symptom_count"] == 0).sum()),
    }
    _write_phase5_report(report_data, flat_df)
    print(
        f"[Phase 5 DONE] incidents={len(records)} | valid={validation['valid']} | "
        f"with_symptoms={validation['incidents_with_derived_symptoms']} | "
        f"json={format_bytes(report_data['json_size_bytes'])} | "
        f"parquet={format_bytes(report_data['parquet_size_bytes'])} | elapsed={elapsed_s:.2f}s"
    )
    return records, flat_df, report_data


def _write_phase5_report(report_data: dict[str, Any], flat_df: pd.DataFrame) -> None:
    v = report_data["validation"]
    lines = [
        "# Phase 5: Structured Incident Dataset Report",
        "",
        f"- **Generated (UTC)**: `{report_data['generated_at_utc']}`",
        f"- **Elapsed Time**: `{report_data['elapsed_seconds']} s`",
        f"- **Total Incidents**: `{v['total_incidents']}`",
        f"- **JSON Output**: `data/incidents/incidents.json` ({format_bytes(report_data['json_size_bytes'])})",
        f"- **Parquet Output**: `data/incidents/incidents.parquet` ({format_bytes(report_data['parquet_size_bytes'])})",
        f"- **Pydantic Schema Validation**: **{'PASS' if v['valid'] else 'FAIL'}** ({v['errors_count']} errors)",
        "",
        "## 1. Field Coverage & Availability",
        "",
        "| Field / Category | Count / Coverage | Notes |",
        "|---|---:|---|",
        f"| Ground-truth `root_cause.service` | {v['total_incidents'] - v['missing_root_cause_count']} / {v['total_incidents']} | `label_source=rcaeval_ground_truth` |",
        f"| Ground-truth `fault_type` | {v['total_incidents'] - v['missing_fault_type_count']} / {v['total_incidents']} | Exact fault-injection label |",
        f"| Related metrics | {int(flat_df['has_metrics'].sum())} / {v['total_incidents']} | All RE2 systems |",
        f"| Related logs | {int(flat_df['has_logs'].sum())} / {v['total_incidents']} | Missing `re2tt_ts-auth-service_cpu_1` |",
        f"| Related traces | {int(flat_df['has_traces'].sum())} / {v['total_incidents']} | Missing all 90 RE2-SS cases |",
        f"| Derived telemetry symptoms (`>=1`) | {v['incidents_with_derived_symptoms']} / {v['total_incidents']} | Avg `{report_data['avg_symptoms_per_incident']}` symptoms/incident (`origin=derived_from_telemetry`) |",
        f"| Deployment / config events | 0 / {v['total_incidents']} | Unavailable in RCAEval (`null`, not fabricated) |",
        f"| Remediation information | 0 / {v['total_incidents']} | Unavailable in RCAEval (`null`, not fabricated) |",
        "",
        "## 2. Distribution by Benchmark",
        "",
        "| Benchmark | Incidents |",
        "|---|---:|",
        *[f"| {k} | {cnt} |" for k, cnt in report_data["by_benchmark"].items()],
        "",
        "## 3. Distribution by Fault Type",
        "",
        "| Fault Type | Incidents |",
        "|---|---:|",
        *[f"| `{k}` | {cnt} |" for k, cnt in report_data["by_fault"].items()],
        "",
        "## 4. Label Provenance Guarantee",
        "",
        "- **Ground truth (`rcaeval_ground_truth`)**: `root_cause`, `fault_type`, `fault_description`, `affected_service`, `injection_timestamp` come verbatim from RCAEval metadata.",
        "- **Derived observations (`derived_from_telemetry`)**: `symptoms` report factual pre-vs-post injection shifts (`>=20%` change on root-cause service metrics/durations or increased error logs/spans). They are never presented as source-labelled ground truth.",
        "- **No fabricated fields**: `deployment_events` and `remediation_information` remain `null` across all 270 records.",
        "",
    ]
    (REPORTS_DIR / "phase5_incident_dataset_report.md").write_text("\n".join(lines), encoding="utf-8")
    with (REPORTS_DIR / "phase5_incident_stats.json").open("w", encoding="utf-8") as f:
        json.dump(report_data, f, indent=2)


def main() -> int:
    _, _, report_data = build_incidents()
    return 0 if report_data["validation"]["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
