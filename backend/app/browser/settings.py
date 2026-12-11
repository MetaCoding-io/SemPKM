"""Settings and LLM configuration sub-router.

Handles user settings, per-user overrides, and instance-wide LLM
connection configuration (API base URL, API key, model selection,
connection testing, and streaming chat proxy).
"""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user, require_role
from app.auth.models import User
from app.config import TIMEOUT_LLM
from app.db.session import get_db_session
from app.services.settings import SettingsService

from ._helpers import get_settings_service

settings_router = APIRouter(tags=["settings"])


@settings_router.get("/settings")
async def settings_page(
    request: Request,
    user: User = Depends(get_current_user),
    settings_svc: SettingsService = Depends(get_settings_service),
    db: AsyncSession = Depends(get_db_session),
):
    """Render the Settings page as an htmx partial."""
    from collections import defaultdict
    from app.services.llm import LLMConfigService

    templates = request.app.state.templates
    all_settings = await settings_svc.get_all_settings()
    user_overrides = await settings_svc.get_user_overrides(user.id, db)
    resolved = await settings_svc.resolve(user.id, db)

    categories = defaultdict(list)
    for s in all_settings:
        categories[s.category].append(s)

    llm_config = None
    cloud_sso_config = None
    if user.role == "owner":
        from app.auth.cloud_sso import is_cloud_sso_disabled
        from app.config import settings as app_settings

        llm_svc = LLMConfigService()
        llm_config = await llm_svc.get_config(db)
        cloud_sso_config = {
            "configured": bool(app_settings.cloud_sso_public_key.strip()),
            "zero_peek_disabled": await is_cloud_sso_disabled(db),
        }

    auth_service = request.app.state.auth_service
    api_tokens = await auth_service.list_api_tokens(user.id)
    webdav_endpoint = str(request.base_url).rstrip("/") + "/dav/"

    from app.hypothesis.service import get_hypothesis_config
    hypothesis_config = await get_hypothesis_config(user.id, db)

    context = {
        "request": request,
        "categories": dict(categories),
        "user_overrides": user_overrides,
        "resolved": resolved,
        "all_settings": all_settings,
        "llm_config": llm_config,
        "cloud_sso_config": cloud_sso_config,
        "hypothesis_config": hypothesis_config,
        "user": user,
        "api_tokens": api_tokens,
        "webdav_endpoint": webdav_endpoint,
    }

    # htmx partial (dockview tab) vs full standalone page
    if request.headers.get("HX-Request") == "true":
        return templates.TemplateResponse(request, "browser/settings_page.html", context)
    return templates.TemplateResponse(request, "browser/settings_standalone.html", context)


@settings_router.get("/settings/context-rules")
async def context_rules_panel(
    request: Request,
    user: User = Depends(get_current_user),
):
    """Return the Context Rules settings partial (HTML fragment).

    Fetches the user's rules and personas, builds a persona_id→name
    lookup, and renders the _context_rules.html template.
    """
    import logging

    logger = logging.getLogger(__name__)
    templates = request.app.state.templates

    # Fetch rules via RulesEngine (on app.state from T01/T02)
    rules_engine = request.app.state.rules_engine
    rules = await rules_engine.list_rules(user.id)

    # Fetch personas via PersonaService (on app.state from M036)
    persona_service = request.app.state.persona_service
    personas = await persona_service.list_for_user(user.id)

    # Build persona_id → name map for display in rule cards
    persona_map = {p.id: p.name for p in personas}

    # Convert rules to dicts for template (conditions needs dict access)
    rule_dicts = []
    for r in rules:
        conds = r.conditions or {}
        has_conditions = any(v is not None and v != "" for v in conds.values())
        rule_dicts.append({
            "id": str(r.id),
            "name": r.name,
            "conditions": conds,
            "has_conditions": has_conditions,
            "persona_id": r.persona_id,
            "priority": r.priority,
            "enabled": r.enabled,
        })

    return templates.TemplateResponse(request, "browser/_context_rules.html", {
        "request": request,
        "rules": rule_dicts,
        "personas": personas,
        "persona_map": persona_map,
    })


@settings_router.get("/settings/notification-preferences")
async def notification_preferences_panel(
    request: Request,
    user: User = Depends(get_current_user),
):
    """Return the Notification Preferences settings partial (HTML fragment).

    Fetches the user's notification preferences via NotificationService
    and renders the _notification_preferences.html template.
    """
    templates = request.app.state.templates
    notification_service = request.app.state.notification_service
    prefs = await notification_service.get_preferences(user.id)

    return templates.TemplateResponse(request, "browser/_notification_preferences.html", {
        "request": request,
        "prefs": prefs,
    })


@settings_router.get("/settings/data")
async def settings_data(
    user: User = Depends(get_current_user),
    settings_svc: SettingsService = Depends(get_settings_service),
    db: AsyncSession = Depends(get_db_session),
):
    """Return resolved settings as JSON for the client-side cache."""
    resolved = await settings_svc.resolve(user.id, db)
    # Never expose the encrypted API key to the browser
    resolved.pop("llm.api_key", None)
    return JSONResponse(content=resolved)


@settings_router.put("/settings/{key:path}")
async def update_setting(
    key: str,
    request: Request,
    user: User = Depends(get_current_user),
    settings_svc: SettingsService = Depends(get_settings_service),
    db: AsyncSession = Depends(get_db_session),
):
    """Upsert a user override. Body: {\"value\": \"...\"}"""
    body = await request.json()
    value = str(body.get("value", ""))
    await settings_svc.set_override(user.id, key, value, db)
    return JSONResponse(content={"key": key, "value": value})


