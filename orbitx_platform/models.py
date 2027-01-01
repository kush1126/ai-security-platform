"""Strict Pydantic v2 schemas shared across all ORBIT-X real-time layers."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

DataSourceKind = Literal["real", "synthetic", "mock"]
MetricScope = Literal["orbitx_host", "orbitx_process", "simulated_service", "customer_infrastructure"]
ServiceHealthStatus = Literal["healthy", "degraded", "unhealthy"]
IncidentSeverity = Literal["info", "warning", "high", "critical"]
IncidentStatus = Literal[
    "detected",
    "analyzing",
    "awaiting_approval",
    "recovering",
    "verifying",
    "recovered",
    "dry_run_completed",
    "recovery_failed",
    "requires_human_intervention",
]

PERMITTED_RECOVERY_ACTIONS: tuple[str, ...] = (
    "restart_service_instance",
    "route_traffic_to_healthy_replica",
    "scale_service_within_limits",
    "rollback_deployment_simulation",
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class RegisteredTenant(BaseModel):
    """Schema readiness for multiple customer companies (no auth/agent implemented yet)."""

    tenant_id: str
    display_name: str
    registered_resource_ids: list[str] = Field(default_factory=list)
    registered_services: list[str] = Field(default_factory=list)
    agent_connected: bool = False


class TelemetryEvent(BaseModel):
    event_id: str
    modality: Literal["log", "metric", "trace"]
    timestamp: str
    ingested_at_ns: int
    source_type: DataSourceKind = "synthetic"
    metric_scope: MetricScope = "simulated_service"
    tenant_id: str = "simulation-local"
    resource_id: str | None = None
    payload: dict[str, Any]
    correlation_id: str | None = None
    trace_id: str | None = None


class ServiceReplica(BaseModel):
    replica_id: str
    service_name: str
    version: str = "v1.2.0"
    healthy: bool = True
    receiving_traffic: bool = True
    restart_count: int = 0
    started_at: str = Field(default_factory=utc_now_iso)


class ServiceSnapshot(BaseModel):
    service_name: str
    display_name: str
    status: ServiceHealthStatus
    health_check_ok: bool
    consecutive_health_failures: int = 0
    active_fault: str | None = None
    request_count: int = 0
    recent_requests: int = 0
    error_count: int = 0
    error_rate: float | None = None
    avg_latency_ms: float | None = None
    p95_latency_ms: float | None = None
    cpu_usage: float | None = None
    memory_usage: float | None = None
    latency_source: str = "measured_perf_counter_ns"
    metrics_note: str = "Simulated Service Metrics (in-process): request/error/latency measured directly; OS CPU/RAM N/A."
    tenant_id: str = "simulation-local"
    resource_id: str | None = None
    metric_scope: MetricScope = "simulated_service"
    active_version: str = "v1.2.0"
    replicas: list[ServiceReplica] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    recent_failures: list[str] = Field(default_factory=list)
    data_source: DataSourceKind = "synthetic"


class RCAEvidenceItem(BaseModel):
    modality: Literal["log", "metric", "trace", "dependency_graph"]
    service_name: str
    summary: str
    timestamp: str | None = None
    value: Any = None


class RCAInputPayload(BaseModel):
    incident_id: str
    trigger_service: str
    trigger_reason: str
    detected_at: str
    correlated_windows: list[dict[str, Any]]
    recent_error_logs: list[dict[str, Any]]
    recent_error_traces: list[dict[str, Any]]
    unexpected_edges: list[dict[str, Any]]
    service_metrics_snapshot: dict[str, dict[str, Any]]
    dependency_edges: list[list[str]]
    data_source: DataSourceKind = "synthetic"


class RCAResult(BaseModel):
    incident_id: str
    suspected_root_cause: str
    affected_service: str
    related_services: list[str]
    supporting_evidence: list[RCAEvidenceItem]
    confidence_score: float | None = Field(default=None, ge=0.0, le=1.0)
    confidence_note: str
    recommended_recovery_action: str
    recommended_reason: str
    model_name: str
    model_type: Literal["mock_heuristic_adapter", "remote_ai_model"]
    is_mock: bool
    disclaimer: str
    analysis_latency_ms: float = 0.0


class IncidentTimelineEntry(BaseModel):
    timestamp: str = Field(default_factory=utc_now_iso)
    stage: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class SafetyCheckResult(BaseModel):
    check_name: str
    passed: bool
    detail: str


class VerificationCheck(BaseModel):
    check_name: str
    passed: bool
    observed_value: Any
    threshold: Any
    detail: str


class RecoveryActionRecord(BaseModel):
    action_id: str
    incident_id: str
    service_name: str
    action_type: str
    reason: str
    idempotency_key: str
    dry_run: bool
    approval_required: bool
    approval_status: Literal["not_required", "pending", "approved", "rejected"]
    execution_status: Literal["pending", "dry_run_simulated", "succeeded", "failed", "blocked", "skipped_duplicate"]
    safety_checks: list[SafetyCheckResult] = Field(default_factory=list)
    payment_safety_verified: bool = True
    payment_metrics: dict[str, int] | None = None
    pre_health_ok: bool | None = None
    post_health_ok: bool | None = None
    verification_status: Literal["pending", "passed", "failed", "skipped_dry_run"] = "pending"
    verification_checks: list[VerificationCheck] = Field(default_factory=list)
    execution_duration_ms: float | None = None
    verification_duration_ms: float | None = None
    rollback_triggered: bool = False
    error_message: str | None = None
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)
    approved_by: str | None = None


class IncidentTimings(BaseModel):
    telemetry_ingestion_ms: float | None = None
    event_processing_ms: float | None = None
    preprocessing_ms: float | None = None
    correlation_ms: float | None = None
    rca_latency_ms: float | None = None
    detection_to_alert_ms: float | None = None
    recovery_execution_ms: float | None = None
    verification_duration_ms: float | None = None
    total_resolution_ms: float | None = None


class IncidentRecord(BaseModel):
    incident_id: str
    fingerprint: str
    title: str
    severity: IncidentSeverity
    status: IncidentStatus
    affected_service: str
    related_services: list[str] = Field(default_factory=list)
    detection_timestamp: str = Field(default_factory=utc_now_iso)
    resolved_timestamp: str | None = None
    trigger_reason: str
    scenario_name: str | None = None
    suspected_root_cause: str | None = None
    rca_result: RCAResult | None = None
    recovery_action: RecoveryActionRecord | None = None
    alert_count: int = 1
    deduped_suppressed_count: int = 0
    evidence_logs: list[dict[str, Any]] = Field(default_factory=list)
    evidence_metrics: list[dict[str, Any]] = Field(default_factory=list)
    evidence_traces: list[dict[str, Any]] = Field(default_factory=list)
    timeline: list[IncidentTimelineEntry] = Field(default_factory=list)
    timings: IncidentTimings = Field(default_factory=IncidentTimings)
    data_source: DataSourceKind = "synthetic"


class AlertRecord(BaseModel):
    alert_id: str
    incident_id: str
    fingerprint: str
    severity: IncidentSeverity
    service_name: str
    title: str
    message: str
    created_at: str = Field(default_factory=utc_now_iso)
    acknowledged: bool = False
    notification_channels: list[str] = Field(default_factory=lambda: ["dashboard_ws"])


class AuditLogEntry(BaseModel):
    audit_id: str
    timestamp: str = Field(default_factory=utc_now_iso)
    actor: str
    event_type: str
    service_name: str | None = None
    incident_id: str | None = None
    action_id: str | None = None
    dry_run: bool | None = None
    outcome: str
    details: dict[str, Any] = Field(default_factory=dict)
