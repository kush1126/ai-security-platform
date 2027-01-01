"""Starlette + Uvicorn REST/WebSocket server for the ORBIT-X platform & dashboard."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket, WebSocketDisconnect

from orbitx_platform.config import OrbitXSettings
from orbitx_platform.engine import OrbitXPlatform
from orbitx_platform.microservices.simulator import FAULT_SCENARIOS
from orbitx_platform.models import PERMITTED_RECOVERY_ACTIONS

DASHBOARD_DIR = Path(__file__).resolve().parent.parent / "dashboard"


class ConnectionManager:
    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._clients.discard(ws)

    async def broadcast(self, event_type: str, data: dict[str, Any]) -> None:
        if not self._clients:
            return
        msg = json.dumps({"type": event_type, "data": data}, default=str)
        dead: list[WebSocket] = []
        for ws in list(self._clients):
            try:
                await ws.send_text(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._clients.discard(ws)


def create_app(platform: OrbitXPlatform | None = None, start_background: bool = True) -> Starlette:
    ws_manager = ConnectionManager()
    svc = platform or OrbitXPlatform(broadcast=ws_manager.broadcast)
    if platform is not None and platform._broadcast is None:
        platform._broadcast = ws_manager.broadcast

    @asynccontextmanager
    async def lifespan(app: Starlette):
        if start_background:
            svc.start_background()
        yield
        if start_background:
            await svc.stop_background()

    async def index(_req: Request) -> FileResponse:
        return FileResponse(DASHBOARD_DIR / "index.html")

    async def health(_req: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "service": "orbitx-realtime-platform", "broker_mode": svc.event_bus.mode, "rca_is_mock": svc.rca_adapter.is_mock})

    async def overview(_req: Request) -> JSONResponse:
        return JSONResponse(svc.get_overview())

    async def architecture(_req: Request) -> JSONResponse:
        return JSONResponse(svc.get_architecture_view())

    async def services_list(_req: Request) -> JSONResponse:
        return JSONResponse({
            "services": [s.model_dump() for s in svc.cluster.get_snapshots()],
            "scenarios": FAULT_SCENARIOS,
            "payment_ledger": svc.cluster.payment_ledger_integrity(),
        })

    async def inject_fault(req: Request) -> JSONResponse:
        body = await req.json()
        scenario = str(body.get("scenario", ""))
        target = body.get("target_service")
        try:
            res = svc.cluster.inject_fault(scenario, target_service=target)
            await svc.run_tick(requests=3)
            return JSONResponse({"ok": True, "result": res})
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def run_scenario(req: Request) -> JSONResponse:
        body = await req.json()
        scenario = str(body.get("scenario", "payment_unavailable"))
        execute_recovery = bool(body.get("execute_recovery", True))
        inject_defects = bool(body.get("inject_defects", False))
        try:
            res = await svc.run_scenario(scenario_name=scenario, execute_recovery=execute_recovery, inject_defects=inject_defects)
            return JSONResponse({"ok": True, "result": res})
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def incidents_list(_req: Request) -> JSONResponse:
        return JSONResponse({"incidents": [i.model_dump() for i in svc.alert_manager.list_incidents(limit=60)]})

    async def incident_detail(req: Request) -> JSONResponse:
        inc_id = req.path_params["incident_id"]
        inc = svc.alert_manager.incidents.get(inc_id)
        if not inc:
            return JSONResponse({"error": "Incident not found"}, status_code=404)
        return JSONResponse(inc.model_dump())

    async def alerts_list(_req: Request) -> JSONResponse:
        return JSONResponse({
            "alerts": [a.model_dump() for a in svc.alert_manager.list_alerts(limit=60)],
            "stats": svc.alert_manager.stats(),
        })

    async def alert_ack(req: Request) -> JSONResponse:
        alert_id = req.path_params["alert_id"]
        alert = svc.alert_manager.acknowledge_alert(alert_id)
        if not alert:
            return JSONResponse({"error": "Alert not found"}, status_code=404)
        return JSONResponse({"ok": True, "alert": alert.model_dump()})

    async def telemetry_view(req: Request) -> JSONResponse:
        service_filter = req.query_params.get("service")
        logs = list(reversed(svc.de_processor.logs))[:120]
        metrics = list(reversed(svc.de_processor.metrics))[:150]
        traces = svc.de_processor.get_grouped_traces(limit=25)
        if service_filter:
            logs = [l for l in logs if l["service_name"] == service_filter]
            metrics = [m for m in metrics if m["service_name"] == service_filter]
        return JSONResponse({
            "logs": logs[:80],
            "metrics": metrics[:120],
            "traces": traces,
            "correlated_windows": svc.de_processor.get_correlated_windows(limit=60),
            "unexpected_edges": list(reversed(svc.de_processor.unexpected_edges))[:40],
            "quarantine": list(reversed(svc.de_processor.quarantine))[:40],
            "de_stats": svc.de_processor.get_stats(),
            "event_bus_stats": svc.event_bus.stats(),
            "event_bus_dlq": list(reversed(svc.event_bus.dlq))[:20],
            "rcaeval_status": svc.de_processor.get_rcaeval_dataset_status(),
        })

    async def recovery_view(_req: Request) -> JSONResponse:
        return JSONResponse({
            "actions": [a.model_dump() for a in svc.recovery_engine.list_actions(limit=60)],
            "audit_log": [e.model_dump() for e in svc.recovery_engine.list_audit_log(limit=80)],
            "allowed_actions": list(PERMITTED_RECOVERY_ACTIONS),
            "policy": svc.settings.recovery.model_dump(),
            "payment_ledger": svc.cluster.payment_ledger_integrity(),
        })

    async def approve_action(req: Request) -> JSONResponse:
        action_id = req.path_params["action_id"]
        action = svc.recovery_engine.actions.get(action_id)
        if not action:
            return JSONResponse({"error": "Action not found"}, status_code=404)
        inc = svc.alert_manager.incidents.get(action.incident_id)
        if not inc:
            return JSONResponse({"error": "Incident not found"}, status_code=404)
        body = {}
        try:
            body = await req.json()
        except Exception:
            pass
        force_execute = bool(body.get("force_execute", True))
        updated = await svc.recovery_engine.approve_and_execute(
            action_id=action_id,
            incident=inc,
            thresholds=svc.settings.thresholds,
            policy=svc.settings.recovery,
            approver="dashboard_operator",
            force_execute=force_execute,
        )
        svc.alert_manager.close_fingerprint_if_resolved(inc)
        await ws_manager.broadcast("incident", inc.model_dump())
        await ws_manager.broadcast("overview", svc.get_overview())
        return JSONResponse({"ok": True, "action": updated.model_dump(), "incident": inc.model_dump()})

    async def reject_action(req: Request) -> JSONResponse:
        action_id = req.path_params["action_id"]
        action = svc.recovery_engine.actions.get(action_id)
        if not action:
            return JSONResponse({"error": "Action not found"}, status_code=404)
        inc = svc.alert_manager.incidents.get(action.incident_id)
        if not inc:
            return JSONResponse({"error": "Incident not found"}, status_code=404)
        updated = svc.recovery_engine.reject_action(action_id=action_id, incident=inc, operator="dashboard_operator")
        svc.alert_manager.close_fingerprint_if_resolved(inc)
        await ws_manager.broadcast("incident", inc.model_dump())
        return JSONResponse({"ok": True, "action": updated.model_dump(), "incident": inc.model_dump()})

    async def execute_dryrun_action(req: Request) -> JSONResponse:
        """Promote a dry-run simulated action to an actual isolated-simulation execution."""
        action_id = req.path_params["action_id"]
        action = svc.recovery_engine.actions.get(action_id)
        if not action:
            return JSONResponse({"error": "Action not found"}, status_code=404)
        inc = svc.alert_manager.incidents.get(action.incident_id)
        if not inc:
            return JSONResponse({"error": "Incident not found"}, status_code=404)
        action.dry_run = False
        if action.approval_required and action.approval_status == "pending":
            action.approval_status = "approved"
            action.approved_by = "dashboard_operator"
        updated = await svc.recovery_engine.execute_action(
            action=action,
            incident=inc,
            thresholds=svc.settings.thresholds,
            policy=svc.settings.recovery,
            actor="dashboard_operator",
        )
        svc.alert_manager.close_fingerprint_if_resolved(inc)
        await ws_manager.broadcast("incident", inc.model_dump())
        await ws_manager.broadcast("overview", svc.get_overview())
        return JSONResponse({"ok": True, "action": updated.model_dump(), "incident": inc.model_dump()})

    async def get_settings(_req: Request) -> JSONResponse:
        return JSONResponse(svc.settings.model_dump())

    async def put_settings(req: Request) -> JSONResponse:
        try:
            body = await req.json()
            new_cfg = OrbitXSettings.model_validate(body)
            saved = svc.update_settings(new_cfg)
            return JSONResponse({"ok": True, "settings": saved.model_dump()})
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=422)

    async def performance(_req: Request) -> JSONResponse:
        return JSONResponse(svc.get_performance_metrics())

    async def verification_status(_req: Request) -> JSONResponse:
        return JSONResponse(svc.get_system_verification())

    async def verification_health_check(_req: Request) -> JSONResponse:
        return JSONResponse(svc.run_system_health_check())

    async def verification_reports(_req: Request) -> JSONResponse:
        return JSONResponse({"reports": list(reversed(list(svc.verification_reports)))})

    async def verification_run_all(req: Request) -> JSONResponse:
        body = {}
        try:
            body = await req.json()
        except Exception:
            pass
        execute_recovery = bool(body.get("execute_recovery", True))
        scenarios = [
            "normal_operation",
            "payment_unavailable",
            "high_latency",
            "database_connection_failure",
            "elevated_error_rate",
            "health_check_failure",
        ]
        prev_cooldown = svc.settings.recovery.cooldown_seconds
        results: list[dict[str, Any]] = []
        try:
            # Allow sequential isolated verification scenarios without waiting on cooldown
            svc.settings.recovery.cooldown_seconds = 0.0
            for scn in scenarios:
                results.append(await svc.run_scenario(scn, execute_recovery=execute_recovery, inject_defects=True))
        finally:
            svc.settings.recovery.cooldown_seconds = prev_cooldown
        passed_n = sum(1 for r in results if r["status"] == "PASSED")
        return JSONResponse({"ok": True, "passed": passed_n, "total": len(results), "reports": results})

    async def ws_endpoint(ws: WebSocket) -> None:
        await ws_manager.connect(ws)
        try:
            await ws.send_text(json.dumps({"type": "overview", "data": svc.get_overview()}, default=str))
            while True:
                # Keep socket alive without tight polling
                await ws.receive_text()
        except (WebSocketDisconnect, asyncio.CancelledError):
            ws_manager.disconnect(ws)
        except Exception:
            ws_manager.disconnect(ws)

    routes = [
        Route("/", index),
        Route("/api/health", health),
        Route("/api/overview", overview),
        Route("/api/architecture", architecture),
        Route("/api/services", services_list),
        Route("/api/services/inject-fault", inject_fault, methods=["POST"]),
        Route("/api/scenarios/run", run_scenario, methods=["POST"]),
        Route("/api/incidents", incidents_list),
        Route("/api/incidents/{incident_id}", incident_detail),
        Route("/api/alerts", alerts_list),
        Route("/api/alerts/{alert_id}/ack", alert_ack, methods=["POST"]),
        Route("/api/telemetry", telemetry_view),
        Route("/api/recovery", recovery_view),
        Route("/api/recovery/actions/{action_id}/approve", approve_action, methods=["POST"]),
        Route("/api/recovery/actions/{action_id}/reject", reject_action, methods=["POST"]),
        Route("/api/recovery/actions/{action_id}/execute", execute_dryrun_action, methods=["POST"]),
        Route("/api/settings", get_settings, methods=["GET"]),
        Route("/api/settings", put_settings, methods=["PUT"]),
        Route("/api/performance", performance),
        Route("/api/verification/status", verification_status),
        Route("/api/verification/health-check", verification_health_check, methods=["POST"]),
        Route("/api/verification/reports", verification_reports),
        Route("/api/verification/run-all", verification_run_all, methods=["POST"]),
        WebSocketRoute("/ws", ws_endpoint),
        Mount("/static", StaticFiles(directory=str(DASHBOARD_DIR)), name="static"),
    ]
    return Starlette(routes=routes, lifespan=lifespan)


app = create_app()
