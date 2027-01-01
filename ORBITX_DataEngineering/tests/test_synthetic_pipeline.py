"""Tests for the additive ORBIT-X synthetic telemetry pipeline.

Covers generation repeatability, all 8 approved scenarios, schema validation,
preprocessing defects/quarantine/reconciliation, exact trace_id and time-window
correlation, incident record generation, and CSV/JSON/Parquet output integrity.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from synthetic_pipeline.config import CANONICAL_SERVICES, DEFAULT_SCENARIO_ORDER  # noqa: E402
from synthetic_pipeline.correlation import NON_CAUSAL_DISCLAIMER, correlate_synthetic_run  # noqa: E402
from synthetic_pipeline.export import export_model_ready_outputs  # noqa: E402
from synthetic_pipeline.generator import generate_synthetic_dataset  # noqa: E402
from synthetic_pipeline.preprocessing import preprocess_synthetic_run  # noqa: E402
from synthetic_pipeline.run_synthetic_pipeline import run_synthetic_pipeline  # noqa: E402


def test_generator_is_repeatable_with_same_seed(tmp_path: Path) -> None:
    m1 = generate_synthetic_dataset(
        run_id="r1", output_root=tmp_path, seed=123, duration_seconds=12, requests_per_second=2,
        scenarios=["normal_baseline", "repeated_auth_failures"],
    )
    m2 = generate_synthetic_dataset(
        run_id="r2", output_root=tmp_path, seed=123, duration_seconds=12, requests_per_second=2,
        scenarios=["normal_baseline", "repeated_auth_failures"],
    )
    assert m1["checksums_sha256"] == m2["checksums_sha256"]
    assert m1["raw_counts"] == m2["raw_counts"]


def test_all_eight_approved_scenarios_generate_and_correlate(tmp_path: Path) -> None:
    summary = run_synthetic_pipeline(
        run_id="full_check",
        output_root=tmp_path,
        seed=42,
        duration_seconds=30,
        requests_per_second=3,
        inject_quality_issues=True,
        include_json_windows=True,
    )
    assert summary["all_reconciled"] is True
    assert len(DEFAULT_SCENARIO_ORDER) == 8
    assert summary["scenarios"] == list(DEFAULT_SCENARIO_ORDER)
    assert summary["correlation"]["incidents_built"] == 7
    assert summary["correlation"]["exact_log_trace_matches_total"] > 0
    assert summary["correlation"]["unexpected_service_edges_total"] > 0

    # Verify preprocessing caught injected quality issues honestly
    prep_l = summary["preprocessing_by_modality"]["logs"]
    prep_m = summary["preprocessing_by_modality"]["metrics"]
    prep_t = summary["preprocessing_by_modality"]["traces"]
    assert prep_l["quarantined"] >= 4  # malformed + dup + bad ts + missing msg
    assert prep_l["aliases_normalized"] >= 1
    assert prep_l["out_of_order_input_rows"] >= 1
    assert prep_m["quarantined"] >= 3  # dup + bad dtype + bad ts
    assert prep_m["aliases_normalized"] >= 1
    assert prep_t["quarantined"] >= 3  # dup + negative duration + missing trace_id
    assert prep_t["aliases_normalized"] >= 1

    # Verify raw data preserved separately from processed & model-ready
    assert (tmp_path / "raw" / "full_check" / "logs.jsonl").exists()
    assert (tmp_path / "processed" / "full_check" / "logs.parquet").exists()
    assert (tmp_path / "quarantine" / "full_check" / "logs_quarantine.jsonl").exists()

    # Verify processed schema & canonical service names
    logs_df = pd.read_parquet(tmp_path / "processed" / "full_check" / "logs.parquet")
    assert set(logs_df["service_name"].unique()).issubset(set(CANONICAL_SERVICES))
    assert str(logs_df["timestamp_utc"].dt.tz) == "UTC"
    assert logs_df["timestamp_utc"].is_monotonic_increasing
    assert {"trace_id", "scenario_id", "incident_id", "severity", "message"}.issubset(logs_df.columns)

    metrics_df = pd.read_parquet(tmp_path / "processed" / "full_check" / "metrics.parquet")
    assert set(metrics_df["service_name"].unique()).issubset(set(CANONICAL_SERVICES))
    assert metrics_df["has_missing_metric"].sum() >= 1  # missing value preserved, not silently dropped!
    assert {"cpu_usage", "memory_usage", "request_count", "error_rate", "response_latency_ms"}.issubset(metrics_df.columns)

    traces_df = pd.read_parquet(tmp_path / "processed" / "full_check" / "traces.parquet")
    assert (traces_df["duration_ms"] >= 0).all()
    assert {"trace_id", "span_id", "parent_span_id", "service_name", "operation_name", "start_timestamp_utc", "status"}.issubset(traces_df.columns)


def test_incident_records_and_timestamp_consistency(tmp_path: Path) -> None:
    run_synthetic_pipeline(
        run_id="inc_check",
        output_root=tmp_path,
        seed=7,
        duration_seconds=30,
        requests_per_second=3,
        scenarios=["normal_baseline", "repeated_auth_failures", "unexpected_service_communication", "abnormal_resource_consumption", "sudden_latency_spike", "abnormal_error_rate"],
    )
    inc_path = tmp_path / "model_ready" / "inc_check" / "incidents.json"
    incidents = json.loads(inc_path.read_text(encoding="utf-8"))
    assert len(incidents) == 5

    required_fields = {
        "incident_id", "scenario_name", "affected_service", "incident_start_time",
        "relevant_logs", "relevant_metrics", "relevant_traces",
        "expected_incident_category", "ground_truth_label", "correlation_note",
    }
    for rec in incidents:
        assert required_fields.issubset(rec.keys())
        assert rec["correlation_note"] == NON_CAUSAL_DISCLAIMER
        assert len(rec["relevant_logs"]) > 0
        assert len(rec["relevant_metrics"]) > 0
        assert len(rec["relevant_traces"]) > 0
        start_ts = pd.to_datetime(rec["incident_start_time"], utc=True)
        for lg in rec["relevant_logs"]:
            assert pd.to_datetime(lg["timestamp_utc"], utc=True) >= start_ts
            assert lg["incident_id"] == rec["incident_id"]

    # Check domain signals show up cleanly in correlation shifts
    by_name = {r["scenario_name"]: r for r in incidents}
    assert by_name["unexpected_service_communication"]["correlation_summary"]["unexpected_service_edges_observed"] > 0
    assert by_name["abnormal_resource_consumption"]["correlation_summary"]["affected_service_metric_shifts"]["cpu_usage"]["delta"] > 30.0
    assert by_name["sudden_latency_spike"]["correlation_summary"]["affected_service_metric_shifts"]["response_latency_ms"]["delta"] > 50.0
    assert by_name["abnormal_error_rate"]["correlation_summary"]["affected_service_metric_shifts"]["error_rate"]["delta"] > 0.25


def test_model_ready_exports_csv_json_parquet_match(tmp_path: Path) -> None:
    run_synthetic_pipeline(
        run_id="fmt_check",
        output_root=tmp_path,
        seed=99,
        duration_seconds=16,
        requests_per_second=2,
        scenarios=["normal_baseline", "high_request_frequency"],
        inject_quality_issues=False,
        include_json_windows=True,
    )
    mr_dir = tmp_path / "model_ready" / "fmt_check"
    df_pq = pd.read_parquet(mr_dir / "correlated_windows.parquet")
    df_csv = pd.read_csv(mr_dir / "correlated_windows.csv")
    json_rows = json.loads((mr_dir / "correlated_windows.json").read_text(encoding="utf-8"))
    manifest = json.loads((mr_dir / "dataset_manifest.json").read_text(encoding="utf-8"))

    assert len(df_pq) == len(df_csv) == len(json_rows) == manifest["row_counts"]["correlated_windows"]
    assert set(df_pq["ground_truth_label"].unique()) == {"normal", "simulated_high_request_frequency"}

    inc_pq = pd.read_parquet(mr_dir / "incidents.parquet")
    inc_csv = pd.read_csv(mr_dir / "incidents.csv")
    inc_json = json.loads((mr_dir / "incidents.json").read_text(encoding="utf-8"))
    assert len(inc_pq) == len(inc_csv) == len(inc_json) == 1

    # Verify checksums exist for every exported file
    assert len(manifest["checksums_sha256"]) == 6


def test_invalid_scenario_and_duration_raise_value_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Unknown scenario"):
        generate_synthetic_dataset(output_root=tmp_path, scenarios=["nonexistent_scenario"])
    with pytest.raises(ValueError, match="duration_seconds"):
        generate_synthetic_dataset(output_root=tmp_path, duration_seconds=2)


def test_repeated_execution_produces_identical_model_ready_counts(tmp_path: Path) -> None:
    s1 = run_synthetic_pipeline(
        run_id="idem_demo", output_root=tmp_path, seed=42, duration_seconds=20, requests_per_second=2,
        scenarios=["normal_baseline", "unusual_access_pattern"],
    )
    s2 = run_synthetic_pipeline(
        run_id="idem_demo", output_root=tmp_path, seed=42, duration_seconds=20, requests_per_second=2,
        scenarios=["normal_baseline", "unusual_access_pattern"],
    )
    assert s1["preprocessing_totals"] == s2["preprocessing_totals"]
    assert s1["correlation"] == s2["correlation"]
    assert s1["export"]["row_counts"] == s2["export"]["row_counts"]
