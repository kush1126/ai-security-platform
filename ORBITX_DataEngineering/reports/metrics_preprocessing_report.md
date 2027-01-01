# Phase 3: Metrics Preprocessing Report

- **Generated (UTC)**: `2026-12-30T16:39:59.576994+00:00`
- **Wide Output Directory**: `data/processed/metrics/wide/` (113.49 MB)
- **Long Output Directory**: `data/processed/metrics/long/` (194.83 MB)
- **Quarantine Directory**: `data/quarantine/metrics/` (0.00 B)

## Summary Metrics

| Metric | Value |
|---|---:|
| Files processed | 270 |
| Files missing / skipped | 0 |
| Rows read (wide) | 388,122 |
| Valid rows exported (wide) | 388,122 |
| Valid measurements exported (long) | 66,345,101 |
| Total metric cells | 66,345,101 |
| Missing (`NaN`) unobserved cells (preserved) | 362,182 (0.55%) |
| Invalid timestamp rows | 0 |
| Infinite (`inf`/`-inf`) cells | 0 |
| Non-numeric cells | 0 |
| Quarantined invalid items | 0 |
| Duplicate timestamp rows | 0 |
| Duplicate long measurements | 0 |
| Column name collisions after normalization | 0 |
| Wide validation passed | 270 / 270 |
| Long validation passed | 270 / 270 |
| Processing errors | 0 |

## Breakdown by System

| Dataset | Files | records_read_rows | valid_long_measurements | missing_metric_cells | infinite_metric_cells | quarantined_records |
|---|---:|---:|---:|---:|---:|---:|
| RE2-OB | 90 | 128,742 | 9,444,334 | 35,333 | 0 | 0 |
| RE2-SS | 90 | 129,690 | 9,935,695 | 86,471 | 0 | 0 |
| RE2-TT | 90 | 129,690 | 46,965,072 | 240,378 | 0 | 0 |

## Notes & Policies

- **Missing values (`NaN`)**: Retained as `null` (`is_missing=True`) because RCAEval records unioned timestamps where unobserved metrics are naturally `null` (no forward-fill or fabrication).
- **Unusual values / spikes**: Intentionally **never removed** because anomalies may represent genuine fault symptoms.
- **Wide & long preservation**: Wide format standardizes columns to `{service_name}__{metric_name}` and the complete reversible mapping is saved in `data/processed/metrics/column_mapping.parquet`.
