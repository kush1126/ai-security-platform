# ORBIT-X Data Engineering — Final Completion Report (Phases 1–7)

- **Owner**: Nihar (Data Engineering, Data Collection & Preprocessing)
- **Source Dataset**: `phamquiluan/RCAEval` — **RE2 Benchmark** (pinned commit `8b6c06a7a15bcecdbf70b611a13b789c5925dc17`)
- **Overall Validation Status**: **PASS — Ready for handoff to Ashu & Kush**
- **Automated Test Suite**: **16 passed, 4 warnings in 19.68 s** (`pytest 9.2.0`; 4 warnings are Pandas' internal `masked.py:678` `DeprecationWarning`)

---

## 1. End-to-End Pipeline Metrics (100% Verified from Real RE2 Data)

| Phase | Metric | Verified Value |
|---|---|---:|
| **Phase 1: Inspection** | RE2 cases indexed / repo alignment | `270 / 270` (`735 / 735` full repo) |
| **Phase 2: Collection** | Downloaded cases / files / exact byte match | `270 / 270` cases, `989 / 989` files, `2.78 GB` exact |
| **Phase 3: Logs** | Files / read / valid / quarantined | `269 / 269` \| `43,631,464` \| `43,492,179` \| `139,285` (null msgs) |
| **Phase 3: Metrics** | Files / wide rows / long measurements / quarantined | `270 / 270` \| `388,122` \| `66,345,101` \| `0` |
| **Phase 3: Traces** | Files / read / valid / quarantined | `180 / 180` \| `101,806,286` \| `101,806,139` \| `147` (exact dup spans) |
| **Phase 4: Correlation** | Cases / `(case, service, s)` windows / multi-modal / 3-modal | `270` \| `12,321,948` \| `3,771,242` \| `1,418,047` |
| **Phase 4: ID Links** | Exact log→trace `trace_id` / trace parent→child links | `0` (none logged in RCAEval) / `98,079,169` |
| **Phase 5: Incidents** | Validated incidents / with derived symptoms / broken refs | `270` / `270` (avg `5.15` symptoms) / `0` |
| **Phase 6: Graph** | Nodes / directed cross-service edges / inferred edges | `34` (`ob`: 7, `tt`: 27, `ss`: 0) / `64` (`ob`: 9, `tt`: 55) / `0` |
| **Phase 7A: Splits** | Train / Val / Test cases (grouped by `case_id`) | `186` / `42` / `42` (`normal=6,162,480`, `anomaly=6,159,468`) |
| **Phase 7B: Validation** | Integrity errors / leakage errors / normal-anomaly overlap | `0` / `0` / `0` |
| **Phase 7C: Docker Package** | Lightweight sample package (`data/samples/`) | `3` representative cases (`17.67 MB`) |
| **Phase 7D: Continuous Ingestion** | Baseline version registered (`registry.db`) | `v0001` (`270` approved records, balanced `45` per fault) |

---

## 2. Storage Footprint (`ORBITX_DataEngineering/data/`)

| Layer | Size |
|---|---:|
| `data/raw/` (unchanged originals + manifest) | `2.78 GB` (`2,851.46 MB`) |
| `data/processed/` (logs + wide/long metrics + traces) | `3.54 GB` (`3,625.49 MB`) |
| `data/correlated/` (service windows + summaries + index) | `0.15 GB` (`158.66 MB`) |
| `data/final/` (leakage-safe splits + remediation status) | `0.14 GB` (`139.74 MB`) |
| `data/samples/` (lightweight Docker dev package) | `0.02 GB` (`17.67 MB`) |
| `data/incidents/` (`incidents.json` + `.parquet`) | `2.02 MB` |
| `data/quarantine/` (rejected rows with reasons) | `0.83 MB` |
| `data/dependency_graph/` (JSON + GraphML + CSVs) | `0.82 MB` |
| `data/continuous_ingestion/` (SQLite registry + `v0001`) | `0.25 MB` |
| **Total `data/`** | **`6.64 GB`** (`82.46 GB` free remaining) |

---

## 3. Handoff Locations
- **For Kush (AI/ML)**:
  - `data/final/normal_operations/` (`train`/`val`/`test` Parquet)
  - `data/final/anomalies/` (`train`/`val`/`test` Parquet)
  - `data/final/root_causes/` (`incidents_{train,val,test}.{parquet,json}`)
  - `data/final/split_assignments.csv` (strictly grouped by `case_id`, 0 leakage)
  - `data/incidents/incidents.{parquet,json}`
  - `data/dependency_graph/service_dependency_graph.{json,graphml}` + `services.csv`, `service_relationships.csv`
  - `data/correlated/service_windows/*.parquet`
- **For Ashu (Backend & Docker)**:
  - `docker_integration/data_loader.py` (`OrbitXDataLoader` — tested against both `data/` and `data/samples/`)
  - `docker_integration/data_config.py` (`ORBITX_DATA_DIR` configurable)
  - `docker_integration/docker-compose.example.yml` (template only — Ashu's repo untouched)
  - `docker_integration/requirements.txt` & `docker_integration/README.md`
  - Lightweight sample mount: `ORBITX_DataEngineering/data/samples/` (`17.67 MB`)
  - Schema docs: `schemas/DATASET_SCHEMAS.md`

---

## 4. Boundary Compliance & Known Limitations
- **Boundaries strictly respected**: No ML models trained, no prediction APIs, no frontend/dashboards, no modifications to Ashu's backend or Docker files, no Kafka/Spark added, no fabricated data/labels/remediation records.
- **Docker integration note**: `OrbitXDataLoader` is verified locally against both `data/` and `data/samples/`; live integration inside Ashu's actual Docker container environment has **not** been claimed or tested.
- **Source dataset limitations**:
  - `RE2-SS` (90 Sock Shop cases) has **no traces** in RCAEval (0 trace-derived dependency graph edges).
  - `re2tt_ts-auth-service_cpu_1` has **no logs** in RCAEval.
  - `RE2-TT` traces have **100% null `methodName` and `statusCode`**.
  - `RE2-OB` logs are plain text with **no embedded timestamps, log levels, or trace IDs** (`0` exact log→trace ID matches across all 269 log files).
  - **1,051,080 orphan spans** (`33,884` incomplete traces) exist across RE2-OB and RE2-TT (flagged and preserved).
  - **0 verified deployment events, configuration changes, remediation actions, or adversarial examples** exist in RCAEval.
