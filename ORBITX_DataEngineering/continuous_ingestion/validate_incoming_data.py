"""Validation rules for newly arriving resolved incident records."""

from __future__ import annotations

from typing import Any

REQUIRED_INCOMING_FIELDS = [
    "incident_id",
    "case_id",
    "system_name",
    "fault_type",
    "root_cause_service",
    "root_cause_description",
    "source",
    "evidence_references",
    "reviewed",
    "approved_for_training",
]


def validate_incoming_incident(
    record: dict[str, Any],
    existing_incident_ids: set[str],
    existing_case_ids: set[str],
    allowed_sources: set[str] | None = None,
) -> dict[str, Any]:
    """Validate source, review/approval status, schema, labels, evidence, and duplicates."""
    errors: list[str] = []
    warnings: list[str] = []

    for field in REQUIRED_INCOMING_FIELDS:
        if field not in record:
            errors.append(f"missing_required_field:{field}")

    if errors:
        return {"valid": False, "eligible_for_training": False, "errors": errors, "warnings": warnings}

    inc_id = str(record["incident_id"]).strip()
    case_id = str(record["case_id"]).strip()
    source = str(record["source"]).strip()

    if not inc_id or not case_id:
        errors.append("empty_incident_or_case_id")
    if inc_id in existing_incident_ids:
        errors.append(f"duplicate_incident_id:{inc_id}")
    if case_id in existing_case_ids:
        errors.append(f"duplicate_case_id:{case_id}")

    if allowed_sources and source not in allowed_sources:
        errors.append(f"unverified_source:{source}")
    elif not source:
        errors.append("empty_source")

    if not str(record["root_cause_service"]).strip():
        errors.append("missing_root_cause_service_label")
    if not str(record["fault_type"]).strip():
        errors.append("missing_fault_type_label")
    if not str(record["root_cause_description"]).strip():
        errors.append("missing_root_cause_description")

    evidence = record["evidence_references"]
    if not isinstance(evidence, (dict, list)) or len(evidence) == 0:
        errors.append("missing_supporting_evidence_references")

    reviewed = bool(record.get("reviewed", False))
    approved = bool(record.get("approved_for_training", False))
    if not reviewed:
        errors.append("incident_not_reviewed")
    if not approved:
        warnings.append("incident_reviewed_but_not_approved_for_training")

    return {
        "valid": len(errors) == 0,
        "eligible_for_training": (len(errors) == 0) and reviewed and approved,
        "errors": errors,
        "warnings": warnings,
    }
