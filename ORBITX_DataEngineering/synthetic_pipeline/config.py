"""Configuration, microservice topology, aliases, and scenario catalog for ORBIT-X synthetic telemetry.

All scenarios represent harmless, controlled simulations for pipeline validation
and downstream AI/ML evaluation. No malicious payloads or real exploitation exist.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SYNTHETIC_DATA_DIR = PROJECT_ROOT / "data" / "synthetic"
RAW_SYNTHETIC_DIR = SYNTHETIC_DATA_DIR / "raw"
PROCESSED_SYNTHETIC_DIR = SYNTHETIC_DATA_DIR / "processed"
QUARANTINE_SYNTHETIC_DIR = SYNTHETIC_DATA_DIR / "quarantine"
CORRELATED_SYNTHETIC_DIR = SYNTHETIC_DATA_DIR / "correlated"
MODEL_READY_SYNTHETIC_DIR = SYNTHETIC_DATA_DIR / "model_ready"

# Deterministic UTC anchor so identical seeds reproduce identical timestamps.
BASE_START_EPOCH_S = 1767225600  # 2026-01-01T00:00:00Z

# Six representative services covering the target distributed architecture.
CANONICAL_SERVICES: tuple[str, ...] = (
    "frontend",
    "auth",
    "user",
    "order",
    "payment",
    "database",
)

# Realistic inconsistent service names mapped back to canonical names.
SERVICE_ALIAS_MAP: dict[str, str] = {
    "frontend": "frontend",
    "frontend-service": "frontend",
    "frontendservice": "frontend",
    "frontend-svc": "frontend",
    "web-frontend": "frontend",
    "auth": "auth",
    "auth-service": "auth",
    "authservice": "auth",
    "authentication-service": "auth",
    "user": "user",
    "user-service": "user",
    "userservice": "user",
    "users-svc": "user",
    "order": "order",
    "order-service": "order",
    "orderservice": "order",
    "orders-svc": "order",
    "payment": "payment",
    "payment-service": "payment",
    "paymentservice": "payment",
    "payments-svc": "payment",
    "database": "database",
    "database-service": "database",
    "db": "database",
    "db-service": "database",
    "postgres": "database",
}

# Normal expected directed service-to-service communication paths.
EXPECTED_SERVICE_EDGES: tuple[tuple[str, str], ...] = (
    ("frontend", "auth"),
    ("frontend", "user"),
    ("frontend", "order"),
    ("auth", "database"),
    ("user", "database"),
    ("order", "user"),
    ("order", "payment"),
    ("order", "database"),
    ("payment", "database"),
)

# Typical operations per service for normal requests.
SERVICE_OPERATIONS: dict[str, tuple[str, ...]] = {
    "frontend": ("GET /home", "POST /login", "GET /profile", "POST /orders"),
    "auth": ("POST /auth/verify", "POST /auth/token"),
    "user": ("GET /users/profile", "GET /users/preferences"),
    "order": ("POST /orders/create", "GET /orders/status"),
    "payment": ("POST /payments/authorize", "POST /payments/capture"),
    "database": ("SELECT user_record", "INSERT order_row", "UPDATE payment_status", "SELECT session_token"),
}

# Baseline resource and performance envelopes per service (mean, std).
SERVICE_BASELINES: dict[str, dict[str, float]] = {
    "frontend": {"cpu": 24.0, "memory": 42.0, "latency_ms": 28.0, "error_rate": 0.004},
    "auth": {"cpu": 18.0, "memory": 35.0, "latency_ms": 19.0, "error_rate": 0.005},
    "user": {"cpu": 16.0, "memory": 38.0, "latency_ms": 16.0, "error_rate": 0.002},
    "order": {"cpu": 26.0, "memory": 48.0, "latency_ms": 36.0, "error_rate": 0.006},
    "payment": {"cpu": 21.0, "memory": 44.0, "latency_ms": 42.0, "error_rate": 0.004},
    "database": {"cpu": 34.0, "memory": 61.0, "latency_ms": 12.0, "error_rate": 0.001},
}

VALID_SEVERITIES: tuple[str, ...] = ("TRACE", "DEBUG", "INFO", "WARN", "ERROR", "FATAL")
VALID_TRACE_STATUSES: tuple[str, ...] = ("OK", "ERROR", "TIMEOUT", "UNAUTHORIZED", "RATE_LIMITED")


@dataclass(frozen=True)
class ScenarioSpec:
    """Definition of one repeatable, harmless synthetic telemetry scenario."""

    scenario_id: str
    scenario_name: str
    is_incident: bool
    affected_service: str | None
    expected_incident_category: str
    ground_truth_label: str
    description: str
    parameters: dict[str, Any]


SCENARIO_CATALOG: dict[str, ScenarioSpec] = {
    "normal_baseline": ScenarioSpec(
        scenario_id="SCN-NORMAL-000",
        scenario_name="normal_baseline",
        is_incident=False,
        affected_service=None,
        expected_incident_category="normal_operation",
        ground_truth_label="normal",
        description="Expected steady-state user requests, successful auth, order creation, and healthy DB queries.",
        parameters={"request_multiplier": 1.0},
    ),
    "high_request_frequency": ScenarioSpec(
        scenario_id="SCN-INC-001",
        scenario_name="high_request_frequency",
        is_incident=True,
        affected_service="frontend",
        expected_incident_category="traffic_anomaly",
        ground_truth_label="simulated_high_request_frequency",
        description="Harmless simulation of sudden unusually high request volume hitting frontend.",
        parameters={"request_multiplier": 6.0, "cpu_delta": 38.0, "memory_delta": 14.0, "latency_factor": 2.4},
    ),
    "repeated_auth_failures": ScenarioSpec(
        scenario_id="SCN-INC-002",
        scenario_name="repeated_auth_failures",
        is_incident=True,
        affected_service="auth",
        expected_incident_category="authentication_anomaly",
        ground_truth_label="simulated_repeated_auth_failures",
        description="Harmless simulation of repeated synthetic authentication failures on auth service.",
        parameters={"auth_failure_prob": 0.85, "request_multiplier": 2.5, "error_rate_override": 0.72},
    ),
    "unexpected_service_communication": ScenarioSpec(
        scenario_id="SCN-INC-003",
        scenario_name="unexpected_service_communication",
        is_incident=True,
        affected_service="frontend",
        expected_incident_category="unexpected_communication",
        ground_truth_label="simulated_unexpected_service_communication",
        description="Harmless simulation of unexpected direct frontend -> database call bypassing order/user services.",
        parameters={"unexpected_caller": "frontend", "unexpected_callee": "database", "unexpected_call_prob": 0.75},
    ),
    "abnormal_resource_consumption": ScenarioSpec(
        scenario_id="SCN-INC-004",
        scenario_name="abnormal_resource_consumption",
        is_incident=True,
        affected_service="payment",
        expected_incident_category="resource_anomaly",
        ground_truth_label="simulated_abnormal_resource_consumption",
        description="Harmless simulation of sustained abnormal CPU and memory pressure on payment service.",
        parameters={"cpu_override": 94.5, "memory_override": 91.0, "latency_factor": 1.9},
    ),
    "unusual_access_pattern": ScenarioSpec(
        scenario_id="SCN-INC-005",
        scenario_name="unusual_access_pattern",
        is_incident=True,
        affected_service="user",
        expected_incident_category="access_pattern_anomaly",
        ground_truth_label="simulated_unusual_access_pattern",
        description="Harmless simulation of sequential bulk-style synthetic profile reads and unusual endpoint tags.",
        parameters={"unusual_endpoint": "GET /users/internal/export_batch", "request_multiplier": 3.0, "warn_prob": 0.8},
    ),
    "sudden_latency_spike": ScenarioSpec(
        scenario_id="SCN-INC-006",
        scenario_name="sudden_latency_spike",
        is_incident=True,
        affected_service="order",
        expected_incident_category="latency_anomaly",
        ground_truth_label="simulated_sudden_latency_spike",
        description="Harmless simulation of abrupt response latency surge on order service and downstream calls.",
        parameters={"latency_factor": 12.0, "timeout_prob": 0.35},
    ),
    "abnormal_error_rate": ScenarioSpec(
        scenario_id="SCN-INC-007",
        scenario_name="abnormal_error_rate",
        is_incident=True,
        affected_service="payment",
        expected_incident_category="error_rate_anomaly",
        ground_truth_label="simulated_abnormal_error_rate",
        description="Harmless simulation of elevated synthetic HTTP/RPC error responses on payment service.",
        parameters={"error_prob": 0.68, "error_rate_override": 0.65, "latency_factor": 1.6},
    ),
}

DEFAULT_SCENARIO_ORDER: tuple[str, ...] = tuple(SCENARIO_CATALOG.keys())
