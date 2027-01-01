"""Phase 1: Inspect the phamquiluan/RCAEval Hugging Face repository.

This script inspects repository metadata, file layout, storage requirements,
and the `cases.parquet` index without downloading the full dataset.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow.parquet as pq
from huggingface_hub import HfApi, hf_hub_download

REPO_ID = "phamquiluan/RCAEval"
REPO_TYPE = "dataset"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = PROJECT_ROOT / "reports"
METADATA_DIR = REPORTS_DIR / "rcaeval_metadata"
SAMPLE_DIR = REPORTS_DIR / "rcaeval_sample"

SPECIAL_FILE_KEYWORDS = (
    "deploy",
    "config",
    "change",
    "remediat",
    "resol",
    "runbook",
    "alert",
    "event",
    "topology",
    "graph",
    "dependency",
)


def format_bytes(num_bytes: int) -> str:
    """Convert raw byte count into a human-readable string."""
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.2f} {unit}"
        size /= 1024
    return f"{num_bytes} B"


def parse_case_prefix(case_dir: str) -> tuple[str, str]:
    """Infer benchmark (e.g., re1/re2/re3) and system code from case folder name."""
    prefix = case_dir.split("_", 1)[0].lower()
    if len(prefix) >= 4 and prefix.startswith("re") and prefix[2].isdigit():
        return prefix[:3], prefix[3:]
    return "other", "unknown"


def check_disk_space(path: Path) -> dict[str, Any]:
    """Inspect free disk space on the drive hosting the project."""
    usage = shutil.disk_usage(path)
    return {
        "path": str(path),
        "total_bytes": int(usage.total),
        "used_bytes": int(usage.used),
        "free_bytes": int(usage.free),
        "total_human": format_bytes(usage.total),
        "used_human": format_bytes(usage.used),
        "free_human": format_bytes(usage.free),
    }


def inspect_repo_files(api: HfApi) -> tuple[dict[str, Any], dict[str, dict[str, int]]]:
    """Inspect all files in the HF repository using metadata only."""
    info = api.dataset_info(REPO_ID, files_metadata=True)
    siblings = info.siblings or []

    root_files: list[dict[str, Any]] = []
    cases: dict[str, dict[str, int]] = defaultdict(dict)
    total_bytes = 0
    special_files: list[str] = []

    for item in siblings:
        size = int(item.size or 0)
        total_bytes += size
        lower_name = item.rfilename.lower()
        if any(kw in lower_name for kw in SPECIAL_FILE_KEYWORDS):
            special_files.append(item.rfilename)

        if "/" not in item.rfilename:
            root_files.append({"filename": item.rfilename, "size_bytes": size})
        else:
            case_dir, rel_file = item.rfilename.split("/", 1)
            cases[case_dir][rel_file] = size

    benchmark_stats: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "case_count": 0,
            "total_bytes": 0,
            "systems": Counter(),
            "file_counts": Counter(),
            "file_bytes": Counter(),
            "file_combinations": Counter(),
        }
    )

    for case_dir, files in sorted(cases.items()):
        benchmark, system = parse_case_prefix(case_dir)
        stats = benchmark_stats[benchmark]
        stats["case_count"] += 1
        stats["systems"][system] += 1
        combo = tuple(sorted(files.keys()))
        stats["file_combinations"][", ".join(combo)] += 1
        for fname, fsize in files.items():
            stats["total_bytes"] += fsize
            stats["file_counts"][fname] += 1
            stats["file_bytes"][fname] += fsize

    formatted_benchmarks: dict[str, Any] = {}
    for bench, stats in sorted(benchmark_stats.items()):
        formatted_benchmarks[bench] = {
            "case_count": stats["case_count"],
            "total_bytes": stats["total_bytes"],
            "total_size_human": format_bytes(stats["total_bytes"]),
            "systems": dict(sorted(stats["systems"].items())),
            "file_counts": dict(sorted(stats["file_counts"].items())),
            "file_sizes_human": {
                k: format_bytes(v) for k, v in sorted(stats["file_bytes"].items())
            },
            "file_combinations": dict(sorted(stats["file_combinations"].items())),
        }

    # Find smallest RE2 case per system (both overall and multi-modal)
    smallest_re2_multimodal: dict[str, Any] = {}
    for sys_code in ("ob", "ss", "tt"):
        candidates = [
            (c_dir, c_files, sum(c_files.values()))
            for c_dir, c_files in cases.items()
            if parse_case_prefix(c_dir) == ("re2", sys_code)
            and "metrics.parquet" in c_files
            and "logs.parquet" in c_files
            and ("traces.parquet" in c_files or sys_code == "ss")
        ]
        if candidates:
            candidates.sort(key=lambda item: item[2])
            c_dir, c_files, c_total = candidates[0]
            smallest_re2_multimodal[sys_code] = {
                "case_id": c_dir,
                "total_bytes": c_total,
                "total_size_human": format_bytes(c_total),
                "files": {
                    k: {"bytes": v, "size_human": format_bytes(v)}
                    for k, v in sorted(c_files.items())
                },
            }

    # Also compute RE2 per-system storage
    re2_storage_by_system: dict[str, Any] = {}
    for sys_code in ("ob", "ss", "tt"):
        sys_cases = {
            k: v for k, v in cases.items() if parse_case_prefix(k) == ("re2", sys_code)
        }
        sys_bytes = sum(sum(f.values()) for f in sys_cases.values())
        re2_storage_by_system[sys_code] = {
            "case_count": len(sys_cases),
            "total_bytes": sys_bytes,
            "total_size_human": format_bytes(sys_bytes),
        }

    report = {
        "repo_id": info.id,
        "sha": getattr(info, "sha", None),
        "last_modified": str(getattr(info, "last_modified", "")),
        "tags": list(getattr(info, "tags", []) or []),
        "total_files": len(siblings),
        "total_bytes": total_bytes,
        "total_size_human": format_bytes(total_bytes),
        "total_case_directories": len(cases),
        "root_files": [
            {**rf, "size_human": format_bytes(rf["size_bytes"])} for rf in root_files
        ],
        "special_deployment_or_remediation_files": special_files,
        "benchmarks": formatted_benchmarks,
        "re2_storage_by_system": re2_storage_by_system,
        "smallest_re2_cases_by_system": smallest_re2_multimodal,
    }
    return report, dict(cases)


def download_metadata_files() -> tuple[Path, Path]:
    """Download only README.md and cases.parquet (tiny metadata files)."""
    METADATA_DIR.mkdir(parents=True, exist_ok=True)
    readme_path = Path(
        hf_hub_download(
            repo_id=REPO_ID,
            filename="README.md",
            repo_type=REPO_TYPE,
            local_dir=str(METADATA_DIR),
        )
    )
    cases_path = Path(
        hf_hub_download(
            repo_id=REPO_ID,
            filename="cases.parquet",
            repo_type=REPO_TYPE,
            local_dir=str(METADATA_DIR),
        )
    )
    return readme_path, cases_path


def inspect_cases_index(cases_path: Path, repo_case_names: list[str]) -> dict[str, Any]:
    """Inspect schema, values, distributions, and alignment with repo folders."""
    schema = pq.read_schema(cases_path)
    df = pd.read_parquet(cases_path)

    schema_fields = [
        {"name": field.name, "type": str(field.type), "nullable": field.nullable}
        for field in schema
    ]

    column_summaries: dict[str, Any] = {}
    for col in df.columns:
        null_count = int(df[col].isna().sum())
        n_unique = int(df[col].nunique(dropna=True))
        entry: dict[str, Any] = {
            "dtype": str(df[col].dtype),
            "null_count": null_count,
            "unique_count": n_unique,
        }
        if n_unique <= 30:
            counts = df[col].value_counts(dropna=False).to_dict()
            entry["value_counts"] = {str(k): int(v) for k, v in counts.items()}
        column_summaries[col] = entry

    # Cross-check with repo directory names
    repo_set = set(repo_case_names)
    alignment: dict[str, Any] = {}
    if "case" in df.columns:
        vals = set(df["case"].dropna().astype(str).tolist())
        overlap = vals & repo_set
        alignment["case"] = {
            "index_rows": int(len(df)),
            "unique_in_index": int(len(vals)),
            "repo_case_dirs": int(len(repo_set)),
            "exact_matches": int(len(overlap)),
            "in_index_only_count": int(len(vals - repo_set)),
            "in_repo_only_count": int(len(repo_set - vals)),
        }

    # Build detailed RE2 breakdown using the actual `suite` column
    re2_summary: dict[str, Any] = {}
    if "suite" in df.columns:
        re2_df = df[df["suite"] == "RE2"].copy()
        re2_summary["total_cases"] = int(len(re2_df))
        re2_summary["by_dataset"] = {}
        for ds_name, grp in re2_df.groupby("dataset"):
            re2_summary["by_dataset"][str(ds_name)] = {
                "cases": int(len(grp)),
                "system_name": str(grp["system_name"].iloc[0]),
                "root_cause_services": sorted(grp["root_cause_service"].unique().tolist()),
                "service_counts": {
                    str(k): int(v)
                    for k, v in grp["root_cause_service"].value_counts().to_dict().items()
                },
                "fault_counts": {
                    str(k): int(v) for k, v in grp["fault"].value_counts().to_dict().items()
                },
                "repetitions": sorted(int(x) for x in grp["repetition"].unique().tolist()),
                "has_logs_count": int(grp["has_logs"].sum()),
                "has_traces_count": int(grp["has_traces"].sum()),
                "has_root_cause_file_count": int(grp["has_root_cause_file"].sum()),
                "metrics_per_case_range": [
                    int(grp["n_metrics"].min()),
                    int(grp["n_metrics"].max()),
                ],
                "timesteps_per_case_range": [
                    int(grp["n_timesteps"].min()),
                    int(grp["n_timesteps"].max()),
                ],
                "duration_minutes_unique": sorted(
                    float(x) for x in grp["duration_minutes"].unique().tolist()
                ),
                "logs_per_case_range": [
                    int(grp["n_logs"].min()),
                    int(grp["n_logs"].max()),
                ],
                "traces_per_case_range": [
                    int(grp["n_traces"].min()),
                    int(grp["n_traces"].max()),
                ],
                "total_log_rows": int(grp["n_logs"].sum()),
                "total_trace_rows": int(grp["n_traces"].sum()),
            }

        re2_summary["missing_logs_cases"] = re2_df[~re2_df["has_logs"]][
            ["case", "dataset", "root_cause_service", "fault"]
        ].to_dict(orient="records")
        re2_summary["missing_traces_by_dataset"] = {
            str(k): int(v)
            for k, v in re2_df[~re2_df["has_traces"]]["dataset"].value_counts().to_dict().items()
        }
        re2_summary["fault_descriptions"] = {
            str(row["fault"]): str(row["fault_description"])
            for _, row in re2_df[["fault", "fault_description"]].drop_duplicates().iterrows()
        }

        # Check time range in UTC
        re2_summary["time_range_utc"] = {
            "earliest_start": str(pd.to_datetime(re2_df["time_start"].min(), unit="s", utc=True)),
            "latest_end": str(pd.to_datetime(re2_df["time_end"].max(), unit="s", utc=True)),
        }

    # Check RE3 root_cause.txt presence for completeness
    re3_rc_info: dict[str, Any] = {}
    if "suite" in df.columns:
        re3_df = df[df["suite"] == "RE3"]
        re3_rc_info = {
            "total_cases": int(len(re3_df)),
            "has_root_cause_file_count": int(re3_df["has_root_cause_file"].sum()),
            "cases_with_root_cause_file": sorted(
                re3_df[re3_df["has_root_cause_file"]]["case"].tolist()
            ),
        }

    return {
        "row_count": int(len(df)),
        "column_count": int(len(df.columns)),
        "schema": schema_fields,
        "columns": column_summaries,
        "sample_rows": df.head(3).to_dict(orient="records"),
        "alignment_with_repo": alignment,
        "re2_breakdown": re2_summary,
        "re3_root_cause_files": re3_rc_info,
    }


def inspect_sample_case(case_id: str, case_files: dict[str, int]) -> dict[str, Any]:
    """Download ONE small RE2 case into reports/rcaeval_sample/ to verify real schemas."""
    SAMPLE_DIR.mkdir(parents=True, exist_ok=True)
    downloaded: dict[str, Path] = {}
    for fname in sorted(case_files.keys()):
        local_path = hf_hub_download(
            repo_id=REPO_ID,
            filename=f"{case_id}/{fname}",
            repo_type=REPO_TYPE,
            local_dir=str(SAMPLE_DIR),
        )
        downloaded[fname] = Path(local_path)

    result: dict[str, Any] = {
        "case_id": case_id,
        "total_size_human": format_bytes(sum(case_files.values())),
        "files": {},
    }

    if "inject_time.txt" in downloaded:
        raw_text = downloaded["inject_time.txt"].read_text(encoding="utf-8").strip()
        ts_val = int(raw_text)
        result["files"]["inject_time.txt"] = {
            "raw_value": raw_text,
            "parsed_utc": str(pd.to_datetime(ts_val, unit="s", utc=True)),
        }

    for parquet_name in ("metrics.parquet", "logs.parquet", "traces.parquet"):
        if parquet_name not in downloaded:
            continue
        p = downloaded[parquet_name]
        schema = pq.read_schema(p)
        df = pd.read_parquet(p)

        info: dict[str, Any] = {
            "rows": int(len(df)),
            "columns_count": int(len(df.columns)),
            "schema": [
                {"name": f.name, "type": str(f.type)} for f in schema
            ][:25],
            "schema_truncated": len(schema) > 25,
            "null_counts_top": {
                k: int(v)
                for k, v in df.isna().sum().sort_values(ascending=False).head(10).to_dict().items()
                if v > 0
            },
            "exact_duplicate_rows": int(df.duplicated().sum()),
        }

        if parquet_name == "metrics.parquet":
            metric_cols = [c for c in df.columns if c != "time"]
            # Group metric suffixes to understand available metric families
            suffix_counter: Counter[str] = Counter()
            service_prefixes: set[str] = set()
            for col in metric_cols:
                if "_" in col:
                    svc, mname = col.split("_", 1)
                    service_prefixes.add(svc)
                    suffix_counter[mname] += 1
            info["time_dtype"] = str(df["time"].dtype)
            info["time_min_raw"] = str(df["time"].dropna().min())
            info["time_max_raw"] = str(df["time"].dropna().max())
            info["service_prefixes"] = sorted(service_prefixes)
            info["metric_name_counts"] = dict(sorted(suffix_counter.items()))
            info["sample_metric_columns"] = metric_cols[:15]
            info["total_null_cells"] = int(df[metric_cols].isna().sum().sum())
            info["total_metric_cells"] = int(df[metric_cols].size)
        elif parquet_name == "logs.parquet":
            if "timestamp" in df.columns:
                info["timestamp_dtype"] = str(df["timestamp"].dtype)
                info["time_min_raw"] = str(df["timestamp"].dropna().min())
                info["time_max_raw"] = str(df["timestamp"].dropna().max())
            if "container_name" in df.columns:
                info["container_name_counts"] = {
                    str(k): int(v)
                    for k, v in df["container_name"].value_counts(dropna=False).to_dict().items()
                }
            info["sample_rows"] = df.head(3).to_dict(orient="records")
        elif parquet_name == "traces.parquet":
            for tcol in [c for c in df.columns if "time" in c.lower()]:
                info[f"{tcol}_dtype"] = str(df[tcol].dtype)
                non_null = df[tcol].dropna()
                if len(non_null) > 0:
                    info[f"{tcol}_min_raw"] = str(non_null.min())
                    info[f"{tcol}_max_raw"] = str(non_null.max())
                    info[f"{tcol}_samples"] = [str(v) for v in non_null.head(3).tolist()]
            if "serviceName" in df.columns:
                info["serviceName_counts"] = {
                    str(k): int(v)
                    for k, v in df["serviceName"].value_counts(dropna=False).to_dict().items()
                }
            if "statusCode" in df.columns:
                info["statusCode_counts"] = {
                    str(k): int(v)
                    for k, v in df["statusCode"].value_counts(dropna=False).head(15).to_dict().items()
                }
            if "parentSpanID" in df.columns:
                info["null_or_empty_parentSpanID"] = int(
                    (df["parentSpanID"].isna() | (df["parentSpanID"].astype(str).str.strip() == "")).sum()
                )
            if "traceID" in df.columns:
                info["unique_trace_ids"] = int(df["traceID"].nunique(dropna=True))
            if "spanID" in df.columns:
                info["unique_span_ids"] = int(df["spanID"].nunique(dropna=True))
                info["duplicate_span_ids"] = int(df["spanID"].duplicated().sum())
            info["sample_rows"] = df.head(3).to_dict(orient="records")

        result["files"][parquet_name] = info

    return result


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Inspect phamquiluan/RCAEval structure without downloading the full dataset."
    )
    parser.add_argument(
        "--sample-case",
        action="store_true",
        help="Download and inspect the smallest RE2-OB case (metrics+logs+traces) and smallest RE2-TT case.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    api = HfApi()

    print(f"[1/4] Inspecting repository metadata for '{REPO_ID}'...")
    repo_report, cases_map = inspect_repo_files(api)

    print("[2/4] Downloading metadata-only files (README.md, cases.parquet)...")
    readme_path, cases_path = download_metadata_files()

    print("[3/4] Inspecting cases.parquet schema and RE2 distributions...")
    cases_report = inspect_cases_index(cases_path, sorted(cases_map.keys()))

    sample_reports: dict[str, Any] = {}
    if args.sample_case:
        for sys_code in ("ob", "tt"):
            candidate = repo_report["smallest_re2_cases_by_system"].get(sys_code)
            if candidate:
                cid = candidate["case_id"]
                print(
                    f"  -> Downloading sample case '{cid}' "
                    f"({candidate['total_size_human']}) for schema verification..."
                )
                sample_reports[sys_code] = inspect_sample_case(cid, cases_map[cid])

    print("[4/4] Checking disk space and saving structured inspection report...")
    disk_info = check_disk_space(PROJECT_ROOT)

    full_report = {
        "repository": repo_report,
        "cases_index": cases_report,
        "sample_case_schemas": sample_reports,
        "local_disk_space": disk_info,
        "metadata_files": {
            "readme_path": str(readme_path),
            "cases_parquet_path": str(cases_path),
        },
    }

    report_path = REPORTS_DIR / "phase1_rcaeval_inspection.json"
    with report_path.open("w", encoding="utf-8") as f:
        json.dump(full_report, f, indent=2, default=str)

    # Concise console summary
    print("\n" + "=" * 76)
    print(f"RCAEval Repository Inspection Summary ({REPO_ID})")
    print("=" * 76)
    print(f"Total files:             {repo_report['total_files']}")
    print(f"Total case directories:  {repo_report['total_case_directories']}")
    print(f"Total dataset size:      {repo_report['total_size_human']}")
    print(f"Local free disk space:   {disk_info['free_human']} / {disk_info['total_human']}")
    print(
        f"Deployment/remediation files found: "
        f"{len(repo_report['special_deployment_or_remediation_files'])}"
    )

    print("\nRE2 Storage by System:")
    for sys_code, sinfo in repo_report["re2_storage_by_system"].items():
        print(f"  - RE2-{sys_code.upper()}: {sinfo['case_count']} cases | {sinfo['total_size_human']}")

    print("\nRE2 Dataset Breakdown (from cases.parquet):")
    for ds_name, dinfo in cases_report["re2_breakdown"].get("by_dataset", {}).items():
        print(
            f"  - {ds_name} ({dinfo['system_name']}): {dinfo['cases']} cases | "
            f"logs={dinfo['has_logs_count']}/{dinfo['cases']} | "
            f"traces={dinfo['has_traces_count']}/{dinfo['cases']} | "
            f"metrics={dinfo['metrics_per_case_range'][0]}-{dinfo['metrics_per_case_range'][1]}"
        )
        print(f"      services: {dinfo['root_cause_services']}")
        print(f"      faults:   {dinfo['fault_counts']}")
        print(
            f"      total rows: logs={dinfo['total_log_rows']:,} | "
            f"traces={dinfo['total_trace_rows']:,}"
        )

    print("\nRE2 Missing Telemetry:")
    print(f"  - Missing logs:   {cases_report['re2_breakdown'].get('missing_logs_cases', [])}")
    print(f"  - Missing traces: {cases_report['re2_breakdown'].get('missing_traces_by_dataset', {})}")

    print("\nSmallest RE2 cases per system:")
    for sys_code, sinfo in repo_report["smallest_re2_cases_by_system"].items():
        print(f"  - RE2-{sys_code.upper()}: {sinfo['case_id']} ({sinfo['total_size_human']})")

    if sample_reports:
        print("\nSample Case Schema Verification:")
        for sys_code, sr in sample_reports.items():
            print(f"  * {sr['case_id']} ({sr['total_size_human']}):")
            for fname, finfo in sr["files"].items():
                if fname == "inject_time.txt":
                    print(f"      - {fname}: {finfo['raw_value']} ({finfo['parsed_utc']})")
                else:
                    print(
                        f"      - {fname}: rows={finfo['rows']:,}, cols={finfo['columns_count']}, "
                        f"dupes={finfo['exact_duplicate_rows']}"
                    )

    print(f"\nSaved full JSON report to: {report_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
