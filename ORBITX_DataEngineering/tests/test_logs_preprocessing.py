"""Unit and real-sample tests for logs preprocessing."""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from preprocessing.preprocess_logs import preprocess_logs_file  # noqa: E402


def test_logs_timestamps_levels_duplicates_and_quarantine(tmp_path: Path) -> None:
    raw_df = pd.DataFrame({
        "timestamp": [
            1708474642,          # valid Spring Boot INFO
            1708474641,          # valid repeated event #1 (out of order to test sorting)
            1708474641,          # valid repeated event #2 (exact duplicate in same second)
            1708474643,          # missing message -> quarantine
            1708474644,          # blank message -> quarantine
            -500,                # invalid timestamp -> quarantine
            1708474645,          # missing service -> quarantine
            1708474646,          # Go logfmt level=error
        ],
        "container_name": [
            "ts-route-service",
            "frontend",
            "frontend",
            "user",
            "user",
            "cartservice",
            None,
            "catalogue",
        ],
        "message": [
            "2024-01-24 02:09:39.999  INFO 1 --- [io-11178-exec-7] RouteController : ok",
            "conversion request successful",
            "conversion request successful",
            None,
            "   ",
            "bad timestamp message",
            "missing service message",
            "ts=2024-01-18T22:09:00.123Z caller=logging.go:85 level=error msg=timeout",
        ],
    })
    raw_path = tmp_path / "logs.parquet"
    raw_df.to_parquet(raw_path, index=False)

    out_dir = tmp_path / "processed"
    q_dir = tmp_path / "quarantine"
    meta = {"case_id": "test_logs_1", "dataset": "RE2-TT", "system": "tt", "inject_time_file": 1708474642}

    stats = preprocess_logs_file(raw_path, meta, output_dir=out_dir, quarantine_dir=q_dir)
    assert stats["status"] == "ok"
    assert stats["validation_passed"] is True
    assert stats["records_read"] == 8
    assert stats["valid_records"] == 4
    assert stats["quarantined_records"] == 4
    assert stats["valid_records"] + stats["quarantined_records"] == stats["records_read"]
    assert stats["duplicate_records"] == 1
    assert stats["embedded_timestamp_extracted"] == 2

    proc = pd.read_parquet(out_dir / "test_logs_1.parquet")
    assert str(proc["timestamp_utc"].dt.tz) == "UTC"
    assert proc["timestamp_utc"].is_monotonic_increasing
    # Both repeated events preserved; second flagged as exact duplicate
    assert (proc["message"] == "conversion request successful").sum() == 2
    assert proc["is_exact_duplicate"].sum() == 1
    assert proc.loc[proc["log_level"] == "INFO", "is_fault_window"].iloc[0] is True or bool(
        proc.loc[proc["log_level"] == "INFO", "is_fault_window"].iloc[0]
    )
    assert "ERROR" in proc["log_level"].dropna().tolist()

    q = pd.read_parquet(q_dir / "test_logs_1.parquet")
    reasons = set(q["quarantine_reason"].tolist())
    assert "missing_message" in reasons
    assert "blank_message" in reasons
    assert "invalid_timestamp" in reasons
    assert "missing_service" in reasons


def test_logs_missing_required_column_returns_error(tmp_path: Path) -> None:
    bad_df = pd.DataFrame({"timestamp": [1708474641], "message": ["hello"]})
    raw_path = tmp_path / "logs.parquet"
    bad_df.to_parquet(raw_path, index=False)

    stats = preprocess_logs_file(
        raw_path,
        {"case_id": "bad_schema", "dataset": "RE2-OB", "system": "ob"},
        output_dir=tmp_path / "out",
        quarantine_dir=tmp_path / "q",
    )
    assert stats["status"] == "error"
    assert any("missing_required_columns" in e for e in stats["errors"])


def test_logs_real_rcaeval_ss_sample_reconciles(tmp_path: Path) -> None:
    raw_path = PROJECT_ROOT / "data" / "raw" / "rcaeval" / "re2ss_user_loss_1" / "logs.parquet"
    if not raw_path.exists():
        pytest.skip("Real RE2-SS sample not present")

    stats = preprocess_logs_file(
        raw_path,
        {"case_id": "re2ss_user_loss_1", "dataset": "RE2-SS", "system": "ss", "inject_time_file": 1705616460},
        output_dir=tmp_path / "out",
        quarantine_dir=tmp_path / "q",
    )
    assert stats["status"] == "ok"
    assert stats["validation_passed"] is True
    assert stats["valid_records"] + stats["quarantined_records"] == stats["records_read"]
    assert stats["missing_message"] == 1019
    assert stats["quarantined_records"] >= 1019
