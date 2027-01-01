# ORBIT-X Real-Time Monitoring, AI Root-Cause Analysis & Self-Healing Architecture

> **Branch:** `feature/orbitx-realtime-self-healing-architecture` (local only; `main` untouched)
> **Base:** `feature/nihar-synthetic-telemetry` (`46e6b59`) + clean merge of `nihar-data-engineering` (`ca8a4dc`)
> **Status:** Functional local end-to-end prototype with clearly labelled real, synthetic, and mock components.

---

## 1. Overall Architecture Diagram

```mermaid
flowchart LR
    MS["Layer 1: Microservices\n(frontend, auth, user,\norder, payment, database)\n[SYNTHETIC SIM]"]
    OTEL["Layer 2: OpenTelemetry\nTracerProvider + Exporter\nLogs / Metrics / Traces\n[REAL SDK]"]
    BUS["Layer 4: Event Bus\nInMemoryEventStream\nDedup / Reorder / Retry / DLQ\n[BROKER-READY]"]
    DE["Layer 3: Data Engineering\nStreamingTelemetryProcessor\nReuses ORBITX_DataEngineering\n[REUSED MODULE]"]
    RCA["Layer 5: AI/ML RCA\nRCAModelAdapter Interface\nMockHeuristicRCAAdapter\n[MOCK — Awaiting Kush]"]
    AL["Layer 6: Alert Manager\nThresholds / Dedup /\nIncident History / WS\n[REAL ENGINE]"]
    SH["Layer 7: Self-Healing\nDry-Run Default / Allowlist\nApproval Gate / Audit Log\n[REAL ENGINE]"]
    VER["Layer 8: Verification\nHealth / Error Rate / Latency\nPayment Idempotency\n[REAL CHECKS]"]
    UI["ORBIT-X Dashboard\n7 Interactive Sections\nREST + WebSocket\n[http://127.0.0.1:8080]"]

    MS --> OTEL --> BUS --> DE --> RCA --> AL --> SH --> VER
    VER -. "Verified recovered\nor escalated" .-> AL
    AL --> UI
    DE --> UI
    SH --> UI
    MS --> UI
```

---

## 2. Repository Inspection & Integration Findings

| Branch | Commit | Contents | Integration Status |
|---|---|---|---|
| `origin/main` | `cba85eb` | Initial repo skeleton (`README.md`) | **Untouched** |
| `origin/nihar-data-engineering` | `ca8a4dc` | Full RCAEval RE2 Data Engineering module | Cleanly merged into this feature branch |
| `origin/feature/nihar-synthetic-telemetry` | `46e6b59` | Synthetic 6-service telemetry pipeline (NOT yet merged to `main`) | Base of this feature branch |
| `origin/feature/kush-ai-engine` | `032ddf4` | `sentinel-ai-engine` (**PhiUSIIL phishing URL classifier**, NOT microservice RCA) | **Untouched** — clean `RCAModelAdapter` interface provided |
| `origin/feature/ashu-security-backend` | `cba85eb` | Empty init branch | **Untouched** — broker & Docker contracts ready |
| `origin/feature/frontend-dashboard` | `cba85eb` | Empty init branch | **Untouched** — zero-build dashboard + REST/WS API ready |

> **Important honesty note on Kush's AI/ML branch:** `sentinel-ai-engine` on `origin/feature/kush-ai-engine` is a phishing URL detection model (`35` URL-only features trained on UCI PhiUSIIL), **not** a distributed-systems RCA model. We did **not** overwrite it and we do **not** present mock RCA output as genuine AI predictions.

---

## 3. Component Responsibilities & Data Provenance

