"""Layer 6: Alert Management with threshold detection, severity assignment & deduplication."""

from __future__ import annotations

import os
import uuid
from collections import deque
from typing import Any, Awaitable, Callable

import httpx

from orbitx_platform.config import AlertThresholds
from orbitx_platform.models import (
    AlertRecord,
    IncidentRecord,
    IncidentSeverity,
    IncidentTimelineEntry,
    ServiceSnapshot,
    utc_now_iso,
)

TERMINAL_INCIDENT_STATUSES = {"recovered", "dry_run_completed", "recovery_failed", "requires_human_intervention"}


class AlertManager:
    """Detects anomalies, deduplicates alerts per incident fingerprint, and tracks history."""

    def __init__(self, notify_callback: Callable[[str, dict[str, Any]], Awaitable[None]] | None = None) -> None:
        self._notify = notify_callback
        self.incidents: dict[str, IncidentRecord] = {}
        self.incident_order: list[str] = []
        self.active_by_fingerprint: dict[str, str] = {}
        self.alerts: deque[AlertRecord] = deque(maxlen=300)
        self.dedup_suppressed_total: int = 0

    def evaluate_service(
        self,
        snapshot: ServiceSnapshot,
        thresholds: AlertThresholds,
        unexpected_edge_for_service: bool = False,
    ) -> dict[str, Any] | None:
        """Evaluate a service snapshot against live thresholds and return anomaly signal if breached."""
        reasons: list[str] = []
        severity: IncidentSeverity | None = None

        if unexpected_edge_for_service:
            reasons.append("unexpected_service_communication")
            severity = "high"

        if not snapshot.health_check_ok and snapshot.consecutive_health_failures >= thresholds.consecutive_health_failures:
            reasons.append("health_check_failure")
            severity = "critical"
        elif snapshot.error_rate is not None and snapshot.error_rate >= thresholds.error_rate_critical:
            reasons.append(f"error_rate_critical:{snapshot.error_rate:.2f}")
            severity = "critical"
        elif snapshot.error_rate is not None and snapshot.error_rate >= thresholds.error_rate_warning:
            reasons.append(f"error_rate_warning:{snapshot.error_rate:.2f}")
            severity = severity or "warning"

        if snapshot.avg_latency_ms is not None and snapshot.avg_latency_ms >= thresholds.latency_ms_critical:
            reasons.append(f"latency_critical:{snapshot.avg_latency_ms:.1f}ms")
            if severity != "critical":
                severity = "high"
        elif snapshot.avg_latency_ms is not None and snapshot.avg_latency_ms >= thresholds.latency_ms_warning:
            reasons.append(f"latency_warning:{snapshot.avg_latency_ms:.1f}ms")
            severity = severity or "warning"

        if snapshot.cpu_usage is not None and snapshot.cpu_usage >= thresholds.cpu_critical:
            reasons.append(f"cpu_critical:{snapshot.cpu_usage:.1f}%")
            if severity not in ("critical", "high"):
                severity = "high"
        elif snapshot.cpu_usage is not None and snapshot.cpu_usage >= thresholds.cpu_warning:
            reasons.append(f"cpu_warning:{snapshot.cpu_usage:.1f}%")
            severity = severity or "warning"

        if not reasons or severity is None:
            return None

        # Prefer fault name as stable fingerprint when available so alerts dedup cleanly
        fp_key = snapshot.active_fault or reasons[0].split(":")[0]
        fingerprint = f"{snapshot.service_name}:{fp_key}"
        return {
            "service_name": snapshot.service_name,
            "severity": severity,
            "fingerprint": fingerprint,
            "reason": "; ".join(reasons),
            "scenario_name": snapshot.active_fault,
        }

    async def register_incident_or_dedup(
        self,
        signal: dict[str, Any],
        evidence_logs: list[dict[str, Any]],
        evidence_metrics: list[dict[str, Any]],
        evidence_traces: list[dict[str, Any]],
        detection_to_alert_ms: float,
    ) -> tuple[IncidentRecord, AlertRecord | None, bool]:
        """Create a new incident + alert, or deduplicate if an active incident matches fingerprint.

        Returns:
            (incident, alert_or_none, is_new_incident)
        """
        fp = signal["fingerprint"]
        existing_id = self.active_by_fingerprint.get(fp)
        if existing_id and existing_id in self.incidents:
            inc = self.incidents[existing_id]
            if inc.status not in TERMINAL_INCIDENT_STATUSES:
                inc.deduped_suppressed_count += 1
                self.dedup_suppressed_total += 1
                return inc, None, False

        incident_id = f"INC-{len(self.incident_order) + 1:04d}-{uuid.uuid4().hex[:6].upper()}"
        title = f"{signal['service_name'].title()} Service — {signal['scenario_name'] or signal['reason']}"
        inc = IncidentRecord(
            incident_id=incident_id,
            fingerprint=fp,
            title=title,
            severity=signal["severity"],
            status="detected",
            affected_service=signal["service_name"],
            trigger_reason=signal["reason"],
            scenario_name=signal.get("scenario_name"),
            evidence_logs=evidence_logs[:20],
            evidence_metrics=evidence_metrics[:20],
            evidence_traces=evidence_traces[:20],
            timeline=[
                IncidentTimelineEntry(
                    stage="detected",
                    message=f"Anomaly detected on {signal['service_name']}: {signal['reason']}",
                    details={"severity": signal["severity"], "fingerprint": fp},
                )
            ],
            data_source="synthetic",
        )
        inc.timings.detection_to_alert_ms = round(detection_to_alert_ms, 4)

        alert = AlertRecord(
            alert_id=f"ALT-{uuid.uuid4().hex[:8].upper()}",
            incident_id=incident_id,
            fingerprint=fp,
            severity=signal["severity"],
            service_name=signal["service_name"],
            title=title,
            message=f"[{signal['severity'].upper()}] {signal['service_name']}: {signal['reason']}",
            notification_channels=["dashboard_ws"],
        )

        # Optional external webhook notification (strictly env-configured, no secrets logged)
        webhook_url = os.environ.get("ORBITX_ALERT_WEBHOOK_URL")
        if webhook_url:
            sent = await self._send_webhook(webhook_url, alert)
            if sent:
                alert.notification_channels.append("external_webhook")

        self.incidents[incident_id] = inc
        self.incident_order.append(incident_id)
        self.active_by_fingerprint[fp] = incident_id
        self.alerts.append(alert)

        if self._notify:
            await self._notify("alert", alert.model_dump())
            await self._notify("incident", inc.model_dump())

        return inc, alert, True

    async def _send_webhook(self, url: str, alert: AlertRecord) -> bool:
        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                resp = await client.post(url, json=alert.model_dump())
                return 200 <= resp.status_code < 300
        except Exception:
            return False

    def close_fingerprint_if_resolved(self, incident: IncidentRecord) -> None:
        if incident.status in TERMINAL_INCIDENT_STATUSES:
            cur = self.active_by_fingerprint.get(incident.fingerprint)
            if cur == incident.incident_id:
                self.active_by_fingerprint.pop(incident.fingerprint, None)

    def acknowledge_alert(self, alert_id: str) -> AlertRecord | None:
        for alert in self.alerts:
            if alert.alert_id == alert_id:
                alert.acknowledged = True
                return alert
        return None

    def list_incidents(self, limit: int = 50) -> list[IncidentRecord]:
        ids = list(reversed(self.incident_order[-limit:]))
        return [self.incidents[i] for i in ids if i in self.incidents]

    def list_alerts(self, limit: int = 50) -> list[AlertRecord]:
        return list(reversed(list(self.alerts)[-limit:]))

    def stats(self) -> dict[str, Any]:
        active = sum(1 for i in self.incidents.values() if i.status not in TERMINAL_INCIDENT_STATUSES)
        recovered = sum(1 for i in self.incidents.values() if i.status == "recovered")
        failed = sum(1 for i in self.incidents.values() if i.status in ("recovery_failed", "requires_human_intervention"))
        attempted = recovered + failed
        return {
            "total_incidents": len(self.incidents),
            "active_incidents": active,
            "recovered_incidents": recovered,
            "failed_incidents": failed,
            "recovery_success_rate": round((recovered / attempted) * 100.0, 1) if attempted > 0 else None,
            "total_alerts": len(self.alerts),
            "dedup_suppressed_total": self.dedup_suppressed_total,
            "external_webhook_configured": bool(os.environ.get("ORBITX_ALERT_WEBHOOK_URL")),
        }
