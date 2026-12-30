"""Build a lightweight, representative sample data package in data/samples/ for Docker dev."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pandas as pd

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from preprocessing.common import MANIFEST_CSV_PATH, PROJECT_ROOT, format_bytes  # noqa: E402

SAMPLES_DIR = PROJECT_ROOT / "data" / "samples"
SAMPLE_CASES = [
    "re2ob_checkoutservice_cpu_2",      # Complete 3-modality Online Boutique (smallest OB)
    "re2ss_user_loss_1",                # Sock Shop (no traces, real null messages)
    "re2tt_ts-order-service_socket_2",  # Complete 3-modality Train Ticket (smallest TT)
]


def _copy_if_exists(src: Path, dst: Path) -> None:
    if src.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def build_sample_package() -> dict[str, object]:
    """Copy representative real RE2 artifacts preserving exact OrbitXDataLoader layout."""
    if SAMPLES_DIR.exists():
        shutil.rmtree(SAMPLES_DIR)
    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)

    # Filtered manifest
    manifest = pd.read_csv(MANIFEST_CSV_PATH)
    sample_manifest = manifest[manifest["case_id"].isin(SAMPLE_CASES)].copy()
    raw_out = SAMPLES_DIR / "raw"
    raw_out.mkdir(parents=True, exist_ok=True)
    sample_manifest.to_csv(raw_out / "re2_collection_manifest.csv", index=False)
    with (raw_out / "re2_collection_manifest.json").open("w", encoding="utf-8") as f:
        json.dump(
            sample_manifest.astype(object).where(pd.notna(sample_manifest), None).to_dict(orient="records"),
            f,
            indent=2,
            allow_nan=False,
        )

    # Per-case processed & correlated artifacts
    data_root = PROJECT_ROOT / "data"
    for cid in SAMPLE_CASES:
        _copy_if_exists(data_root / "processed/logs" / f"{cid}.parquet", SAMPLES_DIR / "processed/logs" / f"{cid}.parquet")
        _copy_if_exists(data_root / "processed/metrics/wide" / f"{cid}.parquet", SAMPLES_DIR / "processed/metrics/wide" / f"{cid}.parquet")
        _copy_if_exists(data_root / "processed/metrics/long" / f"{cid}.parquet", SAMPLES_DIR / "processed/metrics/long" / f"{cid}.parquet")
        _copy_if_exists(data_root / "processed/traces" / f"{cid}.parquet", SAMPLES_DIR / "processed/traces" / f"{cid}.parquet")
        _copy_if_exists(data_root / "correlated/service_windows" / f"{cid}.parquet", SAMPLES_DIR / "correlated/service_windows" / f"{cid}.parquet")
        _copy_if_exists(data_root / "correlated/case_summaries" / f"{cid}.json", SAMPLES_DIR / "correlated/case_summaries" / f"{cid}.json")

    _copy_if_exists(data_root / "processed/service_reference_table.csv", SAMPLES_DIR / "processed/service_reference_table.csv")
    _copy_if_exists(data_root / "processed/metrics/column_mapping.parquet", SAMPLES_DIR / "processed/metrics/column_mapping.parquet")

    # Filtered correlation index & incidents
    corr_idx = pd.read_parquet(data_root / "correlated/correlation_index.parquet")
    corr_idx[corr_idx["case_id"].isin(SAMPLE_CASES)].to_parquet(
        SAMPLES_DIR / "correlated/correlation_index.parquet", index=False, compression="zstd"
    )

    inc_df = pd.read_parquet(data_root / "incidents/incidents.parquet")
    sample_inc_df = inc_df[inc_df["case_id"].isin(SAMPLE_CASES)].copy()
    (SAMPLES_DIR / "incidents").mkdir(parents=True, exist_ok=True)
    sample_inc_df.to_parquet(SAMPLES_DIR / "incidents/incidents.parquet", index=False, compression="zstd")

    with (data_root / "incidents/incidents.json").open("r", encoding="utf-8") as f:
        all_inc = json.load(f)
    with (SAMPLES_DIR / "incidents/incidents.json").open("w", encoding="utf-8") as f:
        json.dump([r for r in all_inc if r["case_id"] in SAMPLE_CASES], f, indent=2)

    # Full dependency graph (already tiny!) + split assignments
    for rel in (
        "dependency_graph/service_dependency_graph.json",
        "dependency_graph/service_dependency_graph.graphml",
        "dependency_graph/services.csv",
        "dependency_graph/service_relationships.csv",
        "final/remediation/remediation_status.json",
        "final/remediation/README.md",
    ):
        _copy_if_exists(data_root / rel, SAMPLES_DIR / rel)

    splits = pd.read_csv(data_root / "final/split_assignments.csv")
    splits[splits["case_id"].isin(SAMPLE_CASES)].to_csv(SAMPLES_DIR / "final/split_assignments.csv", index=False)

    total_bytes = sum(p.stat().st_size for p in SAMPLES_DIR.rglob("*") if p.is_file())
    summary = {
        "sample_cases": SAMPLE_CASES,
        "sample_dir": str(SAMPLES_DIR),
        "total_bytes": int(total_bytes),
        "total_human": format_bytes(total_bytes),
    }
    print(f"[Sample Package DONE] cases={len(SAMPLE_CASES)} | size={summary['total_human']} | dir={SAMPLES_DIR}")
    return summary


if __name__ == "__main__":
    build_sample_package()
