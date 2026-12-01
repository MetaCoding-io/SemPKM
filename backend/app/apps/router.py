"""FastAPI router for app proxy forwarding, token renewal, and app state storage.

Exposes:
- ``ANY /app/{app_id}/{path:path}`` — catch-all proxy to app subprocesses
- ``POST /api/apps/{app_id}/token/renew`` — JWT token renewal with grace period
- ``GET /api/apps/{app_id}/state`` — read app-scoped state key-value entry
- ``PUT|POST /api/apps/{app_id}/state`` — write app-scoped state key-value entry
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.apps.proxy import AppNotReachableError
from app.apps.settings_service import (
    coerce_and_validate_settings,
    notify_settings_changed,
    resolve_app_settings,
    save_app_settings,
)
from app.apps.tokens import generate_app_token, get_app_secret, validate_app_token
from app.auth.dependencies import require_role_or_api
from app.auth.models import User
from app.sparql.builder import safe_iri, safe_literal

logger = logging.getLogger(__name__)

app_proxy_router = APIRouter(tags=["app-proxy"])


@app_proxy_router.api_route(
    "/app/{app_id}/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
)
async def proxy_to_app(app_id: str, path: str, request: Request):
    """Forward any HTTP request to the app subprocess via UDS proxy.

    Returns 503 if the app is not in 'running' status.
    Returns 502 if the app's socket is unreachable.
    """
    manager = request.app.state.app_manager
    proxy = request.app.state.app_proxy

    # Check app is running
    try:
        status = await manager.get_status(app_id)
    except ValueError:
        return JSONResponse(
            status_code=404,
            content={"detail": f"App {app_id} not found"},
        )

    if status["status"] != "running":
        return JSONResponse(
            status_code=503,
            content={"detail": f"App {app_id} is not running"},
        )

    try:
        return await proxy.forward(app_id, path, request)
    except AppNotReachableError:
        return JSONResponse(
            status_code=502,
            content={"detail": f"App {app_id} not reachable"},
        )


@app_proxy_router.post("/api/apps/{app_id}/token/renew")
async def renew_app_token(app_id: str, request: Request):
    """Renew a JWT token for an app subprocess.

    The app presents its current (possibly recently-expired) token in the
    ``Authorization: Bearer {token}`` header.  If valid (or within 300s
    grace), a fresh token is generated and returned.
    """
    manager = request.app.state.app_manager

    # Extract bearer token
    auth_header = request.headers.get("authorization", "")
    if not auth_header.startswith("Bearer "):
        return JSONResponse(
            status_code=401,
            content={"detail": "Missing or malformed Authorization header"},
        )

    old_token = auth_header[len("Bearer "):]
    secret = get_app_secret(app_id)

    # Validate with 300s grace period for renewal
    claims = validate_app_token(old_token, secret, grace_seconds=300)
    if claims is None:
        return JSONResponse(
            status_code=401,
            content={"detail": "Token expired beyond grace period or invalid"},
        )

    # Generate fresh token
    permissions = claims.get("permissions", {})
    new_token = generate_app_token(app_id, permissions, secret)

    # Store in manager's token dict
    manager._tokens[app_id] = new_token

    logger.debug("Token renewed for app %s", app_id)
    return JSONResponse(
        status_code=200,
        content={"token": new_token},
    )


class AppStateSetRequest(BaseModel):
    """Payload for setting an app state key-value pair."""

    key: str = Field(..., min_length=1)
    value: str


def _authenticate_app_jwt(app_id: str, request: Request) -> JSONResponse | None:
    """Validate the per-app HS256 Bearer JWT on app platform endpoints.

    Returns ``None`` if valid and matching *app_id*, or a 401/403 ``JSONResponse``.
    """
    auth_header = request.headers.get("authorization", "")
    parts = auth_header.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        return JSONResponse(
            status_code=401,
            content={"detail": "Missing or malformed Authorization header"},
        )

    token = parts[1].strip()
    secret = get_app_secret(app_id)
    claims = validate_app_token(token, secret)
    if claims is None:
        return JSONResponse(
            status_code=401,
            content={"detail": "Invalid or expired app token"},
        )

    if claims.get("sub") != f"app:{app_id}":
        return JSONResponse(
            status_code=403,
            content={"detail": "App token subject does not match app_id"},
        )

    app_manager = getattr(request.app.state, "app_manager", None)
    if app_manager is not None and hasattr(app_manager, "get_token"):
        if app_manager.get_token(app_id) is None:
            return JSONResponse(
                status_code=401,
                content={"detail": "Invalid or expired API token"},
            )

    return None


def _build_state_refs(app_id: str, key: str) -> tuple[str, str]:
    """Validate and serialize the state graph IRI and key subject IRI."""
    graph_ref = safe_iri(f"urn:sempkm:app:{app_id}:state")
    subject_ref = safe_iri(f"urn:sempkm:state:{key}")
    return graph_ref, subject_ref


@app_proxy_router.get("/api/apps/{app_id}/state")
async def get_app_state(
    app_id: str,
    request: Request,
    key: str = Query(..., min_length=1, description="State key to retrieve"),
):
    """Retrieve a single value from ``urn:sempkm:app:{app_id}:state``."""
    auth_err = _authenticate_app_jwt(app_id, request)
    if auth_err is not None:
        return auth_err

    try:
        graph_ref, subject_ref = _build_state_refs(app_id, key)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    sparql = (
        f"SELECT ?value WHERE {{ "
        f"GRAPH {graph_ref} {{ "
        f"{subject_ref} <urn:sempkm:state:value> ?value . "
        f"}} }} LIMIT 1"
    )
    triplestore = request.app.state.triplestore_client
    result = await triplestore.query(sparql)
    bindings = result.get("results", {}).get("bindings", [])
    value = bindings[0].get("value", {}).get("value") if bindings else None

    return JSONResponse(status_code=200, content={"key": key, "value": value})


@app_proxy_router.api_route("/api/apps/{app_id}/state", methods=["PUT", "POST"])
async def set_app_state(
    app_id: str,
    body: AppStateSetRequest,
    request: Request,
):
    """Upsert a key-value entry in ``urn:sempkm:app:{app_id}:state``."""
    auth_err = _authenticate_app_jwt(app_id, request)
    if auth_err is not None:
        return auth_err

    try:
        graph_ref, subject_ref = _build_state_refs(app_id, body.key)
        value_lit = safe_literal(body.value)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    sparql = (
        f"DELETE {{ GRAPH {graph_ref} {{ "
        f"{subject_ref} <urn:sempkm:state:value> ?old . }} }} "
        f"INSERT {{ GRAPH {graph_ref} {{ "
        f"{subject_ref} <urn:sempkm:state:value> {value_lit} . }} }} "
        f"WHERE {{ OPTIONAL {{ GRAPH {graph_ref} {{ "
        f"{subject_ref} <urn:sempkm:state:value> ?old . }} }} }}"
    )
    triplestore = request.app.state.triplestore_client
    await triplestore.update(sparql)

    logger.debug("state set app=%s key=%s", app_id, body.key)
    return JSONResponse(status_code=200, content={"key": body.key, "value": body.value})


@app_proxy_router.get("/api/apps/{app_id}/settings")
async def get_app_settings_api(
    app_id: str,
    request: Request,
    user: User = Depends(require_role_or_api("owner", "member")),
):
    """Return manifest setting definitions and effective/stored values for an app."""
    app_manager = request.app.state.app_manager
    manifest = app_manager.registry.get_manifest(app_id)
    if manifest is None:
        raise HTTPException(status_code=404, detail=f"App '{app_id}' not found")

    triplestore = request.app.state.triplestore_client
    values, stored = await resolve_app_settings(
        triplestore, app_id, manifest.settings
    )
    return JSONResponse(
        status_code=200,
        content={
            "app_id": app_id,
            "definitions": [s.model_dump() for s in manifest.settings],
            "values": values,
            "stored": stored,
        },
    )


@app_proxy_router.api_route(
    "/api/apps/{app_id}/settings", methods=["PUT", "POST", "PATCH"]
)
async def update_app_settings_api(
    app_id: str,
    request: Request,
    user: User = Depends(require_role_or_api("owner")),
):
    """Update one or more manifest-declared settings for an app and fire hooks."""
    app_manager = request.app.state.app_manager
    manifest = app_manager.registry.get_manifest(app_id)
    if manifest is None:
        raise HTTPException(status_code=404, detail=f"App '{app_id}' not found")

    try:
        body = await request.json()
    except Exception as exc:
        return JSONResponse(
            status_code=400, content={"detail": f"Invalid JSON body: {exc}"}
        )

    if isinstance(body, dict) and isinstance(body.get("settings"), dict):
        submitted = body["settings"]
    elif isinstance(body, dict):
        submitted = body
    else:
        return JSONResponse(
            status_code=400, content={"detail": "Body must be a JSON object"}
        )

    try:
        updates = coerce_and_validate_settings(
            manifest.settings, submitted, partial=True
        )
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    triplestore = request.app.state.triplestore_client
    old_values, _ = await resolve_app_settings(
        triplestore, app_id, manifest.settings
    )
    if updates:
        await save_app_settings(triplestore, app_id, updates)
    new_values, stored = await resolve_app_settings(
        triplestore, app_id, manifest.settings
    )
    changed = {
        k: v for k, v in updates.items() if old_values.get(k) != v
    }

    hook_info = await notify_settings_changed(
        app_id,
        manifest.settings,
        changed,
        new_values,
        app_manager=app_manager,
        app_proxy=getattr(request.app.state, "app_proxy", None),
        webhook_service=getattr(request.app.state, "webhook_service", None),
    )

    return JSONResponse(
        status_code=200,
        content={
            "app_id": app_id,
            "values": new_values,
            "stored": stored,
            "changed": changed,
            **hook_info,
        },
    )