@settings_router.delete("/settings/{key:path}")
async def reset_setting(
    key: str,
    user: User = Depends(get_current_user),
    settings_svc: SettingsService = Depends(get_settings_service),
    db: AsyncSession = Depends(get_db_session),
):
    """Delete a user override, reverting to default."""
    await settings_svc.reset_override(user.id, key, db)
    resolved = await settings_svc.resolve(user.id, db)
    return JSONResponse(content={"key": key, "default_value": resolved.get(key)})


# ── LLM Connection Configuration ─────────────────────────────────────────────


@settings_router.put("/llm/config")
async def save_llm_config(
    request: Request,
    user: User = Depends(require_role("owner")),
    db: AsyncSession = Depends(get_db_session),
):
    """Save a single LLM config field. Owner-only — instance-wide setting.
    Body: {"field": "api_base_url"|"api_key"|"default_model", "value": "..."}
    """
    from app.services.llm import LLMConfigService
    body = await request.json()
    field = body.get("field", "")
    value = str(body.get("value", ""))
    allowed = {"api_base_url", "api_key", "default_model"}
    if field in allowed:
        svc = LLMConfigService()
        kwargs: dict = {field: value}
        await svc.save_config(db, **kwargs)
    return JSONResponse(content={"ok": True})


@settings_router.post("/llm/test")
async def test_llm_connection(
    request: Request,
    user: User = Depends(require_role("owner")),
    db: AsyncSession = Depends(get_db_session),
):
    """Test the configured LLM connection by calling GET {base_url}/v1/models.
    Returns an HTML fragment for #llm-test-status.
    """
    import httpx
    from app.services.llm import LLMConfigService
    templates = request.app.state.templates
    svc = LLMConfigService()
    config = await svc.get_config(db)
    api_key = await svc.get_decrypted_api_key(db)
    base_url = config["api_base_url"].rstrip("/") if config["api_base_url"] else ""

    if not base_url:
        return templates.TemplateResponse(request, "browser/llm/test_result.html",
            {"request": request, "status": "error", "message": "No API base URL configured."})

    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(f"{base_url}/v1/models", headers=headers)
        if resp.status_code == 200:
            return templates.TemplateResponse(request, "browser/llm/test_result.html",
                {"request": request, "status": "ok", "message": "Connection successful"})
        else:
            return templates.TemplateResponse(request, "browser/llm/test_result.html",
                {"request": request, "status": "error",
                 "message": f"HTTP {resp.status_code}: {resp.text[:200]}"})
    except httpx.TimeoutException:
        return templates.TemplateResponse(request, "browser/llm/test_result.html",
            {"request": request, "status": "error", "message": "Connection timed out after 10s"})
    except Exception as e:
        return templates.TemplateResponse(request, "browser/llm/test_result.html",
            {"request": request, "status": "error", "message": str(e)[:200]})


@settings_router.post("/llm/models")
async def fetch_llm_models(
    request: Request,
    user: User = Depends(require_role("owner")),
    db: AsyncSession = Depends(get_db_session),
):
    """Fetch available models from the configured LLM provider.
    Returns an HTML fragment that replaces #llm-model-select.
    """
    import httpx
    from app.services.llm import LLMConfigService
    templates = request.app.state.templates
    svc = LLMConfigService()
    config = await svc.get_config(db)
    api_key = await svc.get_decrypted_api_key(db)
    base_url = config["api_base_url"].rstrip("/") if config["api_base_url"] else ""
    current_model = config["default_model"]

    models: list[str] = []
    error: str | None = None

    if not base_url:
        error = "No API base URL configured."
    else:
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(f"{base_url}/v1/models", headers=headers)
            if resp.status_code == 200:
                data = resp.json()
                models = sorted([m["id"] for m in data.get("data", [])])
            else:
                error = f"HTTP {resp.status_code}"
        except Exception as e:
            error = str(e)[:200]

    return templates.TemplateResponse(request, "browser/llm/models_select.html", {
        "request": request,
        "models": models,
        "current_model": current_model,
        "error": error,
    })


@settings_router.post("/llm/chat/stream")
async def llm_chat_stream(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
):
    """SSE streaming proxy for LLM chat completions.

    Receives JSON body: {"messages": [...], "model": "optional-override"}
    Fetches the encrypted API key from InstanceConfig, then proxies the
    streaming /v1/chat/completions response to the browser as text/event-stream.

    Accessible to any authenticated user (owner sets config; all users stream).
    """
    import httpx
    from fastapi.responses import StreamingResponse
    from app.services.llm import LLMConfigService

    svc = LLMConfigService()
    config = await svc.get_config(db)
    api_key = await svc.get_decrypted_api_key(db)
    base_url = config["api_base_url"].rstrip("/") if config["api_base_url"] else ""

    if not base_url:
        async def error_stream():
            yield 'data: {"error": "LLM not configured"}\n\n'
            yield "data: [DONE]\n\n"
        return StreamingResponse(
            error_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    body = await request.json()
    messages = body.get("messages", [])
    model = body.get("model") or config["default_model"]

    headers: dict[str, str] = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload = {"model": model, "messages": messages, "stream": True}

    async def event_stream():
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT_LLM) as client:
                async with client.stream(
                    "POST",
                    f"{base_url}/v1/chat/completions",
                    headers=headers,
                    json=payload,
                ) as response:
                    async for line in response.aiter_lines():
                        if line:
                            yield f"{line}\n\n"
        except Exception as e:
            yield f'data: {{"error": "{str(e)[:100]}"}}\n\n'
            yield "data: [DONE]\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
