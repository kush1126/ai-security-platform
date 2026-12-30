# Phase 4: Telemetry Correlation Report

- **Generated (UTC)**: `2026-12-30T17:00:22.930168+00:00`
- **Elapsed Time**: `723.05 s`
- **Cases Processed**: `270`
- **Correlated Windows Storage**: `157.13 MB` (`data/correlated/service_windows/`)
- **Validation Status**: **PASS**

## 1. Overall Correlation Coverage

| Metric | Value |
|---|---:|
| Cases processed | 270 |
| Cases with >= 2 correlated modalities | 270 |
| Cases with all 3 modalities (logs + metrics + traces) | 179 |
| Total correlated `(case, service, second)` windows | 12,321,948 |
| Multi-modal windows (`>= 2` modalities aligned) | 3,771,242 |
| Three-modal windows (logs + metrics + traces aligned) | 1,418,047 |
| Exact identifier links: log -> trace (`trace_id` match) | 0 |
| Exact identifier links: trace parent -> child spans | 98,079,169 |
| Inferred post-injection cross-service co-occurrence windows | 5,965,657 |
| Failed / error cases | 0 |

## 2. Breakdown by System

| Dataset | Cases | Windows | Multi-Modal Windows | 3-Modal Windows | Log->Trace Exact IDs | Trace Parent->Child Links | Missing Modalities |
|---|---:|---:|---:|---:|---:|---:|---|
| RE2-OB | 90 | 1,547,591 | 1,105,179 | 477,659 | 0 | 32,331,074 | {'none': 90} |
| RE2-SS | 90 | 1,948,232 | 716,722 | 0 | 0 | 0 | {'traces': 90} |
| RE2-TT | 90 | 8,826,125 | 1,949,341 | 940,388 | 0 | 65,748,095 | {'none': 89, 'logs': 1} |

## 3. Correlation Methods Used (Strictly Distinguished)

1. **Exact identifier correlation (`exact_id_verified`)**:
   - Verified parent-child span links (`parent_span_id -> span_id`) within traces.
   - Explicit `trace_id` references extracted from log messages and matched to `traces.parquet` (0 matches where apps do not log trace IDs — never fabricated!).
2. **Time-based correlation (`time_window_aligned`)**:
   - Aligns logs, metrics, and traces on exact `(case_id, canonical service_name, timestamp_second_utc)` with explicit `seconds_from_injection` and `is_fault_window`.
3. **Inferred temporal co-occurrence (`is_inferred_cooccurrence_window=True`)**:
   - Marks non-root-cause service windows occurring after fault injection; explicitly separated from exact verified links.

## 4. Missing Telemetry & Limitations

- **Missing traces**: 90 case(s) (all 90 `RE2-SS` Sock Shop cases).
- **Missing logs**: ['re2tt_ts-auth-service_cpu_1'].
- **Lack of trace IDs in logs**: Logs in RCAEval generally do not embed OpenTelemetry `trace_id`/`span_id` fields, so log-to-trace linkage relies primarily on `time_based_service_window` alignment rather than exact identifier joins.
- **No forced links**: Single-modality windows are honestly tagged `single_modality_case_only` rather than padded with fabricated cross-modality rows.
