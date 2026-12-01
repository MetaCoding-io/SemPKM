"""Rate limiting configuration for auth endpoints.

Uses slowapi with in-memory storage (no Redis) and per-IP keying
via X-Forwarded-For (nginx already forwards this header).

The Limiter instance is shared between router.py (decorators)
and main.py (middleware + state registration).

Set RATE_LIMIT_ENABLED=false to disable rate limiting entirely
(useful for E2E test environments where auth fixtures rapidly
create sessions).
"""

import os

from slowapi import Limiter
from slowapi.util import get_remote_address

from app.config import settings

DEFAULT_SESSION_RATE_LIMIT = "120/minute"
DEFAULT_API_RATE_LIMIT = "20/minute"
DEFAULT_SERVICE_RATE_LIMIT = "120/minute"


def get_session_rate_limit() -> str:
    """Return configured rate limit for authenticated browser sessions."""
    raw = os.environ.get("SEMPKM_SESSION_RATE_LIMIT")
    if raw and raw.strip():
        return raw.strip()
    return DEFAULT_SESSION_RATE_LIMIT


def get_api_rate_limit() -> str:
    """Return configured rate limit for personal human API tokens & anonymous callers."""
    raw = os.environ.get("SEMPKM_API_RATE_LIMIT")
    if raw and raw.strip():
        return raw.strip()
    return DEFAULT_API_RATE_LIMIT


def get_service_rate_limit() -> str:
    """Return configured rate limit tier for authenticated agent/service principals."""
    raw = os.environ.get("SEMPKM_SERVICE_RATE_LIMIT") or os.environ.get("SERVICE_RATE_LIMIT")
    if raw and raw.strip():
        return raw.strip()
    cfg_val = getattr(settings, "service_rate_limit", None)
    if isinstance(cfg_val, str) and cfg_val.strip():
        return cfg_val.strip()
    return DEFAULT_SERVICE_RATE_LIMIT


limiter = Limiter(
    key_func=get_remote_address,
    enabled=settings.rate_limit_enabled,
)
