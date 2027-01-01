"""Phase 7 Part A: Build final normal, anomaly, root-cause, and remediation datasets with leakage-safe splits.

Splitting methodology:
- Strictly grouped at the `case_id` (fault-injection run) level so no two
  observations from the same failure experiment ever span train/val/test.
- Stratified by `(benchmark, fault_type)` using fixed seed `42` for reproducible
  ~70% / ~15% / ~15% class balance across Online Boutique, Sock Shop, and Train Ticket.
- Note on normal operations: pre-injection windows (`is_fault_window == False`)
  are labelled `pre_injection_baseline` (not guaranteed noise-free production health).
- Note on remediation: RCAEval contains ZERO recovery/remediation records. None are fabricated.
"""

from __future__ import annotations

import json
import random
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from correlation.correlation_utils import CORRELATED_WINDOWS_DIR  # noqa: E402
from incident_dataset.build_incident_dataset import (  # noqa: E402
    INCIDENTS_JSON_PATH,
    INCIDENTS_PARQUET_PATH,
)
from preprocessing.common import PROJECT_ROOT, REPORTS_DIR, atomic_write_parquet, format_bytes  # noqa: E402

FINAL_DIR = PROJECT_ROOT / "data" / "final"
NORMAL_DIR = FINAL_DIR / "normal_operations"
ANOMALY_DIR = FINAL_DIR / "anomalies"
ROOT_CAUSE_DIR = FINAL_DIR / "root_causes"
REMEDIATION_DIR = FINAL_DIR / "remediation"
SPLIT_ASSIGNMENTS_PATH = FINAL_DIR / "split_assignments.csv"

SEED = 42


def _assign_stratified_group_splits(incidents_df: pd.DataFrame, seed: int = SEED) -> pd.DataFrame:
    """Assign each case_id uniquely to train (~70%), val (~15%), or test (~15%)."""
    rng = random.Random(seed)
    assignments: dict[str, str] = {}

    # Each (benchmark, fault_type) stratum in RE2 has 15 cases -> 11/2/2 (~73/13/13%) or balanced 10/3/2
    strata = sorted(incidents_df.groupby(["benchmark", "fault_type"]).groups.keys())
    for idx, (bench, fault) in enumerate(strata):
        sub_ids = sorted(
            incidents_df.loc[
                (incidents_df["benchmark"] == bench) & (incidents_df["fault_type"] == fault),
                "case_id",
            ].astype(str).tolist()
        )
        rng.shuffle(sub_ids)
        n = len(sub_ids)
        if n >= 3:
            n_val = max(1, round(n * 0.15))
            n_test = max(1, round(n * 0.15))
            # Alternate slight rounding remainder across strata to hit ~189/41/40 overall
            if n == 15 and idx % 3 == 0:
                n_val, n_test = 3, 2
            elif n == 15 and idx % 3 == 1:
                n_val, n_test = 2, 3
            else:
                n_val, n_test = 2, 2
            n_train = n - n_val - n_test
        elif n == 2:
            n_train, n_val, n_test = 1, 0, 1
        else:
            n_train, n_val, n_test = 1, 0, 0

        for cid in sub_ids[:n_train]:
            assignments[cid] = "train"
        for cid in sub_ids[n_train : n_train + n_val]:
            assignments[cid] = "val"
        for cid in sub_ids[n_train + n_val :]:
            assignments[cid] = "test"

    split_df = incidents_df[
        ["incident_id", "case_id", "benchmark", "system", "fault_type", "root_cause_service", "repetition"]
    ].copy()
    split_df["split"] = split_df["case_id"].map(assignments)
    if split_df["split"].isna().any():
        raise RuntimeError("Some cases failed to receive a split assignment.")
    return split_df.sort_values(["split", "benchmark", "fault_type", "case_id"]).reset_index(drop=True)


