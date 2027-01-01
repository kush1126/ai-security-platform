# ORBIT-X Telemetry & Data Engineering — Complete Pipeline Guide

**Owner:** Nihar (Telemetry & Data Engineering)
**Scope:** Strictly data collection, synthetic testing-data generation, preprocessing, validation, telemetry correlation, incident dataset preparation, and model-ready handoff. No AI/ML models, backend APIs, Docker infrastructure, or frontend code are modified here.

---

## 1. Overall Data Pipeline Architecture

ORBIT-X maintains **two strictly isolated telemetry tracks** under `ORBITX_DataEngineering/`:

1. **Benchmark Track — RCAEval RE2 (Existing, Unchanged)**
   - Real microservice fault-injection benchmark (`phamquiluan/RCAEval`, 270 cases: `RE2-OB`, `RE2-SS`, `RE2-TT`).
   - Flows: `data/raw/rcaeval/` → `data/processed/` (+ `data/quarantine/`) → `data/correlated/` → `data/incidents/` & `data/dependency_graph/` → `data/final/{normal_operations,anomalies,root_causes}/`.
2. **Controlled Synthetic Testing Track — Microservices Simulation (Additive)**
   - Harmless, seed-repeatable simulation of 6 microservices (`frontend`, `auth`, `user`, `order`, `payment`, `database`).
   - Flows: `data/synthetic/raw/{run_id}/` → `data/synthetic/processed/{run_id}/` (+ `data/synthetic/quarantine/{run_id}/`) → `data/synthetic/correlated/{run_id}/` → `data/synthetic/model_ready/{run_id}/`.

```text
[RCAEval RE2 (270 cases, immutable)]           [Synthetic Generator (6 services, --seed)]
  logs/metrics/traces parquet                    logs.jsonl / metrics.csv / traces.jsonl
               │                                                  │
               ▼                                                  ▼
   preprocessing/ (existing)                      synthetic_pipeline/preprocessing.py
   quarantine/ + processed/                       quarantine/ + processed/ + stats JSON
               │                                                  │
               ▼                                                  ▼
   correlation/ (existing)                        synthetic_pipeline/correlation.py
   incident_dataset/ (270 records)                exact trace_id + time-window correlation
   dependency_graph/ (34 nodes, 64 edges)         unexpected edge detection + incidents
               │                                                  │
               ▼                                                  ▼
   dataset_preparation/ (data/final/)             synthetic_pipeline/export.py
   leakage-safe train/val/test Parquet/JSON       CSV + JSON + Parquet + SHA-256 manifest
               └──────────────────────┬───────────────────────────┘
                                      ▼
                     Downstream AI/ML Evaluation (Kush)
```

---

## 2. Module-by-Module Responsibilities

### Existing RCAEval Modules (Preserved Untouched)
| Directory / File | Responsibility |
|---|---|
| `ingestion/inspect_rcaeval.py` | Inspects Hugging Face metadata, `cases.parquet`, schemas, and storage footprint without bulk download. |
| `ingestion/collect_rcaeval_re2.py` | Downloads & byte-verifies all 270 RE2 cases (989 files, 2.78 GB) into immutable `data/raw/rcaeval/`. |
| `preprocessing/` | Cleans, normalizes UTC timestamps/aliases/metric names, flags duplicates & fault windows, sorts events, and quarantines invalid rows (`common.py`, `validation.py`, `preprocess_{logs,metrics,traces}.py`, `run_preprocessing.py`). |
| `correlation/` | Aligns modalities per `(case_id, service_name, timestamp_second_utc)`, distinguishing exact ID matches, time-window alignment, and inferred co-occurrence. |
| `incident_dataset/` | Builds 270 Pydantic-validated incident records separating `rcaeval_ground_truth` from `derived_from_telemetry` symptoms. |
| `dependency_graph/` | Builds NetworkX directed service dependency graph from exact trace parent-child spans (`JSON`, `GraphML`, `CSV`). |
| `dataset_preparation/prepare_final_datasets.py` | Creates leakage-safe grouped stratified `train/val/test` splits (`186/42/42`). |
| `validation/` | Verifies lineage, Parquet readability, schema consistency, Pydantic validity, graph integrity, and zero data leakage. |
| `continuous_ingestion/` | SQLite version registry (`v0001`), review/approval/duplicate gates, and basic drift monitoring (no auto-retraining). |
| `docker_integration/` | Read-only `OrbitXDataLoader`, `ORBITX_DATA_DIR` config, example compose template, and 17.67 MB `data/samples/`. |

