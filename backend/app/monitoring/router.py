"""Public endpoints for browser error reporting.

``GET /api/monitoring/config`` tells the frontend whether Sentry-protocol
error reporting is on and how to initialise the browser SDK.

``POST /api/monitoring/envelope`` is a same-origin tunnel: the browser SDK
posts its envelopes here and the backend forwards them to the configured
collector. This keeps the strict ``connect-src 'self'`` CSP intact and means
browsers never talk to the collector directly.

The DSN is safe to expose publicly — it only allows submitting events.
"""

import json
import logging

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from app.auth.rate_limit import limiter
from app.config import settings
from app.monitoring.sentry import envelope_url, replay_enabled
from app.template_helpers import asset_url

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/monitoring", tags=["monitoring"])

TUNNEL_PATH = "/api/monitoring/envelope"
# Replay segments are the largest envelopes the browser SDK produces
MAX_ENVELOPE_BYTES = 10 * 1024 * 1024


class MonitoringConfig(BaseModel):
    enabled: bool
    dsn: str = ""
    environment: str = ""
    release: str = ""
    tunnel: str = ""
    sdk_url: str = ""
    replay_session_sample_rate: float = 0.0
    replay_on_error_sample_rate: float = 0.0
    replay_mask_all: bool = True


def _sdk_url() -> str:
    """Return the built browser SDK bundle URL ("" when assets are not built)."""
    name = "vendor-sentry-replay.js" if replay_enabled() else "vendor-sentry.js"
    url = asset_url(name)
    return url if url.startswith("/assets/") else ""


@router.get("/config", response_model=MonitoringConfig)
async def get_monitoring_config() -> MonitoringConfig:
    """Return browser error-reporting configuration."""
    dsn = settings.sentry_dsn.strip()
    sdk_url = _sdk_url() if dsn and envelope_url(dsn) else ""
    if not sdk_url:
        return MonitoringConfig(enabled=False)
    return MonitoringConfig(
        enabled=True,
        dsn=dsn,
        environment=settings.sentry_environment,
        release=f"sempkm@{settings.app_version}",
        tunnel=TUNNEL_PATH,
        sdk_url=sdk_url,
        replay_session_sample_rate=settings.sentry_replay_session_sample_rate,
        replay_on_error_sample_rate=settings.sentry_replay_on_error_sample_rate,
        replay_mask_all=settings.sentry_replay_mask_all,
    )


@router.post("/envelope")
@limiter.limit("120/minute")
async def tunnel_envelope(request: Request) -> Response:
    """Forward a browser SDK envelope to the configured collector."""
    dsn = settings.sentry_dsn.strip()
    target = envelope_url(dsn) if dsn else None
    if target is None:
        raise HTTPException(status_code=404, detail="Error reporting is not enabled")

    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_ENVELOPE_BYTES:
        raise HTTPException(status_code=413, detail="Envelope too large")
    body = await request.body()
    if len(body) > MAX_ENVELOPE_BYTES:
        raise HTTPException(status_code=413, detail="Envelope too large")

    # Only relay envelopes addressed to our own DSN (this is not an open proxy)
    try:
        header = json.loads(body.split(b"\n", 1)[0])
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="Malformed envelope") from None
    if not isinstance(header, dict) or header.get("dsn") != dsn:
        raise HTTPException(status_code=400, detail="Envelope DSN mismatch")

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            upstream = await client.post(
                target,
                content=body,
                headers={"Content-Type": "application/x-sentry-envelope"},
            )
    except httpx.HTTPError as exc:
        logger.warning("Sentry tunnel could not reach collector: %s", type(exc).__name__)
        raise HTTPException(status_code=502, detail="Collector unreachable") from None
    return Response(status_code=upstream.status_code)
