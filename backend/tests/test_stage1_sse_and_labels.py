"""Stage 1 Track 1B tests: Unified Multiplexed SSE, EventBus, LabelService, and Admin Model Detail.

Covers:
1. GET /api/events/stream multiplexed SSE endpoint (auth, fan-in from lint/context/bus,
   keepalive, graceful degradation without broadcasters, clean unsubscribe, legacy stream preservation)
2. frontend/nginx.conf unbuffered /api/events/stream location + lazy DNS + /browser/ SAMEORIGIN
3. frontend/static/js/event-bus.js Web Locks leader election, BroadcastChannel relay,
   automatic failover, standalone fallback, and document CustomEvent dispatch
4. LabelService humanization (QNames, URNs, CamelCase, leaked " Shape" suffix cleanup,
   preservation of explicit user-authored dcterms:title / rdfs:label)
5. Admin Model Detail TOUR.md fixes (#4b Shapes tab, #5 type/xsd badges, #6 growth charts
   + dcterms:created fallback, #7 centered layout & full-height graph, #8 inference list/tooltips,
   #9 batched/parallel SPARQL loading, and #66 marketplace route-order regression test)
"""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from jinja2_fragments.fastapi import Jinja2Blocks

from app.admin.router import (
    ENTAILMENT_DISPLAY,
    _describe_field_type,
    _fetch_type_analytics_fast,
    _query_entailment_examples,
    _query_shapes_batched,
    _resolve_growth_window,
    router as admin_router,
)
from app.services.icons import IconService
from app.auth.dependencies import get_current_user, require_role
from app.auth.models import User
from app.context.broadcast import ContextBroadcast
from app.dependencies import get_model_service
from app.events import stream as event_stream_module
from app.events.stream import (
    WorkspaceEventBus,
    normalize_event_name,
    router as events_stream_router,
)
from app.lint.broadcast import LintBroadcast, SSEEvent
from app.models.registry import InstalledModel
from app.services.labels import (
    LabelService,
    humanize_iri,
    humanize_local_name,
    strip_shape_suffix,
)
from app.services.models import ModelService
from app.services.prefixes import PrefixRegistry

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"


def _make_user(role: str = "owner") -> User:
    return User(
        id=uuid.uuid4(),
        email="stage1b-test@example.com",
        role=role,
    )


def _extract_location_block(conf_text: str, location_header: str) -> str:
    pattern = re.compile(
        rf"location\s+{re.escape(location_header)}\s*\{{(.*?)\n\s*\}}",
        re.DOTALL,
    )
    match = pattern.search(conf_text)
    assert match is not None, f"Missing nginx block: location {location_header}"
    return match.group(1)


# ---------------------------------------------------------------------------
# 1. Unified Multiplexed SSE Endpoint (GET /api/events/stream)
# ---------------------------------------------------------------------------


