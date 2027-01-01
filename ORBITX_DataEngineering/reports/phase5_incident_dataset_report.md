# Phase 5: Structured Incident Dataset Report

- **Generated (UTC)**: `2026-12-30T17:00:36.259493+00:00`
- **Elapsed Time**: `2.36 s`
- **Total Incidents**: `270`
- **JSON Output**: `data/incidents/incidents.json` (1.87 MB)
- **Parquet Output**: `data/incidents/incidents.parquet` (154.26 KB)
- **Pydantic Schema Validation**: **PASS** (0 errors)

## 1. Field Coverage & Availability

| Field / Category | Count / Coverage | Notes |
|---|---:|---|
| Ground-truth `root_cause.service` | 270 / 270 | `label_source=rcaeval_ground_truth` |
| Ground-truth `fault_type` | 270 / 270 | Exact fault-injection label |
| Related metrics | 270 / 270 | All RE2 systems |
| Related logs | 269 / 270 | Missing `re2tt_ts-auth-service_cpu_1` |
| Related traces | 180 / 270 | Missing all 90 RE2-SS cases |
| Derived telemetry symptoms (`>=1`) | 270 / 270 | Avg `5.15` symptoms/incident (`origin=derived_from_telemetry`) |
| Deployment / config events | 0 / 270 | Unavailable in RCAEval (`null`, not fabricated) |
| Remediation information | 0 / 270 | Unavailable in RCAEval (`null`, not fabricated) |

## 2. Distribution by Benchmark

| Benchmark | Incidents |
|---|---:|
| RE2-OB | 90 |
| RE2-SS | 90 |
| RE2-TT | 90 |

## 3. Distribution by Fault Type

| Fault Type | Incidents |
|---|---:|
| `cpu` | 45 |
| `delay` | 45 |
| `disk` | 45 |
| `loss` | 45 |
| `mem` | 45 |
| `socket` | 45 |

## 4. Label Provenance Guarantee

- **Ground truth (`rcaeval_ground_truth`)**: `root_cause`, `fault_type`, `fault_description`, `affected_service`, `injection_timestamp` come verbatim from RCAEval metadata.
- **Derived observations (`derived_from_telemetry`)**: `symptoms` report factual pre-vs-post injection shifts (`>=20%` change on root-cause service metrics/durations or increased error logs/spans). They are never presented as source-labelled ground truth.
- **No fabricated fields**: `deployment_events` and `remediation_information` remain `null` across all 270 records.