### New Additive Synthetic Pipeline Modules
| File | Responsibility |
|---|---|
| `synthetic_pipeline/config.py` | Defines the 6 canonical services, alias map, expected RPC edges, baseline envelopes, deterministic UTC anchor, and all 8 scenarios. |
| `synthetic_pipeline/generator.py` | Generates repeatable raw `logs.jsonl`, `metrics.csv`, `traces.jsonl`, and `scenario_manifest.json` with optional controlled quality-defect injection. |
| `synthetic_pipeline/preprocessing.py` | Validates, parses UTC timestamps (`datetime.fromisoformat`), normalizes service aliases, flags missing metrics, removes exact duplicates to quarantine, sorts out-of-order rows, and writes `preprocessing_stats.json`. |
| `synthetic_pipeline/correlation.py` | Correlates via exact `trace_id`/`span_id`, `service_name`, `scenario_id`, `incident_id`, and UTC second; detects unexpected cross-service edges; builds incident records with non-causal disclaimer. |
| `synthetic_pipeline/export.py` | Exports model-ready correlated windows & incident records in **CSV, JSON, and Parquet** plus `dataset_manifest.json` with SHA-256 checksums. |
| `synthetic_pipeline/run_synthetic_pipeline.py` | End-to-end CLI orchestrator (`--seed`, `--duration-seconds`, `--requests-per-second`, `--scenarios`, `--run-id`). |
| `synthetic_pipeline/benchmark.py` | Measures stage runtime, peak memory (`tracemalloc`), throughput (`records/sec`), and scaling across 4 tiers. |

---

## 3. Telemetry Collection

Both tracks collect all three observability modalities with UTC timestamps:

- **Logs**: timestamp, service name, severity, message, `trace_id` (present in synthetic/live data; absent in RCAEval logs), `scenario_id`/`incident_id`.
- **Metrics**: timestamp, service name, CPU usage, memory usage, request count, error rate, response latency (in RCAEval: `cpu`, `memory`, `disk_io`, `socket`, `latency_p50`, `latency_p90`, `error`, `workload`).
- **Distributed traces**: `trace_id`, `span_id`, `parent_span_id`, service name, operation name, start timestamp, duration, status.

Raw files are stored separately from processed outputs and remain unmodified.

---

## 4. Synthetic Testing-Data Generation

**Safety guarantee:** Purely synthetic in-memory simulation writing local telemetry files only — zero malware, viruses, worms, destructive payloads, network calls, or real exploitation.

Six microservices: `frontend`, `auth`, `user`, `order`, `payment`, `database`.
Expected normal edges:
`frontend → {auth, user, order}`, `order → {user, payment, database}`, `{auth, user, payment} → database`.

Eight repeatable scenarios (`--seed` controls PRNG deterministically from UTC anchor `2026-01-01T00:00:00Z`):

