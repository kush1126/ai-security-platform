# ORBIT-X Dataset Schemas

All datasets use **UTC timezone-aware timestamps** and preserve original identifiers and source file references.

## 1. Processed Logs (`data/processed/logs/{case_id}.parquet`)
- `case_id`, `dataset`, `system` (`string`)
- `timestamp_utc` (`timestamp[ms, tz=UTC]`) — normalized from Unix seconds
- `original_timestamp` (`int64`)
- `service_name` (`string`) — canonical lowercase name (`ob: frontendservice -> frontend`)
- `original_container_name` (`string`), `service_alias_applied` (`bool`)
- `log_level` (`string`, nullable — extracted only when genuinely present)
- `message` (`string` — non-null, non-blank; invalid rows quarantined)
- `embedded_timestamp_raw` (`string`, nullable)
- `is_exact_duplicate` (`bool`), `duplicate_group_size` (`int32`) — repeated same-second events preserved & flagged
- `is_fault_window` (`bool` — `timestamp_utc >= inject_time`)
- `source_file` (`string`)

## 2. Processed Metrics
- **Wide** (`data/processed/metrics/wide/{case_id}.parquet`): metadata columns (`case_id`, `dataset`, `system`, `timestamp_utc`, `original_time`, `is_duplicate_timestamp`, `is_fault_window`, `source_file`) + `{service_name}__{metric_name}` (`float64`).
- **Long** (`data/processed/metrics/long/{case_id}.parquet`): `case_id`, `dataset`, `system`, `timestamp_utc`, `original_time`, `service_name`, `original_service_name`, `service_alias_applied`, `metric_name`, `original_metric_name`, `original_column_name`, `metric_value` (`float64`, `NaN` preserved for unobserved timestamps), `is_missing`, `is_infinite`, `is_duplicate_measurement`, `is_fault_window`, `source_file`.
- Reversible mapping: `data/processed/metrics/column_mapping.parquet`.

## 3. Processed Traces (`data/processed/traces/{case_id}.parquet`)
- `case_id`, `dataset`, `system`, `trace_id`, `span_id`, `parent_span_id` (nullable)
- `service_name`, `original_service_name`, `service_alias_applied`
- `method_name` (nullable — 100% null in RE2-TT), `operation_name`
- `time_raw` (`"HH:MM"` string retained verbatim)
- `start_time_utc` (`timestamp[us, tz=UTC]`), `timestamp_source` (`startTime_us` | `startTimeMillis_ms`)
- `start_time_us_raw`, `start_time_millis_raw`, `duration_us_raw`, `duration_ms`
- `status_code` (nullable), `is_error_status` (nullable `bool`)
- `is_root_span`, `has_missing_parent`, `has_self_parent`, `is_incomplete_trace`, `is_duplicate_span_id`
- `is_fault_window`, `source_file`

## 4. Correlated Service Windows (`data/correlated/service_windows/{case_id}.parquet`)
One row per observed `(case_id, timestamp_second_utc, service_name)` joining available modalities:
- Presence flags: `has_logs`, `has_metrics`, `has_traces`, `modalities_present_count`
- Correlation provenance: `correlation_method` (`exact_identifier_and_time_window` | `time_based_service_window` | `single_modality_case_only`), `correlation_confidence`, `is_inferred_cooccurrence_window`
- Aggregates: log counts, metric means (`metric_cpu`, `metric_memory`, `metric_disk_io`, `metric_socket`, `metric_latency_p50`, `metric_latency_p90`, `metric_error`, `metric_workload`), trace counts/durations/error spans, `source_references`.

## 5. Incidents (`data/incidents/incidents.{json,parquet}`)
Validated by Pydantic (`incident_dataset/incident_schema.py`):
- Ground-truth labels (`label_source="rcaeval_ground_truth"`): `incident_id`, `case_id`, `benchmark`, `system`, `system_name`, `affected_service`, `fault_type`, `fault_description`, `repetition`, `injection_timestamp`, `root_cause`.
- Telemetry-derived observations (`origin="derived_from_telemetry"`): `symptoms`.
- Linked references: `supporting_evidence`, `related_logs`, `related_metrics`, `related_traces`, `source_references`.
- Honestly null unavailable fields: `deployment_events`, `remediation_information`.

## 6. Service Dependency Graph (`data/dependency_graph/`)
- Nodes: `node_id` (`{system}::{service_name}`), `service_name`, `system`, `system_name`, `span_count`, `source_case_count`, `source_cases`, `in_degree`, `out_degree`.
- Directed edges: `source_service`, `destination_service`, `relationship_type="observed_rpc_call"`, `evidence_type="exact_parent_child_span"`, `observation_count`, `supporting_case_count`, `sample_trace_ids`, `mean_child_duration_ms`, `first_observed_utc`, `last_observed_utc`.
