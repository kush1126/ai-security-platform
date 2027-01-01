"""Live-mutable, validated runtime configuration for ORBIT-X."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

REPO_ROOT = Path(__file__).resolve().parent.parent
DE_ROOT = REPO_ROOT / "ORBITX_DataEngineering"
if str(DE_ROOT) not in sys.path:
    sys.path.insert(0, str(DE_ROOT))

from synthetic_pipeline.config import CANONICAL_SERVICES  # noqa: E402

RUNTIME_DATA_DIR = REPO_ROOT / "orbitx_platform" / "runtime_data"


class AlertThresholds(BaseModel):
    error_rate_warning: float = Field(default=0.08, ge=0.01, le=1.0)
    error_rate_critical: float = Field(default=0.25, ge=0.02, le=1.0)
    latency_ms_warning: float = Field(default=150.0, ge=20.0, le=10000.0)
    latency_ms_critical: float = Field(default=350.0, ge=50.0, le=30000.0)
    cpu_warning: float = Field(default=75.0, ge=10.0, le=100.0)
    cpu_critical: float = Field(default=90.0, ge=20.0, le=100.0)
    consecutive_health_failures: int = Field(default=2, ge=1, le=10)


class RecoveryPolicy(BaseModel):
    dry_run_mode: bool = True
    allowed_actions: list[str] = Field(
        default_factory=lambda: [
            "restart_service_instance",
            "route_traffic_to_healthy_replica",
            "scale_service_within_limits",
            "rollback_deployment_simulation",
        ]
    )
    approval_required_actions: list[str] = Field(
        default_factory=lambda: [
            "rollback_deployment_simulation",
            "scale_service_within_limits",
        ]
    )
    require_approval_for_payment: bool = False
    max_replicas_per_service: int = Field(default=4, ge=1, le=10)
    cooldown_seconds: float = Field(default=8.0, ge=0.0, le=300.0)
    verification_probes: int = Field(default=3, ge=1, le=10)
    verification_interval_seconds: float = Field(default=0.25, ge=0.05, le=5.0)
    allow_payment_blind_retry: bool = Field(
        default=False,
        description="Safety lock: must remain False to prevent duplicate payment transactions.",
    )


class EventBusSettings(BaseModel):
    broker_mode: Literal["in_memory_stream", "redis_streams", "nats_jetstream", "kafka"] = "in_memory_stream"
    buffer_capacity: int = Field(default=4096, ge=64, le=100000)
    backpressure_policy: Literal["drop_oldest", "reject_newest"] = "drop_oldest"
    reorder_window_ms: int = Field(default=150, ge=0, le=5000)
    dedup_cache_size: int = Field(default=10000, ge=500, le=100000)
    max_retries: int = Field(default=3, ge=0, le=10)


class MonitoringSettings(BaseModel):
    traffic_interval_seconds: float = Field(default=0.5, ge=0.1, le=10.0)
    requests_per_tick: int = Field(default=2, ge=1, le=20)
    health_check_interval_seconds: float = Field(default=1.0, ge=0.2, le=30.0)
    inject_data_quality_defects: bool = False
    enabled_services: list[str] = Field(default_factory=lambda: list(CANONICAL_SERVICES))


class RCASettings(BaseModel):
    adapter_mode: Literal["mock_heuristic", "http_remote"] = "mock_heuristic"
    remote_endpoint_url: str = Field(
        default_factory=lambda: os.environ.get("ORBITX_RCA_ENDPOINT_URL", ""),
        description="Optional HTTP endpoint for Kush's future live microservice RCA service.",
    )
    remote_timeout_seconds: float = Field(default=3.0, ge=0.2, le=30.0)


class OrbitXSettings(BaseModel):
    monitoring: MonitoringSettings = Field(default_factory=MonitoringSettings)
    thresholds: AlertThresholds = Field(default_factory=AlertThresholds)
    recovery: RecoveryPolicy = Field(default_factory=RecoveryPolicy)
    event_bus: EventBusSettings = Field(default_factory=EventBusSettings)
    rca: RCASettings = Field(default_factory=RCASettings)
    webhook_url_configured: bool = False

    def model_post_init(self, __context: object) -> None:
        self.webhook_url_configured = bool(os.environ.get("ORBITX_ALERT_WEBHOOK_URL"))


def load_settings(settings_path: Path | None = None) -> OrbitXSettings:
    path = settings_path or (RUNTIME_DATA_DIR / "settings.json")
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return OrbitXSettings.model_validate(data)
        except Exception:
            pass
    return OrbitXSettings()


def save_settings(settings: OrbitXSettings, settings_path: Path | None = None) -> None:
    path = settings_path or (RUNTIME_DATA_DIR / "settings.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    # Never persist secrets into settings.json
    payload = settings.model_dump()
    payload.pop("webhook_url_configured", None)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