| Scenario Name | ID | Category | Affected Service | Description |
|---|---|---|---|---|
| `normal_baseline` | `SCN-NORMAL-000` | `normal_operation` | `None` | Steady-state requests, auth, orders, DB reads/writes |
| `high_request_frequency` | `SCN-INC-001` | `traffic_anomaly` | `frontend` | Sudden elevated request volume |
| `repeated_auth_failures` | `SCN-INC-002` | `authentication_anomaly` | `auth` | Repeated synthetic invalid-token auth failures |
| `unexpected_service_communication` | `SCN-INC-003` | `unexpected_communication` | `frontend` | Direct `frontend → database` calls bypassing expected services |
| `abnormal_resource_consumption` | `SCN-INC-004` | `resource_anomaly` | `payment` | Sustained CPU/memory pressure |
| `unusual_access_pattern` | `SCN-INC-005` | `access_pattern_anomaly` | `user` | Sequential batch-style synthetic profile reads |
| `sudden_latency_spike` | `SCN-INC-006` | `latency_anomaly` | `order` | Abrupt latency surge and simulated timeouts |
| `abnormal_error_rate` | `SCN-INC-007` | `error_rate_anomaly` | `payment` | Elevated synthetic 503/error responses |

Each incident scenario reserves the first `40%` (configurable via `--incident-offset-ratio`) as clean **baseline activity** and the remaining `60%` as **simulated incident activity**. Default duration is **45 seconds** per scenario (compact demo); pass `--duration-seconds 180` to `300` for 3–5 minute runs.

---

## 5. Preprocessing & Validation

`synthetic_pipeline/preprocessing.py` handles:
- **Malformed records**: invalid JSON lines / non-object JSON / malformed CSV columns → quarantined with explicit `reason`.
- **Missing values**: missing timestamp/service/message or trace/span IDs quarantined; missing numeric metric values preserved as `null` and flagged `has_missing_metric=True` (never fabricated).
- **Duplicate records**: exact duplicates quarantined and counted explicitly.
- **Incorrect data types & ranges**: non-numeric/infinite metrics, negative durations, CPU/memory outside `[0,100]`, error rate outside `[0,1]` quarantined.
- **Invalid timestamps**: unparseable or out-of-range (`<2000` or `>2100`) UTC timestamps quarantined.
- **Inconsistent service names**: normalized via `SERVICE_ALIAS_MAP` (e.g., `Frontend-Service → frontend`, `db-service → database`, `ORDERSERVICE → order`) while preserving `original_service_name` and `service_alias_applied`.
- **Out-of-order events**: counted (`out_of_order_input_rows`) and stably sorted ascending by UTC timestamp.
- **Full reconciliation**: `valid_records + quarantined_records == records_read` enforced and recorded in `preprocessing_stats.json`.

No records are silently discarded.

---

## 6. Telemetry Correlation

`synthetic_pipeline/correlation.py` correlates logs, metrics, and traces via:
- **Exact identifiers**: matches logs ↔ traces directly on `trace_id`, links spans via `parent_span_id → span_id`, and checks cross-service transitions against `EXPECTED_SERVICE_EDGES` to flag `unexpected_edges.parquet`.
- **Aligned UTC windows**: aggregates per `(timestamp_second_utc, service_name, scenario_id)`.
- **Baseline vs incident separation**: compares each timestamp against `incident_start_time_utc` from `scenario_manifest.json` to set `is_incident_window`, `seconds_from_incident_start`, `incident_id`, and `ground_truth_label`.

> **Analytical boundary:** Correlation alone associates co-occurring telemetry and surfaces observed shifts; it does **not** establish actual root cause. Root-cause reasoning belongs to Kush's AI/ML component.

---

## 7. Incident Record Generation

For each incident scenario, `correlation.py` generates a structured record in `incidents.json` (plus flattened `incidents.csv` and `incidents.parquet`) containing:
- `incident_id`, `scenario_id`, `scenario_name`, `affected_service`
- `incident_start_time`, `incident_end_time`
- `expected_incident_category`, `ground_truth_label`, `label_source`
- `correlation_note` (explicit non-causal disclaimer)
- `correlation_summary` (services observed, modality totals, exact `trace_id` matches, unexpected edges observed, baseline-vs-incident metric shifts)
- `relevant_logs`, `relevant_metrics`, `relevant_traces` (inline slices + `source_references` pointing to full processed Parquet files)