class TestUnifiedSSEEndpoint:
    def test_normalize_event_name_mappings(self):
        assert normalize_event_name("validation_complete", "lint") == "lint:complete"
        assert normalize_event_name("context_update", "context") == "context:update"
        assert normalize_event_name("context_stale", "context") == "context:stale"
        assert normalize_event_name("persona_switched", "context") == "persona:switched"
        assert normalize_event_name("inference_complete", "inference") == "inference:complete"
        assert normalize_event_name("graph_event", "graph") == "graph:event"
        assert normalize_event_name("lint:complete", "lint") == "lint:complete"
        assert normalize_event_name("custom_event", "graph") == "graph:custom_event"

    def test_main_app_registers_unified_and_legacy_sse_routes(self):
        from app.main import app as main_app

        paths = {route.path for route in main_app.routes}
        assert "/api/events/stream" in paths
        assert "/api/lint/stream" in paths
        assert "/api/context/stream" in paths

    @pytest.mark.asyncio
    async def test_stream_requires_auth(self):
        app = FastAPI()
        app.state.shutdown_event = asyncio.Event()
        app.include_router(events_stream_router)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.get("/api/events/stream")
            assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_stream_degrades_gracefully_without_broadcasters_and_emits_keepalive(
        self, monkeypatch
    ):
        monkeypatch.setattr(event_stream_module, "KEEPALIVE_INTERVAL", 0.05)

        app = FastAPI()
        shutdown = asyncio.Event()
        app.state.shutdown_event = shutdown
        app.include_router(events_stream_router)
        app.dependency_overrides[get_current_user] = lambda: _make_user()

        async def _stop_soon():
            await asyncio.sleep(0.14)
            shutdown.set()

        stopper = asyncio.create_task(_stop_soon())
        try:
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as ac:
                resp = await ac.get("/api/events/stream")
                assert resp.status_code == 200
                assert "text/event-stream" in resp.headers["content-type"]
                assert resp.headers.get("x-accel-buffering") == "no"
                assert ": keepalive\n\n" in resp.text
        finally:
            await stopper

    @pytest.mark.asyncio
    async def test_stream_multiplexes_lint_context_inference_and_graph_events(self):
        app = FastAPI()
        shutdown = asyncio.Event()
        lint_broadcast = LintBroadcast()
        context_broadcast = ContextBroadcast()
        event_bus = WorkspaceEventBus()

        app.state.shutdown_event = shutdown
        app.state.lint_broadcast = lint_broadcast
        app.state.context_broadcast = context_broadcast
        app.state.event_bus = event_bus
        app.include_router(events_stream_router)
        app.dependency_overrides[get_current_user] = lambda: _make_user()

        async def _publish_all():
            # Wait until stream subscribes to all three broadcasters
            for _ in range(50):
                if (
                    lint_broadcast.client_count == 1
                    and context_broadcast.client_count == 1
                    and event_bus.client_count == 1
                ):
                    break
                await asyncio.sleep(0.01)

            await lint_broadcast.publish(
                SSEEvent(event="validation_complete", data={"conforms": True, "violation_count": 0})
            )
            await context_broadcast.publish(
                SSEEvent(event="context_update", data={"location_zone": "office"})
            )
            await event_bus.publish(
                SSEEvent(event="inference:complete", data={"inferred_count": 7})
            )
            await event_bus.publish(
                SSEEvent(event="graph:event", data={"event_iri": "urn:sempkm:event:1"})
            )
            await asyncio.sleep(0.05)
            shutdown.set()

        publisher = asyncio.create_task(_publish_all())
        try:
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as ac:
                resp = await ac.get("/api/events/stream")
                assert resp.status_code == 200
                body = resp.text
                assert "event: lint:complete\n" in body
                assert '"violation_count": 0' in body
                assert "event: context:update\n" in body
                assert '"location_zone": "office"' in body
                assert "event: inference:complete\n" in body
                assert '"inferred_count": 7' in body
                assert "event: graph:event\n" in body
                assert '"event_iri": "urn:sempkm:event:1"' in body
        finally:
            await publisher

        # Verify clean teardown of all subscriber queues
        assert lint_broadcast.client_count == 0
        assert context_broadcast.client_count == 0
        assert event_bus.client_count == 0


# ---------------------------------------------------------------------------
# 2. Nginx Configuration for /api/events/stream
# ---------------------------------------------------------------------------


