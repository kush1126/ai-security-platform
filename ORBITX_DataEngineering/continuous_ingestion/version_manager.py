"""Lightweight SQLite dataset version manager and basic drift monitor (no auto-retraining)."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from preprocessing.common import PROJECT_ROOT

CI_DIR = PROJECT_ROOT / "data" / "continuous_ingestion"
DEFAULT_DB_PATH = CI_DIR / "registry.db"
VERSIONS_DIR = CI_DIR / "versions"


class DatasetVersionManager:
    """Tracks immutable approved incident dataset versions and ingestion audit history."""

    def __init__(self, db_path: Path = DEFAULT_DB_PATH, versions_dir: Path = VERSIONS_DIR) -> None:
        self.db_path = Path(db_path)
        self.versions_dir = Path(versions_dir)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.versions_dir.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS dataset_versions (
                    version_id TEXT PRIMARY KEY,
                    created_at_utc TEXT NOT NULL,
                    record_count INTEGER NOT NULL,
                    parent_version TEXT,
                    artifact_path TEXT NOT NULL,
                    fault_distribution_json TEXT NOT NULL,
                    notes TEXT
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS ingestion_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    processed_at_utc TEXT NOT NULL,
                    incident_id TEXT,
                    case_id TEXT,
                    status TEXT NOT NULL,
                    version_id TEXT,
                    reasons_json TEXT
                )
            """)

    def record_history(
        self,
        incident_id: str | None,
        case_id: str | None,
        status: str,
        version_id: str | None,
        reasons: list[str],
    ) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO ingestion_history (processed_at_utc, incident_id, case_id, status, version_id, reasons_json) VALUES (?, ?, ?, ?, ?, ?)",
                (datetime.now(timezone.utc).isoformat(), incident_id, case_id, status, version_id, json.dumps(reasons)),
            )

    def get_latest_version(self) -> dict[str, Any] | None:
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT version_id, created_at_utc, record_count, parent_version, artifact_path, fault_distribution_json, notes "
                "FROM dataset_versions ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
        if not row:
            return None
        return {
            "version_id": row[0],
            "created_at_utc": row[1],
            "record_count": row[2],
            "parent_version": row[3],
            "artifact_path": row[4],
            "fault_distribution": json.loads(row[5]),
            "notes": row[6],
        }

    def create_version(
        self,
        records: list[dict[str, Any]],
        notes: str = "",
    ) -> dict[str, Any]:
        latest = self.get_latest_version()
        next_num = 1
        parent_version = None
        if latest:
            parent_version = latest["version_id"]
            try:
                next_num = int(parent_version.lstrip("v")) + 1
            except ValueError:
                next_num = 1
        version_id = f"v{next_num:04d}"
        artifact_path = self.versions_dir / f"incidents_{version_id}.json"

        with artifact_path.open("w", encoding="utf-8") as f:
            json.dump(records, f, indent=2)

        dist: dict[str, int] = {}
        for r in records:
            ft = str(r.get("fault_type", "unknown"))
            dist[ft] = dist.get(ft, 0) + 1

        now = datetime.now(timezone.utc).isoformat()
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO dataset_versions (version_id, created_at_utc, record_count, parent_version, artifact_path, fault_distribution_json, notes) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (version_id, now, len(records), parent_version, str(artifact_path), json.dumps(dist), notes),
            )

        drift = self.compute_basic_drift(latest["fault_distribution"], dist) if latest else {"new_fault_types": [], "note": "baseline_version"}
        return {
            "version_id": version_id,
            "parent_version": parent_version,
            "record_count": len(records),
            "artifact_path": str(artifact_path),
            "fault_distribution": dist,
            "drift_check": drift,
        }

    @staticmethod
    def compute_basic_drift(baseline_dist: dict[str, int], new_dist: dict[str, int]) -> dict[str, Any]:
        """Flag new unseen fault categories or share shifts >10 percentage points."""
        b_tot = max(1, sum(baseline_dist.values()))
        n_tot = max(1, sum(new_dist.values()))
        new_types = sorted(set(new_dist.keys()) - set(baseline_dist.keys()))
        shifts: dict[str, float] = {}
        for k in sorted(set(baseline_dist.keys()) | set(new_dist.keys())):
            delta_pct = round(100.0 * (new_dist.get(k, 0) / n_tot - baseline_dist.get(k, 0) / b_tot), 2)
            if abs(delta_pct) >= 10.0:
                shifts[k] = delta_pct
        return {
            "new_fault_types": new_types,
            "major_share_shifts_pct": shifts,
            "drift_detected": bool(new_types or shifts),
        }

    def get_history(self) -> list[dict[str, Any]]:
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT processed_at_utc, incident_id, case_id, status, version_id, reasons_json "
                "FROM ingestion_history ORDER BY id ASC"
            ).fetchall()
        return [
            {
                "processed_at_utc": r[0],
                "incident_id": r[1],
                "case_id": r[2],
                "status": r[3],
                "version_id": r[4],
                "reasons": json.loads(r[5]) if r[5] else [],
            }
            for r in rows
        ]