---

## 8. RCAEval Integration

The existing RCAEval RE2 pipeline remains untouched and supports:
- Metadata inspection: `python ORBITX_DataEngineering/ingestion/inspect_rcaeval.py`
- Byte-verified collection / re-verification (no re-download): `python ORBITX_DataEngineering/ingestion/collect_rcaeval_re2.py --verify-only`
- Small-subset preprocessing without running all 270 cases: `run_pipeline(case_ids=[...])` in `preprocessing/run_preprocessing.py`
- Full validation & leakage check: `python ORBITX_DataEngineering/validation/final_data_validation.py`
- Read-only loading: `OrbitXDataLoader` in `docker_integration/data_loader.py`

See [`schemas/DATASET_SCHEMAS.md`](../schemas/DATASET_SCHEMAS.md) for RCAEval schemas and [`reports/final_data_engineering_completion_report.md`](../reports/final_data_engineering_completion_report.md) for verified RE2 counts.

---

## 9. How to Run the Pipeline

```powershell
# Compact demo run (all 8 scenarios, 45s each, repeatable seed=42)
python ORBITX_DataEngineering/synthetic_pipeline/run_synthetic_pipeline.py `
  --run-id demo_seed42 --seed 42 --duration-seconds 45 --requests-per-second 4

# Longer 3-minute run for selected scenarios (skipping JSON windows for speed)
python ORBITX_DataEngineering/synthetic_pipeline/run_synthetic_pipeline.py `
  --run-id eval_3min_seed7 --seed 7 --duration-seconds 180 --requests-per-second 6 `
  --scenarios normal_baseline repeated_auth_failures unexpected_service_communication --no-json-windows

# Performance & scaling benchmark (writes reports/synthetic_pipeline_benchmark.{json,md})
python ORBITX_DataEngineering/synthetic_pipeline/benchmark.py
```

---

## 10. How to Run Tests & Performance Summary

```powershell
# Run only the new synthetic pipeline tests
python -m pytest ORBITX_DataEngineering/tests/test_synthetic_pipeline.py -v

# Run all tests (existing 16 + new 6 = 22)
python -m pytest ORBITX_DataEngineering/tests/ -v
```

### Measured Synthetic Pipeline Benchmark (`reports/synthetic_pipeline_benchmark.md`)

| Tier | Duration (s) | RPS | Raw Records | Total Time (s) | Prep (s) | Corr (s) | Peak RAM (MB) | Overall Rec/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `small` | 20 | 4 | 1,515 | 0.833 | 0.188 | 0.381 | 3.82 | 1,818.7 |
| `medium` | 60 | 6 | 6,459 | 1.520 | 0.521 | 0.431 | 4.12 | 4,249.9 |
| `large` | 120 | 8 | 16,743 | 3.143 | 1.412 | 0.476 | 10.87 | 5,326.9 |
| `xlarge` | 180 | 10 | 30,857 | 5.085 | 2.239 | 0.604 | 19.19 | 6,068.1 |

---

## 11. Output Folder Structure & Consuming Data (for Kush's AI/ML Component)

```text
ORBITX_DataEngineering/data/synthetic/
├── run_summary_{run_id}.json
├── raw/{run_id}/
│   ├── logs.jsonl
│   ├── metrics.csv
│   ├── traces.jsonl
│   └── scenario_manifest.json
├── processed/{run_id}/
│   ├── logs.parquet
│   ├── metrics.parquet
│   ├── traces.parquet
│   └── preprocessing_stats.json
├── quarantine/{run_id}/
│   ├── logs_quarantine.jsonl
│   ├── metrics_quarantine.jsonl
│   └── traces_quarantine.jsonl
├── correlated/{run_id}/
│   ├── correlated_windows.parquet
│   ├── incidents.json
│   ├── unexpected_edges.parquet
│   └── correlation_summary.json
└── model_ready/{run_id}/
    ├── correlated_windows.{parquet,csv,json}
    ├── incidents.{json,csv,parquet}
    └── dataset_manifest.json
