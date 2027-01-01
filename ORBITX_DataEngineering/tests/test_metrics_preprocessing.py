"""Unit and real-sample tests for metrics preprocessing (wide & long formats)."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from preprocessing.preprocess_metrics import preprocess_metrics_file  # noqa: E402


def test_metrics_preserves_nan_and_outliers_quarantines_inf_and_bad_ts(tmp_path: Path) -> None:
    raw_df = pd.DataFrame({
        "time": [1708474642, 1708474641, 1708474641, -1],
        "frontend_cpu": [99.9, 10.0, 10.0, 5.0],       # 99.9 spike must be preserved!
        "frontend_mem": [np.nan, 20.0, np.inf, 12.0],  # NaN kept, inf quarantined
        "frontend_latency-50": [1.5, 2.0, 2.5, 3.0],
        "frontend_diskio": [100.0, 101.0, 102.0, 103.0],
    })
    raw_path = tmp_path / "metrics.parquet"
    raw_df.to_parquet(raw_path, index=False)

    wide_dir = tmp_path / "wide"
    long_dir = tmp_path / "long"
    q_dir = tmp_path / "q"

    stats, mappings = preprocess_metrics_file(
        raw_path,
        {"case_id": "test_metrics_1", "dataset": "RE2-OB", "system": "ob", "inject_time_file": 1708474642},
        wide_output_dir=wide_dir,
        long_output_dir=long_dir,
        quarantine_dir=q_dir,
    )
    assert stats["status"] == "ok"
    assert stats["wide_validation_passed"] is True
    assert stats["long_validation_passed"] is True
    assert stats["records_read_rows"] == 4
    assert stats["valid_wide_rows"] == 3
    assert stats["invalid_timestamp_rows"] == 1
    assert stats["duplicate_timestamp_rows"] == 1
    assert stats["infinite_metric_cells"] == 1
    assert stats["quarantined_records"] == 2  # 1 bad ts row + 1 inf cell
    assert stats["valid_long_measurements"] == 3 * 4

    wide = pd.read_parquet(wide_dir / "test_metrics_1.parquet")
    assert wide["timestamp_utc"].is_monotonic_increasing
    assert str(wide["timestamp_utc"].dt.tz) == "UTC"
    # Spike preserved & renamed cleanly
    assert wide["frontend__cpu"].max() == pytest.approx(99.9)
    assert "frontend__memory" in wide.columns
    assert "frontend__latency_p50" in wide.columns
    assert "frontend__disk_io" in wide.columns
    # Original NaN preserved
    assert wide["frontend__memory"].isna().sum() == 2  # 1 original NaN + 1 masked inf (original quarantined)

    long_df = pd.read_parquet(long_dir / "test_metrics_1.parquet")
    assert long_df["is_duplicate_measurement"].sum() == 4
    assert "frontend_latency-50" in set(long_df["original_column_name"].astype(str))
    assert len(mappings) == 4

    q_df = pd.read_parquet(q_dir / "test_metrics_1.parquet")
    reasons = set(q_df["quarantine_reason"].tolist())
    assert "invalid_timestamp" in reasons
    assert "infinite_value" in reasons


def test_metrics_non_numeric_string_column_quarantined(tmp_path: Path) -> None:
    raw_df = pd.DataFrame({
        "time": [1708474641, 1708474642],
        "adservice_cpu": ["12.5", "not_a_number"],
    })
    raw_path = tmp_path / "metrics.parquet"
    raw_df.to_parquet(raw_path, index=False)

    stats, _ = preprocess_metrics_file(
        raw_path,
        {"case_id": "test_non_num", "dataset": "RE2-OB", "system": "ob"},
        wide_output_dir=tmp_path / "wide",
        long_output_dir=tmp_path / "long",
        quarantine_dir=tmp_path / "q",
    )
    assert stats["status"] == "ok"
    assert stats["non_numeric_metric_cells"] == 1
    assert stats["quarantined_records"] == 1


def test_metrics_real_rcaeval_ob_sample(tmp_path: Path) -> None:
    raw_path = PROJECT_ROOT / "data" / "raw" / "rcaeval" / "re2ob_checkoutservice_cpu_2" / "metrics.parquet"
    if not raw_path.exists():
        pytest.skip("Real RE2-OB sample not present")

    stats, _ = preprocess_metrics_file(
        raw_path,
        {"case_id": "re2ob_checkoutservice_cpu_2", "dataset": "RE2-OB", "system": "ob", "inject_time_file": 1708475361},
        wide_output_dir=tmp_path / "wide",
        long_output_dir=tmp_path / "long",
        quarantine_dir=tmp_path / "q",
    )
    assert stats["status"] == "ok"
    assert stats["wide_validation_passed"] is True
    assert stats["long_validation_passed"] is True
    assert stats["valid_long_measurements"] == stats["valid_wide_rows"] * stats["metric_columns_count"]
