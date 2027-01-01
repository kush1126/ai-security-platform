"""Phase 2: Download, verify, and catalogue the complete RCAEval RE2 benchmark.

This script:
1. Reuses the Phase 1 metadata index (`reports/rcaeval_metadata/cases.parquet`)
   and pinned repository commit SHA (`reports/phase1_rcaeval_inspection.json`).
2. Checks available disk space before downloading.
3. Downloads the RE2 suite (RE2-OB, RE2-SS, RE2-TT) into `data/raw/rcaeval/`
   keeping all original Parquet and text files completely unchanged.
4. Verifies every downloaded file (existence, size, Parquet footer readability,
   `inject_time.txt` agreement, and row-count agreement with `cases.parquet`).
5. Produces:
   - `data/raw/re2_collection_manifest.csv`
   - `data/raw/re2_collection_manifest.json`
   - `reports/phase2_collection_report.json`
   - `reports/phase2_collection_report.md`
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Increase timeouts so transient HF HEAD latency doesn't abort large resumable snapshots.
os.environ.setdefault("HF_HUB_ETAG_TIMEOUT", "60")
os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "120")

import pandas as pd
import pyarrow.parquet as pq
from huggingface_hub import snapshot_download

REPO_ID = "phamquiluan/RCAEval"
REPO_TYPE = "dataset"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = PROJECT_ROOT / "reports"
PHASE1_REPORT_PATH = REPORTS_DIR / "phase1_rcaeval_inspection.json"
INDEX_PATH = REPORTS_DIR / "rcaeval_metadata" / "cases.parquet"

DATA_RAW_DIR = PROJECT_ROOT / "data" / "raw"
RAW_RCAEVAL_DIR = DATA_RAW_DIR / "rcaeval"
LIVE_TELEMETRY_DIR = DATA_RAW_DIR / "live_telemetry"

MANIFEST_CSV_PATH = DATA_RAW_DIR / "re2_collection_manifest.csv"
MANIFEST_JSON_PATH = DATA_RAW_DIR / "re2_collection_manifest.json"
REPORT_JSON_PATH = REPORTS_DIR / "phase2_collection_report.json"
REPORT_MD_PATH = REPORTS_DIR / "phase2_collection_report.md"

SAFETY_DISK_BUFFER_BYTES = 5 * 1024**3  # 5 GiB safety headroom


def format_bytes(num_bytes: int) -> str:
    """Convert raw byte count into a human-readable string."""
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.2f} {unit}"
        size /= 1024
    return f"{num_bytes} B"


def load_phase1_metadata() -> tuple[str | None, int, dict[str, Any]]:
    """Load pinned commit SHA and expected RE2 statistics from Phase 1 report."""
    if not PHASE1_REPORT_PATH.exists():
        raise FileNotFoundError(
            f"Missing Phase 1 report: {PHASE1_REPORT_PATH}. Run Phase 1 inspection first."
        )
    if not INDEX_PATH.exists():
        raise FileNotFoundError(
            f"Missing cases index: {INDEX_PATH}. Run Phase 1 inspection first."
        )

    with PHASE1_REPORT_PATH.open("r", encoding="utf-8") as f:
        phase1 = json.load(f)

    repo = phase1.get("repository", {})
    revision = repo.get("sha")
    re2_info = repo.get("benchmarks", {}).get("re2", {})
    expected_bytes = int(re2_info.get("total_bytes", 0))
    return revision, expected_bytes, re2_info


def check_disk_space_or_raise(target_dir: Path, required_bytes: int) -> dict[str, Any]:
    """Verify sufficient free disk space before starting bulk download."""
    target_dir.mkdir(parents=True, exist_ok=True)
    usage = shutil.disk_usage(target_dir)
    min_needed = required_bytes + SAFETY_DISK_BUFFER_BYTES
    info = {
        "path": str(target_dir),
        "free_bytes": int(usage.free),
        "free_human": format_bytes(usage.free),
        "total_bytes": int(usage.total),
        "total_human": format_bytes(usage.total),
        "expected_download_bytes": int(required_bytes),
        "expected_download_human": format_bytes(required_bytes),
        "safety_buffer_bytes": int(SAFETY_DISK_BUFFER_BYTES),
        "safety_buffer_human": format_bytes(SAFETY_DISK_BUFFER_BYTES),
        "sufficient_space": bool(usage.free >= min_needed),
    }
    if not info["sufficient_space"]:
        raise RuntimeError(
            f"Insufficient disk space: free={info['free_human']}, "
            f"required={format_bytes(min_needed)} (dataset + 5 GiB buffer)."
        )
    return info


def download_re2_snapshot(
    revision: str | None,
    max_workers: int,
    max_retries: int = 8,
) -> float:
    """Download RE2 case folders plus index/README with automatic resume on timeouts."""
    RAW_RCAEVAL_DIR.mkdir(parents=True, exist_ok=True)
    LIVE_TELEMETRY_DIR.mkdir(parents=True, exist_ok=True)

    start = time.monotonic()
    last_error: Exception | None = None
    for attempt in range(1, max_retries + 1):
        try:
            snapshot_download(
                repo_id=REPO_ID,
                repo_type=REPO_TYPE,
                revision=revision,
                allow_patterns=["re2*", "cases.parquet", "README.md"],
                local_dir=str(RAW_RCAEVAL_DIR),
                max_workers=max_workers,
            )
            return round(time.monotonic() - start, 2)
        except Exception as exc:
            last_error = exc
            if attempt == max_retries:
                break
            wait_seconds = min(60, 10 * attempt)
            print(
                f"  -> Download attempt {attempt}/{max_retries} interrupted "
                f"({type(exc).__name__}). Resuming in {wait_seconds}s..."
            )
            time.sleep(wait_seconds)

    raise RuntimeError(
        f"RE2 download failed after {max_retries} attempts: {last_error}"
    ) from last_error


def read_parquet_footer(path: Path) -> tuple[bool, int | None, int | None, str | None]:
    """Read Parquet footer metadata only (read-only, fast integrity check)."""
    try:
        meta = pq.read_metadata(path)
        return True, int(meta.num_rows), int(meta.num_columns), None
    except Exception as exc:  # pragma: no cover - defensive corruption capture
        return False, None, None, f"{type(exc).__name__}: {exc}"


def verify_and_build_manifest(
    re2_index_df: pd.DataFrame,
    expected_re2_info: dict[str, Any],
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Verify every downloaded RE2 case against cases.parquet and Phase 1 repo counts."""
    manifest_rows: list[dict[str, Any]] = []
    corrupt_files: list[dict[str, str]] = []
    empty_files: list[str] = []
    missing_case_dirs: list[str] = []
    unexpected_missing: list[dict[str, Any]] = []
    row_count_mismatches: list[dict[str, Any]] = []
    inject_time_mismatches: list[dict[str, Any]] = []

    expected_cases_set = set(re2_index_df["case"].astype(str).tolist())
    actual_case_dirs = {
        p.name
        for p in RAW_RCAEVAL_DIR.iterdir()
        if p.is_dir() and p.name.startswith("re2") and not p.name.startswith(".")
    }
    extra_dirs = sorted(actual_case_dirs - expected_cases_set)

    file_totals_bytes = {
        "inject_time.txt": 0,
        "metrics.parquet": 0,
        "logs.parquet": 0,
        "traces.parquet": 0,
    }
    file_totals_count = {
        "inject_time.txt": 0,
        "metrics.parquet": 0,
        "logs.parquet": 0,
        "traces.parquet": 0,
    }
    other_files_found: list[str] = []

    for row in re2_index_df.sort_values("case").itertuples(index=False):
        case_id = str(row.case)
        dataset = str(row.dataset)
        system = str(row.system)
        case_dir = RAW_RCAEVAL_DIR / case_id
        issues: list[str] = []

        if not case_dir.exists() or not case_dir.is_dir():
            missing_case_dirs.append(case_id)
            issues.append("missing_case_directory")

        # Discover all actual files inside the case directory
        present_files: list[str] = []
        if case_dir.is_dir():
            for child in sorted(case_dir.iterdir()):
                if child.is_file():
                    present_files.append(child.name)
                    if child.name not in file_totals_count:
                        other_files_found.append(f"{case_id}/{child.name}")

        has_inject = "inject_time.txt" in present_files
        has_metrics = "metrics.parquet" in present_files
        has_logs = "logs.parquet" in present_files
        has_traces = "traces.parquet" in present_files

        expected_has_logs = bool(row.has_logs)
        expected_has_traces = bool(row.has_traces)
        expected_metrics_rows = int(row.n_timesteps)
        expected_logs_rows = int(row.n_logs)
        expected_traces_rows = int(row.n_traces)
        expected_inject_time = int(row.inject_time)

        # File sizes & integrity
        inject_bytes = 0
        metrics_bytes = 0
        logs_bytes = 0
        traces_bytes = 0
        inject_time_file_val: int | None = None
        inject_time_matches = False

        metrics_rows: int | None = None
        metrics_cols: int | None = None
        logs_rows: int | None = None
        traces_rows: int | None = None
        parquet_ok = True

        if has_inject:
            p = case_dir / "inject_time.txt"
            inject_bytes = p.stat().st_size
            file_totals_bytes["inject_time.txt"] += inject_bytes
            file_totals_count["inject_time.txt"] += 1
            if inject_bytes == 0:
                empty_files.append(f"{case_id}/inject_time.txt")
                issues.append("empty_inject_time_txt")
            else:
                try:
                    raw_txt = p.read_text(encoding="utf-8").strip()
                    inject_time_file_val = int(raw_txt)
                    inject_time_matches = inject_time_file_val == expected_inject_time
                    if not inject_time_matches:
                        inject_time_mismatches.append(
                            {
                                "case_id": case_id,
                                "index_value": expected_inject_time,
                                "file_value": inject_time_file_val,
                            }
                        )
                        issues.append("inject_time_mismatch")
                except ValueError as exc:
                    issues.append(f"invalid_inject_time:{exc}")
        else:
            issues.append("missing_inject_time_txt")

        for fname in ("metrics.parquet", "logs.parquet", "traces.parquet"):
            if fname not in present_files:
                continue
            p = case_dir / fname
            fsize = p.stat().st_size
            file_totals_bytes[fname] += fsize
            file_totals_count[fname] += 1
            if fsize == 0:
                empty_files.append(f"{case_id}/{fname}")
                issues.append(f"empty_{fname}")
                parquet_ok = False
            ok, nrows, ncols, err = read_parquet_footer(p)
            if not ok:
                parquet_ok = False
                corrupt_files.append({"file": f"{case_id}/{fname}", "error": str(err)})
                issues.append(f"corrupt_{fname}")
            if fname == "metrics.parquet":
                metrics_bytes = fsize
                metrics_rows, metrics_cols = nrows, ncols
            elif fname == "logs.parquet":
                logs_bytes = fsize
                logs_rows = nrows
            elif fname == "traces.parquet":
                traces_bytes = fsize
                traces_rows = nrows

        # Verify expected presence vs actual presence
        if not has_metrics:
            unexpected_missing.append({"case_id": case_id, "file": "metrics.parquet"})
            issues.append("unexpected_missing_metrics")
        if has_logs != expected_has_logs:
            unexpected_missing.append(
                {
                    "case_id": case_id,
                    "file": "logs.parquet",
                    "expected": expected_has_logs,
                    "actual": has_logs,
                }
            )
            issues.append("logs_presence_mismatch_with_index")
        if has_traces != expected_has_traces:
            unexpected_missing.append(
                {
                    "case_id": case_id,
                    "file": "traces.parquet",
                    "expected": expected_has_traces,
                    "actual": has_traces,
                }
            )
            issues.append("traces_presence_mismatch_with_index")

        # Verify row counts against cases.parquet
        actual_logs_check = logs_rows if has_logs else 0
        actual_traces_check = traces_rows if has_traces else 0
        row_match = (
            (metrics_rows == expected_metrics_rows if has_metrics else False)
            and (actual_logs_check == expected_logs_rows)
            and (actual_traces_check == expected_traces_rows)
        )
        if not row_match:
            row_count_mismatches.append(
                {
                    "case_id": case_id,
                    "metrics": [metrics_rows, expected_metrics_rows],
                    "logs": [actual_logs_check, expected_logs_rows],
                    "traces": [actual_traces_check, expected_traces_rows],
                }
            )
            issues.append("row_count_mismatch_with_index")

        # Determine human-readable completeness status
        missing_telemetry: list[str] = []
        if not has_inject:
            missing_telemetry.append("inject_time.txt")
        if not has_metrics:
            missing_telemetry.append("metrics.parquet")
        if not has_logs:
            missing_telemetry.append("logs.parquet")
        if not has_traces:
            missing_telemetry.append("traces.parquet")

        if has_inject and has_metrics and has_logs and has_traces:
            completeness = "complete_metrics_logs_traces"
        elif has_inject and has_metrics and has_logs and not has_traces and system == "ss":
            completeness = "expected_no_traces_sock_shop"
        elif has_inject and has_metrics and has_traces and not has_logs and not expected_has_logs:
            completeness = "known_source_gap_missing_logs"
        else:
            completeness = "incomplete_unexpected"

        total_bytes = inject_bytes + metrics_bytes + logs_bytes + traces_bytes
        manifest_rows.append(
            {
                "case_id": case_id,
                "dataset": dataset,
                "suite": str(row.suite),
                "system": system,
                "system_name": str(row.system_name),
                "fault": str(row.fault),
                "fault_description": str(row.fault_description),
                "repetition": int(row.repetition),
                "root_cause_service": str(row.root_cause_service),
                "inject_time_index": expected_inject_time,
                "inject_time_file": inject_time_file_val,
                "inject_time_matches": inject_time_matches,
                "time_start": int(row.time_start),
                "time_end": int(row.time_end),
                "duration_minutes": float(row.duration_minutes),
                "raw_case_path": str((RAW_RCAEVAL_DIR / case_id).relative_to(PROJECT_ROOT)),
                "has_inject_time_file": has_inject,
                "has_metrics_file": has_metrics,
                "has_logs_file": has_logs,
                "has_traces_file": has_traces,
                "expected_has_logs": expected_has_logs,
                "expected_has_traces": expected_has_traces,
                "available_telemetry_files": ";".join(present_files),
                "missing_files": ";".join(missing_telemetry),
                "inject_time_bytes": inject_bytes,
                "metrics_bytes": metrics_bytes,
                "logs_bytes": logs_bytes,
                "traces_bytes": traces_bytes,
                "total_bytes": total_bytes,
                "total_size_human": format_bytes(total_bytes),
                "metrics_rows": metrics_rows,
                "metrics_cols": metrics_cols,
                "expected_metrics_rows": expected_metrics_rows,
                "logs_rows": logs_rows,
                "expected_logs_rows": expected_logs_rows,
                "traces_rows": traces_rows,
                "expected_traces_rows": expected_traces_rows,
                "row_counts_match_index": row_match,
                "parquet_integrity_ok": parquet_ok,
                "completeness_status": completeness,
                "issues": ";".join(issues),
            }
        )

    manifest_df = pd.DataFrame(manifest_rows)

    # Compare totals against Phase 1 repository metadata
    expected_file_counts = expected_re2_info.get("file_counts", {})
    expected_total_bytes = int(expected_re2_info.get("total_bytes", 0))
    actual_total_bytes = int(manifest_df["total_bytes"].sum())
    actual_case_files_count = int(sum(file_totals_count.values()))
    expected_case_files_count = int(sum(expected_file_counts.values()))

    # Per-system breakdown
    by_dataset: dict[str, Any] = {}
    for ds_name, grp in manifest_df.groupby("dataset"):
        by_dataset[str(ds_name)] = {
            "system_name": str(grp["system_name"].iloc[0]),
            "cases": int(len(grp)),
            "inject_time_files": int(grp["has_inject_time_file"].sum()),
            "metrics_files": int(grp["has_metrics_file"].sum()),
            "logs_files": int(grp["has_logs_file"].sum()),
            "traces_files": int(grp["has_traces_file"].sum()),
            "total_bytes": int(grp["total_bytes"].sum()),
            "total_size_human": format_bytes(int(grp["total_bytes"].sum())),
            "total_metrics_rows": int(grp["metrics_rows"].fillna(0).sum()),
            "total_logs_rows": int(grp["logs_rows"].fillna(0).sum()),
            "total_traces_rows": int(grp["traces_rows"].fillna(0).sum()),
            "fault_distribution": {
                str(k): int(v) for k, v in grp["fault"].value_counts().sort_index().items()
            },
            "service_distribution": {
                str(k): int(v)
                for k, v in grp["root_cause_service"].value_counts().sort_index().items()
            },
            "completeness_counts": {
                str(k): int(v) for k, v in grp["completeness_status"].value_counts().items()
            },
        }

    # Include downloaded root metadata file sizes (cases.parquet, README.md)
    root_meta_files: dict[str, int] = {}
    for rf in ("cases.parquet", "README.md"):
        p = RAW_RCAEVAL_DIR / rf
        if p.exists():
            root_meta_files[rf] = int(p.stat().st_size)

    summary = {
        "total_expected_cases": int(len(re2_index_df)),
        "total_verified_cases": int(len(manifest_df) - len(missing_case_dirs)),
        "missing_case_directories": missing_case_dirs,
        "extra_case_directories": extra_dirs,
        "other_unexpected_files": other_files_found,
        "expected_case_files_total": expected_case_files_count,
        "actual_case_files_total": actual_case_files_count,
        "file_counts_expected_vs_actual": {
            fname: {
                "expected": int(expected_file_counts.get(fname, 0)),
                "actual": int(file_totals_count[fname]),
                "matches": int(expected_file_counts.get(fname, 0)) == int(file_totals_count[fname]),
            }
            for fname in ("inject_time.txt", "metrics.parquet", "logs.parquet", "traces.parquet")
        },
        "file_sizes_actual": {
            fname: {
                "bytes": int(file_totals_bytes[fname]),
                "human": format_bytes(int(file_totals_bytes[fname])),
            }
            for fname in ("inject_time.txt", "metrics.parquet", "logs.parquet", "traces.parquet")
        },
        "root_metadata_files_downloaded": {
            k: {"bytes": v, "human": format_bytes(v)} for k, v in root_meta_files.items()
        },
        "expected_re2_bytes": expected_total_bytes,
        "expected_re2_human": format_bytes(expected_total_bytes),
        "actual_re2_bytes": actual_total_bytes,
        "actual_re2_human": format_bytes(actual_total_bytes),
        "exact_total_size_match": actual_total_bytes == expected_total_bytes,
        "completeness_breakdown": {
            str(k): int(v) for k, v in manifest_df["completeness_status"].value_counts().items()
        },
        "missing_logs_cases": manifest_df[~manifest_df["has_logs_file"]][
            ["case_id", "dataset", "root_cause_service", "fault", "completeness_status"]
        ].to_dict(orient="records"),
        "missing_traces_summary": {
            str(k): int(v)
            for k, v in manifest_df[~manifest_df["has_traces_file"]]["dataset"].value_counts().items()
        },
        "integrity_checks": {
            "empty_files_count": len(empty_files),
            "empty_files": empty_files,
            "corrupt_parquet_count": len(corrupt_files),
            "corrupt_parquet_files": corrupt_files,
            "unexpected_missing_count": len(unexpected_missing),
            "unexpected_missing": unexpected_missing,
            "row_count_mismatches_count": len(row_count_mismatches),
            "row_count_mismatches": row_count_mismatches,
            "inject_time_mismatches_count": len(inject_time_mismatches),
            "inject_time_mismatches": inject_time_mismatches,
            "all_checks_passed": (
                len(missing_case_dirs) == 0
                and len(empty_files) == 0
                and len(corrupt_files) == 0
                and len(unexpected_missing) == 0
                and len(row_count_mismatches) == 0
                and len(inject_time_mismatches) == 0
                and actual_total_bytes == expected_total_bytes
            ),
        },
        "by_dataset": by_dataset,
    }
    return manifest_df, summary


