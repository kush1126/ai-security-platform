# Final Data Quality & Validation Report

- **Generated (UTC)**: `2026-12-30T17:01:17.348758+00:00`
- **Overall Status**: **PASS — Ready for handoff**
- **Raw-to-Processed Lineage**: `270 / 270` RE2 cases
- **Broken Incident Telemetry References**: `0`
- **Data Leakage Errors**: `0`

## 1. Parquet Integrity & Schema Consistency

| Dataset Layer | Files | Total Rows | Size | Unreadable | Schema Variants |
|---|---:|---:|---:|---:|---:|
| Processed Logs | 269 | 43,492,179 | 551.25 MB | 0 | 1 |
| Processed Metrics (wide) | 270 | 388,122 | 113.49 MB | 0 | 130 |
| Processed Metrics (long) | 270 | 66,345,101 | 194.83 MB | 0 | 2 |
| Processed Traces | 180 | 101,806,139 | 2.70 GB | 0 | 1 |
| Correlated Service Windows | 270 | 12,321,948 | 157.13 MB | 0 | 4 |

## 2. Incident & Dependency Graph Integrity

- **Incidents validated (Pydantic)**: `270` (`valid=True`)
- **Duplicate incident IDs**: `0`
- **Invalid incident timestamps**: `0`
- **Missing remediation records**: `270` (honestly unavailable in RCAEval)
- **Missing deployment events**: `270` (honestly unavailable in RCAEval)
- **Dependency graph valid**: `True` (`nodes=34`, `edges=64`)

## 3. Data Leakage Verification

- **Leakage status**: **PASS (0 overlaps)**
- **Assignment overlaps**: `{'train_val': [], 'train_test': [], 'val_test': []}`
- **Normal vs. Anomaly time-overlap cases**: `0`

| Final Dataset | Train Cases | Val Cases | Test Cases | Case Overlaps (TV/TT/VT) | Incident Overlaps (TV/TT/VT) |
|---|---:|---:|---:|---|---|
| `normal_operations` | 186 | 42 | 42 | 0/0/0 | 0/0/0 |
| `anomalies` | 186 | 42 | 42 | 0/0/0 | 0/0/0 |
| `root_causes` | 186 | 42 | 42 | 0/0/0 | 0/0/0 |

## 4. Unresolved Issues & Source Dataset Limitations

- **Validation errors**: `[]`
- `RE2-SS` (90 Sock Shop cases) has no distributed traces in RCAEval.
- `re2tt_ts-auth-service_cpu_1` has no application logs in RCAEval.
- `RE2-TT` trace `methodName` and `statusCode` are 100% null in RCAEval.
- `RE2-OB` logs are plain text without embedded timestamps, log levels, or trace IDs.
- No verified deployment events, configuration changes, remediation actions, or adversarial examples exist in RCAEval.
