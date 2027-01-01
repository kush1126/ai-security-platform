"""Unit and real-sample tests for distributed traces preprocessing."""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from preprocessing.preprocess_traces import preprocess_traces_file  # noqa: E402


def test_traces_relationships_aliases_dedup_fallback_and_quarantine(tmp_path: Path) -> None:
    raw_df = pd.DataFrame({
        "time": ["00:17", "00:17", "00:17", "00:17", "00:17", "00:17", "00:17"],
        "traceID": ["t1", "t1", "t1", "t2", "t3", None, "t4"],
        "spanID": ["s1", "s2", "s2", "s3", "s4", "s5", "s6"],
        "serviceName": [
            "frontendservice",     # OB alias -> frontend
            "checkoutservice",     # valid child of s1
            "checkoutservice",     # exact duplicate span -> quarantine
            "frontend-external",   # must NOT be merged into frontend
            "paymentservice",      # orphan parent -> incomplete trace t3
            "emailservice",        # missing traceID -> quarantine
            "adservice",           # negative duration -> quarantine
        ],
        "methodName": ["Get", "Place", "Place", "Entry", "Pay", "Send", "Ad"],
        "operationName": ["op1", "op2", "op2", "op3", "op4", "op5", "op6"],
        "parentSpanID": [None, "s1", "s1", None, "missing_parent", None, None],
        "startTimeMillis": [
            1708474641000,
            1708474641010,
            1708474641010,
            1708474641020,  # fallback from null startTime
            1708474641030,
            1708474641040,
            1708474641050,
        ],
        "startTime": [
            1708474641000100,
            1708474641010200,
            1708474641010200,
            None,           # triggers fallback to startTimeMillis
            1708474641030300,
            1708474641040400,
            1708474641050500,
        ],
        "duration": [5000, 2000, 2000, 1500, 800, 100, -10],
        "statusCode": [0, 2, 2, None, 0, 0, 0],
    })
    raw_path = tmp_path / "traces.parquet"
    raw_df.to_parquet(raw_path, index=False)

    out_dir = tmp_path / "processed"
    q_dir = tmp_path / "q"

    stats = preprocess_traces_file(
        raw_path,
        {"case_id": "test_traces_1", "dataset": "RE2-OB", "system": "ob", "inject_time_file": 1708474641},
        output_dir=out_dir,
        quarantine_dir=q_dir,
    )
    assert stats["status"] == "ok"
    assert stats["validation_passed"] is True
    assert stats["records_read"] == 7
    assert stats["valid_records"] == 4
    assert stats["quarantined_records"] == 3
    assert stats["exact_duplicate_spans"] == 1
    assert stats["timestamp_fallback_to_ms"] == 1
    assert stats["missing_parent_spans"] == 1
    assert stats["incomplete_traces"] == 1
    assert stats["service_alias_applied_count"] == 1
    assert stats["error_status_spans"] == 1

    proc = pd.read_parquet(out_dir / "test_traces_1.parquet")
    assert str(proc["start_time_utc"].dt.tz) == "UTC"
    assert "frontend" in set(proc["service_name"])
    assert "frontendservice" not in set(proc["service_name"])
    assert "frontend-external" in set(proc["service_name"])  # kept separate!
    assert proc.loc[proc["span_id"] == "s3", "timestamp_source"].iloc[0] == "startTimeMillis_ms"
    assert bool(proc.loc[proc["span_id"] == "s4", "has_missing_parent"].iloc[0]) is True
    assert bool(proc.loc[proc["span_id"] == "s4", "is_incomplete_trace"].iloc[0]) is True
    assert bool(proc.loc[proc["span_id"] == "s1", "is_root_span"].iloc[0]) is True
    assert bool(proc.loc[proc["span_id"] == "s2", "is_error_status"].iloc[0]) is True
    assert pd.isna(proc.loc[proc["span_id"] == "s3", "is_error_status"].iloc[0])
    assert proc.loc[proc["span_id"] == "s1", "duration_ms"].iloc[0] == pytest.approx(5.0)

    q_df = pd.read_parquet(q_dir / "test_traces_1.parquet")
    reasons = set(q_df["quarantine_reason"].tolist())
    assert "exact_duplicate_span" in reasons
    assert "missing_trace_id" in reasons
    assert "invalid_duration" in reasons


def test_traces_real_rcaeval_tt_null_attributes(tmp_path: Path) -> None:
    raw_path = PROJECT_ROOT / "data" / "raw" / "rcaeval" / "re2tt_ts-order-service_socket_2" / "traces.parquet"
    if not raw_path.exists():
        pytest.skip("Real RE2-TT sample not present")

    stats = preprocess_traces_file(
        raw_path,
        {"case_id": "re2tt_ts-order-service_socket_2", "dataset": "RE2-TT", "system": "tt", "inject_time_file": 1706062900},
        output_dir=tmp_path / "out",
        quarantine_dir=tmp_path / "q",
    )
    assert stats["status"] == "ok"
    assert stats["validation_passed"] is True
    assert stats["valid_records"] + stats["quarantined_records"] == stats["records_read"]
    assert stats["null_method_name"] == stats["valid_records"]
    assert stats["null_status_code"] == stats["valid_records"]
    assert stats["service_alias_applied_count"] == 0
