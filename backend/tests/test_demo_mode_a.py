"""Unit tests for Mode A DEMO_MODE read-only middleware, LLM budget guard,
SPARQL guest demo allowlist, and full demo seeder metadata.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from app.auth.models import User
from app.config import settings
from app.demo.readonly_middleware import (
    DemoReadOnlyMiddleware,
    demo_llm_budget,
    is_llm_post_allowed,
    is_readonly_post_allowed,
)
from app.demo.seed import ALL_DEMO_MODELS, CROSS_MODEL_EDGES, DEMO_APPS, DEMO_CANVASES
from app.sparql.router import _enforce_sparql_role


def _build_test_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(DemoReadOnlyMiddleware)

    @app.get("/browser/")
    async def browser_home():
        return {"ok": True}

    @app.post("/api/sparql")
    async def sparql_post():
        return {"results": []}

    @app.post("/api/canvas/nodes-meta")
    async def canvas_nodes_meta():
        return {"nodes": []}

    @app.post("/api/canvas/{canvas_id}/evaluate-rules")
    async def canvas_eval_rules(canvas_id: str):
        return {"canvas_id": canvas_id}

    @app.post("/api/copilot/chat")
    async def copilot_chat():
        return {"reply": "ok"}

    @app.post("/api/canvas/convo/turn")
    async def canvas_convo():
        return {"turn": "ok"}

    @app.post("/api/commands")
    async def commands():
        return {"mutated": True}

    @app.post("/api/copilot/approve")
    async def copilot_approve():
        return {"approved": True}

    @app.put("/api/canvas/abc")
    async def canvas_put():
        return {"saved": True}

    @app.delete("/api/objects/123")
    async def delete_obj():
        return {"deleted": True}

    return app


@pytest.mark.asyncio
async def test_middleware_noop_when_demo_mode_false(monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", False)
    app = _build_test_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post("/api/commands")
        assert resp.status_code == 200
        resp_del = await client.delete("/api/objects/123")
        assert resp_del.status_code == 200


@pytest.mark.asyncio
async def test_mode_a_allows_safe_gets_and_readonly_posts(monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", True)
    app = _build_test_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/browser/")).status_code == 200
        assert (await client.post("/api/sparql")).status_code == 200
        assert (await client.post("/api/canvas/nodes-meta")).status_code == 200
        assert (await client.post("/api/canvas/c1/evaluate-rules")).status_code == 200


@pytest.mark.asyncio
async def test_mode_a_blocks_mutating_methods_with_403(monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", True)
    app = _build_test_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for method, path in [
            ("POST", "/api/commands"),
            ("POST", "/api/copilot/approve"),
            ("PUT", "/api/canvas/abc"),
            ("DELETE", "/api/objects/123"),
        ]:
            resp = await client.request(method, path)
            assert resp.status_code == 403, f"{method} {path} should be 403"
            assert resp.json() == {"error": "Demo instance is read-only"}


@pytest.mark.asyncio
async def test_mode_a_llm_rate_limit_and_daily_budget(monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", True)
    monkeypatch.setattr(settings, "demo_llm_rate_limit_per_minute", 2)
    monkeypatch.setattr(settings, "demo_llm_daily_limit", 3)
    demo_llm_budget.reset()

    app = _build_test_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # First 2 requests from IP A pass
        r1 = await client.post("/api/copilot/chat", headers={"X-Forwarded-For": "1.2.3.4"})
        r2 = await client.post("/api/canvas/convo/turn", headers={"X-Forwarded-For": "1.2.3.4"})
        assert r1.status_code == 200
        assert r2.status_code == 200

        # 3rd request from IP A hits per-minute limit
        r3 = await client.post("/api/copilot/chat", headers={"X-Forwarded-For": "1.2.3.4"})
        assert r3.status_code == 429
        assert "rate limit" in r3.json()["error"].lower()
        assert "retry-after" in r3.headers

        # 1st request from IP B passes (daily count becomes 3)
        r4 = await client.post("/api/copilot/chat", headers={"X-Forwarded-For": "5.6.7.8"})
        assert r4.status_code == 200

        # 2nd request from IP B hits global daily budget (3)
        r5 = await client.post("/api/copilot/chat", headers={"X-Forwarded-For": "5.6.7.8"})
        assert r5.status_code == 429
        assert "daily budget" in r5.json()["error"].lower()

    demo_llm_budget.reset()


def test_sparql_role_allows_guest_in_demo_mode_only(monkeypatch):
    guest = User(
        id=uuid.UUID("00000000-0000-0000-0000-000000000000"),
        email="demo@sempkm.app",
        display_name="Demo Visitor",
        role="guest",
    )

    # Normal mode: guest is denied
    monkeypatch.setattr(settings, "demo_mode", False)
    with pytest.raises(HTTPException) as exc:
        _enforce_sparql_role(guest, "SELECT * WHERE { ?s ?p ?o }", False)
    assert exc.value.status_code == 403

    # Demo mode: read-only SELECT allowed
    monkeypatch.setattr(settings, "demo_mode", True)
    _enforce_sparql_role(guest, "SELECT * WHERE { ?s ?p ?o }", False)

    # Demo mode: all_graphs still forbidden
    with pytest.raises(HTTPException) as exc2:
        _enforce_sparql_role(guest, "SELECT * WHERE { ?s ?p ?o }", True)
    assert exc2.value.status_code == 403


def test_allowlist_helpers_and_seeder_inventory():
    assert is_readonly_post_allowed("/api/sparql")
    assert is_readonly_post_allowed("/api/canvas/my-id/lens-frames/run")
    assert not is_readonly_post_allowed("/api/commands")
    assert is_llm_post_allowed("/api/copilot/chat")
    assert is_llm_post_allowed("/api/canvas/my-id/generate-diagram")
    assert not is_llm_post_allowed("/api/copilot/approve")

    # 10 additional models + basic-pkm = 11 total
    assert len(ALL_DEMO_MODELS) == 10
    assert set(DEMO_APPS) == {"rss-reader", "media-scheduler"}
    assert len(CROSS_MODEL_EDGES) >= 20
    assert len(DEMO_CANVASES) >= 2
