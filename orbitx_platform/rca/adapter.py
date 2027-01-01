"""Layer 5: AI/ML Root-Cause Analysis integration interface & clearly labelled mock adapter.

IMPORTANT HONESTY NOTE:
Inspection of Kush's branch (`origin/feature/kush-ai-engine`) shows `sentinel-ai-engine`
is currently a **phishing URL classification model** (PhiUSIIL dataset, 35 URL-only features),
NOT a microservice root-cause analysis (RCA) model.

We do NOT overwrite Kush's work or claim our mock adapter is genuine AI.
- `RCAModelAdapter` defines the exact integration contract for Kush's future live RCA model.
- `HttpRCAModelAdapter` connects over HTTP once that service is available.
- `MockHeuristicRCAAdapter` is clearly marked `is_mock=True` and `model_type="mock_heuristic_adapter"`
  for local end-to-end architecture testing only.
"""

from __future__ import annotations

import time
from collections import deque
from typing import Any, Protocol

import httpx

from orbitx_platform.models import RCAEvidenceItem, RCAInputPayload, RCAResult

MOCK_DISCLAIMER = (
    "MOCK/HEURISTIC ADAPTER ONLY — NOT a genuine AI/ML prediction. "
    "Awaiting Kush's microservice RCA model integration via HttpRCAModelAdapter."
)


def kush_branch_integration_status() -> dict[str, Any]:
    return {
        "owner": "Kush",
        "branch": "origin/feature/kush-ai-engine",
        "existing_module": "sentinel-ai-engine",
        "existing_model_purpose": "Phishing URL detection (PhiUSIIL, 35 URL-only features, PyTorch MLP / XGBoost / RF / LogReg)",
        "microservice_rca_model_ready": False,
        "integration_contract": "POST {ORBITX_RCA_ENDPOINT_URL}/rca/analyze accepting RCAInputPayload -> returning RCAResult",
        "active_adapter": "MockHeuristicRCAAdapter (is_mock=True)",
    }


class RCAModelAdapter(Protocol):
    """Contract that Kush's future microservice RCA model or HTTP adapter implements."""

    name: str
    is_mock: bool

    async def analyze(self, payload: RCAInputPayload) -> RCAResult: ...


