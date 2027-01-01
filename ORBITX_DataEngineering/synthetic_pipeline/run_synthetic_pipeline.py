"""Repeatable CLI orchestrator for the ORBIT-X synthetic telemetry pipeline.

Runs: generation -> preprocessing & quarantine -> correlation & incidents -> CSV/JSON/Parquet export -> integrity verification.
Completely isolated under `data/synthetic/` — never touches RCAEval data or existing pipeline modules.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from synthetic_pipeline.config import (  # noqa: E402
    DEFAULT_SCENARIO_ORDER,
    SYNTHETIC_DATA_DIR,
)
from synthetic_pipeline.correlation import correlate_synthetic_run  # noqa: E402
from synthetic_pipeline.export import export_model_ready_outputs  # noqa: E402
from synthetic_pipeline.generator import generate_synthetic_dataset  # noqa: E402
from synthetic_pipeline.preprocessing import preprocess_synthetic_run  # noqa: E402


def run_synthetic_pipeline(
    run_id: str = "demo_seed42",
    output_root: Path = SYNTHETIC_DATA_DIR,
    seed: int = 42,
    duration_seconds: int = 45,
    requests_per_second: int = 4,
    incident_offset_ratio: float = 0.4,
    scenarios: list[str] | None = None,
    inject_quality_issues: bool = True,
    include_json_windows: bool = True,
) -> dict[str, Any]:
    """Execute the complete synthetic telemetry engineering pipeline end-to-end."""
    t0 = time.perf_counter()
    base = Path(output_root)
    raw_root = base / "raw"
    proc_root = base / "processed"
    quar_root = base / "quarantine"
    corr_root = base / "correlated"
    model_root = base / "model_ready"

    gen_manifest = generate_synthetic_dataset(
        run_id=run_id,
        output_root=raw_root,
        seed=seed,
        duration_seconds=duration_seconds,
        requests_per_second=requests_per_second,
        incident_offset_ratio=incident_offset_ratio,
        scenarios=scenarios,
        inject_quality_issues=inject_quality_issues,
    )
    t_gen = time.perf_counter()

    raw_run_dir = raw_root / run_id
    prep_summary = preprocess_synthetic_run(
        raw_run_dir=raw_run_dir,
        processed_root=proc_root,
        quarantine_root=quar_root,
    )
    t_prep = time.perf_counter()

    proc_run_dir = proc_root / run_id
    corr_summary = correlate_synthetic_run(
        processed_run_dir=proc_run_dir,
        scenario_manifest_path=raw_run_dir / "scenario_manifest.json",
        correlated_root=corr_root,
    )
    t_corr = time.perf_counter()

    corr_run_dir = corr_root / run_id
    export_manifest = export_model_ready_outputs(
        correlated_run_dir=corr_run_dir,
        model_ready_root=model_root,
        include_json_windows=include_json_windows,
    )
    t_end = time.perf_counter()

    report = {
        "run_id": run_id,
        "seed": seed,
        "duration_seconds_per_scenario": duration_seconds,
        "requests_per_second": requests_per_second,
        "scenarios": [s["scenario_name"] for s in gen_manifest["scenarios"]],
        "all_reconciled": prep_summary["all_reconciled"],
        "timings_seconds": {
            "generation": round(t_gen - t0, 4),
            "preprocessing": round(t_prep - t_gen, 4),
            "correlation": round(t_corr - t_prep, 4),
            "export": round(t_end - t_corr, 4),
            "total": round(t_end - t0, 4),
        },
        "generation": gen_manifest["raw_counts"],
        "injected_quality_defects": gen_manifest["injected_quality_defects"],
        "preprocessing_totals": prep_summary["totals"],
        "preprocessing_by_modality": {
            k: {
                "read": v["records_read"],
                "valid": v["valid_records"],
                "quarantined": v["quarantined_records"],
                "aliases_normalized": v["service_aliases_normalized"],
                "duplicates_quarantined": v["duplicates_quarantined"],
                "out_of_order_input_rows": v["out_of_order_input_rows"],
                "reconciled": v["reconciled"],
            }
            for k, v in prep_summary["modalities"].items()
        },
        "correlation": {
            "total_correlated_windows": corr_summary["total_correlated_windows"],
            "baseline_windows": corr_summary["baseline_windows"],
            "incident_windows": corr_summary["incident_windows"],
            "three_modal_windows": corr_summary["three_modal_windows"],
            "exact_log_trace_matches_total": corr_summary["exact_log_trace_matches_total"],
            "unexpected_service_edges_total": corr_summary["unexpected_service_edges_total"],
            "incidents_built": corr_summary["incidents_built"],
        },
        "export": {
            "formats": export_manifest["formats"],
            "row_counts": export_manifest["row_counts"],
            "files": export_manifest["files"],
        },
    }

    report_path = base / f"run_summary_{run_id}.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with report_path.open("w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    return report


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run ORBIT-X controlled synthetic telemetry pipeline.")
    parser.add_argument("--run-id", default="demo_seed42", help="Run identifier folder under data/synthetic/")
    parser.add_argument("--seed", type=int, default=42, help="Random seed for repeatable scenario generation")
    parser.add_argument("--duration-seconds", type=int, default=45, help="Simulated duration per scenario in seconds (default: 45; use 180-300 for 3-5 min)")
    parser.add_argument("--requests-per-second", type=int, default=4, help="Baseline requests per second per scenario")
    parser.add_argument("--incident-offset-ratio", type=float, default=0.4, help="Fraction of scenario duration treated as pre-incident baseline")
    parser.add_argument(
        "--scenarios",
        nargs="+",
        default=None,
        help=f"Optional subset of scenarios. Default: all ({', '.join(DEFAULT_SCENARIO_ORDER)})",
    )
    parser.add_argument("--no-quality-defects", action="store_true", help="Disable injected raw data-quality defects")
    parser.add_argument("--no-json-windows", action="store_true", help="Skip writing JSON copy of correlated windows")
    parser.add_argument("--output-root", default=str(SYNTHETIC_DATA_DIR), help="Root directory for synthetic outputs")
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    summary = run_synthetic_pipeline(
        run_id=args.run_id,
        output_root=Path(args.output_root),
        seed=args.seed,
        duration_seconds=args.duration_seconds,
        requests_per_second=args.requests_per_second,
        incident_offset_ratio=args.incident_offset_ratio,
        scenarios=args.scenarios,
        inject_quality_issues=not args.no_quality_defects,
        include_json_windows=not args.no_json_windows,
    )
    print(json.dumps(summary, indent=2))
    return 0 if summary["all_reconciled"] else 1


if __name__ == "__main__":
    sys.exit(main())
