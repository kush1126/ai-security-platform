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
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psutil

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
    "auth": "Authentication-Service",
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
    cpu_usage: float | None = None
    memory_usage: float | None = None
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

        self._process = psutil.Process()
        self._process.cpu_percent(interval=None)  # prime counter
        self._started_at = time.time()

        for svc in CANONICAL_SERVICES:
            st = MicroserviceState(name=svc, cpu_usage=None, memory_usage=None)
            st.ensure_replicas()
            self.services[svc] = st

    def get_runtime_process_metrics(self) -> dict[str, Any]:
        """Return clearly separated ORBIT-X Host Metrics, ORBIT-X Process Metrics, and unpopulated Customer slot."""
        try:
            mem = self._process.memory_info()
            vm = psutil.virtual_memory()
            host_cpu = round(float(psutil.cpu_percent(interval=None)), 2)
            host_mem_pct = round(float(vm.percent), 2)
            host_mem_used_gb = round((vm.total - vm.available) / (1024 ** 3), 2)
            host_mem_total_gb = round(vm.total / (1024 ** 3), 2)
            proc_cpu = round(float(self._process.cpu_percent(interval=None)), 2)
            proc_rss_mb = round(mem.rss / (1024 * 1024), 2)
            proc_threads = self._process.num_threads()
            uptime_s = round(time.time() - self._started_at, 1)

            return {
                "source": "psutil_runtime",
                "orbitx_host_metrics": {
                    "label": "ORBIT-X Host Metrics",
                    "metric_scope": "orbitx_host",
                    "description": "CPU and RAM of the local machine running the ORBIT-X backend — NOT customer infrastructure.",
                    "cpu_pct": host_cpu,
                    "memory_pct": host_mem_pct,
                    "memory_used_gb": host_mem_used_gb,
                    "memory_total_gb": host_mem_total_gb,
                },
                "orbitx_process_metrics": {
                    "label": "ORBIT-X Process Metrics",
                    "metric_scope": "orbitx_process",
                    "description": "CPU, RSS memory, threads, and uptime of the Python process running ORBIT-X itself.",
                    "pid": self._process.pid,
                    "cpu_pct": proc_cpu,
                    "memory_rss_mb": proc_rss_mb,
                    "threads": proc_threads,
                    "uptime_seconds": uptime_s,
                },
                "customer_infrastructure_metrics": {
                    "label": "Customer Infrastructure Metrics",
                    "metric_scope": "customer_infrastructure",
                    "description": "Reserved for external customer company infrastructure/service agents keyed by tenant_id and resource_id.",
                    "connected": False,
                    "registered_tenants": [],
                    "tenants": {},
                    "note": "No customer infrastructure agent connected. Local ORBIT-X host/process metrics are never shown as customer metrics.",
                },
                # Backwards-compatible flat keys for existing callers/tests
                "process_pid": self._process.pid,
                "process_cpu_pct": proc_cpu,
                "process_memory_rss_mb": proc_rss_mb,
                "process_threads": proc_threads,
                "uptime_seconds": uptime_s,
                "host_cpu_pct": host_cpu,
                "host_memory_pct": host_mem_pct,
                "host_memory_used_gb": host_mem_used_gb,
                "host_memory_total_gb": host_mem_total_gb,
                "per_service_os_metrics_available": False,
                "note": "ORBIT-X Host/Process metrics measure only the platform runtime. Simulated Service Metrics are separate; customer infrastructure metrics remain N/A until an agent is connected.",
            }
        except Exception as exc:
            return {"source": "psutil_runtime", "error": str(exc), "per_service_os_metrics_available": False}

    def reset_to_healthy(self) -> None:
        for st in self.services.values():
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
            st.cpu_usage = None
            st.memory_usage = None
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
            fault = st.active_fault
            status = "OK"
            err_msg: str | None = None
            t_step_start = time.perf_counter_ns()

            if fault == "payment_unavailable" and svc == "payment":
                status = "ERROR"
                err_msg = "HTTP 503 Service Unavailable: payment-service primary instance down"
                upstream_failed = True
            elif fault == "elevated_error_rate" and svc == "payment":
                if self._rng.random() < 0.72:
                    status = "ERROR"
                    err_msg = f"HTTP 500 Internal Error in {svc} ({st.active_version}): payment gateway error"
                    upstream_failed = True
            elif fault == "high_latency" and svc == "order":
                # Actual bounded wall-clock delay so perf_counter_ns() genuinely measures elevated latency.
                time.sleep(0.22)
                if self._rng.random() < 0.35:
                    status = "TIMEOUT"
                    err_msg = "Simulated timeout waiting for order processing thread pool"
                    upstream_failed = True
                upstream_slow = True
            elif fault == "database_connection_failure" and svc == "database":
                status = "ERROR"
                err_msg = "ConnectionPoolExhausted: database max_connections reached (simulated)"
                upstream_failed = True
            elif fault == "health_check_failure" and svc == "auth":
                status = "ERROR"
                err_msg = "AuthService readiness probe failing: token signing cache stale (simulated)"
                upstream_failed = True
            elif fault == "unexpected_service_communication" and svc == "frontend":
                status = "OK"
                err_msg = None

            if svc == "payment" and status == "OK" and idempotency_key:
                self.process_payment_idempotent(idempotency_key)

            # Genuine wall-clock latency measured via perf_counter_ns() — zero fabricated gauss/uniform values.
            latency = max(0.001, (time.perf_counter_ns() - t_step_start) / 1e6)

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
            st.recent_latencies_ms.append(round(latency, 3))
            st.window_latencies_ms.append(round(latency, 3))
            # Per-service container CPU/memory is genuinely unavailable in single-process simulation.
            st.cpu_usage = None
            st.memory_usage = None

            svc_label = ALIAS_EXAMPLES[svc] if (inject_alias and self._rng.random() < 0.25) else svc
            results.append({
                "service_name": svc,
                "emitted_service_name": svc_label,
                "operation_name": op,
                "status": status,
                "duration_ms": round(latency, 3),
                "cpu_usage": None,
                "memory_usage": None,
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
        """Produce per-service metric events using ONLY actual counted/measured window values."""
        now_iso = datetime.now(timezone.utc).isoformat()
        metrics: list[dict[str, Any]] = []
        for svc, st in self.services.items():
            req = st.window_requests
            errs = st.window_errors
            lats = st.window_latencies_ms
            avg_lat: float | None = round(float(sum(lats) / len(lats)), 3) if lats else None
            err_rate: float | None = round(errs / req, 4) if req > 0 else None

            metrics.append({
                "timestamp": now_iso,
                "tenant_id": "simulation-local",
                "resource_id": f"sim-{svc}",
                "metric_scope": "simulated_service",
                "service_name": svc,
                "cpu_usage": None,
                "memory_usage": None,
                "request_count": req,
                "error_rate": err_rate,
                "response_latency_ms": avg_lat,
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
            lats = sorted(st.recent_latencies_ms)
            avg_lat: float | None = round(sum(lats) / len(lats), 3) if lats else None
            p95_lat: float | None = round(lats[min(len(lats) - 1, int(len(lats) * 0.95))], 3) if lats else None
            err_rate: float | None = round(sum(st.recent_statuses) / len(st.recent_statuses), 4) if st.recent_statuses else None
            health = self.check_health(svc)
            if not health["healthy"] or (err_rate is not None and err_rate >= 0.25):
                status = "unhealthy"
            elif (err_rate is not None and err_rate >= 0.08) or (avg_lat is not None and avg_lat >= 150.0) or st.active_fault is not None:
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
                    cpu_usage=None,
                    memory_usage=None,
                    tenant_id="simulation-local",
                    resource_id=f"sim-{svc}",
                    metric_scope="simulated_service",
                    active_version=st.active_version,
                    replicas=[r.model_copy() for r in st.replicas],
                    dependencies=list(self.dependencies[svc]),
                    recent_failures=list(st.recent_failures),
                    data_source="synthetic",
                )
            )
        return out