| Layer | Module | Provenance | Responsibility |
|---|---|---|---|
| 1 | `orbitx_platform/microservices/simulator.py` | **SYNTHETIC** | 6-service simulator (`frontend`, `auth`, `user`, `order`, `payment`, `database`), replicas, health checks, payment idempotency ledger (`0` duplicate charges), 7 controlled failure scenarios |
| 2 | `orbitx_platform/telemetry/otel_collector.py` | **REAL SDK** | Real `opentelemetry-sdk` `TracerProvider` + `OrbitXSpanExporter` emitting W3C `trace_id`/`span_id`/`parent_span_id`, correlated logs, and metrics |
| 3 | `orbitx_platform/data_engineering/streaming_processor.py` | **REUSED MODULE** | Continuous event-by-event processor importing `CANONICAL_SERVICES`, `EXPECTED_SERVICE_EDGES`, `_normalize_service`, `_parse_iso_utc`, and read-only `OrbitXDataLoader` from `ORBITX_DataEngineering/` |
| 4 | `orbitx_platform/event_bus/broker.py` | **SYNTHETIC / IN-MEMORY** | Async topic stream (`InMemoryEventStream`) with bounded buffers, backpressure (`drop_oldest`/`reject_newest`), dedup LRU cache, out-of-order reorder buffer, retry/backoff, and DLQ. Swap-in adapter contracts for Redis Streams / NATS / Kafka |
| 5 | `orbitx_platform/rca/adapter.py` | **MOCK ADAPTER** | Typed `RCAModelAdapter` + `HttpRCAModelAdapter` (for Kush's future live RCA endpoint) + clearly labelled `MockHeuristicRCAAdapter` (`is_mock=True`, confidence omitted) |
| 6 | `orbitx_platform/alerts/manager.py` | **REAL ENGINE** | Configurable thresholds, severity assignment, fingerprint deduplication, incident history & timeline, WebSocket broadcast, optional env-configured webhook |
| 7 | `orbitx_platform/recovery/engine.py` | **REAL ENGINE** | Strict allowlist, **dry-run default**, approval gate for risky actions, idempotency guard, cooldowns, payment blind-retry lock, immutable JSONL audit log |
| 8 | `orbitx_platform/recovery/verifier.py` | **REAL CHECKS** | Post-recovery probes verifying health, error rate, latency, fault clearance, and payment idempotency before marking `recovered` |
| UI | `orbitx_platform/api/server.py` + `dashboard/` | **REAL UI** | Starlette + Uvicorn REST/WebSocket server + dark-mode zero-build dashboard (7 sections, zero dead controls, zero CDN dependencies) |

---

## 4. Event & Data Flow

1. **Simulated traffic & faults** execute call trees matching `EXPECTED_SERVICE_EDGES` (or unexpected `frontend → database` for `unexpected_service_communication`).
2. **OpenTelemetry Collector** emits nested spans (`trace_id`, `span_id`, `parent_span_id`) plus correlated logs and per-tick metrics as `TelemetryEvent` records.
3. **Event Bus** routes events on `telemetry.raw` with deduplication, backpressure, out-of-order buffering, retry/backoff, and DLQ.
4. **Streaming DE Processor** validates schemas, normalizes UTC timestamps and service aliases (e.g., `Payment-Service → payment`), quarantines malformed/duplicate rows with explicit reasons, correlates logs ↔ traces via exact `trace_id`, detects unexpected cross-service edges, updates 1-second rolling windows, and exports model-ready JSON snapshots to `runtime_data/model_ready_snapshots/`.
5. **Alert Manager** evaluates live thresholds, suppresses duplicate active alerts by fingerprint, creates `IncidentRecord` + `AlertRecord`, and notifies WebSocket dashboard clients.
6. **RCA Adapter** receives `RCAInputPayload` (correlated windows, logs, traces, unexpected edges, metrics, dependency edges) and returns structured `RCAResult`.
7. **Self-Healing Engine** runs safety checks (allowlist, no-shell guard, idempotency, cooldown, payment duplicate-tx guard, scale limit), respects dry-run default & approval gates, logs to immutable `runtime_data/audit_log.jsonl`, and triggers allowed simulation primitives.
8. **Recovery Verifier** runs active post-recovery probes and transitions incident status to `recovered` **only** when every check passes. Otherwise escalates to `requires_human_intervention`.

---

## 5. Recovery Safety Controls

- **Dry-run enabled by default** (`recovery.dry_run_mode = true`).
- **Strict allowlist** (`restart_service_instance`, `route_traffic_to_healthy_replica`, `scale_service_within_limits`, `rollback_deployment_simulation`).
- **Zero shell command execution** (`subprocess`, `os.system`, `eval` not used anywhere).
- **Approval required** for risky actions (`rollback_deployment_simulation`, `scale_service_within_limits`, optionally Payment Service).
- **Idempotency key lock** prevents running the same recovery action twice on the same incident.
- **Per-service cooldowns** prevent restart storms.
- **Payment safety lock**: `allow_payment_blind_retry` is hard-locked to `False` (enforced even in `PUT /api/settings`). Checkout calls use idempotency keys (`duplicate_transactions_created == 0`).
- **Immutable audit trail**: every plan, approval, rejection, dry-run, execution, and verification is appended to `runtime_data/audit_log.jsonl`.

---

## 6. Event Bus Technology Evaluation

| Option | Pros | Cons for Local Prototype | Status |
|---|---|---|---|
| `InMemoryEventStream` (chosen for local dev) | Zero external dependencies, async-native, sub-ms latency, full dedup/reorder/retry/DLQ | Single-process only, non-durable across restarts | **Active & tested** |
| Redis Streams | Simple Docker footprint, persistent consumer groups, low latency | Requires Docker/Redis server (not installed on host) | Adapter interface documented |
| NATS JetStream | Lightweight Go binary, great pub/sub + replay | Requires external broker binary/container | Adapter interface documented |
| Apache Kafka | High throughput, partitioned durability | Heavy JVM/KRaft footprint for prototype | Adapter interface documented |

---

## 7. Quick Start & Commands

```powershell
# 1. Start the ORBIT-X real-time platform & dashboard
cd _repo_upload/ai-security-platform
python run_orbitx.py --host 127.0.0.1 --port 8080

# 2. Open the dashboard in your browser
#    http://127.0.0.1:8080

# 3. Trigger end-to-end Payment Service Failure + Recovery via API (optional)
curl -X POST http://127.0.0.1:8080/api/scenarios/run -H "Content-Type: application/json" -d "{\"scenario\":\"payment_unavailable\",\"execute_recovery\":true}"

# 4. Run all new platform tests
python -m pytest orbitx_platform/tests/ -v

# 5. Run existing synthetic pipeline tests (zero regressions)
python -m pytest ORBITX_DataEngineering/tests/test_synthetic_pipeline.py -v
```

---

## 8. Environment Variables (Optional, Never Committed)

- `ORBITX_RCA_ENDPOINT_URL`: Base URL for Kush's future live microservice RCA HTTP service (`POST /rca/analyze`).
- `ORBITX_ALERT_WEBHOOK_URL`: Optional external webhook URL for alert notifications.
- `ORBITX_DATA_DIR`: Optional override pointing to prepared RCAEval datasets for `OrbitXDataLoader`.

---

## 9. Known Limitations & Future Team Integration

- **Kush (AI/ML):** Replace `MockHeuristicRCAAdapter` by deploying a microservice RCA model implementing `POST /rca/analyze` (`RCAInputPayload → RCAResult`) and setting `ORBITX_RCA_ENDPOINT_URL`. Current `sentinel-ai-engine` branch targets phishing URLs, not microservices RCA.
- **Ashu (Backend & Docker):** Containerize the platform, replace `InMemoryEventStream` with Redis Streams / NATS / Kafka via the `EventBroker` protocol, and wire real service orchestrators (Docker/K8s) behind the allowlisted recovery primitives.
- **Adi (Frontend & App Security):** Add auth/RBAC, rate limiting, and optionally consume the `/api/*` + `/ws` endpoints from the React/Vite dashboard on `feature/frontend-dashboard`.
- **Nihar (Data Engineering):** Existing offline RCAEval RE2 (270 cases) and synthetic batch pipelines remain completely intact; `StreamingTelemetryProcessor` reuses their rules directly for live event streams.
