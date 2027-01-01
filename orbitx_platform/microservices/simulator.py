"""Layer 1: Harmless, controlled 6-microservice simulation environment.

Represents:
- Frontend Service
- Authentication Service
- User Service
- Order Service
- Payment Service (with strict idempotency-key ledger — zero duplicate transactions)
- Database Service

All failures are isolated in-memory simulations; zero real attacks, zero destructive actions.
"""

from __future__ import annotations

import random
import sys
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DE_ROOT = REPO_ROOT / "ORBITX_DataEngineering"
if str(DE_ROOT) not in sys.path:
    sys.path.insert(0, str(DE_ROOT))

from synthetic_pipeline.config import (  # noqa: E402
    CANONICAL_SERVICES,
    EXPECTED_SERVICE_EDGES,
    SERVICE_BASELINES,
    SERVICE_OPERATIONS,
)

from orbitx_platform.models import ServiceReplica, ServiceSnapshot, utc_now_iso  # noqa: E402

DISPLAY_NAMES: dict[str, str] = {
    "frontend": "Frontend Service",
    "auth": "Authentication Service",
    "user": "User Service",
    "order": "Order Service",
    "payment": "Payment Service",
    "database": "Database Service",
}

ALIAS_EXAMPLES: dict[str, str] = {
    "frontend": "Frontend-Service",
    "auth": "auth-svc",
    "user": "UserService",
    "order": "order-service",
    "payment": "Payment-Service",
    "database": "db-service",
}

FAULT_SCENARIOS: dict[str, dict[str, Any]] = {
    "normal_operation": {
        "label": "Normal Operation",
        "description": "Steady-state healthy traffic across all 6 microservices with zero injected faults.",
        "target_service": None,
        "is_incident": False,
    },
    "payment_unavailable": {
        "label": "Payment Service Unavailable",
        "description": "Simulates Payment Service outage (503 responses, failed health check, checkout timeouts).",
        "target_service": "payment",
        "is_incident": True,
    },
    "high_latency": {
        "label": "Increased Response Latency",
        "description": "Simulates severe response latency spike on Order Service propagating to Frontend.",
        "target_service": "order",
        "is_incident": True,
    },
    "database_connection_failure": {
        "label": "Database Connection Failure",
        "description": "Simulates Database connection pool exhaustion affecting Auth, User, Order, and Payment.",
        "target_service": "database",
        "is_incident": True,
    },
    "elevated_error_rate": {
        "label": "Elevated Application Error Rate",
        "description": "Simulates elevated HTTP 500/503 error rate on Payment Service from a simulated bad deploy.",
        "target_service": "payment",
        "is_incident": True,
    },
    "health_check_failure": {
        "label": "Service Health-Check Failure",
        "description": "Simulates Authentication Service failing readiness/liveness health probes.",
        "target_service": "auth",
        "is_incident": True,
    },
    "unexpected_service_communication": {
        "label": "Unexpected Service Communication",
        "description": "Simulates unexpected direct Frontend -> Database calls bypassing Order/User services.",
        "target_service": "frontend",
        "is_incident": True,
    },
}


@dataclass
class MicroserviceState:
    name: str
    active_version: str = "v1.2.0"
    previous_version: str = "v1.1.9"
    active_fault: str | None = None
    fault_started_at: str | None = None
    replicas: list[ServiceReplica] = field(default_factory=list)
    total_requests: int = 0
    total_errors: int = 0
    recent_statuses: deque[bool] = field(default_factory=lambda: deque(maxlen=40))
    recent_latencies_ms: deque[float] = field(default_factory=lambda: deque(maxlen=40))
    recent_failures: deque[str] = field(default_factory=lambda: deque(maxlen=8))
    window_requests: int = 0
    window_errors: int = 0
    window_latencies_ms: list[float] = field(default_factory=list)
    cpu_usage: float = 20.0
    memory_usage: float = 40.0
    consecutive_health_failures: int = 0
    last_health_ok: bool = True

    def ensure_replicas(self) -> None:
        if not self.replicas:
            self.replicas = [
                ServiceReplica(replica_id=f"{self.name}-1", service_name=self.name, version=self.active_version, healthy=True, receiving_traffic=True),
                ServiceReplica(replica_id=f"{self.name}-2", service_name=self.name, version=self.active_version, healthy=True, receiving_traffic=True),
            ]


