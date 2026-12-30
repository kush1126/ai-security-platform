# Phase 3: RE2 Data Preprocessing Summary

- **Generated (UTC)**: `2026-12-30T16:39:59.576994+00:00`
- **Manifest Cases Evaluated**: `270`
- **Total Elapsed Time**: `1524.99 s`
- **Raw Data Untouched**: `data/raw/rcaeval/` (strictly read-only)

## Modality Overview

| Modality | Files Processed | Missing / Skipped | Input Records | Valid Exported | Quarantined | Validation Passed | Errors | Processed Size |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Logs** | 269 | 1 | 43,631,464 | 43,492,179 | 139,285 | 269/269 | 0 | 551.25 MB |
| **Metrics (wide + long)** | 270 | 0 | 388,122 rows (66,345,101 cells) | 388,122 wide / 66,345,101 long | 0 | 270/270 (wide), 270/270 (long) | 0 | 308.32 MB |
| **Traces** | 180 | 90 | 101,806,286 | 101,806,139 | 147 | 180/180 | 0 | 2.70 GB |

## Key Artifacts

- Processed logs: `data/processed/logs/`
- Processed metrics (wide): `data/processed/metrics/wide/`
- Processed metrics (long): `data/processed/metrics/long/`
- Metric column mapping: `data/processed/metrics/column_mapping.parquet`
- Service reference table: `data/processed/service_reference_table.csv`
- Processed traces: `data/processed/traces/`
- Quarantine storage: `data/quarantine/{logs,metrics,traces}/`
- Detailed stats JSON: `reports/phase3_processing_stats.json`
- Per-modality reports: `reports/logs_preprocessing_report.md`, `reports/metrics_preprocessing_report.md`, `reports/traces_preprocessing_report.md`

## Remaining Limitations (Honest Documentation)

- **RE2-SS traces unavailable**: All 90 Sock Shop cases have no `traces.parquet` in RCAEval.
- **Missing RE2-TT logs**: `re2tt_ts-auth-service_cpu_1` has no `logs.parquet` in RCAEval.
- **Train Ticket trace attributes**: `methodName` and `statusCode` are null across Train Ticket traces.
- **Online Boutique log formats**: Plain text messages lack embedded timestamps and explicit log levels.
- **Deployment & remediation records**: Not present in RCAEval (0 files).
- **Phase boundary**: Telemetry correlation (Phase 4) has **not** been started.