class MockHeuristicRCAAdapter:
    """Deterministic, clearly-labelled mock RCA adapter for prototype development & testing."""

    name = "mock-heuristic-rca-v0"
    is_mock = True

    async def analyze(self, payload: RCAInputPayload) -> RCAResult:
        t0 = time.perf_counter_ns()
        metrics = payload.service_metrics_snapshot
        trigger = payload.trigger_service

        # Build adjacency map for upstream/downstream impact traversal
        outbound: dict[str, list[str]] = {}
        inbound: dict[str, list[str]] = {}
        for src, dst in payload.dependency_edges:
            outbound.setdefault(src, []).append(dst)
            inbound.setdefault(dst, []).append(src)

        evidence: list[RCAEvidenceItem] = []

        # Detect unexpected direct edges first (only genuine canonical services)
        real_unexpected = [
            e for e in payload.unexpected_edges
            if e.get("caller_service") in metrics and e.get("callee_service") in metrics
        ]
        if real_unexpected:
            edge = real_unexpected[-1]
            caller = edge["caller_service"]
            callee = edge["callee_service"]
            evidence.append(RCAEvidenceItem(
                modality="trace",
                service_name=caller,
                summary=f"Unexpected cross-service call detected: {caller} -> {callee} ({edge['operation_name']})",
                timestamp=edge.get("timestamp_utc"),
                value=f"{caller}->{callee}",
            ))
            related = sorted({caller, callee, *inbound.get(caller, []), *outbound.get(callee, [])} - {caller})
            latency_ms = (time.perf_counter_ns() - t0) / 1e6
            return RCAResult(
                incident_id=payload.incident_id,
                suspected_root_cause=f"Unexpected direct service communication ({caller} -> {callee}) bypassing expected dependency path.",
                affected_service=caller,
                related_services=related,
                supporting_evidence=evidence,
                confidence_score=None,
                confidence_note="Confidence omitted: mock rule-based adapter does not produce calibrated AI probabilities.",
                recommended_recovery_action="rollback_deployment_simulation",
                recommended_reason="Revert suspected misrouted service configuration in isolated test environment.",
                model_name=self.name,
                model_type="mock_heuristic_adapter",
                is_mock=True,
                disclaimer=MOCK_DISCLAIMER,
                analysis_latency_ms=round(latency_ms, 4),
            )

        # Score candidate services by observed downstream anomaly signals (preferring deepest unhealthy dependency)
        def _anomaly_score(svc: str) -> float:
            m = metrics.get(svc, {})
            score = 0.0
            if not m.get("health_check_ok", True):
                score += 6.0
            score += float(m.get("error_rate") or 0.0) * 8.0
            if float(m.get("response_latency_ms") or 0.0) >= 150.0:
                score += 3.0
            if float(m.get("cpu_usage") or 0.0) >= 85.0:
                score += 1.5
            # Slight preference for callee/dependency over caller when both show errors
            if svc in ("database", "payment", "auth", "user", "order"):
                score += 0.5
            return score

        candidates = sorted(metrics.keys(), key=_anomaly_score, reverse=True)
        root_svc = candidates[0] if candidates and _anomaly_score(candidates[0]) > 1.0 else trigger
        rm = metrics.get(root_svc, {})

        # Collect concrete telemetry evidence strictly from payload (never invented)
        svc_error_logs = [lg for lg in payload.recent_error_logs if lg.get("service_name") == root_svc]
        svc_error_traces = [tr for tr in payload.recent_error_traces if tr.get("service_name") == root_svc]
        has_observed_503 = any("503" in str(lg.get("message", "")) for lg in svc_error_logs)
        has_observed_500 = any("500" in str(lg.get("message", "")) for lg in svc_error_logs)

        if not rm.get("health_check_ok", True):
            evidence.append(RCAEvidenceItem(
                modality="metric",
                service_name=root_svc,
                summary=f"[observed:metric] Health check probe failing on {root_svc}",
                value=False,
            ))
        if (rm.get("error_rate") is not None) and float(rm["error_rate"]) >= 0.08:
            evidence.append(RCAEvidenceItem(
                modality="metric",
                service_name=root_svc,
                summary=f"[observed:metric] Elevated error rate observed: {float(rm['error_rate']) * 100:.1f}%",
                value=rm["error_rate"],
            ))
        if (rm.get("response_latency_ms") is not None) and float(rm["response_latency_ms"]) >= 150.0:
            evidence.append(RCAEvidenceItem(
                modality="metric",
                service_name=root_svc,
                summary=f"[observed:metric] High response latency observed: {float(rm['response_latency_ms']):.1f} ms",
                value=rm["response_latency_ms"],
            ))
        for lg in svc_error_logs[:3]:
            evidence.append(RCAEvidenceItem(
                modality="log",
                service_name=root_svc,
                summary=f"[observed:log] {lg.get('message', 'Error log')}",
                timestamp=lg.get("timestamp_utc"),
            ))
        for tr in svc_error_traces[:2]:
            evidence.append(RCAEvidenceItem(
                modality="trace",
                service_name=root_svc,
                summary=f"[observed:trace] Span {tr.get('operation_name')} returned {tr.get('status')} ({tr.get('duration_ms')} ms)",
                timestamp=tr.get("start_timestamp_utc"),
                value=tr.get("duration_ms"),
            ))

        # BFS upstream callers impacted by root_svc
        impacted: list[str] = []
        queue = deque([root_svc])
        seen = {root_svc}
        while queue:
            cur = queue.popleft()
            for caller in inbound.get(cur, []):
                if caller not in seen:
                    seen.add(caller)
                    impacted.append(caller)
                    queue.append(caller)

        if impacted:
            evidence.append(RCAEvidenceItem(
                modality="dependency_graph",
                service_name=root_svc,
                summary=f"[inferred:dependency_graph] Upstream callers potentially impacted: {', '.join(impacted)}",
                value=impacted,
            ))

        # Build concise observed-evidence source string so every explanation cites what actually existed
        obs_parts: list[str] = []
        if not rm.get("health_check_ok", True):
            obs_parts.append("health_check_probe")
        if svc_error_logs:
            obs_parts.append(f"{len(svc_error_logs)}_error_log(s)")
        if svc_error_traces:
            obs_parts.append(f"{len(svc_error_traces)}_error_trace(s)")
        if (rm.get("error_rate") is not None) and float(rm["error_rate"]) >= 0.08:
            obs_parts.append("error_rate_metric")
        if (rm.get("response_latency_ms") is not None) and float(rm["response_latency_ms"]) >= 150.0:
            obs_parts.append("latency_metric")
        evidence_source_tag = ", ".join(obs_parts) if obs_parts else "trigger_signal_only"

        # Determine mock suspected cause & recovery recommendation strictly from observed evidence
        err_rate = float(rm.get("error_rate") or 0.0)
        lat_ms = float(rm.get("response_latency_ms") or 0.0)
        health_ok = bool(rm.get("health_check_ok", True))
        fault_hint = str(rm.get("active_fault") or payload.trigger_reason).lower()
        has_request_errors = bool(svc_error_logs or svc_error_traces)

        if "elevated_error_rate" in fault_hint or ("canary" in str(rm.get("active_version", ""))):
            err_detail = "HTTP 500 errors observed" if has_observed_500 else ("request errors observed" if has_request_errors else "elevated error-rate metric observed")
            cause = (
                f"Observed ({evidence_source_tag}): {err_detail} on {root_svc} "
                f"(active version: {rm.get('active_version', 'unknown')}). "
                f"Inferred: faulty deployment causing regression."
            )
            action = "rollback_deployment_simulation"
            reason = f"Error signal ({err_rate * 100:.1f}%) on {rm.get('active_version', 'unknown')} sourced from [{evidence_source_tag}]; rolling back isolates the regression."
        elif "high_latency" in fault_hint or (health_ok and lat_ms >= 150.0):
            cause = (
                f"Observed ({evidence_source_tag}): elevated latency on {root_svc} ({lat_ms:.1f} ms). "
                f"Inferred: capacity/latency saturation propagating to upstream callers."
            )
            action = "scale_service_within_limits"
            reason = f"Latency threshold breached (sourced from [{evidence_source_tag}]); adding a replica within limits reduces queuing latency."
        elif not health_ok and root_svc == "payment":
            if has_observed_503:
                obs_clause = f"health-check failure and observed HTTP 503 error log(s)/trace(s) ({len(svc_error_logs)} log(s), {len(svc_error_traces)} trace(s))"
            elif has_request_errors:
                obs_clause = f"health-check failure and observed request error telemetry ({len(svc_error_logs)} log(s), {len(svc_error_traces)} trace(s))"
            else:
                obs_clause = "health-check failure only (no HTTP error logs or error traces observed in correlated window)"
            cause = (
                f"Observed ({evidence_source_tag}): {obs_clause} on {root_svc}. "
                f"Inferred: primary {root_svc} instance unavailable."
            )
            action = "route_traffic_to_healthy_replica"
            reason = f"Evidence [{evidence_source_tag}] indicates unhealthy primary {root_svc} instance; shifting traffic to a healthy replica avoids blind payment retries and preserves transaction idempotency."
        elif not health_ok and root_svc == "database":
            obs_clause = f"health-check failure with {len(svc_error_logs)} error log(s) and {len(svc_error_traces)} error trace(s)" if has_request_errors else "health-check failure only (no error logs or traces observed)"
            cause = (
                f"Observed ({evidence_source_tag}): {obs_clause} on {root_svc}. "
                f"Inferred: database instance/connection failure."
            )
            action = "restart_service_instance"
            reason = f"Evidence [{evidence_source_tag}] indicates unhealthy {root_svc} instance; controlled restart clears simulated failure state before verification."
        elif not health_ok:
            obs_clause = f"health-check failure with {len(svc_error_logs)} error log(s) and {len(svc_error_traces)} error trace(s)" if has_request_errors else "health-check failure only (no error logs or traces observed)"
            cause = (
                f"Observed ({evidence_source_tag}): {obs_clause} on {root_svc}. "
                f"Inferred: readiness/liveness failure on {root_svc} instance."
            )
            action = "restart_service_instance"
            reason = f"Evidence [{evidence_source_tag}] shows failing {root_svc} health check; controlled restart restores the instance without altering cluster topology."
        else:
            cause = (
                f"Observed ({evidence_source_tag}): anomaly signals on {root_svc} "
                f"(error_rate={err_rate * 100:.1f}%, latency={lat_ms:.1f} ms). "
                f"Inferred: degraded service requiring inspection."
            )
            action = "restart_service_instance"
            reason = f"Safe controlled restart recommended from [{evidence_source_tag}] pending live AI/ML model confirmation."

        latency_ms = (time.perf_counter_ns() - t0) / 1e6
        return RCAResult(
            incident_id=payload.incident_id,
            suspected_root_cause=cause,
            affected_service=root_svc,
            related_services=impacted,
            supporting_evidence=evidence,
            confidence_score=None,
            confidence_note="Confidence omitted: mock heuristic adapter does not output genuine calibrated AI probabilities.",
            recommended_recovery_action=action,
            recommended_reason=reason,
            model_name=self.name,
            model_type="mock_heuristic_adapter",
            is_mock=True,
            disclaimer=MOCK_DISCLAIMER,
            analysis_latency_ms=round(latency_ms, 4),
        )


class HttpRCAModelAdapter:
    """HTTP adapter for plugging in Kush's future live microservice RCA service."""

    is_mock = False

    def __init__(self, endpoint_url: str, timeout_seconds: float = 3.0) -> None:
        self.endpoint_url = endpoint_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.name = f"remote-rca({self.endpoint_url})"

    async def analyze(self, payload: RCAInputPayload) -> RCAResult:
        t0 = time.perf_counter_ns()
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.post(f"{self.endpoint_url}/rca/analyze", json=payload.model_dump())
            resp.raise_for_status()
            data = resp.json()
        data["analysis_latency_ms"] = round((time.perf_counter_ns() - t0) / 1e6, 4)
        data["is_mock"] = False
        data["model_type"] = "remote_ai_model"
        return RCAResult.model_validate(data)
