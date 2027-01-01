# Phase 3: Logs Preprocessing Report

- **Generated (UTC)**: `2026-12-30T16:39:59.576994+00:00`
- **Output Directory**: `data/processed/logs/` (551.25 MB)
- **Quarantine Directory**: `data/quarantine/logs/` (820.87 KB)

## Summary Metrics

| Metric | Value |
|---|---:|
| Files processed | 269 |
| Files missing / skipped | 1 |
| Records read | 43,631,464 |
| Valid records exported | 43,492,179 |
| Invalid records | 139,285 |
| Quarantined records | 139,285 |
| Exact duplicate rows (preserved & flagged) | 10,734,028 |
| Duplicate groups | 2,192,827 |
| Missing raw timestamps | 0 |
| Invalid timestamps | 0 |
| Missing service/container names | 0 |
| Missing (`null`) messages | 139,285 |
| Blank/whitespace-only messages | 0 |
| Log rows with no explicit log level | 21,910,065 |
| Embedded timestamps extracted | 23,341,929 |
| Validation passed | 269 / 269 |
| Processing errors | 0 |

## Breakdown by System

| Dataset | Files | records_read | valid_records | quarantined_records | duplicate_records | missing_message |
|---|---:|---:|---:|---:|---:|---:|
| RE2-OB | 90 | 15,053,223 | 15,053,223 | 0 | 9,975,937 | 0 |
| RE2-SS | 90 | 7,566,220 | 7,427,869 | 138,351 | 670,667 | 138,351 |
| RE2-TT | 89 | 21,012,021 | 21,011,087 | 934 | 87,424 | 934 |

## Missing Cases & Handling Notes

- **Missing `logs.parquet` files**: `['re2tt_ts-auth-service_cpu_1']`
- **Duplicate policy**: Because RCAEval log timestamps are truncated to integer seconds, identical `(timestamp_utc, service_name, message)` rows can represent legitimate repeated requests in the same second. They are **flagged** (`is_exact_duplicate`, `duplicate_group_size`) and **preserved** in `data/processed/logs/`.
- **Missing/blank message policy**: Rows with `null` or whitespace-only `message`, invalid `timestamp`, or missing `container_name` are **quarantined** (never silently dropped) with explicit `quarantine_reason`.
- **Log levels**: Extracted only when genuinely present in the message text (e.g., Spring Boot `INFO`/`WARN`/`ERROR`, Go logfmt `level=...`). Left as `null` when absent (no fabricated levels).
