"""Layer 2: OpenTelemetry SDK instrumentation & collector bridge.

Uses the genuine `opentelemetry-sdk` TracerProvider + custom SpanExporter to capture
distributed spans with real W3C trace_id/span_id/parent_span_id, timestamps, durations,
and status codes, emitting structured TelemetryEvent objects into the event bus.
"""

from __future__ import annotations

import contextlib
import time
import uuid
from datetime import datetime, timezone
from typing import Callable, Sequence

from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.trace import StatusCode

from orbitx_platform.models import TelemetryEvent


class OrbitXSpanExporter(SpanExporter):
    """Exports OpenTelemetry ReadableSpans as ORBIT-X TelemetryEvent records."""

    def __init__(self, emit_callback: Callable[[TelemetryEvent], None]) -> None:
        self._emit = emit_callback
        self.exported_spans: int = 0

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        for span in spans:
            ctx = span.get_span_context()
            parent = span.parent
            trace_id = f"{ctx.trace_id:032x}"
            span_id = f"{ctx.span_id:016x}"
            parent_span_id = f"{parent.span_id:016x}" if parent else None
            attrs = dict(span.attributes or {})
            start_ns = span.start_time or time.time_ns()
            end_ns = span.end_time or start_ns
            start_dt = datetime.fromtimestamp(start_ns / 1e9, tz=timezone.utc)
            dur_ms = float(attrs.get("orbitx.simulated_duration_ms", max(0.0, (end_ns - start_ns) / 1e6)))
            status_str = str(attrs.get("orbitx.status", "OK" if span.status.status_code != StatusCode.ERROR else "ERROR"))
            svc_name = str(attrs.get("service.name", "unknown"))

            event = TelemetryEvent(
                event_id=f"trc_{span_id}_{uuid.uuid4().hex[:6]}",
                modality="trace",
                timestamp=start_dt.isoformat(),
                ingested_at_ns=time.perf_counter_ns(),
                source_type="synthetic",
                trace_id=trace_id,
                correlation_id=trace_id,
                payload={
                    "trace_id": trace_id,
                    "span_id": span_id,
                    "parent_span_id": parent_span_id,
                    "service_name": svc_name,
                    "operation_name": span.name,
                    "start_timestamp": start_dt.isoformat(),
                    "duration_ms": round(dur_ms, 3),
                    "status": status_str,
                    "scenario_id": str(attrs.get("orbitx.scenario_id", "normal_operation")),
                    "incident_id": attrs.get("orbitx.incident_id"),
                },
            )
            self._emit(event)
            self.exported_spans += 1
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        return None


class OpenTelemetryCollector:
    """Wraps a real OpenTelemetry TracerProvider emitting traces, logs, and metrics."""

    def __init__(self, emit_callback: Callable[[TelemetryEvent], None]) -> None:
        self._emit = emit_callback
        self._exporter = OrbitXSpanExporter(emit_callback)
        resource = Resource.create({"service.namespace": "orbitx", "deployment.environment": "local-prototype"})
        self._provider = TracerProvider(resource=resource)
        self._provider.add_span_processor(SimpleSpanProcessor(self._exporter))
        self._tracer = self._provider.get_tracer("orbitx.telemetry.collector", "0.1.0")
        self.logs_emitted: int = 0
        self.metrics_emitted: int = 0

    @property
    def spans_emitted(self) -> int:
        return self._exporter.exported_spans

    def emit_trace_flow(self, flow_result: dict) -> str:
        """Emit nested OpenTelemetry spans + correlated logs for one simulated request flow."""
        steps = flow_result["steps"]
        if not steps:
            return ""
        root_step = steps[0]
        scenario_label = "unexpected_service_communication" if flow_result.get("unexpected_edge") else "live_stream"
        trace_id_hex = ""

        with contextlib.ExitStack() as stack:
            for idx, step in enumerate(steps):
                span = stack.enter_context(self._tracer.start_as_current_span(step["operation_name"]))
                if idx == 0:
                    trace_id_hex = f"{span.get_span_context().trace_id:032x}"
                span.set_attribute("service.name", step["emitted_service_name"])
                span.set_attribute("orbitx.simulated_duration_ms", step["duration_ms"])
                span.set_attribute("orbitx.status", step["status"])
                span.set_attribute("orbitx.scenario_id", scenario_label)
                if step.get("idempotency_key"):
                    span.set_attribute("payment.idempotency_key", step["idempotency_key"])
                if step["status"] != "OK":
                    span.set_status(StatusCode.ERROR, step.get("error_message") or step["status"])
                self._emit_log_for_step(step, trace_id_hex, scenario_label)

        return trace_id_hex

    def _emit_log_for_step(self, step: dict, trace_id: str, scenario_id: str) -> None:
        severity = "ERROR" if step["status"] in {"ERROR", "TIMEOUT"} else "INFO"
        if step.get("is_unexpected_edge"):
            severity = "WARN"
            msg = f"Unexpected direct call to database from frontend op={step['operation_name']} trace_id={trace_id}"
        elif step.get("error_message"):
            msg = f"{step['error_message']} op={step['operation_name']} duration_ms={step['duration_ms']}"
        else:
            msg = f"Handled {step['operation_name']} status={step['status']} duration_ms={step['duration_ms']}"

        event = TelemetryEvent(
            event_id=f"log_{uuid.uuid4().hex[:12]}",
            modality="log",
            timestamp=datetime.now(timezone.utc).isoformat(),
            ingested_at_ns=time.perf_counter_ns(),
            source_type="synthetic",
            trace_id=trace_id,
            correlation_id=trace_id,
            payload={
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "service_name": step["emitted_service_name"],
                "severity": severity,
                "message": msg,
                "trace_id": trace_id,
                "scenario_id": scenario_id,
                "incident_id": None,
            },
        )
        self._emit(event)
        self.logs_emitted += 1

    def emit_metrics(self, metric_rows: list[dict]) -> None:
        for row in metric_rows:
            event = TelemetryEvent(
                event_id=f"met_{row['service_name']}_{uuid.uuid4().hex[:10]}",
                modality="metric",
                timestamp=row["timestamp"],
                ingested_at_ns=time.perf_counter_ns(),
                source_type="synthetic",
                correlation_id=f"met:{row['service_name']}:{row['timestamp'][:19]}",
                payload=row,
            )
            self._emit(event)
            self.metrics_emitted += 1

    def stats(self) -> dict[str, int | str]:
        return {
            "sdk": "opentelemetry-sdk 1.37.0 (in-process TracerProvider + OrbitXSpanExporter)",
            "spans_emitted": self.spans_emitted,
            "logs_emitted": self.logs_emitted,
            "metrics_emitted": self.metrics_emitted,
        }

    def shutdown(self) -> None:
        self._provider.shutdown()
