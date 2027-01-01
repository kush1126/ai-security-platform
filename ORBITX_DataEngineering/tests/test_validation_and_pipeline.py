"""Tests for validation helpers, idempotent re-execution, and missing-file resilience."""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from preprocessing.preprocess_logs import preprocess_logs_file  # noqa: E402
from preprocessing.preprocess_metrics import preprocess_metrics_file  # noqa: E402
from preprocessing.preprocess_traces import preprocess_traces_file  # noqa: E402
from preprocessing.run_preprocessing import run_pipeline  # noqa: E402
from preprocessing.validation import (  # noqa: E402
    validate_metric_values,
    validate_parquet_readable,
    validate_trace_relationships,
)


def test_validation_helpers_catch_empty_corrupt_and_inf(tmp_path: Path) -> None:
    empty_file = tmp_path / "empty.parquet"
    empty_file.write_bytes(b"")
    ok, info = validate_parquet_readable(empty_file)
    assert ok is False
    assert info["error"] == "empty_file_zero_bytes"

    corrupt_file = tmp_path / "corrupt.parquet"
    corrupt_file.write_bytes(b"not a valid parquet file")
    ok, _ = validate_parquet_readable(corrupt_file)
    assert ok is False

    mres = validate_metric_values(pd.Series([1.0, None, float("inf"), "abc"]))
    assert mres["missing_count"] == 1
    assert mres["infinite_count"] == 1
    assert mres["non_numeric_count"] == 1
    assert mres["invalid_count"] == 2

    tdf = pd.DataFrame({
        "trace_id": ["t1", "t1", "t2"],
        "span_id": ["s1", "s2", "s3"],
        "parent_span_id": [None, "s2", "missing"],  # s2 self-parent, s3 orphan
    })
    tres = validate_trace_relationships(tdf)
    assert tres["self_parent_span_count"] == 1
    assert tres["missing_parent_span_count"] == 1
    assert tres["incomplete_trace_count"] == 1


def test_repeated_execution_is_idempotent_no_duplicates(tmp_path: Path) -> None:
    logs_raw = tmp_path / "logs.parquet"
    pd.DataFrame({
        "timestamp": [1708474641, 1708474642, 1708474643],
        "container_name": ["frontend", "frontend", "frontend"],
        "message": ["ok", "ok", None],
    }).to_parquet(logs_raw, index=False)

    out_dir = tmp_path / "out_logs"
    q_dir = tmp_path / "q_logs"
    meta = {"case_id": "idem_case", "dataset": "RE2-OB", "system": "ob", "inject_time_file": 1708474642}

    s1 = preprocess_logs_file(logs_raw, meta, output_dir=out_dir, quarantine_dir=q_dir)
    s2 = preprocess_logs_file(logs_raw, meta, output_dir=out_dir, quarantine_dir=q_dir)

    assert s1["valid_records"] == s2["valid_records"] == 2
    assert s1["quarantined_records"] == s2["quarantined_records"] == 1
    assert len(list(out_dir.glob("*.parquet"))) == 1
    assert len(list(q_dir.glob("*.parquet"))) == 1


def test_pipeline_handles_missing_files_without_stopping() -> None:
    # Includes re2tt_ts-auth-service_cpu_1 (missing logs) and re2ss_user_loss_1 (no traces)
    summary = run_pipeline(
        case_ids=["re2tt_ts-auth-service_cpu_1", "re2ss_user_loss_1"],
        write_reports=False,
    )
    assert summary["logs"]["files_processed"] == 1
    assert summary["logs"]["files_missing_skipped"] == 1
    assert "re2tt_ts-auth-service_cpu_1" in summary["logs"]["missing_cases"]
    assert summary["metrics"]["files_processed"] == 2
    assert summary["traces"]["files_processed"] == 1
    assert summary["traces"]["files_missing_skipped"] == 1
    assert summary["logs"]["error_files"] == 0
    assert summary["metrics"]["error_files"] == 0
    assert summary["traces"]["error_files"] == 0
