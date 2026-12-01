"""Setup routes for instance deployment configuration.

Provides the ``POST /api/setup/configure-instance`` endpoint that the
setup wizard calls before account creation to set the deployment mode,
BASE_NAMESPACE, and APP_BASE_URL.
"""

import logging
import re
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel

from app.config import _apply_instance_config_overrides, settings
from app.instance_config import (
    DEFAULT_CONFIG_PATH,
    InstanceConfig,
    generate_instance_id,
    load_instance_config,
    save_instance_config,
)
from app.rdf.namespaces import CURRENT_GRAPH

logger = logging.getLogger(__name__)

setup_router = APIRouter(prefix="/api/setup", tags=["setup"])

# Hostname regex: RFC-952/RFC-1123 compliant, no protocol prefix, no path.
# Enforces no leading/trailing hyphens on every label, max 63 chars per label.
_HOSTNAME_RE = re.compile(
    r"^(?!-)[A-Za-z0-9-]{1,63}(?<!-)(\.(?!-)[A-Za-z0-9-]{1,63}(?<!-))*\.[A-Za-z]{2,}$"
)
_INVALID_PATH_CHARS_RE = re.compile(r'[<>{}|^`"]')


def _normalize_hostname(hostname: str) -> str:
    """Lowercase hostname and punycode non-ASCII IDN labels."""
    host = hostname.lower()
    if host and not host.isascii():
        try:
            host = host.encode("idna").decode("ascii").lower()
        except UnicodeError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid internationalized hostname: '{hostname}'.",
            ) from exc
    return host


class ConfigureInstanceRequest(BaseModel):
    """Request body for POST /api/setup/configure-instance."""

    mode: Literal["local", "domain", "later"]
    domain: str | None = None


class ConfigureInstanceResponse(BaseModel):
    """Response after successful instance configuration."""

    base_namespace: str
    app_base_url: str
    instance_id: str


def _validate_domain(domain: str | None, mode: str) -> str:
    """Validate and normalise a bare domain or HTTP(S) namespace URI.

    Accepts:
    - Bare hostnames (e.g. ``sempkm.example.com``) -> returned as lowercase host.
    - Explicit ``http://`` or ``https://`` URIs with optional namespace path
      (e.g. ``https://example.org/kb/``, ``https://pkm.example.com/sempkm``)
      -> returned with lowercase scheme/host and trailing ``/`` on path.

    Raises HTTPException(400) on validation failure.
    """
    if mode != "domain":
        return ""

    if not domain or not domain.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Domain is required when mode is 'domain'.",
        )

    raw = domain.strip()

    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid domain or namespace URI: must not contain whitespace or control characters.",
        )

    if "\\" in raw:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid domain or namespace URI: must not contain backslashes.",
        )

    if "?" in raw or "#" in raw:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Namespace URI must not include query strings (?) or fragments (#).",
        )

    if "@" in raw:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Namespace URI must not include userinfo (user:pass@).",
        )

    if raw.startswith("//"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid URI: protocol-relative URLs are not allowed. Use https://, http://, or a bare hostname.",
        )

    if "://" in raw:
        parsed = urlsplit(raw)
        scheme = parsed.scheme.lower()
        if scheme not in ("http", "https"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid URI scheme: only http:// and https:// are supported.",
            )

        if parsed.username is not None or parsed.password is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Namespace URI must not include userinfo (user:pass@).",
            )

        try:
            port = parsed.port
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid URI port: {exc}",
            ) from exc

        if ":" in parsed.netloc and port is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid URI: empty or malformed port.",
            )

        if port is not None:
            if port <= 0 or port > 65535:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid URI port: must be between 1 and 65535.",
                )
            if (scheme == "https" and port == 443) or (scheme == "http" and port == 80):
                port = None

        hostname = _normalize_hostname((parsed.hostname or "").rstrip("."))
        if not hostname or (hostname != "localhost" and not _HOSTNAME_RE.match(hostname)):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid hostname in URI: '{hostname}'. Must be a valid domain or localhost.",
            )

        path = parsed.path
        if "//" in path or _INVALID_PATH_CHARS_RE.search(path):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid URI path.",
            )

        segments = [seg for seg in path.split("/") if seg]
        if any(seg in (".", "..") for seg in segments):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid URI path: dot segments are not allowed.",
            )

        norm_path = "/" if not segments else f"/{'/'.join(segments)}/"
        netloc = f"{hostname}:{port}" if port is not None else hostname
        return f"{scheme}://{netloc}{norm_path}"

    # Bare hostname path (no "://")
    if ":" in raw:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid domain or namespace URI: include http:// or https:// for full URIs.",
        )

    candidate = raw[:-1] if raw.endswith("/") else raw
    if "/" in candidate:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid domain: include http:// or https:// when specifying a namespace path (e.g. https://example.org/kb/).",
        )

    host = _normalize_hostname(candidate)
    if not _HOSTNAME_RE.match(host):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid domain: '{host}'. Must be a valid hostname (e.g. sempkm.example.com) or HTTP/HTTPS namespace URI.",
        )

    return host


