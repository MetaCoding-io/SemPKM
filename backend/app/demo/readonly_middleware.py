"""Mode A read-only enforcement middleware for public DEMO_MODE instances.

Pure ASGI middleware (never buffers SSE streams) that activates only when
``settings.demo_mode`` is True.

Policy:
- Safe HTTP methods (GET, HEAD, OPTIONS) always pass through.
- Mutating methods (POST, PUT, DELETE, PATCH, etc.) are rejected with
  HTTP 403 ``{"error": "Demo instance is read-only"}`` unless the request
  is a POST to an explicitly allowlisted endpoint:
  1. Read-only query / canvas evaluation endpoints (no persistent writes).
  2. Interactive LLM endpoints (Copilot, Canvas Convo, AI helpers),
     protected by an in-memory per-IP per-minute rate limit and a global
     UTC-daily request cap so public demo visitors can try AI features
     without exhausting provider quotas.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections import defaultdict, deque
from datetime import datetime, timezone

from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import settings

logger = logging.getLogger(__name__)

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

# POST paths that perform read-only queries / evaluations without mutating state.
_READONLY_POST_PATHS = frozenset({
    "/api/sparql",
    "/api/canvas/nodes-meta",
    "/api/canvas/resolve-wikilinks",
    "/api/canvas/batch-edges",
    "/api/canvas/smart-frame/query",
    "/api/canvas/nodes-properties",
})

_READONLY_POST_REGEXES = (
    re.compile(
        r"^/api/canvas/[^/]+/(?:evaluate-rules|structure-lens|graph-diff|patterns/detect|linearize|lens-frames/run)$"
    ),
)

# POST paths that invoke an LLM provider (allowed in Mode A, but rate/budget limited).
_LLM_POST_PATHS = frozenset({
    "/api/copilot/chat",
    "/browser/llm/chat/stream",
    "/api/llm/stream",
    "/api/canvas/convo/turn",
    "/api/ai/summarize",
    "/api/ai/detect-claims",
    "/api/ai/match-claims",
    "/api/ai/suggest-relationships",
})

_LLM_POST_REGEXES = (
    re.compile(r"^/api/canvas/[^/]+/generate-diagram$"),
)


def is_readonly_post_allowed(path: str) -> bool:
    """Return True if *path* is an allowlisted read-only POST route."""
    if path in _READONLY_POST_PATHS:
        return True
    return any(rx.match(path) for rx in _READONLY_POST_REGEXES)


def is_llm_post_allowed(path: str) -> bool:
    """Return True if *path* is an allowlisted LLM POST route."""
    if path in _LLM_POST_PATHS:
        return True
    return any(rx.match(path) for rx in _LLM_POST_REGEXES)


def _extract_client_ip(scope: Scope) -> str:
    """Extract client IP, honoring X-Forwarded-For when behind Caddy/nginx."""
    for name, value in scope.get("headers") or ():
        if name.lower() == b"x-forwarded-for":
            first = value.decode("latin-1", errors="ignore").split(",")[0].strip()
            if first:
                return first
    client = scope.get("client")
    if client and client[0]:
        return str(client[0])
    return "unknown"


class DemoLLMBudgetTracker:
    """In-memory per-IP per-minute rate limiter and global UTC-day budget cap."""

    def __init__(self) -> None:
        self._ip_windows: dict[str, deque[float]] = defaultdict(deque)
        self._budget_day: str = ""
        self._daily_count: int = 0

    def reset(self) -> None:
        """Clear all counters (useful in tests)."""
        self._ip_windows.clear()
        self._budget_day = ""
        self._daily_count = 0

    def check_and_record(
        self,
        client_ip: str,
        *,
        per_minute_limit: int,
        daily_limit: int,
        now: float | None = None,
    ) -> tuple[bool, str, int]:
        """Validate limits and record one LLM request if allowed.

        Returns ``(allowed, error_message, retry_after_seconds)``.
        """
        ts = time.monotonic() if now is None else now
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        if self._budget_day != today:
            self._budget_day = today
            self._daily_count = 0

        if daily_limit > 0 and self._daily_count >= daily_limit:
            return (
                False,
                "Demo AI daily budget reached. Please try again tomorrow.",
                3600,
            )

        if per_minute_limit > 0:
            window = self._ip_windows[client_ip]
            cutoff = ts - 60.0
            while window and window[0] <= cutoff:
                window.popleft()
            if len(window) >= per_minute_limit:
                retry_after = max(1, int(60.0 - (ts - window[0])))
                return (
                    False,
                    "Demo AI rate limit exceeded. Please try again in a minute.",
                    retry_after,
                )
            window.append(ts)

        self._daily_count += 1
        return (True, "", 0)


# Shared module-level tracker so tests can inspect/reset it cleanly.
demo_llm_budget = DemoLLMBudgetTracker()


async def _send_json_error(
    send: Send,
    status_code: int,
    message: str,
    *,
    retry_after: int | None = None,
) -> None:
    body = json.dumps({"error": message}).encode("utf-8")
    headers: list[tuple[bytes, bytes]] = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode("ascii")),
    ]
    if retry_after is not None:
        headers.append((b"retry-after", str(retry_after).encode("ascii")))
    await send(
        {
            "type": "http.response.start",
            "status": status_code,
            "headers": headers,
        }
    )
    await send({"type": "http.response.body", "body": body})


class DemoReadOnlyMiddleware:
    """ASGI middleware enforcing Mode A read-only policy when DEMO_MODE=true."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http" or not settings.demo_mode:
            await self.app(scope, receive, send)
            return

        method = (scope.get("method") or "GET").upper()
        if method in _SAFE_METHODS:
            await self.app(scope, receive, send)
            return

        path = scope.get("path") or "/"

        if method == "POST":
            if is_readonly_post_allowed(path):
                await self.app(scope, receive, send)
                return

            if is_llm_post_allowed(path):
                client_ip = _extract_client_ip(scope)
                allowed, err_msg, retry_after = demo_llm_budget.check_and_record(
                    client_ip,
                    per_minute_limit=settings.demo_llm_rate_limit_per_minute,
                    daily_limit=settings.demo_llm_daily_limit,
                )
                if not allowed:
                    logger.warning(
                        "demo.llm_limit_blocked ip=%s path=%s reason=%s",
                        client_ip,
                        path,
                        err_msg,
                    )
                    await _send_json_error(
                        send, 429, err_msg, retry_after=retry_after
                    )
                    return
                await self.app(scope, receive, send)
                return

        logger.debug("demo.readonly_blocked method=%s path=%s", method, path)
        await _send_json_error(send, 403, "Demo instance is read-only")
