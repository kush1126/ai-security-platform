# Phase 3: Distributed Traces Preprocessing Report

- **Generated (UTC)**: `2026-12-30T16:39:59.576994+00:00`
- **Output Directory**: `data/processed/traces/` (2.70 GB)
- **Quarantine Directory**: `data/quarantine/traces/` (24.75 KB)

## Summary Metrics

| Metric | Value |
|---|---:|
| Files processed | 180 |
| Files missing / skipped (e.g., RE2-SS) | 90 |
| Records read (spans) | 101,806,286 |
| Valid spans exported | 101,806,139 |
| Structurally invalid spans | 0 |
| Exact duplicate spans (quarantined copies) | 147 |
| Quarantined records total | 147 |
| Missing `traceID` | 0 |
| Missing `spanID` | 0 |
| Missing `serviceName` | 0 |
| Invalid start timestamps | 0 |
| Timestamp fallback (`startTime` -> `startTimeMillis`) | 0 |
| Invalid durations (null/negative/non-finite) | 0 |
| Null `methodName` attributes | 68,972,829 |
| Null `statusCode` attributes | 68,972,829 |
| Non-zero (`is_error_status=True`) spans | 9,313 |
| Unique traces | 2,688,567 |
| Root spans (`parentSpanID` empty/null) | 2,675,890 |
| Orphan spans (missing parent in same case) | 1,051,080 |
| Self-parent spans | 0 |
| Incomplete traces (orphan span or no root) | 33,884 |
| Duplicate `span_id` remaining after exact dedup | 0 |
| Service aliases applied (`frontendservice` -> `frontend`) | 17,588,284 |
| Validation passed | 180 / 180 |
| Processing errors | 0 |

## Breakdown by System

| Dataset | Files | records_read | valid_records | quarantined_records | missing_parent_spans | incomplete_traces |
|---|---:|---:|---:|---:|---:|---:|
| RE2-OB | 90 | 34,461,235 | 34,461,088 | 147 | 17,801 | 5,219 |
| RE2-TT | 90 | 67,345,051 | 67,345,051 | 0 | 1,033,279 | 28,665 |

## Notes & Policies

- **Timestamp normalization**: Uses `startTime` (Unix microseconds) as primary UTC timestamp, falling back to `startTimeMillis` (Unix ms) only when needed. Original `time` (`HH:MM` string) is retained as `time_raw`.
- **Duration**: Preserved as `duration_us_raw` (microseconds, matching Jaeger `startTime` convention) and also provided as `duration_ms`.
- **Missing parent spans & incomplete traces**: Preserved (not deleted) and explicitly flagged via `has_missing_parent` and `is_incomplete_trace`.
- **System-level nulls**: `methodName` and `statusCode` are 100% null in Train Ticket (`RE2-TT`); preserved honestly as `null` (`is_error_status` is `null` when `status_code` is missing).