def _write_partitioned_windows(
    split_df: pd.DataFrame,
    incidents_df: pd.DataFrame,
) -> dict[str, Any]:
    """Stream correlated service windows into split-specific normal & anomaly Parquet files."""
    label_lookup = incidents_df.set_index("case_id")[["incident_id", "fault_type", "root_cause_service"]].to_dict(
        orient="index"
    )
    split_stats: dict[str, dict[str, int]] = {
        s: {"normal_rows": 0, "anomaly_rows": 0, "cases": 0} for s in ("train", "val", "test")
    }

    for split_name in ("train", "val", "test"):
        cids = split_df.loc[split_df["split"] == split_name, "case_id"].astype(str).tolist()
        split_stats[split_name]["cases"] = len(cids)

        normal_frames: list[pd.DataFrame] = []
        anomaly_frames: list[pd.DataFrame] = []

        for cid in cids:
            wpath = CORRELATED_WINDOWS_DIR / f"{cid}.parquet"
            if not wpath.exists():
                continue
            df = pd.read_parquet(wpath)
            meta = label_lookup[cid]
            df["incident_id"] = meta["incident_id"]
            df["fault_type"] = meta["fault_type"]
            df["root_cause_service_label"] = meta["root_cause_service"]
            df["split"] = split_name

            norm = df.loc[~df["is_fault_window"]].copy()
            norm["operation_label"] = "pre_injection_baseline"
            norm["label_note"] = "Pre-injection period; absence of injected fault does not guarantee zero background errors."
            if len(norm) > 0:
                normal_frames.append(norm)

            anom = df.loc[df["is_fault_window"]].copy()
            anom["operation_label"] = "fault_injection_window"
            anom["label_note"] = "Confirmed post-injection window from RCAEval controlled fault experiment."
            if len(anom) > 0:
                anomaly_frames.append(anom)

        # Write atomically via PyArrow concatenation (keeps RAM tidy & schema consistent)
        norm_out = NORMAL_DIR / f"service_windows_normal_{split_name}.parquet"
        anom_out = ANOMALY_DIR / f"service_windows_anomaly_{split_name}.parquet"

        if normal_frames:
            n_df = pd.concat(normal_frames, ignore_index=True)
            atomic_write_parquet(n_df, norm_out, compression="zstd")
            split_stats[split_name]["normal_rows"] = int(len(n_df))
            del n_df
        del normal_frames

        if anomaly_frames:
            a_df = pd.concat(anomaly_frames, ignore_index=True)
            atomic_write_parquet(a_df, anom_out, compression="zstd")
            split_stats[split_name]["anomaly_rows"] = int(len(a_df))
            del a_df
        del anomaly_frames

    return split_stats


def _write_root_cause_splits(split_df: pd.DataFrame, incidents_df: pd.DataFrame) -> dict[str, int]:
    """Export incident-level root-cause datasets split strictly by case_id."""
    with INCIDENTS_JSON_PATH.open("r", encoding="utf-8") as f:
        incidents_json = json.load(f)
    json_by_case = {rec["case_id"]: rec for rec in incidents_json}
    counts: dict[str, int] = {}

    for split_name in ("train", "val", "test"):
        cids = set(split_df.loc[split_df["split"] == split_name, "case_id"].astype(str).tolist())
        sub_df = incidents_df.loc[incidents_df["case_id"].isin(cids)].copy()
        sub_df["split"] = split_name
        sub_df = sub_df.sort_values("incident_id").reset_index(drop=True)
        atomic_write_parquet(sub_df, ROOT_CAUSE_DIR / f"incidents_{split_name}.parquet", compression="zstd")

        sub_json = [
            {**json_by_case[cid], "split": split_name}
            for cid in sub_df["case_id"].astype(str).tolist()
        ]
        with (ROOT_CAUSE_DIR / f"incidents_{split_name}.json").open("w", encoding="utf-8") as f:
            json.dump(sub_json, f, indent=2)
        counts[split_name] = int(len(sub_df))

    return counts


