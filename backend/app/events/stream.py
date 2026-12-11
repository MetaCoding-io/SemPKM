"""Unified multiplexed Server-Sent Events (SSE) stream for workspace updates.

Consolidates real-time workspace notifications onto a single HTTP connection
(``GET /api/events/stream``) to avoid HTTP/1.1 per-origin connection pool
exhaustion across browser tabs. Legacy ``/api/lint/stream`` and
``/api/context/stream`` endpoints remain intact for backward compatibility.

The stream discovers available broadcast managers on ``request.app.state``
(degrading gracefully when some or all are absent in isolated unit tests),
normalizes event names to typed ``<domain>:<action>`` channels, and emits
periodic ``: keepalive`` comments.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.config import TIMEOUT_DEFAULT, settings
from app.lint.broadcast import SSEEvent

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/events", tags=["events"])

# Module-level constant so tests can lower the keepalive timeout cleanly.
KEEPALIVE_INTERVAL: float = float(TIMEOUT_DEFAULT)

# Canonical mapping from legacy/un-namespaced event names to multiplexed names.
_EVENT_NAME_MAP: dict[str, str] = {
    "validation_complete": "lint:complete",
    "lint_complete": "lint:complete",
    "context_update": "context:update",
    "context_stale": "context:stale",
    "persona_switched": "persona:switched",
    "inference_complete": "inference:complete",
    "graph_event": "graph:event",
    "federation_inbox": "federation:inbox",
}

# Candidate app.state attribute names and their logical domain prefixes.
_BROADCAST_SOURCES: tuple[tuple[str, str], ...] = (
    ("lint_broadcast", "lint"),
    ("lint_stream", "lint"),
    ("validation_queue", "lint"),
    ("context_broadcast", "context"),
    ("inference_broadcast", "inference"),
    ("graph_broadcast", "graph"),
    ("event_bus", "bus"),
    ("workspace_event_bus", "bus"),
)


class WorkspaceEventBus:
    """Fan-out SSE broadcast manager for multiplexed workspace events.

    Follows the same subscriber-queue contract as ``LintBroadcast`` and
    ``ContextBroadcast`` so any service (inference, event store, federation,
    etc.) can publish typed ``SSEEvent`` messages directly.
    """

    def __init__(self, maxsize: int = 32) -> None:
        self._clients: set[asyncio.Queue[SSEEvent]] = set()
        self._maxsize = maxsize

    def subscribe(self) -> asyncio.Queue[SSEEvent]:
        """Register a new subscriber queue and return it."""
        q: asyncio.Queue[SSEEvent] = asyncio.Queue(maxsize=self._maxsize)
        self._clients.add(q)
        logger.debug("WorkspaceEventBus client subscribed (total: %d)", len(self._clients))
        return q

    def unsubscribe(self, q: asyncio.Queue[SSEEvent]) -> None:
        """Unregister a subscriber queue."""
        self._clients.discard(q)
        logger.debug("WorkspaceEventBus client unsubscribed (total: %d)", len(self._clients))

    async def publish(self, event: SSEEvent) -> None:
        """Broadcast an event to all subscribers, dropping slow full queues."""
        to_remove: list[asyncio.Queue[SSEEvent]] = []
        for q in list(self._clients):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                logger.warning("WorkspaceEventBus client queue full, dropping subscriber")
                to_remove.append(q)
        for q in to_remove:
            self._clients.discard(q)

    @property
    def client_count(self) -> int:
        """Return the number of active subscribers."""
        return len(self._clients)


def normalize_event_name(event_name: str, source: str = "bus") -> str:
    """Normalize a broadcaster event name to the multiplexed ``domain:action`` schema."""
    raw = (event_name or "").strip()
    if not raw:
        return f"{source}:event" if source != "bus" else "graph:event"
    if raw in _EVENT_NAME_MAP:
        return _EVENT_NAME_MAP[raw]
    if ":" in raw:
        return raw
    if source and source != "bus":
        return f"{source}:{raw}"
    return raw


def _discover_broadcasters(app_state: Any) -> list[tuple[str, Any]]:
    """Collect available pub/sub broadcasters from ``app.state``.

    Degrades gracefully if attributes are missing or do not expose the
    ``subscribe`` / ``unsubscribe`` methods (e.g., ``AsyncValidationQueue``
    without pub/sub methods, or minimal unit-test FastAPI apps).
    """
    discovered: list[tuple[str, Any]] = []
    seen_ids: set[int] = set()
    for attr_name, domain in _BROADCAST_SOURCES:
        candidate = getattr(app_state, attr_name, None)
        if candidate is None:
            continue
        if id(candidate) in seen_ids:
            continue
        if callable(getattr(candidate, "subscribe", None)) and callable(
            getattr(candidate, "unsubscribe", None)
        ):
            seen_ids.add(id(candidate))
            discovered.append((domain, candidate))
    return discovered


def _coerce_sse_event(item: Any, source: str) -> SSEEvent:
    """Coerce an incoming queue item into a normalized ``SSEEvent``."""
    if isinstance(item, SSEEvent):
        return SSEEvent(
            event=normalize_event_name(item.event, source),
            data=item.data if isinstance(item.data, dict) else {"value": item.data},
        )
    if isinstance(item, dict):
        event_name = normalize_event_name(str(item.get("event", "")), source)
        data = item.get("data", {})
        if not isinstance(data, dict):
            data = {"value": data}
        return SSEEvent(event=event_name, data=data)
    event_attr = getattr(item, "event", "")
    data_attr = getattr(item, "data", {})
    if not isinstance(data_attr, dict):
        data_attr = {"value": data_attr}
    return SSEEvent(
        event=normalize_event_name(str(event_attr), source),
        data=data_attr,
    )


@router.get("/stream")
async def unified_event_stream(
    request: Request,
    user: User = Depends(get_current_user),
):
    """Unified multiplexed SSE stream for workspace events.

    Subscribes to all available app-state event broadcasters
    (``lint_broadcast``, ``context_broadcast``, optional ``inference_broadcast``,
    ``graph_broadcast``, ``event_bus``) and streams normalized typed events:

    - ``event: lint:complete``
    - ``event: context:update`` / ``event: context:stale`` / ``event: persona:switched``
    - ``event: inference:complete``
    - ``event: graph:event``
    - ``: keepalive`` comments on idle timeout
    """
    shutdown_event: asyncio.Event = (
        getattr(request.app.state, "shutdown_event", None) or asyncio.Event()
    )
    broadcasters = _discover_broadcasters(request.app.state)

    async def event_generator():
        merged_queue: asyncio.Queue[SSEEvent] = asyncio.Queue(maxsize=64)
        subscriptions: list[tuple[Any, asyncio.Queue]] = []
        forward_tasks: list[asyncio.Task] = []

        async def _forward(src_queue: asyncio.Queue, domain: str) -> None:
            try:
                while not shutdown_event.is_set():
                    raw_item = await src_queue.get()
                    sse_event = _coerce_sse_event(raw_item, domain)
                    try:
                        merged_queue.put_nowait(sse_event)
                    except asyncio.QueueFull:
                        # Drop oldest unread event to make room for freshest state
                        try:
                            merged_queue.get_nowait()
                        except asyncio.QueueEmpty:
                            pass
                        try:
                            merged_queue.put_nowait(sse_event)
                        except asyncio.QueueFull:
                            pass
            except asyncio.CancelledError:
                return

        try:
            for domain, broadcaster in broadcasters:
                try:
                    src_q = broadcaster.subscribe()
                except Exception:
                    logger.warning(
                        "Failed to subscribe to SSE broadcaster domain=%s",
                        domain,
                        exc_info=True,
                    )
                    continue
                subscriptions.append((broadcaster, src_q))
                forward_tasks.append(asyncio.create_task(_forward(src_q, domain)))

            last_event_time = asyncio.get_running_loop().time()

            while not shutdown_event.is_set():
                if await request.is_disconnected():
                    break
                max_idle = float(getattr(settings, "sse_max_idle_seconds", 0) or 0)
                now = asyncio.get_running_loop().time()
                if max_idle > 0:
                    remaining_idle = max(0.0, max_idle - (now - last_event_time))
                    if remaining_idle <= 0:
                        yield 'retry: 15000\nevent: server:idle-close\ndata: {"reason":"idle_timeout"}\n\n'
                        break
                    wait_timeout = min(KEEPALIVE_INTERVAL, remaining_idle)
                else:
                    wait_timeout = KEEPALIVE_INTERVAL

                try:
                    get_task = asyncio.ensure_future(merged_queue.get())
                    shutdown_task = asyncio.ensure_future(shutdown_event.wait())
                    done, pending = await asyncio.wait(
                        {get_task, shutdown_task},
                        timeout=wait_timeout,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for task in pending:
                        task.cancel()
                    if pending:
                        await asyncio.gather(*pending, return_exceptions=True)
                    if shutdown_task in done:
                        break
                    if get_task in done:
                        last_event_time = asyncio.get_running_loop().time()
                        yield get_task.result().format()
                    else:
                        now = asyncio.get_running_loop().time()
                        if max_idle > 0 and (now - last_event_time) >= max_idle:
                            yield 'retry: 15000\nevent: server:idle-close\ndata: {"reason":"idle_timeout"}\n\n'
                            break
                        yield ": keepalive\n\n"
                except asyncio.CancelledError:
                    break
        finally:
            for task in forward_tasks:
                task.cancel()
            if forward_tasks:
                await asyncio.gather(*forward_tasks, return_exceptions=True)
            for broadcaster, src_q in subscriptions:
                try:
                    broadcaster.unsubscribe(src_q)
                except Exception:
                    logger.debug("Failed to unsubscribe SSE broadcaster", exc_info=True)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