def write_markdown_report(report: dict[str, Any]) -> None:
    """Generate a clean human-readable Markdown collection report."""
    s = report["verification_summary"]
    ic = s["integrity_checks"]
    disk_after = report["disk_space_after"]

    lines: list[str] = [
        "# Phase 2: RCAEval RE2 Dataset Collection Report",
        "",
        f"- **Generated (UTC)**: `{report['generated_at_utc']}`",
        f"- **Source Repository**: `{report['repo_id']}` (pinned commit `{report['repo_revision']}`)",
        f"- **Raw Data Directory**: `{report['raw_data_dir']}`",
        f"- **Download Duration**: `{report['download_elapsed_seconds']}` seconds",
        f"- **Integrity Status**: **{'PASS — All checks passed' if ic['all_checks_passed'] else 'FAIL — Review issues below'}**",
        f"- **Free Disk Space Remaining**: `{disk_after['free_human']}` / `{disk_after['total_human']}`",
        "",
        "## 1. Overall Collection Summary",
        "",
        "| Metric | Expected (Repo Index) | Actual (Downloaded) | Match |",
        "|---|---:|---:|:---:|",
        f"| RE2 Case Directories | {s['total_expected_cases']} | {s['total_verified_cases']} | {'✅' if s['total_expected_cases'] == s['total_verified_cases'] else '❌'} |",
        f"| Total Case Files | {s['expected_case_files_total']} | {s['actual_case_files_total']} | {'✅' if s['expected_case_files_total'] == s['actual_case_files_total'] else '❌'} |",
        f"| Total Storage (RE2 Telemetry) | {s['expected_re2_human']} ({s['expected_re2_bytes']:,} B) | {s['actual_re2_human']} ({s['actual_re2_bytes']:,} B) | {'✅' if s['exact_total_size_match'] else '❌'} |",
        "",
        "### File Counts & Storage by Telemetry Type",
        "",
        "| File Type | Expected Count | Actual Count | Actual Size | Match |",
        "|---|---:|---:|---:|:---:|",
    ]
    for fname, info in s["file_counts_expected_vs_actual"].items():
        sz = s["file_sizes_actual"][fname]["human"]
        lines.append(
            f"| `{fname}` | {info['expected']} | {info['actual']} | {sz} | {'✅' if info['matches'] else '❌'} |"
        )

    lines.extend(
        [
            "",
            "## 2. Case Coverage by System",
            "",
            "| Dataset | System | Cases | `inject_time.txt` | `metrics.parquet` | `logs.parquet` | `traces.parquet` | Size | Total Metrics Rows | Total Log Rows | Total Trace Rows |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for ds_name, d in s["by_dataset"].items():
        lines.append(
            f"| {ds_name} | {d['system_name']} | {d['cases']} | {d['inject_time_files']} | "
            f"{d['metrics_files']} | {d['logs_files']} | {d['traces_files']} | "
            f"{d['total_size_human']} | {d['total_metrics_rows']:,} | {d['total_logs_rows']:,} | {d['total_traces_rows']:,} |"
        )

    lines.extend(
        [
            "",
            "## 3. Case Completeness Breakdown",
            "",
            "| Completeness Status | Cases |",
            "|---|---:|",
        ]
    )
    for status, count in s["completeness_breakdown"].items():
        lines.append(f"| `{status}` | {count} |")

    lines.extend(
        [
            "",
            "## 4. Missing or Incomplete Telemetry (Not Fabricated)",
            "",
            f"- **Missing `logs.parquet`**: {len(s['missing_logs_cases'])} case(s)",
        ]
    )
    for item in s["missing_logs_cases"]:
        lines.append(
            f"  - `{item['case_id']}` ({item['dataset']}, service=`{item['root_cause_service']}`, fault=`{item['fault']}`, status=`{item['completeness_status']}`)"
        )
    lines.append(f"- **Missing `traces.parquet`**: {s['missing_traces_summary']}")
    lines.append("- **Deployment / configuration-change events**: Not available in RCAEval (0 files).")
    lines.append("- **Remediation / recovery-action records**: Not available in RCAEval (0 files).")

    lines.extend(
        [
            "",
            "## 5. Integrity Verification Results",
            "",
            f"- Empty files (0 bytes): `{ic['empty_files_count']}`",
            f"- Corrupt/unreadable Parquet files: `{ic['corrupt_parquet_count']}`",
            f"- Unexpected missing files vs. `cases.parquet`: `{ic['unexpected_missing_count']}`",
            f"- Row-count mismatches vs. `cases.parquet`: `{ic['row_count_mismatches_count']}`",
            f"- `inject_time.txt` mismatches vs. `cases.parquet`: `{ic['inject_time_mismatches_count']}`",
            f"- Missing case directories: `{len(s['missing_case_directories'])}`",
            f"- Extra case directories: `{len(s['extra_case_directories'])}`",
            "",
            "## 6. Immutability & Outputs",
            "",
            "- All original downloaded Parquet and text files remain **completely unchanged** inside `data/raw/rcaeval/`.",
            "- `data/raw/live_telemetry/` created separately to keep future live application telemetry isolated from benchmark files.",
            "- Collection manifest (CSV): `data/raw/re2_collection_manifest.csv`",
            "- Collection manifest (JSON): `data/raw/re2_collection_manifest.json`",
            "- Collection report (JSON): `reports/phase2_collection_report.json`",
            "- Collection report (Markdown): `reports/phase2_collection_report.md`",
            "",
        ]
    )

    REPORT_MD_PATH.write_text("\n".join(lines), encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Download and verify the complete RCAEval RE2 benchmark."
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Skip downloading and only verify already-downloaded RE2 files.",
    )
    parser.add_argument(
        "--max-workers",
        type=int,
        default=4,
        help="Number of concurrent download workers (default: 4).",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    DATA_RAW_DIR.mkdir(parents=True, exist_ok=True)
    RAW_RCAEVAL_DIR.mkdir(parents=True, exist_ok=True)
    LIVE_TELEMETRY_DIR.mkdir(parents=True, exist_ok=True)

    print("[1/4] Loading Phase 1 metadata and cases.parquet index...")
    revision, expected_re2_bytes, expected_re2_info = load_phase1_metadata()
    cases_df = pd.read_parquet(INDEX_PATH)
    re2_index_df = cases_df[cases_df["suite"] == "RE2"].copy()
    print(
        f"  -> RE2 cases in index: {len(re2_index_df)} | "
        f"Expected size: {format_bytes(expected_re2_bytes)} | Pinned SHA: {revision}"
    )

    elapsed_seconds = 0.0
    disk_before = check_disk_space_or_raise(RAW_RCAEVAL_DIR, expected_re2_bytes)
    print(
        f"  -> Disk space check passed: {disk_before['free_human']} free "
        f"(needed >= {format_bytes(expected_re2_bytes + SAFETY_DISK_BUFFER_BYTES)})"
    )

    if args.verify_only:
        print("[2/4] Skipping download (--verify-only mode).")
    else:
        print(
            f"[2/4] Downloading complete RE2 benchmark into '{RAW_RCAEVAL_DIR}' "
            f"(max_workers={args.max_workers})..."
        )
        elapsed_seconds = download_re2_snapshot(revision, args.max_workers)
        print(f"  -> Download finished in {elapsed_seconds:.2f} s.")

    print("[3/4] Verifying downloaded files, Parquet footers, and row counts...")
    manifest_df, summary = verify_and_build_manifest(re2_index_df, expected_re2_info)

    print("[4/4] Writing collection manifest and Phase 2 reports...")
    manifest_df.to_csv(MANIFEST_CSV_PATH, index=False)
    manifest_records = manifest_df.astype(object).where(pd.notna(manifest_df), None).to_dict(orient="records")
    with MANIFEST_JSON_PATH.open("w", encoding="utf-8") as f:
        json.dump(manifest_records, f, indent=2, allow_nan=False)

    disk_after_usage = shutil.disk_usage(RAW_RCAEVAL_DIR)
    disk_after = {
        "free_bytes": int(disk_after_usage.free),
        "free_human": format_bytes(disk_after_usage.free),
        "total_bytes": int(disk_after_usage.total),
        "total_human": format_bytes(disk_after_usage.total),
    }

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "repo_id": REPO_ID,
        "repo_revision": revision,
        "raw_data_dir": str(RAW_RCAEVAL_DIR),
        "download_elapsed_seconds": elapsed_seconds,
        "disk_space_before": disk_before,
        "disk_space_after": disk_after,
        "verification_summary": summary,
    }
    with REPORT_JSON_PATH.open("w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    write_markdown_report(report)

    ic = summary["integrity_checks"]
    print("\n" + "=" * 78)
    print("PHASE 2: RE2 DATASET COLLECTION SUMMARY")
    print("=" * 78)
    print(f"Cases verified:         {summary['total_verified_cases']} / {summary['total_expected_cases']}")
    print(f"Case files verified:    {summary['actual_case_files_total']} / {summary['expected_case_files_total']}")
    print(f"Total RE2 size:         {summary['actual_re2_human']} (expected {summary['expected_re2_human']})")
    print(f"Exact byte match:       {summary['exact_total_size_match']}")
    print(f"All integrity passed:   {ic['all_checks_passed']}")
    print(f"Free disk remaining:    {disk_after['free_human']}")
    print("\nBy dataset:")
    for ds_name, d in summary["by_dataset"].items():
        print(
            f"  - {ds_name}: {d['cases']} cases | metrics={d['metrics_files']} | "
            f"logs={d['logs_files']} | traces={d['traces_files']} | {d['total_size_human']}"
        )
    print("\nMissing telemetry:")
    print(f"  - Missing logs:   {[x['case_id'] for x in summary['missing_logs_cases']]}")
    print(f"  - Missing traces: {summary['missing_traces_summary']}")
    print(f"\nManifest CSV:   {MANIFEST_CSV_PATH}")
    print(f"Manifest JSON:  {MANIFEST_JSON_PATH}")
    print(f"Report JSON:    {REPORT_JSON_PATH}")
    print(f"Report MD:      {REPORT_MD_PATH}")

    return 0 if ic["all_checks_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