def _resolve_domain_urls(validated_domain: str) -> tuple[str, str]:
    """Compute (base_namespace, app_base_url) from a validated domain or URI."""
    if validated_domain.startswith(("http://", "https://")):
        parsed = urlsplit(validated_domain)
        return validated_domain, f"{parsed.scheme}://{parsed.netloc}"
    return f"https://{validated_domain}/data/", f"https://{validated_domain}"


async def _check_user_data_exists(request: Request) -> bool:
    """Check if the triplestore has user-created data in urn:sempkm:current.

    Returns True if at least one user-created object exists, excluding the
    `urn:sempkm:StateGraph` sentinel triple and built-in Mental Model seed
    objects (`urn:sempkm:model:*`) installed automatically on first boot
    (neither of which depends on BASE_NAMESPACE).
    """
    client = request.app.state.triplestore_client
    sparql = (
        f"ASK {{ GRAPH <{CURRENT_GRAPH}> {{ "
        f"?s a ?type . "
        f"FILTER(?s != <{CURRENT_GRAPH}> && ?type != <urn:sempkm:StateGraph> "
        f'&& !STRSTARTS(STR(?s), "urn:sempkm:model:")) '
        f"}} }}"
    )
    try:
        result = await client.query(sparql)
        return result.get("boolean", False)
    except Exception:
        logger.warning("Failed to check for user data in triplestore", exc_info=True)
        # Fail open — don't block configuration if triplestore is unreachable.
        # The worst case is reconfiguring an instance with existing data,
        # which the user was warned about in the wizard UI.
        return False


@setup_router.post(
    "/configure-instance",
    response_model=ConfigureInstanceResponse,
    summary="Configure instance deployment mode",
    description=(
        "Sets the deployment mode, BASE_NAMESPACE, and APP_BASE_URL. "
        "Must be called before account creation. Refuses to change "
        "configuration if user data already exists in the triplestore."
    ),
)
async def configure_instance(
    body: ConfigureInstanceRequest,
    request: Request,
) -> ConfigureInstanceResponse:
    """Configure the instance deployment mode and namespace."""

    # Guard: refuse if setup mode is not active (owner already exists)
    if not getattr(request.app.state, "setup_mode", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Instance configuration is only available during initial setup. "
                "Setup mode is not active."
            ),
        )

    # Guard: refuse if user data already exists
    if await _check_user_data_exists(request):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Cannot change deployment configuration: user data already exists "
                "in the triplestore. BASE_NAMESPACE cannot be changed after objects "
                "are created without a data migration."
            ),
        )

    # Validate domain for 'domain' mode
    domain = _validate_domain(body.domain, body.mode)

    # Preserve existing instance_id if config already exists, else generate new
    existing = load_instance_config()
    instance_id = existing.instance_id if existing else generate_instance_id()

    # Compute namespace and base URL per deployment mode
    if body.mode == "local":
        base_namespace = f"urn:sempkm:{instance_id}/"
        # Respect APP_BASE_URL env var; otherwise derive from request origin
        import os
        app_base_url = os.environ.get("APP_BASE_URL", "").strip()
        if not app_base_url:
            app_base_url = f"{request.url.scheme}://{request.url.netloc}"
    elif body.mode == "domain":
        base_namespace, app_base_url = _resolve_domain_urls(domain)
    else:  # "later"
        base_namespace = f"urn:sempkm:{instance_id}/"
        app_base_url = ""

    # Build and persist config
    from datetime import datetime, timezone

    config = InstanceConfig(
        instance_id=instance_id,
        deployment_mode=body.mode,
        base_namespace=base_namespace,
        app_base_url=app_base_url,
        configured_at=datetime.now(timezone.utc).isoformat(),
    )
    save_instance_config(config)
    _apply_instance_config_overrides()

    app_manager = getattr(request.app.state, "app_manager", None)
    if app_manager is not None and settings.app_base_url:
        app_manager.platform_url = settings.app_base_url

    logger.info(
        "Instance configured: mode=%s, base_namespace=%s, app_base_url=%s",
        body.mode,
        base_namespace,
        app_base_url,
    )

    return ConfigureInstanceResponse(
        base_namespace=base_namespace,
        app_base_url=app_base_url,
        instance_id=instance_id,
    )
