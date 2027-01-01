# ORBIT-X Synthetic & Live Telemetry Schemas

This document describes the schemas produced by the additive [`synthetic_pipeline/`](../synthetic_pipeline/) package.
All timestamps are **UTC timezone-aware** (`ISO 8601` in raw JSONL/CSV/JSON and `timestamp[us, tz=UTC]` in Parquet).
These schemas are **separate from** and do **not** modify the existing RCAEval RE2 schemas documented in [`DATASET_SCHEMAS.md`](DATASET_SCHEMAS.md).

---

## 1. Raw Telemetry (`data/synthetic/raw/{run_id}/`)

| File | Format | Key Fields |
|---|---|---|
| `logs.jsonl` | JSONL | `timestamp`, `service_name`, `severity`, `message`, `trace_id`, `scenario_id`, `incident_id` |
| `metrics.csv` | CSV | `timestamp`, `service_name`, `cpu_usage`, `memory_usage`, `request_count`, `error_rate`, `response_latency_ms`, `scenario_id`, `incident_id` |
| `traces.jsonl` | JSONL | `trace_id`, `span_id`, `parent_span_id`, `service_name`, `operation_name`, `start_timestamp`, `duration_ms`, `status`, `scenario_id`, `incident_id` |
| `scenario_manifest.json` | JSON | Run seed, duration, RPS, services, injected quality-defect counts, per-scenario windows, incident start times, expected categories, ground-truth labels, SHA-256 checksums |

> Raw files are never altered after generation; optional injected defects (duplicates, malformed JSON, wrong dtypes, invalid timestamps, missing values, service aliases, out-of-order rows) are preserved verbatim in raw storage to verify preprocessing and quarantine.

---

## 2. Processed Telemetry (`data/synthetic/processed/{run_id}/`)

### 2.1 Processed Logs (`logs.parquet`)
- `timestamp_utc` (`timestamp[us, tz=UTC]`)
- `service_name` (`string`) — canonical lowercase (`frontend`, `auth`, `user`, `order`, `payment`, `database`)
- `original_service_name` (`string`), `service_alias_applied` (`bool`)
- `severity` (`string`) — `TRACE`, `DEBUG`, `INFO`, `WARN`, `ERROR`, `FATAL`, or `UNKNOWN`
- `message` (`string`, non-null, non-blank)
- `trace_id` (`string`, nullable)
- `scenario_id` (`string`)
- `incident_id` (`string`, nullable — populated only inside incident window)
- `source_file` (`string`)

### 2.2 Processed Metrics (`metrics.parquet`)
- `timestamp_utc` (`timestamp[us, tz=UTC]`)
- `service_name` (`string`), `original_service_name` (`string`), `service_alias_applied` (`bool`)
- `cpu_usage` (`float64`, `0–100`)
- `memory_usage` (`float64`, `0–100`)
- `request_count` (`Int64`, `>= 0`)
- `error_rate` (`float64`, `0–1`)
- `response_latency_ms` (`float64`, `>= 0`)
- `has_missing_metric` (`bool`) — missing numeric fields preserved honestly without fabrication
- `scenario_id` (`string`), `incident_id` (`string`, nullable), `source_file` (`string`)

### 2.3 Processed Traces (`traces.parquet`)
- `trace_id` (`string`), `span_id` (`string`), `parent_span_id` (`string`, nullable)
- `service_name` (`string`), `original_service_name` (`string`), `service_alias_applied` (`bool`)
- `operation_name` (`string`)
- `start_timestamp_utc` (`timestamp[us, tz=UTC]`)
- `duration_ms` (`float64`, `>= 0`)
- `status` (`string`) — `OK`, `ERROR`, `TIMEOUT`, `UNAUTHORIZED`, `RATE_LIMITED`, or `UNKNOWN`
- `is_error_status` (`bool`), `is_root_span` (`bool`), `has_missing_parent` (`bool`)
- `scenario_id` (`string`), `incident_id` (`string`, nullable), `source_file` (`string`)

### 2.4 Quarantine Storage (`data/synthetic/quarantine/{run_id}/`)
- `logs_quarantine.jsonl`, `metrics_quarantine.jsonl`, `traces_quarantine.jsonl`
- Each line retains `line_no` / `row_no`, explicit semicolon-separated `reason`, and verbatim `raw` record.
- Reconciled counts are persisted in `preprocessing_stats.json` (`valid_records + quarantined_records == records_read`).

---

## 3. Correlated Windows (`data/synthetic/model_ready/{run_id}/correlated_windows.{parquet,csv,json}`)

One row per `(timestamp_second_utc, service_name, scenario_id)`:
- Keys & time: `timestamp_second_utc`, `service_name`, `scenario_id`, `scenario_name`, `incident_id`, `is_incident_window`, `seconds_from_incident_start`
- Metrics aggregates: `cpu_usage`, `memory_usage`, `request_count`, `error_rate`, `response_latency_ms`
- Logs aggregates: `log_count`, `log_error_count`, `log_warn_count`, `log_exact_trace_matches`
- Traces aggregates: `trace_span_count`, `trace_unique_count`, `trace_error_span_count`, `trace_mean_duration_ms`, `trace_max_duration_ms`, `unexpected_outbound_calls`
- Modality & method provenance: `has_logs`, `has_metrics`, `has_traces`, `modalities_present_count`, `correlation_method` (`exact_trace_id_and_time_window` | `time_based_service_window` | `single_modality_only`)
- Labels: `expected_incident_category`, `ground_truth_label`

---

## 4. Incident Records (`data/synthetic/model_ready/{run_id}/incidents.{json,csv,parquet}`)

### Full Nested JSON (`incidents.json`)
- `incident_id`, `scenario_id`, `scenario_name`, `affected_service`
- `incident_start_time`, `incident_end_time` (ISO 8601 UTC)
- `expected_incident_category`, `ground_truth_label`, `description`, `label_source` (`"synthetic_scenario_manifest"`)
- `correlation_note` — explicit statement that correlation alone does **not** establish root cause
- `correlation_summary` — observed services, total incident logs/metrics/traces, exact log-trace matches, unexpected edges observed, baseline-vs-incident metric shifts on the affected service
- `relevant_logs`, `relevant_metrics`, `relevant_traces` — inline sample slices (default up to 25 rows each)
- `source_references` — paths to full processed Parquet files

### Flattened Tabular Summary (`incidents.csv`, `incidents.parquet`)
One row per incident with IDs, labels, timestamps, modality totals, exact `trace_id` match count, unexpected edge count, and observed service counts/names.

---

## 5. Unexpected Service Edges (`data/synthetic/correlated/{run_id}/unexpected_edges.parquet`)
Exact cross-service parent-child span transitions absent from `EXPECTED_SERVICE_EDGES`:
`trace_id`, `span_id`, `parent_span_id`, `caller_service`, `callee_service`, `operation_name`, `scenario_id`, `incident_id`, `start_timestamp_utc`, `timestamp_second_utc`.
