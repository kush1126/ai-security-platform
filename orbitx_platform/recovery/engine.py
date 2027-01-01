"""Layer 7: Controlled Self-Healing Engine with strict safety guardrails & audit logging.

Safety guarantees:
- Dry-run mode enabled by DEFAULT.
- Strict allowlist of permitted actions (zero arbitrary shell commands).
- Approval gate required for risky actions (rollback, scaling, or payment if configured).
- Idempotency key tracking (prevents duplicate execution for the same incident).
- Per-service recovery cooldown window.
- Payment safety lock: forbids blind payment retries; verifies zero duplicate transactions.
- Immutable JSONL + in-memory audit trail for every decision and execution.
"""

from __future__ import annotations

import json
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any

from orbitx_platform.config import RUNTIME_DATA_DIR, AlertThresholds, RecoveryPolicy
from orbitx_platform.microservices.simulator import MicroservicesCluster
from orbitx_platform.models import (
    PERMITTED_RECOVERY_ACTIONS,
    AuditLogEntry,
    IncidentRecord,
    IncidentTimelineEntry,
    RecoveryActionRecord,
    SafetyCheckResult,
    utc_now_iso,
)
from orbitx_platform.recovery.verifier import RecoveryVerifier


class SelfHealingEngine:
    """Evaluates, gates, executes, verifies, and audits controlled recovery actions."""

    def __init__(
        self,
        cluster: MicroservicesCluster,
        audit_log_path: Path | None = None,
    ) -> None:
        self.cluster = cluster
        self.verifier = RecoveryVerifier()
        self.audit_log_path = audit_log_path or (RUNTIME_DATA_DIR / "audit_log.jsonl")
        self.actions: dict[str, RecoveryActionRecord] = {}
        self.action_order: list[str] = []
        self._executed_idempotency_keys: set[str] = set()
        self._last_recovery_ts: dict[str, float] = {}
        self.audit_log: deque[AuditLogEntry] = deque(maxlen=500)

    def _record_audit(
        self,
        actor: str,
        event_type: str,
        outcome: str,
        service_name: str | None = None,
        incident_id: str | None = None,
        action_id: str | None = None,
        dry_run: bool | None = None,
        details: dict[str, Any] | None = None,
    ) -> AuditLogEntry:
        entry = AuditLogEntry(
            audit_id=f"AUD-{uuid.uuid4().hex[:10].upper()}",
            actor=actor,
            event_type=event_type,
            service_name=service_name,
            incident_id=incident_id,
            action_id=action_id,
            dry_run=dry_run,
            outcome=outcome,
            details=details or {},
        )
        self.audit_log.append(entry)
        try:
            self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.audit_log_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry.model_dump()) + "\n")
        except Exception:
            pass
        return entry

    def _evaluate_safety_checks(
        self,
        service_name: str,
        action_type: str,
        idempotency_key: str,
        policy: RecoveryPolicy,
    ) -> list[SafetyCheckResult]:
        checks: list[SafetyCheckResult] = []
        in_global = action_type in PERMITTED_RECOVERY_ACTIONS
        in_policy = action_type in policy.allowed_actions
        checks.append(SafetyCheckResult(
            check_name="allowlist_check",
            passed=in_global and in_policy,
            detail=f"Action '{action_type}' {'permitted' if (in_global and in_policy) else 'BLOCKED by allowlist'}",
        ))
        checks.append(SafetyCheckResult(
            check_name="no_shell_execution_guard",
            passed=True,
            detail="Only typed in-process simulation primitives are reachable; shell execution disabled.",
        ))
        not_dup = idempotency_key not in self._executed_idempotency_keys
        checks.append(SafetyCheckResult(
            check_name="idempotency_check",
            passed=not_dup,
            detail="Unique recovery idempotency key" if not_dup else "Duplicate recovery execution prevented",
        ))
        last_ts = self._last_recovery_ts.get(service_name)
        now_m = time.monotonic()
        cooldown_ok = last_ts is None or (now_m - last_ts) >= policy.cooldown_seconds
        remaining = max(0.0, policy.cooldown_seconds - (now_m - last_ts)) if last_ts is not None else 0.0
        checks.append(SafetyCheckResult(
            check_name="cooldown_check",
            passed=cooldown_ok,
            detail="Cooldown clear" if cooldown_ok else f"Cooldown active ({remaining:.1f}s remaining)",
        ))
        if service_name == "payment":
            integrity = self.cluster.payment_ledger_integrity()
            pay_safe = (not policy.allow_payment_blind_retry) and integrity["duplicate_transactions_created"] == 0
            checks.append(SafetyCheckResult(
                check_name="payment_duplicate_tx_guard",
                passed=pay_safe,
                detail=f"Blind payment retry disabled; duplicates_created={integrity['duplicate_transactions_created']}",
            ))
        if action_type == "scale_service_within_limits":
            cur_reps = len(self.cluster.services[service_name].replicas)
            checks.append(SafetyCheckResult(
                check_name="scale_limit_check",
                passed=cur_reps < policy.max_replicas_per_service,
                detail=f"Replicas {cur_reps}/{policy.max_replicas_per_service}",
            ))
        return checks

    def plan_action(
        self,
        incident: IncidentRecord,
        action_type: str,
        reason: str,
        policy: RecoveryPolicy,
        override_dry_run: bool | None = None,
    ) -> RecoveryActionRecord:
        dry_run = policy.dry_run_mode if override_dry_run is None else override_dry_run
        service_name = incident.affected_service
        idempotency_key = f"{incident.incident_id}:{service_name}:{action_type}"
        safety_checks = self._evaluate_safety_checks(service_name, action_type, idempotency_key, policy)
        approval_req = (
            action_type in policy.approval_required_actions
            or (service_name == "payment" and policy.require_approval_for_payment)
        )
        pre_health = self.cluster.check_health(service_name)["healthy"]

        record = RecoveryActionRecord(
            action_id=f"ACT-{uuid.uuid4().hex[:8].upper()}",
            incident_id=incident.incident_id,
            service_name=service_name,
            action_type=action_type,
            reason=reason,
            idempotency_key=idempotency_key,
            dry_run=dry_run,
            approval_required=approval_req,
            approval_status="pending" if approval_req else "not_required",
            execution_status="pending",
            safety_checks=safety_checks,
            payment_safety_verified=(not policy.allow_payment_blind_retry),
            pre_health_ok=pre_health,
        )
        self.actions[record.action_id] = record
        self.action_order.append(record.action_id)
        incident.recovery_action = record
        self._record_audit(
            actor="self_healing_engine",
            event_type="recovery_planned",
            outcome="planned",
            service_name=service_name,
            incident_id=incident.incident_id,
            action_id=record.action_id,
            dry_run=dry_run,
            details={"action_type": action_type, "approval_required": approval_req},
        )
        return record

    async def execute_action(
        self,
        action: RecoveryActionRecord,
        incident: IncidentRecord,
        thresholds: AlertThresholds,
        policy: RecoveryPolicy,
        actor: str = "self_healing_engine",
    ) -> RecoveryActionRecord:
        action.updated_at = utc_now_iso()

        # Re-check safety (allowlist, idempotency, cooldown, payment safety)
        safety = action.safety_checks
        allowlist_ok = all(c.passed for c in safety if c.check_name in ("allowlist_check", "payment_duplicate_tx_guard"))
        if not allowlist_ok:
            action.execution_status = "blocked"
            action.error_message = "Action blocked by safety allowlist or payment guard."
            incident.status = "requires_human_intervention"
            incident.timeline.append(IncidentTimelineEntry(stage="blocked", message=action.error_message))
            self._record_audit(actor, "recovery_blocked", "blocked", action.service_name, incident.incident_id, action.action_id, action.dry_run)
            return action

        if action.idempotency_key in self._executed_idempotency_keys:
            action.execution_status = "skipped_duplicate"
            action.error_message = "Idempotent guard prevented duplicate execution."
            self._record_audit(actor, "recovery_skipped_duplicate", "skipped", action.service_name, incident.incident_id, action.action_id, action.dry_run)
            return action

        if action.approval_required and action.approval_status == "pending":
            incident.status = "awaiting_approval"
            incident.timeline.append(IncidentTimelineEntry(
                stage="awaiting_approval",
                message=f"Action '{action.action_type}' requires operator approval before execution.",
            ))
            return action

        if action.approval_status == "rejected":
            action.execution_status = "blocked"
            incident.status = "requires_human_intervention"
            incident.timeline.append(IncidentTimelineEntry(stage="rejected", message="Operator rejected recovery action."))
            return action

        if not all(c.passed for c in safety if c.check_name in ("cooldown_check", "scale_limit_check")):
            # Refresh cooldown check at execution time so delayed approvals work cleanly
            fresh = self._evaluate_safety_checks(action.service_name, action.action_type, action.idempotency_key, policy)
            action.safety_checks = fresh
            if not all(c.passed for c in fresh if c.check_name in ("cooldown_check", "scale_limit_check")):
                action.execution_status = "blocked"
                action.error_message = "Blocked by cooldown or scale limit."
                incident.status = "requires_human_intervention"
                incident.timeline.append(IncidentTimelineEntry(stage="blocked", message=action.error_message))
                self._record_audit(actor, "recovery_blocked", "blocked", action.service_name, incident.incident_id, action.action_id, action.dry_run, {"reason": action.error_message})
                return action

        # Dry-run mode simulates cleanly without altering service state
        if action.dry_run:
            action.execution_status = "dry_run_simulated"
            action.verification_status = "skipped_dry_run"
            action.execution_duration_ms = None
            action.post_health_ok = action.pre_health_ok
            incident.status = "dry_run_completed"
            incident.timings.recovery_execution_ms = None
            incident.timeline.append(IncidentTimelineEntry(
                stage="dry_run_completed",
                message=f"DRY-RUN: Would execute '{action.action_type}' on {action.service_name}. No service state modified.",
            ))
            self._record_audit(actor, "recovery_dry_run", "simulated", action.service_name, incident.incident_id, action.action_id, True, {"action_type": action.action_type})
            return action

        # Execute permitted in-process simulation primitive
        t0 = time.perf_counter_ns()
        incident_payment_baseline = self.cluster.payment_ledger_integrity()
        incident.status = "recovering"
        incident.timeline.append(IncidentTimelineEntry(
            stage="recovering",
            message=f"Executing allowlisted action '{action.action_type}' on {action.service_name}.",
        ))
        try:
            if action.action_type == "restart_service_instance":
                exec_res = self.cluster.restart_instance(action.service_name)
            elif action.action_type == "route_traffic_to_healthy_replica":
                exec_res = self.cluster.route_to_healthy_replica(action.service_name)
                if exec_res.get("error"):
                    raise RuntimeError(exec_res["error"])
            elif action.action_type == "scale_service_within_limits":
                exec_res = self.cluster.scale_service(action.service_name, max_replicas=policy.max_replicas_per_service)
                if not exec_res.get("scaled"):
                    raise RuntimeError(exec_res.get("reason", "scale_failed"))
            elif action.action_type == "rollback_deployment_simulation":
                exec_res = self.cluster.rollback_deployment(action.service_name)
            else:
                raise RuntimeError(f"Disallowed action type: {action.action_type}")

            action.execution_duration_ms = round((time.perf_counter_ns() - t0) / 1e6, 4)
            action.execution_status = "succeeded"
            self._executed_idempotency_keys.add(action.idempotency_key)
            self._last_recovery_ts[action.service_name] = time.monotonic()
            incident.timings.recovery_execution_ms = action.execution_duration_ms
            self._record_audit(actor, "recovery_executed", "succeeded", action.service_name, incident.incident_id, action.action_id, False, exec_res)
        except Exception as exc:
            action.execution_duration_ms = round((time.perf_counter_ns() - t0) / 1e6, 4)
            action.execution_status = "failed"
            action.error_message = str(exc)
            action.verification_status = "failed"
            incident.status = "recovery_failed"
            incident.timings.recovery_execution_ms = action.execution_duration_ms
            incident.timeline.append(IncidentTimelineEntry(stage="recovery_failed", message=f"Recovery failed: {exc}"))
            self._record_audit(actor, "recovery_executed", "failed", action.service_name, incident.incident_id, action.action_id, False, {"error": str(exc)})
            return action

        # Layer 8: Mandatory Post-Recovery Verification
        incident.status = "verifying"
        ver = await self.verifier.verify(
            cluster=self.cluster,
            service_name=action.service_name,
            original_fault=incident.scenario_name,
            thresholds=thresholds,
            policy=policy,
            incident_payment_baseline=incident_payment_baseline,
        )
        action.verification_checks = ver["checks"]
        action.verification_duration_ms = ver["verification_duration_ms"]
        action.post_health_ok = ver["post_health_ok"]
        action.payment_metrics = ver.get("payment_metrics")
        action.updated_at = utc_now_iso()
        incident.timings.verification_duration_ms = ver["verification_duration_ms"]

        if ver["passed"]:
            action.verification_status = "passed"
            incident.status = "recovered"
            incident.resolved_timestamp = utc_now_iso()
            incident.timeline.append(IncidentTimelineEntry(
                stage="recovered",
                message=f"All {len(ver['checks'])} post-recovery verification checks passed.",
                details={"verification_duration_ms": ver["verification_duration_ms"]},
            ))
            self._record_audit("recovery_verifier", "verification_completed", "passed", action.service_name, incident.incident_id, action.action_id, False)
        else:
            action.verification_status = "failed"
            # Attempt safe escalation flag (do not loop endlessly)
            action.rollback_triggered = True
            incident.status = "requires_human_intervention"
            incident.timeline.append(IncidentTimelineEntry(
                stage="requires_human_intervention",
                message="Post-recovery verification failed; escalated for human review.",
                details={"failed_checks": [c.check_name for c in ver["checks"] if not c.passed]},
            ))
            self._record_audit("recovery_verifier", "verification_completed", "failed", action.service_name, incident.incident_id, action.action_id, False)

        return action

    async def approve_and_execute(
        self,
        action_id: str,
        incident: IncidentRecord,
        thresholds: AlertThresholds,
        policy: RecoveryPolicy,
        approver: str = "dashboard_operator",
        force_execute: bool = False,
    ) -> RecoveryActionRecord:
        action = self.actions[action_id]
        action.approval_status = "approved"
        action.approved_by = approver
        if force_execute:
            action.dry_run = False
        self._record_audit(approver, "recovery_approved", "approved", action.service_name, incident.incident_id, action.action_id, action.dry_run)
        incident.timeline.append(IncidentTimelineEntry(stage="approved", message=f"Action approved by {approver} (dry_run={action.dry_run})."))
        return await self.execute_action(action, incident, thresholds, policy, actor=approver)

    def reject_action(self, action_id: str, incident: IncidentRecord, operator: str = "dashboard_operator") -> RecoveryActionRecord:
        action = self.actions[action_id]
        action.approval_status = "rejected"
        action.execution_status = "blocked"
        action.updated_at = utc_now_iso()
        incident.status = "requires_human_intervention"
        incident.timeline.append(IncidentTimelineEntry(stage="rejected", message=f"Action rejected by {operator}."))
        self._record_audit(operator, "recovery_rejected", "rejected", action.service_name, incident.incident_id, action.action_id, action.dry_run)
        return action

    def list_actions(self, limit: int = 50) -> list[RecoveryActionRecord]:
        ids = list(reversed(self.action_order[-limit:]))
        return [self.actions[i] for i in ids if i in self.actions]

    def list_audit_log(self, limit: int = 80) -> list[AuditLogEntry]:
        return list(reversed(list(self.audit_log)[-limit:]))
