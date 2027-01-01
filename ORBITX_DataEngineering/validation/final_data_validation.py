"""Phase 7 Part B: Run full final data validation and generate reports/final_data_quality_report.md."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from preprocessing.common import REPORTS_DIR, format_bytes  # noqa: E402
from validation.dataset_integrity_check import run_integrity_checks  # noqa: E402
from validation.leakage_check import run_leakage_checks  # noqa: E402


def run_final_validation() -> dict[str, Any]:
    """Run integrity + leakage checks and save final data quality reports."""
    integrity = run_integrity_checks()
    leakage = run_leakage_checks()
    overall_valid = bool(integrity["valid"] and leakage["valid"])
    generated_at = datetime.now(timezone.utc).isoformat()

    report = {
        "generated_at_utc": generated_at,
        "overall_valid": overall_valid,
        "integrity": integrity,
        "leakage": leakage,
    }
    with (REPORTS_DIR / "final_data_quality_stats.json").open("w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    lines = [
        "# Final Data Quality & Validation Report",
        "",
        f"- **Generated (UTC)**: `{generated_at}`",
        f"- **Overall Status**: **{'PASS — Ready for handoff' if overall_valid else 'FAIL — Review errors below'}**",
        f"- **Raw-to-Processed Lineage**: `{integrity['raw_case_dirs']} / {integrity['expected_cases']}` RE2 cases",
        f"- **Broken Incident Telemetry References**: `{integrity['broken_incident_telemetry_refs']}`",
        f"- **Data Leakage Errors**: `{len(leakage['errors'])}`",
        "",
        "## 1. Parquet Integrity & Schema Consistency",
        "",
        "| Dataset Layer | Files | Total Rows | Size | Unreadable | Schema Variants |",
        "|---|---:|---:|---:|---:|---:|",
        f"| Processed Logs | {integrity['processed_logs']['file_count']} | {integrity['processed_logs']['total_rows']:,} | {format_bytes(integrity['processed_logs']['total_bytes'])} | {integrity['processed_logs']['unreadable_count']} | {integrity['processed_logs']['unique_schema_count']} |",
        f"| Processed Metrics (wide) | {integrity['processed_metrics_wide']['file_count']} | {integrity['processed_metrics_wide']['total_rows']:,} | {format_bytes(integrity['processed_metrics_wide']['total_bytes'])} | {integrity['processed_metrics_wide']['unreadable_count']} | {integrity['processed_metrics_wide']['unique_schema_count']} |",
        f"| Processed Metrics (long) | {integrity['processed_metrics_long']['file_count']} | {integrity['processed_metrics_long']['total_rows']:,} | {format_bytes(integrity['processed_metrics_long']['total_bytes'])} | {integrity['processed_metrics_long']['unreadable_count']} | {integrity['processed_metrics_long']['unique_schema_count']} |",
        f"| Processed Traces | {integrity['processed_traces']['file_count']} | {integrity['processed_traces']['total_rows']:,} | {format_bytes(integrity['processed_traces']['total_bytes'])} | {integrity['processed_traces']['unreadable_count']} | {integrity['processed_traces']['unique_schema_count']} |",
        f"| Correlated Service Windows | {integrity['correlated_windows']['file_count']} | {integrity['correlated_windows']['total_rows']:,} | {format_bytes(integrity['correlated_windows']['total_bytes'])} | {integrity['correlated_windows']['unreadable_count']} | {integrity['correlated_windows']['unique_schema_count']} |",
        "",
        "## 2. Incident & Dependency Graph Integrity",
        "",
        f"- **Incidents validated (Pydantic)**: `{integrity['incident_validation']['total_incidents']}` (`valid={integrity['incident_validation']['valid']}`)",
        f"- **Duplicate incident IDs**: `{integrity['duplicate_incident_ids']}`",
        f"- **Invalid incident timestamps**: `{integrity['invalid_incident_timestamps']}`",
        f"- **Missing remediation records**: `{integrity['incident_validation']['missing_remediation_count']}` (honestly unavailable in RCAEval)",
        f"- **Missing deployment events**: `{integrity['incident_validation']['missing_deployment_events_count']}` (honestly unavailable in RCAEval)",
        f"- **Dependency graph valid**: `{integrity['dependency_graph_validation'].get('valid')}` (`nodes={integrity['dependency_graph_validation'].get('node_count')}`, `edges={integrity['dependency_graph_validation'].get('edge_count')}`)",
        "",
        "## 3. Data Leakage Verification",
        "",
        f"- **Leakage status**: **{'PASS (0 overlaps)' if leakage['valid'] else 'FAIL'}**",
        f"- **Assignment overlaps**: `{leakage['assignment_overlaps']}`",
        f"- **Normal vs. Anomaly time-overlap cases**: `{leakage['normal_anomaly_time_overlap_cases']}`",
        "",
        "| Final Dataset | Train Cases | Val Cases | Test Cases | Case Overlaps (TV/TT/VT) | Incident Overlaps (TV/TT/VT) |",
        "|---|---:|---:|---:|---|---|",
    ]
    for name, info in leakage["dataset_checks"].items():
        cps = info["cases_per_split"]
        co = info["case_overlaps"]
        io = info["incident_overlaps"]
        lines.append(
            f"| `{name}` | {cps['train']} | {cps['val']} | {cps['test']} | "
            f"{co['train_val']}/{co['train_test']}/{co['val_test']} | "
            f"{io['train_val']}/{io['train_test']}/{io['val_test']} |"
        )

    lines.extend([
        "",
        "## 4. Unresolved Issues & Source Dataset Limitations",
        "",
        f"- **Validation errors**: `{integrity['errors'] + leakage['errors']}`",
        "- `RE2-SS` (90 Sock Shop cases) has no distributed traces in RCAEval.",
        "- `re2tt_ts-auth-service_cpu_1` has no application logs in RCAEval.",
        "- `RE2-TT` trace `methodName` and `statusCode` are 100% null in RCAEval.",
        "- `RE2-OB` logs are plain text without embedded timestamps, log levels, or trace IDs.",
        "- No verified deployment events, configuration changes, remediation actions, or adversarial examples exist in RCAEval.",
        "",
    ])
    (REPORTS_DIR / "final_data_quality_report.md").write_text("\n".join(lines), encoding="utf-8")
    print(
        f"[Phase 7B DONE] overall_valid={overall_valid} | "
        f"integrity_errors={len(integrity['errors'])} | leakage_errors={len(leakage['errors'])}"
    )
    return report


def main() -> int:
    res = run_final_validation()
    return 0 if res["overall_valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
