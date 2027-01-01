"""Layer 8: Recovery Verification checking health, error rate, latency & original signal."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from orbitx_platform.config import AlertThresholds, RecoveryPolicy
from orbitx_platform.microservices.simulator import MicroservicesCluster
from orbitx_platform.models import VerificationCheck


class RecoveryVerifier:
    """Runs post-recovery probes before allowing an incident to transition to `recovered`."""

    async def verify(
        self,
        cluster: MicroservicesCluster,
        service_name: str,
        original_fault: str | None,
        thresholds: AlertThresholds,
        policy: RecoveryPolicy,
        incident_payment_baseline: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        t0 = time.perf_counter_ns()
        pre_pay = incident_payment_baseline or cluster.payment_ledger_integrity()
        probe_errors = 0
        probe_latencies: list[float] = []
        health_ok = True

        # Generate controlled synthetic verification probes through the recovered service
        flow_map = {"auth": "login", "user": "profile", "payment": "checkout", "order": "checkout", "database": "checkout", "frontend": "checkout"}
        flow_type = flow_map.get(service_name, "checkout")

        for idx in range(policy.verification_probes):
            health = cluster.check_health(service_name)
            if not health["healthy"]:
                health_ok = False
            flow = cluster.simulate_request_flow(flow_type=flow_type)
            for step in flow["steps"]:
                if step["service_name"] == service_name:
                    probe_latencies.append(step["duration_ms"])
                    if step["status"] != "OK":
                        probe_errors += 1
            if idx < policy.verification_probes - 1:
                await asyncio.sleep(policy.verification_interval_seconds)

        # Final health check & active fault state check
        final_health = cluster.check_health(service_name)
        health_ok = health_ok and final_health["healthy"]
        avg_lat = round(sum(probe_latencies) / len(probe_latencies), 2) if probe_latencies else 0.0
        err_rate = round(probe_errors / len(probe_latencies), 4) if probe_latencies else 0.0
        fault_cleared = final_health["active_fault"] is None or (original_fault is not None and final_health["active_fault"] != original_fault)

        checks = [
            VerificationCheck(
                check_name="service_health_probe",
                passed=health_ok,
                observed_value=health_ok,
                threshold=True,
                detail=f"{final_health['routed_healthy_replicas']}/{final_health['total_replicas']} routed healthy replicas",
            ),
            VerificationCheck(
                check_name="error_rate_below_threshold",
                passed=err_rate < thresholds.error_rate_warning,
                observed_value=err_rate,
                threshold=f"< {thresholds.error_rate_warning}",
                detail=f"Observed {err_rate * 100:.1f}% error rate across {len(probe_latencies)} verification probes",
            ),
            VerificationCheck(
                check_name="latency_below_threshold",
                passed=avg_lat < thresholds.latency_ms_warning,
                observed_value=avg_lat,
                threshold=f"< {thresholds.latency_ms_warning} ms",
                detail=f"Observed {avg_lat:.1f} ms average latency across probes",
            ),
            VerificationCheck(
                check_name="original_incident_cleared",
                passed=fault_cleared,
                observed_value=final_health["active_fault"],
                threshold=None,
                detail="Original fault state no longer active" if fault_cleared else f"Fault still active: {final_health['active_fault']}",
            ),
        ]

        payment_metrics: dict[str, int] | None = None
        if service_name == "payment":
            integrity = cluster.payment_ledger_integrity()
            inc_auth = integrity["unique_payments_authorized"] - pre_pay.get("unique_payments_authorized", 0)
            inc_dups = integrity["duplicate_transactions_created"] - pre_pay.get("duplicate_transactions_created", 0)
            inc_prev = integrity["duplicate_payments_prevented"] - pre_pay.get("duplicate_payments_prevented", 0)
            payment_metrics = {
                "current_incident_authorized_transactions": inc_auth,
                "current_incident_duplicate_transactions": inc_dups,
                "current_incident_duplicates_prevented": inc_prev,
                "session_authorized_transactions": integrity["unique_payments_authorized"],
                "session_duplicate_transactions": integrity["duplicate_transactions_created"],
                "session_duplicates_prevented": integrity["duplicate_payments_prevented"],
            }
            checks.append(
                VerificationCheck(
                    check_name="payment_idempotency_integrity",
                    passed=inc_dups == 0 and integrity["duplicate_transactions_created"] == 0,
                    observed_value=inc_dups,
                    threshold=0,
                    detail=(
                        f"Incident: {inc_auth} authorized, {inc_dups} duplicate(s) (prevented={inc_prev}); "
                        f"Session: {integrity['unique_payments_authorized']} authorized, "
                        f"{integrity['duplicate_transactions_created']} duplicate(s)"
                    ),
                )
            )

        all_passed = all(c.passed for c in checks)
        duration_ms = round((time.perf_counter_ns() - t0) / 1e6, 4)
        return {
            "passed": all_passed,
            "post_health_ok": health_ok,
            "checks": checks,
            "verification_duration_ms": duration_ms,
            "payment_metrics": payment_metrics,
        }
