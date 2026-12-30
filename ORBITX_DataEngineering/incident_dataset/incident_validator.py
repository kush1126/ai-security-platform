"""Validation helpers for Phase 5 structured incident dataset."""

from __future__ import annotations

from typing import Any

from incident_dataset.incident_schema import IncidentRecord


def validate_incident_records(records: list[dict[str, Any]], expected_count: int) -> dict[str, Any]:
    """Validate every incident record against the Pydantic schema and integrity rules."""
    errors: list[dict[str, Any]] = []
    seen_incident_ids: set[str] = set()
    seen_case_ids: set[str] = set()
    missing_root_cause = 0
    missing_fault_type = 0
    missing_remediation = 0
    missing_deployments = 0
    with_symptoms = 0

    for idx, raw in enumerate(records):
        try:
            rec = IncidentRecord.model_validate(raw)
        except Exception as exc:
            errors.append({"index": idx, "case_id": raw.get("case_id"), "error": str(exc)})
            continue

        if rec.incident_id in seen_incident_ids:
            errors.append({"index": idx, "case_id": rec.case_id, "error": "duplicate_incident_id"})
        seen_incident_ids.add(rec.incident_id)

        if rec.case_id in seen_case_ids:
            errors.append({"index": idx, "case_id": rec.case_id, "error": "duplicate_case_id"})
        seen_case_ids.add(rec.case_id)

        if not rec.root_cause.get("service"):
            missing_root_cause += 1
        if not rec.fault_type:
            missing_fault_type += 1
        if rec.remediation_information is None:
            missing_remediation += 1
        if rec.deployment_events is None:
            missing_deployments += 1
        if len(rec.symptoms) > 0:
            with_symptoms += 1

    if len(records) != expected_count:
        errors.append({"index": -1, "case_id": None, "error": f"expected_{expected_count}_got_{len(records)}"})

    return {
        "valid": len(errors) == 0,
        "total_incidents": len(records),
        "unique_incident_ids": len(seen_incident_ids),
        "unique_case_ids": len(seen_case_ids),
        "incidents_with_derived_symptoms": with_symptoms,
        "missing_root_cause_count": missing_root_cause,
        "missing_fault_type_count": missing_fault_type,
        "missing_remediation_count": missing_remediation,
        "missing_deployment_events_count": missing_deployments,
        "errors_count": len(errors),
        "errors": errors[:25],
    }
