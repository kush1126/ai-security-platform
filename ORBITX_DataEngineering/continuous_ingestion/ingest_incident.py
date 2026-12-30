"""Phase 7 Part D: Ingest verified resolved incidents into versioned dataset storage.

Only reviewed and approved incidents are promoted into a new dataset version.
Never triggers automatic ML model retraining.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from continuous_ingestion.validate_incoming_data import validate_incoming_incident  # noqa: E402
from continuous_ingestion.version_manager import DEFAULT_DB_PATH, VERSIONS_DIR, DatasetVersionManager  # noqa: E402
from incident_dataset.build_incident_dataset import INCIDENTS_JSON_PATH  # noqa: E402

DEFAULT_ALLOWED_SOURCES = {"phamquiluan/RCAEval", "orbitx_production_verified", "manual_postmortem_reviewed"}


def initialize_baseline_version(
    db_path: Path = DEFAULT_DB_PATH,
    versions_dir: Path = VERSIONS_DIR,
    incidents_json_path: Path = INCIDENTS_JSON_PATH,
) -> dict[str, Any]:
    """Register the Phase 5 RE2 incident dataset as baseline version v0001 if none exists."""
    mgr = DatasetVersionManager(db_path=db_path, versions_dir=versions_dir)
    latest = mgr.get_latest_version()
    if latest is not None:
        return latest

    with incidents_json_path.open("r", encoding="utf-8") as f:
        base_incidents = json.load(f)
    # Normalize compact summary representation for version registry
    normalized = [
        {
            "incident_id": r["incident_id"],
            "case_id": r["case_id"],
            "system_name": r["system_name"],
            "fault_type": r["fault_type"],
            "root_cause_service": r["root_cause"]["service"],
            "root_cause_description": r["root_cause"]["description"],
            "source": "phamquiluan/RCAEval",
            "evidence_references": r["source_references"]["processed"],
            "reviewed": True,
            "approved_for_training": True,
        }
        for r in base_incidents
    ]
    return mgr.create_version(normalized, notes="Baseline RCAEval RE2 incident dataset (270 cases).")


def ingest_new_incident(
    record: dict[str, Any],
    db_path: Path = DEFAULT_DB_PATH,
    versions_dir: Path = VERSIONS_DIR,
    allowed_sources: set[str] | None = None,
) -> dict[str, Any]:
    """Validate and conditionally append a new verified incident to a new dataset version."""
    mgr = DatasetVersionManager(db_path=db_path, versions_dir=versions_dir)
    latest = mgr.get_latest_version()
    existing_records: list[dict[str, Any]] = []
    if latest:
        with Path(latest["artifact_path"]).open("r", encoding="utf-8") as f:
            existing_records = json.load(f)

    existing_inc_ids = {str(r["incident_id"]) for r in existing_records}
    existing_case_ids = {str(r["case_id"]) for r in existing_records}
    sources = allowed_sources if allowed_sources is not None else DEFAULT_ALLOWED_SOURCES

    val = validate_incoming_incident(
        record,
        existing_incident_ids=existing_inc_ids,
        existing_case_ids=existing_case_ids,
        allowed_sources=sources,
    )
    inc_id = str(record.get("incident_id", ""))
    case_id = str(record.get("case_id", ""))

    if not val["valid"]:
        mgr.record_history(inc_id, case_id, "rejected", None, val["errors"])
        return {"accepted": False, "status": "rejected", "validation": val, "new_version": None}

    if not val["eligible_for_training"]:
        mgr.record_history(inc_id, case_id, "held_pending_approval", None, val["warnings"])
        return {"accepted": False, "status": "held_pending_approval", "validation": val, "new_version": None}

    updated = existing_records + [record]
    new_ver = mgr.create_version(updated, notes=f"Appended approved incident {inc_id} ({case_id}).")
    mgr.record_history(inc_id, case_id, "approved_and_versioned", new_ver["version_id"], val["warnings"])
    return {"accepted": True, "status": "approved_and_versioned", "validation": val, "new_version": new_ver}


if __name__ == "__main__":
    info = initialize_baseline_version()
    print(json.dumps(info, indent=2))