class TestNginxUnifiedSSE:
    def test_nginx_events_stream_block_preserves_lazy_dns_and_sameorigin(self):
        conf = (REPO_ROOT / "frontend" / "nginx.conf").read_text(encoding="utf-8")

        # Lazy Docker DNS preserved
        assert "resolver 127.0.0.11" in conf
        assert 'set $sempkm_api "api:8000";' in conf

        # /api/events/stream unbuffered SSE block
        events_block = _extract_location_block(conf, "= /api/events/stream")
        assert "proxy_pass http://$sempkm_api$request_uri;" in events_block
        assert "proxy_buffering off;" in events_block
        assert "proxy_cache off;" in events_block
        assert "proxy_read_timeout 86400s;" in events_block
        assert 'add_header X-Accel-Buffering "no" always;' in events_block
        assert 'add_header X-Content-Type-Options "nosniff" always;' in events_block
        assert 'add_header X-Frame-Options "DENY" always;' in events_block

        # /browser/ SAMEORIGIN preserved; per-request nonce CSP with
        # frame-ancestors 'self' is emitted by FastAPI CSPMiddleware (no duplicate nginx CSP)
        browser_block = _extract_location_block(conf, "/browser/")
        assert 'add_header X-Frame-Options "SAMEORIGIN" always;' in browser_block
        assert "Content-Security-Policy" not in browser_block
        from app.middleware.csp import build_csp_header
        browser_csp = build_csp_header("test-nonce", allow_same_origin_framing=True)
        assert "frame-ancestors 'self'" in browser_csp
        assert "'unsafe-inline'" not in browser_csp.split("script-src")[1].split(";")[0]

    def test_nginx_preserves_port_on_redirects_and_sidebar_uses_trailing_slash(self):
        """Regression test: port-mapped deployments (:4000) must never lose port on redirects."""
        for fname in ("nginx.conf", "nginx.demo.conf"):
            conf = (REPO_ROOT / "frontend" / fname).read_text(encoding="utf-8")
            assert "absolute_redirect off;" in conf, f"{fname} missing absolute_redirect off"
            assert "proxy_set_header Host $host;" not in conf, (
                f"{fname} still uses Host $host instead of $http_host"
            )
            assert "proxy_set_header Host $http_host;" in conf

        sidebar = (TEMPLATES_DIR / "components" / "_sidebar.html").read_text(encoding="utf-8")
        assert 'href="/browser/?panel=sparql"' in sidebar
        assert 'href="/browser?' not in sidebar

        inbox = (TEMPLATES_DIR / "browser" / "partials" / "inbox_list.html").read_text(encoding="utf-8")
        assert 'href="/browser?' not in inbox


# ---------------------------------------------------------------------------
# 3. Client EventBus (frontend/static/js/event-bus.js)
# ---------------------------------------------------------------------------


