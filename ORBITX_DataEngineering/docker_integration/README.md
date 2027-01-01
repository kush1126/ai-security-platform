# ORBIT-X Docker Data Handoff Guide (for Ashu & Kush)

This directory provides a **read-only, volume-mountable** Python interface to the verified ORBIT-X Data Engineering datasets (`RCAEval RE2`, 270 cases).

> **Important:** `docker-compose.example.yml` is an illustrative template only. It has **not** been integrated into or tested against Ashu's actual backend Docker environment.

## 1. Environment Variable & Mount Layout

Mount either the **full dataset** (`ORBITX_DataEngineering/data/`) or the **lightweight sample package** (`ORBITX_DataEngineering/data/samples/`) read-only at `/app/data`:

```yaml
services:
  orbitx-backend:
    volumes:
      - ./ORBITX_DataEngineering/data:/app/data:ro
    environment:
      - ORBITX_DATA_DIR=/app/data
```

## 2. Quick Usage Example

```python
from docker_integration.data_loader import OrbitXDataLoader

loader = OrbitXDataLoader()  # reads ORBITX_DATA_DIR
print(loader.health_check())

manifest = loader.load_manifest()
cases = loader.list_available_cases()

sample_case = cases[0]
logs = loader.load_logs(sample_case)
metrics_wide = loader.load_metrics_wide(sample_case)
metrics_long = loader.load_metrics_long(sample_case)
traces = loader.load_traces(sample_case)
windows = loader.load_correlated_windows(sample_case)

incidents = loader.load_incidents_json()
graph = loader.load_dependency_graph()

train_incidents = loader.load_final_split("root_causes", "train")
val_anomalies = loader.load_final_split("anomalies", "val")
```

## 3. Available Datasets

| Path inside `ORBITX_DATA_DIR` | Format | Contents |
|---|---|---|
| `raw/re2_collection_manifest.csv` | CSV / JSON | 270 RE2 case index & completeness flags |
| `processed/logs/{case_id}.parquet` | Parquet (zstd) | Cleaned UTC logs (269 cases; repeated same-second events preserved & flagged) |
| `processed/metrics/wide/{case_id}.parquet` | Parquet (zstd) | Standardized wide metrics (270 cases) |
| `processed/metrics/long/{case_id}.parquet` | Parquet (zstd) | Long-format metrics preserving original names & `is_missing` flags (270 cases) |
| `processed/traces/{case_id}.parquet` | Parquet (zstd) | Cleaned UTC traces with parent/child & incomplete flags (180 cases) |
| `processed/service_reference_table.csv` | CSV | Observed services & alias mapping (`ob: frontendservice -> frontend`) |
| `correlated/service_windows/{case_id}.parquet` | Parquet (zstd) | Aligned `(case, service, second)` windows across available modalities (270 cases) |
| `incidents/incidents.{parquet,json}` | Parquet / JSON | 270 schema-validated incident records with ground-truth root causes |
| `dependency_graph/service_dependency_graph.{json,graphml}` | JSON / GraphML | Directed trace-derived service dependency graph (OB + TT) |
| `final/{normal_operations,anomalies,root_causes}/` | Parquet / JSON | Leakage-safe `train`/`val`/`test` splits grouped by `case_id` |
| `final/remediation/` | JSON / MD | Status only (`0` records — unavailable in RCAEval) |

## 4. Known Data Limitations
- **Sock Shop (`RE2-SS`)**: 90/90 cases have **no distributed traces** (`traces.parquet` unavailable; 0 trace-derived graph edges).
- **Train Ticket (`RE2-TT`)**: `re2tt_ts-auth-service_cpu_1` has **no logs**; `methodName` and `statusCode` are 100% null in `RE2-TT` traces.
- **Online Boutique (`RE2-OB`)**: Plain-text logs lack embedded timestamps, log levels, and trace IDs.
- **No deployment events, configuration changes, remediation actions, or adversarial examples** exist in RCAEval.
- See `schemas/DATASET_SCHEMAS.md` for full column definitions.