def _write_remediation_limitation() -> None:
    """Explicitly document that RCAEval contains zero remediation/recovery records."""
    status = {
        "category": "remediation",
        "available_records": 0,
        "status": "unavailable_in_source_dataset",
        "source_checked": "phamquiluan/RCAEval (RE2 benchmark, 270 cases)",
        "required_future_schema": [
            "incident_id",
            "root_cause",
            "recovery_action",
            "recovery_result",
            "verification_evidence",
            "source_reference",
            "reviewed_by",
            "approved_for_training",
        ],
        "note": (
            "No fictional or synthetic remediation records were generated. "
            "New verified recovery records can be ingested via continuous_ingestion/ingest_incident.py."
        ),
        "adversarial_examples_available": 0,
        "adversarial_note": "No adversarial telemetry examples exist in RCAEval; none were fabricated.",
    }
    with (REMEDIATION_DIR / "remediation_status.json").open("w", encoding="utf-8") as f:
        json.dump(status, f, indent=2)

    (REMEDIATION_DIR / "README.md").write_text(
        "# Remediation Dataset Status\n\n"
        "- **Verified records available**: `0`\n"
        "- **Reason**: `phamquiluan/RCAEval` does not include recovery actions, runbooks, or resolution outcomes.\n"
        "- **Policy**: No fictional remediation solutions were fabricated.\n"
        "- **Future ingestion**: Use `continuous_ingestion/ingest_incident.py` once verified post-mortem recovery records exist.\n",
        encoding="utf-8",
    )


def prepare_final_datasets() -> dict[str, Any]:
    """Build all final Phase 7 datasets and leakage-safe partitions."""
    start = time.monotonic()
    for d in (FINAL_DIR, NORMAL_DIR, ANOMALY_DIR, ROOT_CAUSE_DIR, REMEDIATION_DIR):
        d.mkdir(parents=True, exist_ok=True)

    incidents_df = pd.read_parquet(INCIDENTS_PARQUET_PATH)
    split_df = _assign_stratified_group_splits(incidents_df, seed=SEED)
    split_df.to_csv(SPLIT_ASSIGNMENTS_PATH, index=False)

    print("[Phase 7A] Writing leakage-safe normal & anomaly Parquet splits...")
    win_stats = _write_partitioned_windows(split_df, incidents_df)

    print("[Phase 7A] Writing root-cause incident splits (Parquet + JSON)...")
    rc_counts = _write_root_cause_splits(split_df, incidents_df)

    print("[Phase 7A] Documenting unavailable remediation & adversarial categories...")
    _write_remediation_limitation()

    elapsed_s = round(time.monotonic() - start, 2)
    sizes = {
        "normal_operations_bytes": sum(p.stat().st_size for p in NORMAL_DIR.glob("*.parquet")),
        "anomalies_bytes": sum(p.stat().st_size for p in ANOMALY_DIR.glob("*.parquet")),
        "root_causes_bytes": sum(p.stat().st_size for p in ROOT_CAUSE_DIR.glob("*")),
    }
    summary = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "elapsed_seconds": elapsed_s,
        "random_seed": SEED,
        "split_method": "grouped_stratified_by_case_id_on_benchmark_and_fault_type",
        "total_cases": int(len(split_df)),
        "cases_per_split": {k: int(v) for k, v in split_df["split"].value_counts().to_dict().items()},
        "fault_distribution_by_split": {
            s: {str(k): int(v) for k, v in g["fault_type"].value_counts().sort_index().items()}
            for s, g in split_df.groupby("split")
        },
        "benchmark_distribution_by_split": {
            s: {str(k): int(v) for k, v in g["benchmark"].value_counts().sort_index().items()}
            for s, g in split_df.groupby("split")
        },
        "window_split_stats": win_stats,
        "root_cause_incident_counts": rc_counts,
        "remediation_records": 0,
        "adversarial_records": 0,
        "storage_bytes": sizes,
        "storage_human": {k: format_bytes(v) for k, v in sizes.items()},
    }
    with (FINAL_DIR / "dataset_summary.json").open("w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    print(
        f"[Phase 7A DONE] cases={summary['cases_per_split']} | "
        f"normal={sum(x['normal_rows'] for x in win_stats.values()):,} | "
        f"anomaly={sum(x['anomaly_rows'] for x in win_stats.values()):,} | "
        f"elapsed={elapsed_s:.2f}s"
    )
    return summary


def main() -> int:
    prepare_final_datasets()
    return 0


if __name__ == "__main__":
    sys.exit(main())
