"""Check cross-split data leakage across Phase 7 final datasets."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pandas as pd

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from dataset_preparation.prepare_final_datasets import (  # noqa: E402
    ANOMALY_DIR,
    NORMAL_DIR,
    ROOT_CAUSE_DIR,
    SPLIT_ASSIGNMENTS_PATH,
)


def run_leakage_checks(
    split_csv: Path = SPLIT_ASSIGNMENTS_PATH,
    normal_dir: Path = NORMAL_DIR,
    anomaly_dir: Path = ANOMALY_DIR,
    root_cause_dir: Path = ROOT_CAUSE_DIR,
) -> dict[str, Any]:
    """Verify zero case_id or incident_id overlap across train, val, and test splits."""
    errors: list[str] = []
    splits = ("train", "val", "test")

    assign_df = pd.read_csv(split_csv)
    assign_sets = {
        s: set(assign_df.loc[assign_df["split"] == s, "case_id"].astype(str)) for s in splits
    }
    assign_overlaps = {
        "train_val": sorted(assign_sets["train"] & assign_sets["val"]),
        "train_test": sorted(assign_sets["train"] & assign_sets["test"]),
        "val_test": sorted(assign_sets["val"] & assign_sets["test"]),
    }
    for k, vals in assign_overlaps.items():
        if vals:
            errors.append(f"split_assignment_overlap:{k}:{len(vals)}")

    # Check actual Parquet files for normal, anomaly, and root-cause splits
    dataset_checks: dict[str, Any] = {}
    for label, directory, pattern in [
        ("normal_operations", normal_dir, "service_windows_normal_{s}.parquet"),
        ("anomalies", anomaly_dir, "service_windows_anomaly_{s}.parquet"),
        ("root_causes", root_cause_dir, "incidents_{s}.parquet"),
    ]:
        case_sets: dict[str, set[str]] = {}
        inc_sets: dict[str, set[str]] = {}
        ts_mismatch = 0
        for s in splits:
            p = directory / pattern.format(s=s)
            if not p.exists():
                errors.append(f"missing_split_file:{p.name}")
                case_sets[s] = set()
                inc_sets[s] = set()
                continue
            df = pd.read_parquet(p, columns=["case_id", "incident_id", "split"])
            case_sets[s] = set(df["case_id"].astype(str).unique().tolist())
            inc_sets[s] = set(df["incident_id"].astype(str).unique().tolist())
            if not (df["split"].astype(str) == s).all():
                errors.append(f"wrong_split_tag_in:{p.name}")
            if not case_sets[s].issubset(assign_sets[s]):
                errors.append(f"case_not_in_assigned_split:{p.name}")

        ov_case = {
            "train_val": len(case_sets["train"] & case_sets["val"]),
            "train_test": len(case_sets["train"] & case_sets["test"]),
            "val_test": len(case_sets["val"] & case_sets["test"]),
        }
        ov_inc = {
            "train_val": len(inc_sets["train"] & inc_sets["val"]),
            "train_test": len(inc_sets["train"] & inc_sets["test"]),
            "val_test": len(inc_sets["val"] & inc_sets["test"]),
        }
        for pair, cnt in ov_case.items():
            if cnt > 0:
                errors.append(f"case_leakage:{label}:{pair}:{cnt}")
        for pair, cnt in ov_inc.items():
            if cnt > 0:
                errors.append(f"incident_leakage:{label}:{pair}:{cnt}")

        dataset_checks[label] = {
            "cases_per_split": {s: len(case_sets[s]) for s in splits},
            "case_overlaps": ov_case,
            "incident_overlaps": ov_inc,
            "timestamp_mismatch_count": ts_mismatch,
        }

    # Check exact time-window separation between normal (pre) and anomaly (post) per case
    normal_all = pd.concat(
        [
            pd.read_parquet(normal_dir / f"service_windows_normal_{s}.parquet", columns=["case_id", "timestamp_second_utc"])
            for s in splits if (normal_dir / f"service_windows_normal_{s}.parquet").exists()
        ],
        ignore_index=True,
    )
    anomaly_all = pd.concat(
        [
            pd.read_parquet(anomaly_dir / f"service_windows_anomaly_{s}.parquet", columns=["case_id", "timestamp_second_utc"])
            for s in splits if (anomaly_dir / f"service_windows_anomaly_{s}.parquet").exists()
        ],
        ignore_index=True,
    )
    n_max = normal_all.groupby("case_id")["timestamp_second_utc"].max()
    a_min = anomaly_all.groupby("case_id")["timestamp_second_utc"].min()
    joined = pd.concat([n_max.rename("normal_max"), a_min.rename("anomaly_min")], axis=1).dropna()
    time_overlap_cases = int((joined["normal_max"] >= joined["anomaly_min"]).sum())
    if time_overlap_cases > 0:
        errors.append(f"normal_anomaly_time_overlap_cases:{time_overlap_cases}")

    return {
        "valid": len(errors) == 0,
        "assignment_overlaps": assign_overlaps,
        "dataset_checks": dataset_checks,
        "normal_anomaly_time_overlap_cases": time_overlap_cases,
        "errors": errors,
    }