```

Full field definitions: [`schemas/SYNTHETIC_TELEMETRY_SCHEMAS.md`](../schemas/SYNTHETIC_TELEMETRY_SCHEMAS.md).

**Example consumption (Python, read-only):**
```python
import json, pandas as pd

base = "ORBITX_DataEngineering/data/synthetic/model_ready/demo_seed42"
windows = pd.read_parquet(f"{base}/correlated_windows.parquet")  # or .csv
incidents = json.load(open(f"{base}/incidents.json", encoding="utf-8"))
manifest = json.load(open(f"{base}/dataset_manifest.json", encoding="utf-8"))
```

No assumptions are imposed on model architecture, feature scaling, or tensor shapes.

---

## 12. End-to-End Walkthrough Example (`demo_seed42`, verified output)

In the default `demo_seed42` run (`--seed 42 --duration-seconds 45 --requests-per-second 4`):
- **Total raw records read:** `19,067` (`8,452` logs, `2,164` metrics, `8,451` traces)
- **Valid exported:** `19,057` | **Quarantined:** `10` (`4` logs, `3` metrics, `3` traces) — **100% reconciled**
- **Correlated windows:** `2,160` (`1,026` baseline, `1,134` incident, `1,812` three-modal)
- **Exact log ↔ trace `trace_id` matches:** `8,448 / 8,448` (`100%`)
- **Unexpected cross-service edges detected:** `82` (`frontend → database`)
- **Total runtime:** `1.217 s` (`generation=0.183s`, `preprocessing=0.368s`, `correlation=0.424s`, `export=0.243s`)

### Normal vs. Simulated Incident (`repeated_auth_failures`)

Sample verified incident record excerpt from `data/synthetic/model_ready/demo_seed42/incidents.json`:

```json
{
  "incident_id": "SYN-SCN-INC-002-42-03",
  "scenario_id": "SCN-INC-002",
  "scenario_name": "repeated_auth_failures",
  "affected_service": "auth",
  "incident_start_time": "2026-01-01T00:02:18+00:00",
  "incident_end_time": "2026-01-01T00:02:45+00:00",
  "expected_incident_category": "authentication_anomaly",
  "ground_truth_label": "simulated_repeated_auth_failures",
  "label_source": "synthetic_scenario_manifest",
  "correlation_note": "Correlation alone associates co-occurring telemetry across logs, metrics, and traces and does not establish root cause. Root-cause determination is delegated to the AI/ML component.",
  "correlation_summary": {
    "services_observed_in_incident": ["auth", "database", "frontend", "order", "payment", "user"],
    "total_incident_logs": 581,
    "total_incident_metrics": 162,
    "total_incident_traces": 581,
    "exact_log_trace_matches": 581,
    "unexpected_service_edges_observed": 0,
    "affected_service_metric_shifts": {
      "request_count": { "baseline_mean": 1.0556, "incident_mean": 10.0, "delta": 8.9444 },
      "error_rate":    { "baseline_mean": 0.0011, "incident_mean": 0.7231, "delta": 0.722 }
    }
  }
}
```

Corresponding correlated log & trace sharing `trace_id = 677c25b06d234155a057c558f1ba308e`:
- **Log (`auth`, `ERROR`):** `"Simulated authentication failure (invalid synthetic token) for user_1000 trace_id=677c25b06d234155a057c558f1ba308e span_id=7bee45828fae46a9"`
- **Root Span (`frontend`):** `POST /login`, `duration_ms=30.765`, `status=UNAUTHORIZED`
- **Child Span (`auth`):** `POST /auth/verify`, `parent_span_id=608775a56f654201`, `duration_ms=20.625`, `status=UNAUTHORIZED`
