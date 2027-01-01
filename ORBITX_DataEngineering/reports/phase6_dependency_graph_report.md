# Phase 6: Service Dependency Graph Report

- **Generated (UTC)**: `2026-12-30T16:56:30.377505+00:00`
- **Elapsed Time**: `295.85 s`
- **Traced Cases Processed**: `180`
- **Untraced Cases Excluded**: `90` (`{'RE2-SS': 90}`)
- **Graph Validation**: **PASS**

## 1. Overall Graph Summary

| Metric | Value |
|---|---:|
| Total nodes (system-scoped services) | 34 |
| Total directed edges (cross-service calls) | 64 |
| Inferred / unverified edges | 0 |
| Total spans scanned | 101,806,139 |
| Exact cross-service parent->child links | 26,866,189 |
| Intra-service (same-service) parent->child links (excluded from edges) | 71,212,980 |
| Orphan spans skipped (parent absent in same case) | 1,051,080 |

## 2. Coverage by System

| System | Nodes | Edges | Connected Components | Isolated Nodes | Simple Cycles |
|---|---:|---:|---:|---:|---:|
| `ob` | 7 | 9 | 1 | 0 | 0 |
| `tt` | 27 | 55 | 3 | 1 | 2 |
| `ss` (Sock Shop) | 0 | 0 | N/A | N/A | N/A (no traces in RCAEval — not fabricated) |

## 3. Top Observed Directed Dependencies (by Observation Count)

| System | Source Service | Destination Service | Observations | Cases | Mean Child Duration (ms) |
|---|---|---|---:|---:|---:|
| `ob` | `frontend` | `productcatalogservice` | 7,387,863 | 90 | 0.0343 |
| `ob` | `frontend` | `currencyservice` | 4,632,941 | 90 | 0.525 |
| `tt` | `ts-basic-service` | `ts-station-service` | 2,446,883 | 90 | 3.0219 |
| `tt` | `ts-ticketinfo-service` | `ts-basic-service` | 1,747,205 | 90 | 16.4559 |
| `tt` | `ts-travel2-service` | `ts-ticketinfo-service` | 1,198,485 | 90 | 19.7828 |
| `ob` | `frontend` | `recommendationservice` | 1,134,719 | 90 | 26.7447 |
| `ob` | `recommendationservice` | `productcatalogservice` | 1,132,368 | 90 | 0.0341 |
| `tt` | `ts-travel2-service` | `ts-route-service` | 1,073,425 | 90 | 7.9728 |
| `tt` | `ts-seat-service` | `ts-travel2-service` | 548,407 | 78 | 22.4211 |
| `tt` | `ts-travel-service` | `ts-ticketinfo-service` | 537,361 | 90 | 23.1095 |
| `tt` | `ts-travel-service` | `ts-route-service` | 535,790 | 90 | 8.1563 |
| `tt` | `ts-travel2-service` | `ts-train-service` | 505,359 | 90 | 13.2025 |
| `tt` | `ts-seat-service` | `ts-config-service` | 443,284 | 78 | 3.7332 |
| `tt` | `ts-travel-service` | `ts-train-service` | 363,636 | 90 | 12.9389 |
| `tt` | `ts-seat-service` | `ts-travel-service` | 361,011 | 78 | 34.0755 |
| `tt` | `ts-seat-service` | `ts-order-other-service` | 274,223 | 78 | 7.4477 |
| `tt` | `ts-travel2-service` | `ts-seat-service` | 269,672 | 78 | 70.9599 |
| `tt` | `ts-basic-service` | `ts-train-service` | 233,222 | 78 | 14.5303 |
| `tt` | `ts-basic-service` | `ts-price-service` | 233,099 | 78 | 4.4637 |
| `tt` | `ts-basic-service` | `ts-route-service` | 233,057 | 78 | 8.7431 |
| `ob` | `checkoutservice` | `currencyservice` | 196,743 | 90 | 0.8158 |
| `tt` | `ts-seat-service` | `ts-order-service` | 180,471 | 78 | 10.8391 |
| `tt` | `ts-travel-service` | `ts-seat-service` | 173,585 | 78 | 108.1665 |
| `ob` | `checkoutservice` | `productcatalogservice` | 139,591 | 90 | 0.0514 |
| `tt` | `ts-travel2-service` | `ts-order-other-service` | 134,842 | 78 | 7.4179 |

## 4. Exported Files & Limitations

- `data/dependency_graph/service_dependency_graph.json`
- `data/dependency_graph/service_dependency_graph.graphml`
- `data/dependency_graph/services.csv`
- `data/dependency_graph/service_relationships.csv`
- **Limitations**: Sock Shop (`RE2-SS`) has no traces in RCAEval, so zero edges are created for `ss`. Services seen only in logs/metrics (e.g., databases like `redis` or `ts-*-mongo` not instrumented with tracing spans) do not appear as trace-derived nodes. Orphan spans (`1,051,080` across RE2) cannot form parent->child edges and are skipped honestly.
