"""Optional Sentry-protocol error reporting.

Disabled unless ``SENTRY_DSN`` is set. The DSN can point at sentry.io, a
self-hosted Sentry, or any collector that speaks the Sentry protocol
(GlitchTip, Bugsink).

Events are scrubbed before they leave the process, because a knowledge base
is private by nature: no cookies, auth headers, request bodies, query
strings, local variables or log breadcrumbs are sent. Exception messages and
stack frames are sent as-is.
"""

import logging
from urllib.parse import urlsplit, urlunsplit

import sentry_sdk
from sentry_sdk.integrations.logging import LoggingIntegration

from app.config import settings

logger = logging.getLogger(__name__)

_enabled = False

# Request headers that are safe to keep on an event
_SAFE_HEADERS = frozenset({"accept", "content-type", "host", "user-agent"})


def strip_query(url: str) -> str:
    """Return ``url`` without its query string and fragment."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def envelope_url(dsn: str) -> str | None:
    """Return the collector's envelope endpoint for ``dsn`` (None if invalid).

    ``https://<key>@host/<prefix>/<project>`` maps to
    ``https://host/<prefix>/api/<project>/envelope/``.
    """
    try:
        parts = urlsplit(dsn)
    except ValueError:
        return None
    path = parts.path.rstrip("/")
    prefix, _, project_id = path.rpartition("/")
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or not parts.username
        or not project_id
    ):
        return None
    host = parts.hostname
    if parts.port:
        host = f"{host}:{parts.port}"
    return f"{parts.scheme}://{host}{prefix}/api/{project_id}/envelope/"


def scrub_event(event: dict, hint: dict | None = None) -> dict:
    """``before_send`` hook: drop request data that can carry user content."""
    request = event.get("request")
    if isinstance(request, dict):
        for key in ("query_string", "cookies", "data", "env"):
            request.pop(key, None)
        if isinstance(request.get("url"), str):
            request["url"] = strip_query(request["url"])
        headers = request.get("headers")
        if isinstance(headers, dict):
            request["headers"] = {
                k: v for k, v in headers.items() if k.lower() in _SAFE_HEADERS
            }
    event.pop("user", None)
    return event


def scrub_breadcrumb(crumb: dict, hint: dict | None = None) -> dict:
    """``before_breadcrumb`` hook: strip query strings from outgoing-request crumbs."""
    data = crumb.get("data")
    if isinstance(data, dict):
        data.pop("http.query", None)
        data.pop("http.fragment", None)
        if isinstance(data.get("url"), str):
            data["url"] = strip_query(data["url"])
    return crumb


def replay_enabled() -> bool:
    """True when browser session replay is switched on."""
    return bool(settings.sentry_dsn) and (
        settings.sentry_replay_session_sample_rate > 0
        or settings.sentry_replay_on_error_sample_rate > 0
    )


def init_sentry() -> None:
    """Initialise the Sentry SDK when a valid DSN is configured.

    Call this before the FastAPI app is created so the Starlette/FastAPI
    integrations can hook the application.
    """
    global _enabled
    dsn = settings.sentry_dsn.strip()
    if not dsn:
        logger.debug("Sentry error reporting disabled (SENTRY_DSN not set)")
        return
    if envelope_url(dsn) is None:
        logger.warning("SENTRY_DSN is not a valid DSN — error reporting disabled")
        return

    sentry_sdk.init(
        dsn=dsn,
        environment=settings.sentry_environment or None,
        release=f"sempkm@{settings.app_version}",
        send_default_pii=False,
        include_local_variables=False,
        max_request_body_size="never",
        # Report ERROR-level log records, but keep log lines out of breadcrumbs
        integrations=[LoggingIntegration(level=None, event_level=logging.ERROR)],
        before_send=scrub_event,
        before_breadcrumb=scrub_breadcrumb,
    )
    _enabled = True
    logger.info("Sentry error reporting enabled (host=%s)", urlsplit(dsn).hostname)


def shutdown_sentry() -> None:
    """Flush pending events on shutdown."""
    if _enabled:
        sentry_sdk.flush(timeout=2.0)


def is_enabled() -> bool:
    """Return True if the Sentry SDK was initialised."""
    return _enabled
