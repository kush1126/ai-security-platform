"""Pydantic schema for ORBIT-X structured incident records (Phase 5)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class DerivedSymptom(BaseModel):
    """Telemetry-derived symptom observation (distinct from source labels)."""

    model_config = ConfigDict(extra="forbid")

    symptom_type: str
    modality: str
    service_name: str
    description: str
    pre_value: float | None = None
    post_value: float | None = None
    delta: float | None = None
    pct_change: float | None = None
    origin: str = "derived_from_telemetry"


class IncidentRecord(BaseModel):
    """Canonical structured incident schema preserving provenance and missingness."""

    model_config = ConfigDict(extra="forbid")

    incident_id: str
    case_id: str
    benchmark: str
    system: str
    system_name: str
    affected_service: str | None = Field(
        default=None,
        description="Source-labelled root-cause service; additional impacted services are not ground-truth labelled in RCAEval.",
    )
    fault_type: str
    fault_description: str
    repetition: int
    injection_timestamp: str
    injection_epoch_seconds: int
    time_start_utc: str
    time_end_utc: str
    duration_minutes: float
    symptoms: list[DerivedSymptom] = Field(default_factory=list)
    symptoms_origin: str = "derived_from_telemetry_pre_vs_post_injection"
    root_cause: dict[str, Any]
    supporting_evidence: dict[str, Any]
    related_logs: dict[str, Any]
    related_metrics: dict[str, Any]
    related_traces: dict[str, Any]
    deployment_events: None = None
    remediation_information: None = None
    trigger_event_note: str = (
        "Controlled fault injection recorded at injection_timestamp; no external deployment or config-change event exists in RCAEval."
    )
    source_references: dict[str, Any]
    label_source: str = "rcaeval_ground_truth"
    confidence_or_verification_status: str = "source_labelled_fault_injection"
    missing_fields: list[str] = Field(default_factory=list)
