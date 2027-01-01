# ORBIT-X — Data Engineering Module

Complete Data Engineering pipeline for **ORBIT-X** (AI-powered distributed application monitoring and Root Cause Analysis platform), built on the **RCAEval RE2** benchmark (`phamquiluan/RCAEval`, **270 cases**, `RE2-OB`, `RE2-SS`, `RE2-TT`).

## Team Boundaries
- **Nihar (this module)**: Data inspection, collection, preprocessing, correlation, incident dataset, service dependency graph, leakage-safe splits, validation, continuous ingestion foundation, and Docker-ready handoff.
- **Kush**: AI/ML model development and training (consumes `data/final/`, `data/incidents/`, `data/dependency_graph/`).
- **Ashu**: Backend, security, and Docker integration (consumes `docker_integration/` via read-only volume mount).

## Phases Completed (1–7)
1. **Phase 1 (`ingestion/inspect_rcaeval.py`)**: Inspected `phamquiluan/RCAEval` metadata, `cases.parquet`, schemas, and storage.
2. **Phase 2 (`ingestion/collect_rcaeval_re2.py`)**: Downloaded & byte-verified all 270 RE2 cases (989 files, 2.78 GB) into immutable `data/raw/rcaeval/`.
3. **Phase 3 (`preprocessing/`)**: Cleaned, standardized, validated, and quarantined logs, metrics (wide & long), and traces.
4. **Phase 4 (`correlation/`)**: Correlated modalities per `(case_id, service_name, second)` distinguishing exact ID, time-based, and inferred co-occurrence.
5. **Phase 5 (`incident_dataset/`)**: Built 270 Pydantic-validated incident records with ground-truth labels and telemetry-derived symptoms.
6. **Phase 6 (`dependency_graph/`)**: Constructed NetworkX directed service dependency graph from exact trace parent-child spans.
7. **Phase 7 (`dataset_preparation/`, `validation/`, `continuous_ingestion/`, `docker_integration/`)**: Built leakage-safe splits, integrity/leakage verification, continuous ingestion registry, lightweight Docker sample package, and read-only `OrbitXDataLoader`.

## Quick Commands
```powershell
# Re-verify raw downloads (no re-download)
python ORBITX_DataEngineering/ingestion/collect_rcaeval_re2.py --verify-only

# Run automated tests
python -m pytest ORBITX_DataEngineering/tests/ -v

# Check Docker data loader health
python ORBITX_DataEngineering/docker_integration/data_loader.py

# Run final integrity & leakage validation
python ORBITX_DataEngineering/validation/final_data_validation.py
```

## Documentation & Reports
- Schemas: `schemas/DATASET_SCHEMAS.md`
- Docker Handoff: `docker_integration/README.md`
- Reports: `reports/` (`phase2_collection_report.md`, `phase3_preprocessing_summary.md`, `phase4_correlation_report.md`, `phase5_incident_dataset_report.md`, `phase6_dependency_graph_report.md`, `final_data_quality_report.md`, `final_data_engineering_completion_report.md`)
