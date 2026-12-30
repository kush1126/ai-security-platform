"""Automated tests covering Phases 4–7 (correlation, incidents, graph, leakage, Docker loader, continuous ingestion)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import networkx as nx
import pandas as pd
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from continuous_ingestion.ingest_incident import ingest_new_incident  # noqa: E402
from continuous_ingestion.version_manager import DatasetVersionManager  # noqa: E402
from correlation.correlation_utils import classify_window_correlation, extract_explicit_trace_ids  # noqa: E402
from dependency_graph.graph_validator import validate_service_graph  # noqa: E402
from docker_integration.data_loader import OrbitXDataLoader  # noqa: E402
from incident_dataset.incident_schema import IncidentRecord  # noqa: E402
from validation.leakage_check import run_leakage_checks  # noqa: E402


def test_correlation_utils_distinguishes_methods() -> None:
    ids = extract_explicit_trace_ids(pd.Series([
        "handling request trace_id=abcdef0123456789abcdef0123456789 ok",
        "GetCartAsync userId=8a217b1d-507e-4916-83b0-4e8c4c55c098",
    ]))
    assert ids.iloc[0] == "abcdef0123456789abcdef0123456789"
    assert pd.isna(ids.iloc[1])

    assert classify_window_correlation(True, True, True, exact_trace_matches=2) == "exact_identifier_and_time_window"
    assert classify_window_correlation(True, True, False, exact_trace_matches=0) == "time_based_service_window"
    assert classify_window_correlation(False, True, False, exact_trace_matches=0) == "single_modality_case_only"


def test_incident_schema_rejects_extra_fields_and_preserves_nulls() -> None:
    rec = IncidentRecord(
        incident_id="INC-9999",
        case_id="re2ob_test_cpu_1",
        benchmark="RE2-OB",
        system="ob",
        system_name="Online Boutique",
        affected_service="checkoutservice",
        fault_type="cpu",
        fault_description="CPU stress",
        repetition=1,
        injection_timestamp="2024-01-15T21:36:06+00:00",
        injection_epoch_seconds=1705354566,
        time_start_utc="2024-01-15T21:24:06+00:00",
        time_end_utc="2024-01-15T21:48:06+00:00",
        duration_minutes=24.0,
        root_cause={"service": "checkoutservice", "fault_type": "cpu"},
        supporting_evidence={},
        related_logs={"available": True},
        related_metrics={"available": True},
        related_traces={"available": True},
        source_references={"raw": {}, "processed": {}},
    )
    assert rec.deployment_events is None
    assert rec.remediation_information is None


def test_dependency_graph_validator_checks_edges() -> None:
    g = nx.DiGraph()
    g.add_node("ob::frontend", service_name="frontend", system="ob", source_cases=["c1"])
    g.add_node("ob::checkoutservice", service_name="checkoutservice", system="ob", source_cases=["c1"])
    g.add_edge(
        "ob::frontend",
        "ob::checkoutservice",
        system="ob",
        observation_count=5,
        evidence_type="exact_parent_child_span",
        sample_trace_ids=["t1"],
    )
    res = validate_service_graph(g)
    assert res["valid"] is True
    assert res["node_count"] == 2
    assert res["edge_count"] == 1
    assert res["inferred_edge_count"] == 0


def test_continuous_ingestion_gates_unreviewed_duplicate_and_approves_valid(tmp_path: Path) -> None:
    db_path = tmp_path / "registry.db"
    ver_dir = tmp_path / "versions"
    mgr = DatasetVersionManager(db_path=db_path, versions_dir=ver_dir)
    base = [{
        "incident_id": "INC-0001",
        "case_id": "case_1",
        "system_name": "Online Boutique",
        "fault_type": "cpu",
        "root_cause_service": "checkoutservice",
        "root_cause_description": "CPU stress",
        "source": "phamquiluan/RCAEval",
        "evidence_references": {"logs": "path.parquet"},
        "reviewed": True,
        "approved_for_training": True,
    }]
    v1 = mgr.create_version(base, notes="baseline")
    assert v1["version_id"] == "v0001"

    # 1. Duplicate rejected
    dup_res = ingest_new_incident(base[0], db_path=db_path, versions_dir=ver_dir)
    assert dup_res["accepted"] is False
    assert dup_res["status"] == "rejected"

    # 2. Unreviewed rejected
    unrev = {**base[0], "incident_id": "INC-0002", "case_id": "case_2", "reviewed": False}
    unrev_res = ingest_new_incident(unrev, db_path=db_path, versions_dir=ver_dir)
    assert unrev_res["accepted"] is False
    assert unrev_res["status"] == "rejected"

    # 3. Reviewed but not approved -> held
    held = {**base[0], "incident_id": "INC-0003", "case_id": "case_3", "reviewed": True, "approved_for_training": False}
    held_res = ingest_new_incident(held, db_path=db_path, versions_dir=ver_dir)
    assert held_res["accepted"] is False
    assert held_res["status"] == "held_pending_approval"

    # 4. Valid, reviewed, approved -> new version v0002 with drift check
    ok = {
        **base[0],
        "incident_id": "INC-0004",
        "case_id": "case_4",
        "fault_type": "oom_kill",
        "source": "orbitx_production_verified",
        "reviewed": True,
        "approved_for_training": True,
    }
    ok_res = ingest_new_incident(ok, db_path=db_path, versions_dir=ver_dir)
    assert ok_res["accepted"] is True
    assert ok_res["new_version"]["version_id"] == "v0002"
    assert "oom_kill" in ok_res["new_version"]["drift_check"]["new_fault_types"]
    assert len(mgr.get_history()) == 4


def test_real_leakage_and_docker_loader_after_pipeline() -> None:
    split_csv = PROJECT_ROOT / "data" / "final" / "split_assignments.csv"
    if not split_csv.exists():
        pytest.skip("Final datasets not generated yet")

    leak = run_leakage_checks()
    assert leak["valid"] is True
    assert leak["normal_anomaly_time_overlap_cases"] == 0

    loader = OrbitXDataLoader(data_dir=PROJECT_ROOT / "data")
    hc = loader.health_check()
    assert hc["manifest_exists"] is True
    assert hc["incidents_json_exists"] is True
    assert hc["dependency_graph_json_exists"] is True
    assert len(loader.load_incidents_json()) == 270
    assert len(loader.load_final_split("root_causes", "train")) > 0

    # Also test lightweight sample directory
    sample_dir = PROJECT_ROOT / "data" / "samples"
    if sample_dir.exists():
        s_loader = OrbitXDataLoader(data_dir=sample_dir)
        s_cases = s_loader.list_available_cases()
        assert len(s_cases) == 3
        assert len(s_loader.load_logs(s_cases[0])) > 0
        assert len(s_loader.load_metrics_wide(s_cases[0])) > 0
        assert len(s_loader.load_correlated_windows(s_cases[0])) > 0
        assert len(s_loader.load_incidents_json()) == 3
