"""Layer 4: Event-driven streaming bus with pluggable broker interface.

Active local prototype broker: `InMemoryEventStream` (zero external infra required).
Supports:
- Topic-based routing (`telemetry.raw`, `telemetry.validated`, `incidents.detected`, etc.)
- Bounded buffers & explicit backpressure policies (`drop_oldest`, `reject_newest`)
- Duplicate event filtering (bounded LRU seen-ID cache)
- Out-of-order event reorder buffer (configurable watermark window)
- Handler retries with exponential backoff + Dead-Letter Queue (DLQ)
- Measured event-processing latency & throughput counters

Also defines documented adapter contracts for Redis Streams, NATS JetStream, and Kafka
so Ashu can swap in external broker infrastructure later without changing callers.
"""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Literal, Protocol

from orbitx_platform.models import utc_now_iso

EventHandler = Callable[["BusEnvelope"], Awaitable[None]]


@dataclass
class BusEnvelope:
    topic: str
    event_id: str
    event_timestamp: str
    payload: Any
    published_at_ns: int = field(default_factory=time.perf_counter_ns)
    attempts: int = 0
    reordered: bool = False


class EventBroker(Protocol):
    """Pluggable broker contract implemented by in-memory and future external brokers."""

    mode: str

    def subscribe(self, topic: str, handler: EventHandler) -> None: ...
    async def publish(self, topic: str, event_id: str, payload: Any, event_timestamp: str | None = None) -> dict[str, Any]: ...
    async def flush(self) -> int: ...
    def stats(self) -> dict[str, Any]: ...