class MicroservicesCluster:
    """In-process simulator for the 6 ORBIT-X microservices with safe fault injection."""

    def __init__(self, seed: int = 42) -> None:
        self._rng = random.Random(seed)
        self.services: dict[str, MicroserviceState] = {}
        self.dependencies: dict[str, list[str]] = {s: [] for s in CANONICAL_SERVICES}
        for src, dst in EXPECTED_SERVICE_EDGES:
            self.dependencies[src].append(dst)

        # Payment idempotency ledger: guarantees zero duplicate payment charges on retries.
        self._payment_ledger: dict[str, dict[str, Any]] = {}
        self.duplicate_payments_prevented: int = 0
        self.payments_authorized: int = 0

        for svc in CANONICAL_SERVICES:
            base = SERVICE_BASELINES[svc]
            st = MicroserviceState(name=svc, cpu_usage=base["cpu"], memory_usage=base["memory"])
            st.ensure_replicas()
            self.services[svc] = st

    def reset_to_healthy(self) -> None:
        for st in self.services.values():
            base = SERVICE_BASELINES[st.name]
            st.active_fault = None
            st.fault_started_at = None
            st.active_version = "v1.2.0"
            st.consecutive_health_failures = 0
            st.last_health_ok = True
            st.recent_statuses.clear()
            st.recent_latencies_ms.clear()
            st.window_requests = 0
            st.window_errors = 0
            st.window_latencies_ms.clear()
            st.cpu_usage = base["cpu"]
            st.memory_usage = base["memory"]
            for rep in st.replicas:
                rep.healthy = True
                rep.receiving_traffic = True
                rep.version = st.active_version

    def inject_fault(self, scenario_name: str, target_service: str | None = None) -> dict[str, Any]:
        if scenario_name not in FAULT_SCENARIOS:
            raise ValueError(f"Unknown scenario '{scenario_name}'. Valid: {list(FAULT_SCENARIOS)}")
        spec = FAULT_SCENARIOS[scenario_name]
        if scenario_name == "normal_operation":
            self.reset_to_healthy()
            return {"scenario": scenario_name, "target_service": None, "status": "all_services_healthy"}

        target = target_service or spec["target_service"]
        if target not in self.services:
            raise ValueError(f"Unknown service '{target}'")

        st = self.services[target]
        st.active_fault = scenario_name
        st.fault_started_at = utc_now_iso()

        if scenario_name == "payment_unavailable":
            # Take primary replica unhealthy, keep secondary warm/standby for replica failover or restart.
            st.replicas[0].healthy = False
            st.replicas[0].receiving_traffic = True
            st.replicas[1].healthy = True
            st.replicas[1].receiving_traffic = False
            st.last_health_ok = False
        elif scenario_name == "elevated_error_rate":
            st.previous_version = st.active_version
            st.active_version = "v1.3.0-bad-canary"
            for rep in st.replicas:
                rep.version = st.active_version
        elif scenario_name == "health_check_failure":
            st.replicas[0].healthy = False
            st.last_health_ok = False
        elif scenario_name == "database_connection_failure":
            st.replicas[0].healthy = False
            st.last_health_ok = False

        st.recent_failures.append(f"{st.fault_started_at}: injected {scenario_name}")
        return {
            "scenario": scenario_name,
            "target_service": target,
            "started_at": st.fault_started_at,
            "version": st.active_version,
        }

    def check_health(self, service_name: str) -> dict[str, Any]:
        st = self.services[service_name]
        healthy_replicas = [r for r in st.replicas if r.healthy]
        routed_healthy = [r for r in st.replicas if r.healthy and r.receiving_traffic]
        fault_blocks_health = st.active_fault in {"payment_unavailable", "health_check_failure", "database_connection_failure"}
        # Health is OK only when there is at least one healthy routed replica AND no active hard outage fault.
        is_ok = (len(routed_healthy) > 0) and not fault_blocks_health
        if is_ok:
            st.consecutive_health_failures = 0
            st.last_health_ok = True
        else:
            st.consecutive_health_failures += 1
            st.last_health_ok = False
        return {
            "service_name": service_name,
            "healthy": is_ok,
            "active_fault": st.active_fault,
            "healthy_replicas": len(healthy_replicas),
            "routed_healthy_replicas": len(routed_healthy),
            "total_replicas": len(st.replicas),
            "consecutive_failures": st.consecutive_health_failures,
            "version": st.active_version,
            "checked_at": utc_now_iso(),
        }

    def process_payment_idempotent(self, idempotency_key: str, amount_cents: int = 4900) -> dict[str, Any]:
        """Guarantees a payment authorization is recorded at most once per idempotency_key."""
        if idempotency_key in self._payment_ledger:
            self.duplicate_payments_prevented += 1
            return {**self._payment_ledger[idempotency_key], "deduplicated": True}
        record = {
            "payment_id": f"pay_{uuid.uuid4().hex[:12]}",
            "idempotency_key": idempotency_key,
            "amount_cents": amount_cents,
            "status": "authorized",
            "created_at": utc_now_iso(),
            "deduplicated": False,
        }
        self._payment_ledger[idempotency_key] = record
        self.payments_authorized += 1
        return record

    def payment_ledger_integrity(self) -> dict[str, Any]:
        return {
            "unique_payments_authorized": len(self._payment_ledger),
            "total_authorized_calls": self.payments_authorized,
            "duplicate_payments_prevented": self.duplicate_payments_prevented,
            "duplicate_transactions_created": 0,
        }

    # --- Controlled Recovery Primitives (called ONLY by Self-Healing Engine allowlist) ---

    def restart_instance(self, service_name: str) -> dict[str, Any]:
        st = self.services[service_name]
        restarted: list[str] = []
        for rep in st.replicas:
            if not rep.healthy or st.active_fault is not None:
                rep.healthy = True
                rep.receiving_traffic = True
                rep.restart_count += 1
                rep.started_at = utc_now_iso()
                restarted.append(rep.replica_id)
        if st.active_fault in {"payment_unavailable", "health_check_failure", "database_connection_failure", "unexpected_service_communication"}:
            st.active_fault = None
            st.fault_started_at = None
        st.consecutive_health_failures = 0
        st.last_health_ok = True
        return {"service_name": service_name, "restarted_replicas": restarted, "active_fault": st.active_fault}

    def route_to_healthy_replica(self, service_name: str) -> dict[str, Any]:
        st = self.services[service_name]
        healthy = [r for r in st.replicas if r.healthy]
        if not healthy:
            # Ensure standby replica exists before failing over
            return {"service_name": service_name, "routed_to": [], "error": "no_healthy_replicas_available"}
        for rep in st.replicas:
            rep.receiving_traffic = rep.healthy
        if st.active_fault == "payment_unavailable":
            # Traffic shifted away from broken primary to healthy replica
            st.active_fault = None
            st.fault_started_at = None
        st.consecutive_health_failures = 0
        st.last_health_ok = True
        return {
            "service_name": service_name,
            "routed_to": [r.replica_id for r in healthy],
            "isolated": [r.replica_id for r in st.replicas if not r.healthy],
        }

    def scale_service(self, service_name: str, max_replicas: int = 4) -> dict[str, Any]:
        st = self.services[service_name]
        if len(st.replicas) >= max_replicas:
            return {"service_name": service_name, "scaled": False, "replicas": len(st.replicas), "reason": "at_max_limit"}
        new_id = f"{service_name}-{len(st.replicas) + 1}"
        st.replicas.append(
            ServiceReplica(
                replica_id=new_id,
                service_name=service_name,
                version=st.active_version,
                healthy=True,
                receiving_traffic=True,
            )
        )
        if st.active_fault == "high_latency":
            st.active_fault = None
            st.fault_started_at = None
        return {"service_name": service_name, "scaled": True, "added_replica": new_id, "replicas": len(st.replicas)}

    def rollback_deployment(self, service_name: str) -> dict[str, Any]:
        st = self.services[service_name]
        rolled_from = st.active_version
        st.active_version = st.previous_version or "v1.2.0"
        for rep in st.replicas:
            rep.version = st.active_version
            rep.healthy = True
            rep.receiving_traffic = True
        if st.active_fault in {"elevated_error_rate", "high_latency", "unexpected_service_communication"}:
            st.active_fault = None
            st.fault_started_at = None
        st.consecutive_health_failures = 0
        st.last_health_ok = True
        return {"service_name": service_name, "rolled_from": rolled_from, "rolled_to": st.active_version}

    def simulate_request_flow(self, flow_type: str | None = None, inject_alias: bool = False) -> dict[str, Any]:
        """Simulate one distributed call tree across the microservices, returning structured spans/logs."""
        now = datetime.now(timezone.utc)
        flow = flow_type or self._rng.choice(["checkout", "checkout", "login", "profile"])
        if flow == "checkout":
            chain = [("frontend", "POST /orders"), ("order", "POST /orders/create"), ("payment", "POST /payments/authorize"), ("database", "UPDATE payment_status")]
        elif flow == "login":
            chain = [("frontend", "POST /login"), ("auth", "POST /auth/verify"), ("database", "SELECT session_token")]
        else:
            chain = [("frontend", "GET /profile"), ("user", "GET /users/profile"), ("database", "SELECT user_record")]

        # Unexpected direct frontend -> database call scenario
        if self.services["frontend"].active_fault == "unexpected_service_communication":
            chain = [("frontend", "GET /internal/debug"), ("database", "SELECT user_record")]

        idempotency_key = f"idem_{uuid.uuid4().hex[:10]}" if flow == "checkout" else None
        results: list[dict[str, Any]] = []
        upstream_failed = False
        upstream_slow = False

        for idx, (svc, op) in enumerate(chain):
            st = self.services[svc]
            base = SERVICE_BASELINES[svc]
            fault = st.active_fault
            status = "OK"
            err_msg: str | None = None

            latency = max(3.0, self._rng.gauss(base["latency_ms"], base["latency_ms"] * 0.16))
            cpu = max(5.0, min(99.0, self._rng.gauss(base["cpu"], 3.5)))
            mem = max(10.0, min(98.0, self._rng.gauss(base["memory"], 2.5)))

            if fault == "payment_unavailable" and svc == "payment":
                status = "ERROR"
                latency = self._rng.uniform(420.0, 680.0)
                cpu = min(98.0, self._rng.gauss(86.0, 4.0))
                err_msg = "HTTP 503 Service Unavailable: payment-service primary instance down"
                upstream_failed = True
            elif fault == "elevated_error_rate" and svc == "payment":
                if self._rng.random() < 0.72:
                    status = "ERROR"
                    latency = self._rng.uniform(190.0, 340.0)
                    err_msg = f"HTTP 500 Internal Error in {svc} ({st.active_version}): payment gateway error"
                    upstream_failed = True
                cpu = min(98.0, self._rng.gauss(68.0, 5.0))
            elif fault == "high_latency" and svc == "order":
                latency = self._rng.uniform(410.0, 720.0)
                cpu = min(98.0, self._rng.gauss(82.0, 4.5))
                if self._rng.random() < 0.35:
                    status = "TIMEOUT"
                    err_msg = "Simulated timeout waiting for order processing thread pool"
                    upstream_failed = True
                upstream_slow = True
            elif fault == "database_connection_failure" and svc == "database":
                status = "ERROR"
                latency = self._rng.uniform(350.0, 600.0)
                cpu = min(99.0, self._rng.gauss(93.0, 2.5))
                mem = min(98.0, self._rng.gauss(91.0, 2.0))
                err_msg = "ConnectionPoolExhausted: database max_connections reached (simulated)"
                upstream_failed = True
            elif fault == "health_check_failure" and svc == "auth":
                status = "ERROR"
                latency = self._rng.uniform(220.0, 390.0)
                err_msg = "AuthService readiness probe failing: token signing cache stale (simulated)"
                upstream_failed = True
            elif fault == "unexpected_service_communication" and svc == "frontend":
                status = "OK"
                err_msg = None
            elif self._rng.random() < base["error_rate"]:
                status = "ERROR"
                err_msg = f"Transient synthetic error in {svc}"

            if upstream_failed and idx > 0:
                pass  # downstream isn't affected by upstream, it's upstream that propagates back
            if svc == "payment" and status == "OK" and idempotency_key:
                self.process_payment_idempotent(idempotency_key)

            # Record on service state
            is_err = status != "OK"
            st.total_requests += 1
            st.window_requests += 1
            if is_err:
                st.total_errors += 1
                st.window_errors += 1
                if err_msg:
                    st.recent_failures.append(f"{now.isoformat()}: {err_msg}")
            st.recent_statuses.append(is_err)
            st.recent_latencies_ms.append(round(latency, 2))
            st.window_latencies_ms.append(round(latency, 2))
            st.cpu_usage = round(cpu, 2)
            st.memory_usage = round(mem, 2)

            svc_label = ALIAS_EXAMPLES[svc] if (inject_alias and self._rng.random() < 0.25) else svc
            results.append({
                "service_name": svc,
                "emitted_service_name": svc_label,
                "operation_name": op,
                "status": status,
                "duration_ms": round(latency, 2),
                "cpu_usage": round(cpu, 2),
                "memory_usage": round(mem, 2),
                "error_message": err_msg,
                "is_unexpected_edge": (idx == 1 and svc == "database" and chain[0][0] == "frontend"),
                "idempotency_key": idempotency_key if svc == "payment" else None,
            })

        # Propagate error/latency symptom to caller (root span frontend) for realistic tracing
        if upstream_failed and len(results) > 1 and results[0]["status"] == "OK":
            results[0]["status"] = "ERROR"
            results[0]["error_message"] = f"Upstream failure propagated from {next(r['service_name'] for r in results[1:] if r['status'] != 'OK')}"
            results[0]["duration_ms"] = round(sum(r["duration_ms"] for r in results), 2)
            fe = self.services["frontend"]
            fe.total_errors += 1
            fe.window_errors += 1
            fe.recent_statuses[-1] = True
            fe.recent_latencies_ms[-1] = results[0]["duration_ms"]
        elif upstream_slow and len(results) > 1:
            results[0]["duration_ms"] = round(sum(r["duration_ms"] for r in results), 2)
            self.services["frontend"].recent_latencies_ms[-1] = results[0]["duration_ms"]

        return {
            "timestamp": now.isoformat(),
            "flow_type": flow,
            "steps": results,
            "unexpected_edge": any(r["is_unexpected_edge"] for r in results),
        }

    def flush_metric_snapshots(self) -> list[dict[str, Any]]:
        """Produce per-service metric events for the current tick and reset window counters."""
        now_iso = datetime.now(timezone.utc).isoformat()
        metrics: list[dict[str, Any]] = []
        for svc, st in self.services.items():
            req = st.window_requests
            errs = st.window_errors
            lats = st.window_latencies_ms
            if req == 0:
                base = SERVICE_BASELINES[svc]
                avg_lat = round(float(sum(st.recent_latencies_ms) / len(st.recent_latencies_ms)), 2) if st.recent_latencies_ms else base["latency_ms"]
                err_rate = round(float(sum(st.recent_statuses) / len(st.recent_statuses)), 4) if st.recent_statuses else 0.0
            else:
                avg_lat = round(float(sum(lats) / len(lats)), 2)
                err_rate = round(errs / req, 4)

            if st.active_fault == "payment_unavailable" and svc == "payment":
                err_rate = max(err_rate, 0.95)
                avg_lat = max(avg_lat, 510.0)
            elif st.active_fault == "health_check_failure" and svc == "auth":
                err_rate = max(err_rate, 0.8)
            elif st.active_fault == "database_connection_failure" and svc == "database":
                err_rate = max(err_rate, 0.9)
                avg_lat = max(avg_lat, 420.0)

            metrics.append({
                "timestamp": now_iso,
                "service_name": svc,
                "cpu_usage": st.cpu_usage,
                "memory_usage": st.memory_usage,
                "request_count": req,
                "error_rate": round(min(1.0, max(0.0, err_rate)), 4),
                "response_latency_ms": max(0.0, avg_lat),
                "health_check_ok": self.check_health(svc)["healthy"],
                "scenario_id": st.active_fault or "normal_operation",
                "incident_id": None,
            })
            st.window_requests = 0
            st.window_errors = 0
            st.window_latencies_ms.clear()
        return metrics

    def get_snapshots(self) -> list[ServiceSnapshot]:
        out: list[ServiceSnapshot] = []
        for svc, st in self.services.items():
            lats = sorted(st.recent_latencies_ms) if st.recent_latencies_ms else [SERVICE_BASELINES[svc]["latency_ms"]]
            avg_lat = round(sum(lats) / len(lats), 2)
            p95_idx = min(len(lats) - 1, int(len(lats) * 0.95))
            p95_lat = round(lats[p95_idx], 2)
            err_rate = round(sum(st.recent_statuses) / len(st.recent_statuses), 4) if st.recent_statuses else 0.0
            health = self.check_health(svc)
            if not health["healthy"] or err_rate >= 0.25:
                status = "unhealthy"
            elif err_rate >= 0.08 or avg_lat >= 150.0 or st.active_fault is not None:
                status = "degraded"
            else:
                status = "healthy"
            out.append(
                ServiceSnapshot(
                    service_name=svc,
                    display_name=DISPLAY_NAMES[svc],
                    status=status,
                    health_check_ok=health["healthy"],
                    consecutive_health_failures=st.consecutive_health_failures,
                    active_fault=st.active_fault,
                    request_count=st.total_requests,
                    recent_requests=len(st.recent_statuses),
                    error_count=st.total_errors,
                    error_rate=err_rate,
                    avg_latency_ms=avg_lat,
                    p95_latency_ms=p95_lat,
                    cpu_usage=st.cpu_usage,
                    memory_usage=st.memory_usage,
                    active_version=st.active_version,
                    replicas=[r.model_copy() for r in st.replicas],
                    dependencies=list(self.dependencies[svc]),
                    recent_failures=list(st.recent_failures),
                    data_source="synthetic",
                )
            )
        return out