class TestClientEventBusJS:
    def test_event_bus_syntax_and_leader_election_failover(self):
        js_path = REPO_ROOT / "frontend" / "static" / "js" / "event-bus.js"
        assert js_path.is_file()

        # Syntax check
        chk = subprocess.run(
            ["node", "--check", str(js_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert chk.returncode == 0, chk.stderr

        # Behavioral test under Node with mocked Web Locks, BroadcastChannel, EventSource, document
        harness = f"""
const assert = require('assert');

// Mock DOM CustomEvent + document
const dispatched = [];
global.CustomEvent = class CustomEvent {{
  constructor(type, init) {{
    this.type = type;
    this.detail = init && init.detail;
  }}
}};
global.document = {{
  dispatchEvent(ev) {{ dispatched.push(ev); }}
}};

// Mock EventSource
const openEventSources = [];
global.EventSource = class MockEventSource {{
  constructor(url) {{
    this.url = url;
    this.readyState = 1;
    this.listeners = {{}};
    this.closed = false;
    openEventSources.push(this);
    setTimeout(() => {{ if (!this.closed && this.onopen) this.onopen(); }}, 0);
  }}
  addEventListener(name, fn) {{
    (this.listeners[name] = this.listeners[name] || []).push(fn);
  }}
  emit(name, payload) {{
    const fns = this.listeners[name] || [];
    for (const fn of fns) fn({{ data: JSON.stringify(payload) }});
  }}
  close() {{
    this.closed = true;
    this.readyState = 2;
  }}
}};

// Mock BroadcastChannel
const channelsByName = {{}};
global.BroadcastChannel = class MockBroadcastChannel {{
  constructor(name) {{
    this.name = name;
    this.closed = false;
    (channelsByName[name] = channelsByName[name] || []).push(this);
  }}
  postMessage(msg) {{
    for (const peer of (channelsByName[this.name] || [])) {{
      if (peer !== this && !peer.closed && peer.onmessage) {{
        peer.onmessage({{ data: msg }});
      }}
    }}
  }}
  close() {{
    this.closed = true;
    channelsByName[this.name] = (channelsByName[this.name] || []).filter(c => c !== this);
  }}
}};

// Mock Web Locks API (FIFO queue per lock name)
const lockQueues = {{}};
const lockHeld = {{}};
global.navigator = {{
  locks: {{
    request(name, cb) {{
      return new Promise((resolve, reject) => {{
        const run = () => {{
          lockHeld[name] = true;
          Promise.resolve(cb()).then((val) => {{
            lockHeld[name] = false;
            const next = (lockQueues[name] || []).shift();
            if (next) next();
            resolve(val);
          }}, (err) => {{
            lockHeld[name] = false;
            const next = (lockQueues[name] || []).shift();
            if (next) next();
            reject(err);
          }});
        }};
        if (!lockHeld[name]) {{
          run();
        }} else {{
          (lockQueues[name] = lockQueues[name] || []).push(run);
        }}
      }});
    }}
  }}
}};

global.window = global;
const mod = require({json.dumps(str(js_path))});

(async () => {{
  assert.ok(global.SemPKM && global.SemPKM.eventBus);
  assert.strictEqual(typeof global.SemPKM.eventBus.subscribe, 'function');
  assert.strictEqual(typeof global.SemPKM.eventBus.start, 'function');
  assert.strictEqual(typeof global.SemPKM.eventBus.stop, 'function');
  assert.strictEqual(typeof global.SemPKM.eventBus.getState, 'function');

  // Create two simulated tabs
  const tab1 = mod.createEventBus();
  const tab2 = mod.createEventBus();

  const tab1Events = [];
  const tab2Events = [];
  const unsub1 = tab1.subscribe('lint:complete', (data) => tab1Events.push(data));
  tab2.subscribe('lint:complete', (data) => tab2Events.push(data));

  tab1.start();
  tab2.start();
  await new Promise(r => setTimeout(r, 20));

  // Only ONE EventSource opened across both tabs!
  assert.strictEqual(openEventSources.length, 1);
  assert.strictEqual(openEventSources[0].url, '/api/events/stream');
  assert.strictEqual(tab1.getState().role, 'leader');
  assert.strictEqual(tab1.getState().connected, true);
  assert.strictEqual(tab2.getState().role, 'follower');
  assert.strictEqual(tab2.getState().channelName, 'sempkm-sse');

  // Leader receives SSE frame -> both tabs receive it + document CustomEvents dispatched
  openEventSources[0].emit('lint:complete', {{ conforms: true, violation_count: 0 }});
  assert.strictEqual(tab1Events.length, 1);
  assert.strictEqual(tab2Events.length, 1);
  assert.strictEqual(tab2Events[0].conforms, true);
  const eventNames = dispatched.map(e => e.type);
  assert.ok(eventNames.includes('sempkm:sse:lint'));
  assert.ok(eventNames.includes('sempkm:sse:lint:complete'));

  // Leader stops -> follower automatically promotes to leader and opens a new EventSource
  unsub1();
  tab1.stop();
  await new Promise(r => setTimeout(r, 25));
  assert.strictEqual(tab1.getState().status, 'stopped');
  assert.strictEqual(tab2.getState().role, 'leader');
  assert.strictEqual(openEventSources.length, 2);
  tab2.stop();

  // Standalone fallback when navigator.locks is unavailable
  delete global.navigator;
  const solo = mod.createEventBus();
  solo.start();
  await new Promise(r => setTimeout(r, 15));
  assert.strictEqual(solo.getState().role, 'standalone');
  assert.strictEqual(openEventSources.length, 3);
  solo.stop();

  console.log('EVENT_BUS_OK');
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        run = subprocess.run(
            ["node", "-e", harness],
            capture_output=True,
            text=True,
            check=False,
        )
        assert run.returncode == 0, run.stderr
        assert "EVENT_BUS_OK" in run.stdout


# ---------------------------------------------------------------------------
# 4. LabelService Humanization
# ---------------------------------------------------------------------------


class TestLabelServiceHumanization:
    def test_humanize_helpers(self):
        assert humanize_iri("bpkm:ActionItem") == "Action Item"
        assert humanize_iri("urn:sempkm:model:basic-pkm:Note") == "Note"
        assert humanize_iri("urn:sempkm:model:basic-pkm:ActionItem") == "Action Item"
        assert humanize_iri("urn:sempkm:model:basic-pkm:ProjectShape") == "Project"
        assert humanize_iri("http://purl.org/dc/terms/dateCreated") == "Date Created"
        assert humanize_iri("http://example.org/ns#HTTPRequest") == "HTTP Request"
        assert humanize_iri("http://example.org/ns/action_item") == "Action Item"
        assert humanize_local_name("Shape") == "Shape"
        assert strip_shape_suffix("Project Shape") == "Project"
        assert strip_shape_suffix("Shape") == "Shape"

    @pytest.mark.asyncio
    async def test_fallback_humanizes_qnames_urns_and_shapes(self):
        client = AsyncMock()
        client.query = AsyncMock(return_value={"results": {"bindings": []}})
        prefixes = PrefixRegistry()
        prefixes.register_model_prefixes({"bpkm": "urn:sempkm:model:basic-pkm:"})
        svc = LabelService(client, prefixes)

        iris = [
            "urn:sempkm:model:basic-pkm:ActionItem",
            "urn:sempkm:model:basic-pkm:Note",
            "urn:sempkm:model:basic-pkm:ProjectShape",
            "bpkm:ActionItem",
            "http://purl.org/dc/terms/dateCreated",
        ]
        resolved = await svc.resolve_batch(iris)
        assert resolved["urn:sempkm:model:basic-pkm:ActionItem"] == "Action Item"
        assert resolved["urn:sempkm:model:basic-pkm:Note"] == "Note"
        assert resolved["urn:sempkm:model:basic-pkm:ProjectShape"] == "Project"
        assert resolved["bpkm:ActionItem"] == "Action Item"
        assert resolved["http://purl.org/dc/terms/dateCreated"] == "Date Created"

    @pytest.mark.asyncio
    async def test_preserves_explicit_user_titles_while_stripping_shape_suffix_on_shapes(self):
        shape_iri = "urn:sempkm:model:basic-pkm:ProjectShape"
        user_obj_iri = "https://example.org/data/Note/custom-shape-note"
        rdfs_obj_iri = "https://example.org/data/Concept/geom-shape"

        client = AsyncMock()
        client.query = AsyncMock(
            return_value={
                "results": {
                    "bindings": [
                        {
                            "iri": {"value": shape_iri},
                            "label": {"value": "Project Shape"},
                        },
                        {
                            "iri": {"value": user_obj_iri},
                            "label": {"value": "My Project Shape"},
                            "t": {"value": "My Project Shape"},
                        },
                        {
                            "iri": {"value": rdfs_obj_iri},
                            "label": {"value": "Geometric Shape"},
                        },
                    ]
                }
            }
        )
        svc = LabelService(client, PrefixRegistry())
        resolved = await svc.resolve_batch([shape_iri, user_obj_iri, rdfs_obj_iri])

        # Leaked " Shape" suffix stripped on SHACL shape IRI
        assert resolved[shape_iri] == "Project"
        # Explicit user-authored dcterms:title untouched
        assert resolved[user_obj_iri] == "My Project Shape"
        # Ordinary non-shape resource rdfs:label untouched
        assert resolved[rdfs_obj_iri] == "Geometric Shape"

        # Cache hit avoids second query
        again = await svc.resolve(user_obj_iri)
        assert again == "My Project Shape"
        assert client.query.await_count == 1

        # Invalidation forces re-query
        svc.invalidate([user_obj_iri])
        await svc.resolve(user_obj_iri)
        assert client.query.await_count == 2


# ---------------------------------------------------------------------------
# 5. Admin Model Detail TOUR.md Fixes (#4b, #5, #6, #7, #8, #9, #66)
# ---------------------------------------------------------------------------


class TestAdminModelDetailFixes:
    def test_marketplace_route_registered_before_model_id_catchall(self):
        """Regression test for TOUR #66: /models/marketplace must precede /models/{model_id}."""
        get_paths = [
            route.path
            for route in admin_router.routes
            if "GET" in getattr(route, "methods", set())
        ]
        assert "/admin/models/marketplace" in get_paths
        assert "/admin/models/{model_id}" in get_paths
        assert get_paths.index("/admin/models/marketplace") < get_paths.index(
            "/admin/models/{model_id}"
        )

    def test_describe_field_type_humanizes_xsd_and_model_refs(self):
        type_meta = {
            "Person": {"label": "Person", "icon": "user", "color": "#2563eb"},
        }
        dt_badge = _describe_field_type("xsd:dateTime", type_meta)
        assert dt_badge["kind"] == "datatype"
        assert dt_badge["label"] == "Date & Time"
        assert dt_badge["icon"] == "clock"
        assert dt_badge["raw"] == "xsd:dateTime"

        ref_badge = _describe_field_type("Person (ref)", type_meta)
        assert ref_badge["kind"] == "ref"
        assert ref_badge["label"] == "Person"
        assert ref_badge["icon"] == "user"
        assert ref_badge["color"] == "#2563eb"

    @pytest.mark.asyncio
    async def test_query_shapes_batched_runs_single_sparql_query(self):
        """TOUR #9: fetching N shapes + properties uses 1 batched query instead of 1 + N."""
        client = AsyncMock()
        client.query = AsyncMock(
            return_value={
                "results": {
                    "bindings": [
                        {
                            "shape": {"value": "urn:sempkm:model:basic-pkm:NoteShape"},
                            "shapeLabel": {"value": "Note Shape"},
                            "targetClass": {"value": "urn:sempkm:model:basic-pkm:Note"},
                            "name": {"value": "Title"},
                            "path": {"value": "http://purl.org/dc/terms/title"},
                            "datatype": {"value": "http://www.w3.org/2001/XMLSchema#string"},
                            "minCount": {"value": "1"},
                            "maxCount": {"value": "1"},
                            "order": {"value": "1"},
                        },
                        {
                            "shape": {"value": "urn:sempkm:model:basic-pkm:ProjectShape"},
                            "shapeLabel": {"value": "Project Shape"},
                            "targetClass": {"value": "urn:sempkm:model:basic-pkm:Project"},
                            "name": {"value": "Start Date"},
                            "path": {"value": "https://schema.org/startDate"},
                            "datatype": {"value": "http://www.w3.org/2001/XMLSchema#date"},
                            "order": {"value": "2"},
                        },
                    ]
                }
            }
        )
        shapes = await _query_shapes_batched(
            client, "urn:sempkm:model:basic-pkm:shapes", "urn:sempkm:model:basic-pkm:"
        )
        assert client.query.await_count == 1
        assert len(shapes) == 2
        assert shapes[0]["label"] == "Note Shape"
        assert shapes[0]["properties"][0]["type"] == "xsd:string"
        assert shapes[0]["properties"][0]["cardinality"] == "1..1"
        assert shapes[1]["label"] == "Project Shape"
        assert shapes[1]["properties"][0]["type"] == "xsd:date"

    @pytest.mark.asyncio
    async def test_fetch_type_analytics_fast_uses_created_fallback_for_growth(self):
        """TOUR #6 & #9: growth_trend populates from dcterms:created when object.create events are empty."""
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
        type_iri = "urn:sempkm:model:basic-pkm:Note"

        async def _query(sparql: str):
            if "COUNT(DISTINCT ?s) AS ?count" in sparql:
                return {"results": {"bindings": [{"type": {"value": type_iri}, "count": {"value": "3"}}]}}
            if "MAX(?mod) AS ?lastMod" in sparql:
                return {"results": {"bindings": [{"type": {"value": type_iri}, "lastMod": {"value": now_iso}}]}}
            if "object.create" in sparql:
                return {"results": {"bindings": []}}
            if "dc/terms/created" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {"type": {"value": type_iri}, "ts": {"value": now_iso}},
                            {"type": {"value": type_iri}, "ts": {"value": now_iso}},
                        ]
                    }
                }
            if "ORDER BY DESC(?linkCount) LIMIT 5" in sparql:
                return {"results": {"bindings": [{"label": {"value": "Seed Note"}, "linkCount": {"value": "2"}}]}}
            if "COUNT(?link) AS ?linkCount" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {"s": {"value": "urn:obj:1"}, "linkCount": {"value": "3"}},
                            {"s": {"value": "urn:obj:2"}, "linkCount": {"value": "6"}},
                        ]
                    }
                }
            return {"results": {"bindings": []}}

        client = AsyncMock()
        client.query = AsyncMock(side_effect=_query)
        result = await _fetch_type_analytics_fast(client, [type_iri])

        entry = result[type_iri]
        assert entry["count"] == 3
        assert entry["avg_connections"] == 3.0  # (3 + 6 + 0) / 3
        assert entry["last_modified"] == now_iso
        assert len(entry["growth_trend"]) == 8
        assert entry["growth_trend"][-1]["count"] == 2  # populated via dcterms:created fallback!

    @pytest.mark.asyncio
    async def test_query_entailment_examples_parallel_and_adds_tooltips(self):
        """TOUR #8 & #9: entailment examples run concurrently and include plain-English tooltips."""
        async def _query(sparql: str):
            if "owl#inverseOf" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {
                                "p": {"value": "urn:sempkm:model:basic-pkm:hasPart"},
                                "q": {"value": "urn:sempkm:model:basic-pkm:partOf"},
                            }
                        ]
                    }
                }
            return {"results": {"bindings": []}}

        client = AsyncMock()
        client.query = AsyncMock(side_effect=_query)
        label_svc = AsyncMock()
        label_svc.resolve_batch = AsyncMock(
            return_value={
                "urn:sempkm:model:basic-pkm:hasPart": "Has Part",
                "urn:sempkm:model:basic-pkm:partOf": "Part Of",
            }
        )

        examples = await _query_entailment_examples(client, "basic-pkm", label_svc)
        assert "owl:inverseOf" in examples
        ex = examples["owl:inverseOf"][0]
        assert ex["label_a"] == "Has Part"
        assert ex["label_b"] == "Part Of"
        assert "automatically infers" in ex["tooltip"]
        assert all("tooltip" in meta for meta in ENTAILMENT_DISPLAY.values())

    @pytest.mark.asyncio
    async def test_model_detail_renders_shapes_tab_badges_and_htmx_charts(self):
        """TOUR #4b, #5, #6, #7, #8: rendered Model Detail HTML includes all fixes (even on HX-Request)."""
        app = FastAPI()
        templates = Jinja2Blocks(directory=TEMPLATES_DIR)
        templates.env.filters["asset_url"] = lambda name: f"/js/{name}"
        app.state.templates = templates
        app.include_router(admin_router)

        mock_model_svc = AsyncMock(spec=ModelService)
        mock_model_svc.get_model_detail = AsyncMock(
            return_value={
                "info": InstalledModel(
                    model_id="basic-pkm",
                    version="1.0.0",
                    name="Basic PKM",
                    description="Starter personal knowledge management model.",
                    namespace="urn:sempkm:model:basic-pkm:",
                    installed_at="2026-10-28T00:00:00Z",
                ),
                "types": [
                    {
                        "iri": "urn:sempkm:model:basic-pkm:Note",
                        "local_name": "Note",
                        "label": "Note",
                        "comment": "A markdown note.",
                    }
                ],
                "properties": [
                    {
                        "iri": "urn:sempkm:model:basic-pkm:relatedNote",
                        "label": "Related Note",
                        "comment": "",
                        "prop_type": "Object",
                        "domain": "Note",
                        "range": "Note",
                        "inverse": "",
                    }
                ],
                "views": [],
                "shapes": [
                    {
                        "label": "Note Shape",
                        "target_class": "Note",
                        "target_class_iri": "urn:sempkm:model:basic-pkm:Note",
                        "property_count": 2,
                        "properties": [
                            {
                                "name": "Title",
                                "path": "dcterms:title",
                                "type": "xsd:string",
                                "cardinality": "1..1",
                                "group": "Basic Info",
                                "required": True,
                            },
                            {
                                "name": "Related",
                                "path": "relatedNote",
                                "type": "Note (ref)",
                                "cardinality": "0..*",
                                "group": "Links",
                                "required": False,
                            },
                        ],
                    }
                ],
                "prefixes": {},
                "subclass_edges": [],
            }
        )
        mock_model_svc.get_type_analytics = AsyncMock(
            return_value={
                "urn:sempkm:model:basic-pkm:Note": {
                    "count": 4,
                    "top_nodes": [{"label": "Welcome Note", "link_count": 2}],
                    "avg_connections": 2.0,
                    "last_modified": "2026-10-28T10:00:00Z",
                    "growth_trend": [
                        {"week": f"2026-W3{i}", "count": 1 if i == 7 else 0}
                        for i in range(8)
                    ],
                    "link_distribution": [{"bucket": "1-2", "count": 4}],
                }
            }
        )

        app.dependency_overrides[get_model_service] = lambda: mock_model_svc
        # Override require_role("owner") dependency registered on the route
        for route in admin_router.routes:
            if getattr(route, "path", "") == "/admin/models/{model_id}":
                for dep in route.dependant.dependencies:
                    if dep.call is not get_model_service:
                        app.dependency_overrides[dep.call] = lambda: _make_user("owner")

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.get("/admin/models/basic-pkm", headers={"HX-Request": "true"})
            assert resp.status_code == 200
            html_out = resp.text

            # #4b Shapes tab & panel
            assert 'data-tab="shapes"' in html_out
            assert 'id="shapes-panel"' in html_out
            assert "SHACL Shapes" in html_out

            # #5 Styled datatype & reference badges (instead of raw xsd:string only)
            assert "type-badge type-badge--datatype" in html_out
            assert "type-badge type-badge--ref" in html_out
            assert 'title="xsd:string"' in html_out
            assert ">Text<" in html_out or "Text" in html_out

            # #6 Chart initializer present inside content block (works on htmx swaps!)
            assert "function initTypeCharts" in html_out
            assert "+1 created" in html_out

            # #7 Centered layout & full-size relationship graph rules
            assert "margin: 0 auto;" in html_out
            assert "#relationships-panel .ontology-cy-container" in html_out

            # #8 Inference settings list & tooltip enhancement
            assert "enhanceInferenceExamples" in html_out
            assert "entailment-examples-list" in html_out
            # Chart.js config preserves all 5 link-distribution labels & theme awareness
            assert "autoSkip: false" in html_out
            assert "_getChartTheme" in html_out

    def test_resolve_growth_window_anchors_historical_seed_data(self):
        """When dated objects predate the trailing 8 weeks, anchor the window to the latest active week."""
        now = datetime(2026, 11, 28, tzinfo=timezone.utc)
        trend, label = _resolve_growth_window({"2026-W03": 2, "2026-W05": 1}, now)
        assert len(trend) == 8
        assert sum(pt["count"] for pt in trend) == 3
        assert trend[-1] == {"week": "2026-W05", "count": 1}
        assert "2026" in label

        # Recent activity keeps standard "last 8 weeks" window
        recent_trend, recent_label = _resolve_growth_window({"2026-W48": 4}, now)
        assert recent_label == "last 8 weeks"
        assert recent_trend[-1] == {"week": "2026-W48", "count": 4}

    def test_icon_service_loads_all_models_not_only_last(self):
        """Regression test: IconService._build_cache must load icons from every model directory."""
        svc = IconService(models_dir=str(REPO_ROOT / "models"))
        icon_map = svc.get_icon_map("tree")
        assert "urn:sempkm:model:basic-pkm:Note" in icon_map
        assert "urn:sempkm:model:basic-pkm:Concept" in icon_map
        assert icon_map["urn:sempkm:model:basic-pkm:Concept"]["icon"] != "circle"
        assert "urn:sempkm:model:crm:Contact" in icon_map

    def test_ontology_diagram_uses_lazy_cytoscape_loader(self):
        """Regression test: Relationships tab must lazy-load Cytoscape via ensureCytoscape()."""
        tpl = (TEMPLATES_DIR / "admin" / "model_ontology_diagram.html").read_text(encoding="utf-8")
        assert "ensureCytoscape" in tpl
        assert "var cy = cytoscape({" not in tpl
