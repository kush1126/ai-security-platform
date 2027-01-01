# Phase 2: RCAEval RE2 Dataset Collection Report

- **Generated (UTC)**: `2026-12-30T15:40:18.289107+00:00`
- **Source Repository**: `phamquiluan/RCAEval` (pinned commit `8b6c06a7a15bcecdbf70b611a13b789c5925dc17`)
- **Raw Data Directory**: `C:\Users\kparm\OneDrive\Desktop\ORBIT-X\ORBITX_DataEngineering\data\raw\rcaeval`
- **Download Duration**: `755.68` seconds
- **Integrity Status**: **PASS — All checks passed**
- **Free Disk Space Remaining**: `86.63 GB` / `451.27 GB`

## 1. Overall Collection Summary

| Metric | Expected (Repo Index) | Actual (Downloaded) | Match |
|---|---:|---:|:---:|
| RE2 Case Directories | 270 | 270 | ✅ |
| Total Case Files | 989 | 989 | ✅ |
| Total Storage (RE2 Telemetry) | 2.78 GB (2,989,319,121 B) | 2.78 GB (2,989,319,121 B) | ✅ |

### File Counts & Storage by Telemetry Type

| File Type | Expected Count | Actual Count | Actual Size | Match |
|---|---:|---:|---:|:---:|
| `inject_time.txt` | 270 | 270 | 2.64 KB | ✅ |
| `metrics.parquet` | 270 | 270 | 108.45 MB | ✅ |
| `logs.parquet` | 269 | 269 | 354.75 MB | ✅ |
| `traces.parquet` | 180 | 180 | 2.33 GB | ✅ |

## 2. Case Coverage by System

| Dataset | System | Cases | `inject_time.txt` | `metrics.parquet` | `logs.parquet` | `traces.parquet` | Size | Total Metrics Rows | Total Log Rows | Total Trace Rows |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| RE2-OB | Online Boutique | 90 | 90 | 90 | 90 | 90 | 879.75 MB | 128,742 | 15,053,223 | 34,461,235 |
| RE2-SS | Sock Shop | 90 | 90 | 90 | 90 | 0 | 96.40 MB | 129,690 | 7,566,220 | 0 |
| RE2-TT | Train Ticket | 90 | 90 | 90 | 89 | 90 | 1.83 GB | 129,690 | 21,012,021 | 67,345,051 |

## 3. Case Completeness Breakdown

| Completeness Status | Cases |
|---|---:|
| `complete_metrics_logs_traces` | 179 |
| `expected_no_traces_sock_shop` | 90 |
| `known_source_gap_missing_logs` | 1 |

## 4. Missing or Incomplete Telemetry (Not Fabricated)

- **Missing `logs.parquet`**: 1 case(s)
  - `re2tt_ts-auth-service_cpu_1` (RE2-TT, service=`ts-auth-service`, fault=`cpu`, status=`known_source_gap_missing_logs`)
- **Missing `traces.parquet`**: {'RE2-SS': 90}
- **Deployment / configuration-change events**: Not available in RCAEval (0 files).
- **Remediation / recovery-action records**: Not available in RCAEval (0 files).

## 5. Integrity Verification Results

- Empty files (0 bytes): `0`
- Corrupt/unreadable Parquet files: `0`
- Unexpected missing files vs. `cases.parquet`: `0`
- Row-count mismatches vs. `cases.parquet`: `0`
- `inject_time.txt` mismatches vs. `cases.parquet`: `0`
- Missing case directories: `0`
- Extra case directories: `0`

## 6. Immutability & Outputs

- All original downloaded Parquet and text files remain **completely unchanged** inside `data/raw/rcaeval/`.
- `data/raw/live_telemetry/` created separately to keep future live application telemetry isolated from benchmark files.
- Collection manifest (CSV): `data/raw/re2_collection_manifest.csv`
- Collection manifest (JSON): `data/raw/re2_collection_manifest.json`
- Collection report (JSON): `reports/phase2_collection_report.json`
- Collection report (Markdown): `reports/phase2_collection_report.md`