class InMemoryEventStream:
    """Bounded async event stream with dedup, reorder window, backpressure, retries, and DLQ."""

    mode = "in_memory_stream"

    def __init__(
        self,
        buffer_capacity: int = 4096,
        backpressure_policy: Literal["drop_oldest", "reject_newest"] = "drop_oldest",
        reorder_window_ms: int = 150,
        dedup_cache_size: int = 10000,
        max_retries: int = 3,
    ) -> None:
        self.buffer_capacity = buffer_capacity
        self.backpressure_policy = backpressure_policy
        self.reorder_window_ms = reorder_window_ms
        self.dedup_cache_size = dedup_cache_size
        self.max_retries = max_retries

        self._handlers: dict[str, list[EventHandler]] = {}
        self._buffer: deque[BusEnvelope] = deque()
        self._reorder_hold: list[BusEnvelope] = []
        self._seen_ids: OrderedDict[str, None] = OrderedDict()
        self._last_ts: dict[str, datetime] = {}
        self.dlq: deque[dict[str, Any]] = deque(maxlen=250)

        self._latencies_ms: deque[float] = deque(maxlen=500)
        self._published_total = 0
        self._processed_total = 0
        self._duplicates_dropped = 0
        self._backpressure_dropped = 0
        self._out_of_order_buffered = 0
        self._retries_total = 0
        self._dlq_total = 0
        self._by_topic: dict[str, int] = {}

    def reconfigure(
        self,
        buffer_capacity: int,
        backpressure_policy: Literal["drop_oldest", "reject_newest"],
        reorder_window_ms: int,
        dedup_cache_size: int,
        max_retries: int,
    ) -> None:
        self.buffer_capacity = buffer_capacity
        self.backpressure_policy = backpressure_policy
        self.reorder_window_ms = reorder_window_ms
        self.dedup_cache_size = dedup_cache_size
        self.max_retries = max_retries

    def subscribe(self, topic: str, handler: EventHandler) -> None:
        self._handlers.setdefault(topic, []).append(handler)

    def _is_duplicate(self, key: str) -> bool:
        if key in self._seen_ids:
            self._seen_ids.move_to_end(key)
            return True
        self._seen_ids[key] = None
        if len(self._seen_ids) > self.dedup_cache_size:
            self._seen_ids.popitem(last=False)
        return False

    def _parse_ts(self, ts_str: str | None) -> datetime:
        if not ts_str:
            return datetime.now(timezone.utc)
        try:
            dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except Exception:
            return datetime.now(timezone.utc)

    async def publish(
        self,
        topic: str,
        event_id: str,
        payload: Any,
        event_timestamp: str | None = None,
    ) -> dict[str, Any]:
        ts_str = event_timestamp or utc_now_iso()
        dedup_key = f"{topic}:{event_id}"
        if self._is_duplicate(dedup_key):
            self._duplicates_dropped += 1
            return {"accepted": False, "reason": "duplicate_event_id"}

        # Backpressure check
        if len(self._buffer) >= self.buffer_capacity:
            if self.backpressure_policy == "drop_oldest":
                self._buffer.popleft()
                self._backpressure_dropped += 1
            else:
                self._backpressure_dropped += 1
                return {"accepted": False, "reason": "backpressure_buffer_full"}

        envelope = BusEnvelope(topic=topic, event_id=event_id, event_timestamp=ts_str, payload=payload)
        self._published_total += 1
        self._by_topic[topic] = self._by_topic.get(topic, 0) + 1

        # Out-of-order detection & bounded hold for reorder sorting
        ts = self._parse_ts(ts_str)
        prev = self._last_ts.get(topic)
        if prev is not None and ts < prev and self.reorder_window_ms > 0:
            envelope.reordered = True
            self._out_of_order_buffered += 1
            self._reorder_hold.append(envelope)
            if len(self._reorder_hold) >= 8:
                self._release_reordered()
        else:
            self._last_ts[topic] = ts
            self._buffer.append(envelope)

        return {"accepted": True, "reordered": envelope.reordered}

    def _release_reordered(self) -> None:
        if not self._reorder_hold:
            return
        self._reorder_hold.sort(key=lambda e: self._parse_ts(e.event_timestamp))
        for env in self._reorder_hold:
            self._buffer.append(env)
        self._reorder_hold.clear()

    async def flush(self) -> int:
        """Drain buffered and reordered events through subscribed handlers with retries & DLQ."""
        self._release_reordered()
        processed = 0
        while self._buffer:
            env = self._buffer.popleft()
            handlers = self._handlers.get(env.topic, [])
            if not handlers:
                self._processed_total += 1
                processed += 1
                continue

            for handler in handlers:
                succeeded = False
                last_err: str | None = None
                for attempt in range(self.max_retries + 1):
                    env.attempts = attempt + 1
                    try:
                        await handler(env)
                        succeeded = True
                        break
                    except Exception as exc:
                        last_err = f"{type(exc).__name__}: {exc}"
                        if attempt < self.max_retries:
                            self._retries_total += 1
                            await asyncio.sleep(min(0.05, 0.005 * (2 ** attempt)))
                if not succeeded:
                    self._dlq_total += 1
                    self.dlq.append({
                        "failed_at": utc_now_iso(),
                        "topic": env.topic,
                        "event_id": env.event_id,
                        "attempts": env.attempts,
                        "error": last_err,
                        "payload_preview": str(env.payload)[:240],
                    })

            elapsed_ms = (time.perf_counter_ns() - env.published_at_ns) / 1e6
            self._latencies_ms.append(elapsed_ms)
            self._processed_total += 1
            processed += 1
        return processed

    def stats(self) -> dict[str, Any]:
        avg_ms = round(sum(self._latencies_ms) / len(self._latencies_ms), 4) if self._latencies_ms else 0.0
        p95_ms = 0.0
        if self._latencies_ms:
            s = sorted(self._latencies_ms)
            p95_ms = round(s[min(len(s) - 1, int(len(s) * 0.95))], 4)
        return {
            "broker_mode": self.mode,
            "is_external_broker": False,
            "buffer_capacity": self.buffer_capacity,
            "queue_depth": len(self._buffer) + len(self._reorder_hold),
            "backpressure_policy": self.backpressure_policy,
            "reorder_window_ms": self.reorder_window_ms,
            "published_total": self._published_total,
            "processed_total": self._processed_total,
            "duplicates_dropped": self._duplicates_dropped,
            "backpressure_dropped": self._backpressure_dropped,
            "out_of_order_buffered": self._out_of_order_buffered,
            "retries_total": self._retries_total,
            "dlq_total": self._dlq_total,
            "avg_processing_ms": avg_ms,
            "p95_processing_ms": p95_ms,
            "topics": dict(self._by_topic),
            "external_adapters": {
                "redis_streams": "adapter_stub_awaiting_docker_redis",
                "nats_jetstream": "adapter_stub_awaiting_docker_nats",
                "kafka": "adapter_stub_awaiting_docker_kafka",
            },
        }


class ExternalBrokerAdapterStub:
    """Placeholder contract documenting future Redis Streams / NATS / Kafka integration."""

    def __init__(self, mode: str) -> None:
        self.mode = mode

    def status(self) -> dict[str, str]:
        return {
            "broker_mode": self.mode,
            "status": "not_connected",
            "note": (
                f"External broker '{self.mode}' requires running infrastructure (Docker/cloud) "
                "owned by Ashu. Local prototype uses InMemoryEventStream via the same EventBroker interface."
            ),
        }
