"""Spatial Canvas v3.0 Hardening tests (`canvas-v3-0-hardening`).

Covers all 7 confirmed Canvas 2.1 defects + input ergonomics:
  1. Revision conflict guard (backend PUT 409 + frontend revision tracking & Conflict pill)
  2. >100-card batch cliff (chunked <=100 pairwise batch-edges + <=200 nodes-meta)
  3. AI convo `'root'` / `'convo'` sentinel edge source resolution (convo.py + JS)
  4. Node & frame `color` rendering (presets "1"-"6", named palette, #RRGGBB, XSS guard)
  5. Per-user scoped `canvas_resource_iri` in `rdf_sync.py` + legacy fallback read
  6. & 7. JSON Canvas 1.0 import/export fidelity (file/image/link, edge sides/ends/color,
     edgeKind='annotation', strict color normalization omitting 'slate')
  8. Input ergonomics (wheel-pan vs Ctrl/Cmd+zoom, right-click pan guard, multi-select
     arrow-key nudging across Grid/Shift/Alt steps)
"""

from __future__ import annotations

import json
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.canvas.convo import sanitize_canvas_op
from app.canvas.jsoncanvas import (
    canvas_document_to_jsoncanvas,
    jsoncanvas_to_canvas_document,
    normalize_jsoncanvas_color,
)
from app.canvas.rdf_sync import (
    build_delete_canvas_sparql,
    build_read_canvas_sparql,
    build_sync_canvas_sparql,
    candidate_canvas_iris,
    canvas_resource_iri,
    legacy_canvas_resource_iri,
)
from app.canvas.router import (
    api_router,
    get_canvas_icon_service,
    get_canvas_prefix_registry,
    get_canvas_service,
    router as canvas_router,
)
from app.canvas.service import CanvasService
from app.db.base import Base
from app.db.session import get_db_session
from app.dependencies import (
    get_label_service,
    get_shapes_service,
    get_triplestore_client,
)
from app.services.icons import IconService
from app.services.prefixes import PrefixRegistry
from tests.test_stage2_canvas_frontend import DOM_HARNESS_JS, _run_node


def _make_user(email: str, user_id: uuid.UUID | None = None, role: str = "owner") -> User:
    return User(
        id=user_id or uuid.uuid4(),
        email=email,
        role=role,
    )


async def _make_test_app(user: User, triplestore_mock: MagicMock | None = None):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    db_session = session_factory()
    db_session.add(user)
    await db_session.commit()

    canvas_svc = CanvasService()
    ts = triplestore_mock or MagicMock()
    if triplestore_mock is None:
        ts.update = AsyncMock(return_value=None)
        ts.query = AsyncMock(return_value={"results": {"bindings": []}})

    app = FastAPI()
    app.include_router(canvas_router)
    app.include_router(api_router)

    async def _ov_user():
        return user

    async def _ov_db():
        yield db_session

    async def _ov_canvas_svc():
        return canvas_svc

    async def _ov_ts():
        return ts

    app.dependency_overrides[get_current_user] = _ov_user
    app.dependency_overrides[get_db_session] = _ov_db
    app.dependency_overrides[get_canvas_service] = _ov_canvas_svc
    app.dependency_overrides[get_triplestore_client] = _ov_ts
    app.dependency_overrides[get_label_service] = lambda: MagicMock()
    app.dependency_overrides[get_shapes_service] = lambda: MagicMock()
    app.dependency_overrides[get_canvas_icon_service] = lambda: IconService(models_dir=None)
    app.dependency_overrides[get_canvas_prefix_registry] = lambda: PrefixRegistry()

    return app, db_session, engine, ts


# ---------------------------------------------------------------------------
# Defect 1: Revision Conflict Guard (Backend HTTP + Frontend Engine)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_backend_canvas_revision_409_conflict_guard() -> None:
    """PUT /api/canvas/{id} enforces optimistic locking via revision and returns 409 on stale writes."""
    user = _make_user("rev-guard@example.com")
    app, db, engine, _ = await _make_test_app(user)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Initial GET returns revision 0 when unset
            get_r = await client.get("/api/canvas/default")
            assert get_r.status_code == 200
            assert get_r.json()["revision"] == 0

            # First PUT creates document at revision 1
            put1 = await client.put(
                "/api/canvas/default",
                json={"document": {"nodes": [{"id": "n1", "x": 24, "y": 24}], "edges": []}, "revision": 0},
            )
            assert put1.status_code == 200
            assert put1.json()["revision"] == 1

            # Second tab trying to save with stale revision 0 fails with 409 Conflict
            put_stale = await client.put(
                "/api/canvas/default",
                json={"document": {"nodes": [{"id": "n2", "x": 48, "y": 48}], "edges": []}, "revision": 0},
            )
            assert put_stale.status_code == 409
            assert "Revision conflict" in put_stale.json()["detail"]

            # Current revision 1 still succeeds and increments to 2
            put2 = await client.put(
                "/api/canvas/default",
                json={"document": {"nodes": [{"id": "n1", "x": 72, "y": 24}], "edges": []}, "revision": 1},
            )
            assert put2.status_code == 200
            assert put2.json()["revision"] == 2

            # POST /api/canvas/sessions includes revision: 1
            create_r = await client.post("/api/canvas/sessions", json={"name": "Rev Session"})
            assert create_r.status_code == 200
            assert create_r.json()["revision"] == 1
    finally:
        await db.close()
        await engine.dispose()


def _full_harness() -> str:
    return (
        DOM_HARNESS_JS
        .replace(
            "'canvas/canvas-engine.js',",
            "'canvas/canvas-frames.js',\n  'canvas/canvas-convo.js',\n  'canvas/canvas-interop.js',\n  'canvas/canvas-lod.js',\n  'canvas/canvas-mindmap.js',\n  'canvas/canvas-engine.js',",
        )
        .replace(
            '<div class="spatial-canvas-layer"></div>',
            '<div class="spatial-frames-layer"></div>\n          <div class="spatial-canvas-layer"></div>',
        )
    )


def test_frontend_revision_tracking_and_409_conflict_pill() -> None:
    """Frontend sends state.revision on PUT, updates it on 200, and shows Conflict on 409."""
    script = _full_harness() + r"""
(async () => {
const putBodies = [];
let putCount = 0;

global.apiFetch = async (url, opts) => {
  const method = (opts && opts.method) || 'GET';
  if (url === '/api/canvas/sessions/list' && method === 'GET') {
    return {
      ok: true,
      status: 200,
      json: async () => ({ sessions: [{ id: 'default', name: 'Default' }], active_session_id: 'default' }),
    };
  }
  if (url === '/api/canvas/default' && method === 'GET') {
    return {
      ok: true,
      status: 200,
      json: async () => ({
        canvas_id: 'default',
        revision: 3,
        updated_at: '2026-12-10T00:00:00Z',
        document: {
          nodes: [{ id: 'n1', title: 'Alpha', uri: 'urn:test:alpha', x: 48, y: 48 }],
          edges: [],
        },
      }),
    };
  }
  if (url === '/api/canvas/default' && method === 'PUT') {
    putCount += 1;
    putBodies.push(JSON.parse(opts.body));
    if (putCount === 1) {
      return {
        ok: true,
        status: 200,
        json: async () => ({ canvas_id: 'default', revision: 4, updated_at: '2026-12-10T00:01:00Z' }),
      };
    }
    const err = new Error('Request failed (409).');
    err.status = 409;
    err.body = JSON.stringify({ detail: 'Revision conflict: expected 4, current is 5' });
    throw err;
  }
  return { ok: true, status: 200, json: async () => ({}) };
};

const host = createCanvasDom('');
const inst = window.SemPKMCanvas.mount(host);
await new Promise(r => setTimeout(r, 25));

const revAfterLoad = inst.state.revision;
await window.SemPKMCanvas.save();
const revAfterFirstSave = inst.state.revision;

// Second save hits 409 Conflict
await window.SemPKMCanvas.save();
const pill = host.querySelector('[data-role="autosave-pill"]');

console.log(JSON.stringify({
  revAfterLoad,
  firstPutRevision: putBodies[0].revision,
  revAfterFirstSave,
  secondPutRevision: putBodies[1].revision,
  revAfterConflict: inst.state.revision,
  saveStatusAfterConflict: inst.state.saveStatus,
  pillStatus: pill ? pill.getAttribute('data-status') : null,
  pillText: pill ? pill.textContent : null,
  toasts: global.SemPKM._toasts,
}));
})().catch(err => { console.error(err); process.exit(1); });
"""
    res = _run_node(script)
    assert res["revAfterLoad"] == 3
    assert res["firstPutRevision"] == 3
    assert res["revAfterFirstSave"] == 4
    assert res["secondPutRevision"] == 4
    assert res["revAfterConflict"] == 4
    assert res["saveStatusAfterConflict"] == "conflict"
    assert res["pillStatus"] == "conflict"
    assert res["pillText"] == "Conflict"
    assert any("Revision conflict" in t for t in res["toasts"])


# ---------------------------------------------------------------------------
# Defect 2: >100-Card Batch Cliff (Chunked batch-edges & nodes-meta)
# ---------------------------------------------------------------------------


def test_frontend_chunked_batch_edges_and_nodes_meta_over_100_cards() -> None:
    """fetchBulkEdges chunks <=100 IRIs pairwise; hydrateNodesMeta chunks <=200 IRIs."""
    script = _full_harness() + r"""
(async () => {
const batchEdgeCalls = [];
const nodesMetaCalls = [];

global.apiFetch = async (url, opts) => {
  const method = (opts && opts.method) || 'GET';
  if (url === '/api/canvas/sessions' && method === 'GET') {
    return { ok: true, status: 200, json: async () => ({ sessions: [], active_session_id: null }) };
  }
  if (url === '/api/canvas/batch-edges' && method === 'POST') {
    const body = JSON.parse(opts.body);
    batchEdgeCalls.push(body.iris);
    const set = new Set(body.iris);
    const edges = [];
    // Cross-chunk edge between urn:n:0 (chunk 0) and urn:n:120 (chunk 2)
    if (set.has('urn:n:0') && set.has('urn:n:120')) {
      edges.push({
        source: 'urn:n:0',
        target: 'urn:n:120',
        predicate: 'urn:p:rel',
        predicate_label: 'relatedTo',
      });
    }
    // Duplicate within/across blocks to verify deduplication
    if (set.has('urn:n:0') && set.has('urn:n:1')) {
      edges.push({
        source: 'urn:n:0',
        target: 'urn:n:1',
        predicate: 'urn:p:dup',
        predicate_label: 'dupEdge',
      });
    }
    return { ok: true, status: 200, json: async () => ({ edges }) };
  }
  if (url === '/api/canvas/nodes-meta' && method === 'POST') {
    const body = JSON.parse(opts.body);
    nodesMetaCalls.push(body.iris);
    const nodes = {};
    for (const iri of body.iris) {
      nodes[iri] = {
        type_iri: 'urn:test:Note',
        type_label: 'Note',
        type_color: '#0d9488',
        properties: [],
      };
    }
    return { ok: true, status: 200, json: async () => ({ nodes }) };
  }
  return { ok: true, status: 200, json: async () => ({}) };
};

global.confirm = () => true;
const host = createCanvasDom('');
const inst = window.SemPKMCanvas.mount(host);

// Drop 250 RDF nodes via bulk drag payload (>200 for nodes-meta, >100 for batch-edges)
const dropItems = [];
for (let i = 0; i < 250; i++) {
  dropItems.push({ iri: 'urn:n:' + i, label: 'N' + i });
}
global.SemPKM.__canvasDragPayload = { items: dropItems };
document.dispatchEvent({
  type: 'drop',
  clientX: 200,
  clientY: 200,
  dataTransfer: { getData: () => '' },
});
await new Promise(r => setTimeout(r, 40));

const exported = window.SemPKMCanvas.exportState();

console.log(JSON.stringify({
  batchEdgeCallCount: batchEdgeCalls.length,
  maxBatchEdgeSize: batchEdgeCalls.reduce((m, c) => Math.max(m, c.length), 0),
  minBatchEdgeSize: batchEdgeCalls.reduce((m, c) => Math.min(m, c.length), 9999),
  nodesMetaCallSizes: nodesMetaCalls.map(c => c.length),
  crossChunkFound: exported.edges.some(e => e.source === 'urn:n:0' && e.target === 'urn:n:120'),
  dupEdgeCount: exported.edges.filter(e => e.source === 'urn:n:0' && e.target === 'urn:n:1' && e.label === 'dupEdge').length,
  node249HydratedType: inst.state.nodes.find(n => n.id === 'urn:n:249').typeLabel,
}));
})().catch(err => { console.error(err); process.exit(1); });
"""
    res = _run_node(script)
    assert res["batchEdgeCallCount"] > 1
    assert res["maxBatchEdgeSize"] <= 100
    assert res["minBatchEdgeSize"] > 0
    assert res["nodesMetaCallSizes"] == [200, 50]
    assert res["crossChunkFound"] is True
    assert res["dupEdgeCount"] == 1
    assert res["node249HydratedType"] == "Note"


# ---------------------------------------------------------------------------
# Defect 3: AI Convo 'root' / 'convo' Edge Source Sentinel Resolution
# ---------------------------------------------------------------------------


def test_convo_py_preserves_root_and_convo_edge_sources() -> None:
    """sanitize_canvas_op normalizes case variants of 'root' and 'convo' edge sources."""
    raw_json = json.dumps(
        {
            "op": "spawn_cluster",
            "nodes": [
                {"tempId": "temp-1", "title": "Idea 1", "markdown": "Point 1"},
                {"tempId": "temp-2", "title": "Idea 2", "markdown": "Point 2"},
            ],
            "edges": [
                {"from": "ROOT", "to": "temp-1", "label": "mentions"},
                {"from": "Convo", "to": "temp-2", "label": "explains"},
            ],
        }
    )
    op_root = sanitize_canvas_op(raw_json)
    assert op_root is not None
    assert op_root["edges"][0]["from"] == "root"
    assert op_root["edges"][1]["from"] == "convo"


def test_frontend_convo_root_and_convo_edge_source_mapping() -> None:
    """Both canvas-convo.js (runConvoTurn fallback) and canvas-engine.js (spawnClusterFromConvo) map 'root'/'convo' edge sources to convoNode.id."""
    script = _full_harness() + r"""
(async () => {
global.apiFetch = async (url, opts) => {
  if (url === '/api/canvas/convo/turn') {
    const sseBody =
      'event: canvas_op\n' +
      'data: ' + JSON.stringify({
        op: 'spawn_cluster',
        nodes: [
          { tempId: 't1', title: 'Idea A', markdown: 'A' },
          { tempId: 't2', title: 'Idea B', markdown: 'B' },
        ],
        edges: [
          { from: 'root', to: 't1', label: 'spawns' },
          { from: 'convo', to: 't2', label: 'notes' },
        ],
      }) + '\n\n' +
      'event: done\n' +
      'data: {}\n\n';
    return {
      ok: true,
      status: 200,
      text: async () => sseBody,
    };
  }
  return { ok: true, status: 200, json: async () => ({ sessions: [], active_session_id: null }) };
};

// 1. Direct SemPKMCanvasConvo.runConvoTurn fallback (no onSpawnCluster callback)
const convoA = { id: 'convo-main-1', nodeType: 'ai-convo', x: 120, y: 120, width: 320, height: 300, convoMeta: { turns: [] } };
const stateA = {
  nodes: [convoA],
  edges: [],
  selectedNodeId: null,
  selectedNodeIds: new Set(),
};
await window.SemPKMCanvasConvo.runConvoTurn(stateA, convoA, 'Explore ideas', {});

// 2. canvas-engine.js spawnClusterFromConvo
const host = createCanvasDom('');
const inst = window.SemPKMCanvas.mount(host);
window.SemPKMCanvas.importState({
  nodes: [
    { id: 'convo-host', title: 'Convo', nodeType: 'ai-convo', x: 120, y: 120, width: 320, height: 300, convoMeta: { turns: [] } },
  ],
  edges: [],
});
const convoHost = inst.state.nodes.find(n => n.id === 'convo-host');
inst.spawnClusterFromConvo(convoHost, {
  op: 'spawn_cluster',
  nodes: [
    { tempId: 'e1', title: 'Engine A', markdown: 'EA' },
    { tempId: 'e2', title: 'Engine B', markdown: 'EB' },
  ],
  edges: [
    { from: 'root', to: 'e1', label: 'spawns' },
    { from: 'convo', to: 'e2', label: 'notes' },
  ],
});

const t1NodeA = stateA.nodes.find(n => n.title === 'Idea A');
const t2NodeA = stateA.nodes.find(n => n.title === 'Idea B');
const e1Node = inst.state.nodes.find(n => n.title === 'Engine A');
const e2Node = inst.state.nodes.find(n => n.title === 'Engine B');

console.log(JSON.stringify({
  edgesA: stateA.edges.map(e => ({ source: e.source, target: e.target, label: e.label })),
  convoIdA: convoA.id,
  t1IdA: t1NodeA.id,
  t2IdA: t2NodeA.id,
  hasDanglingRootA: stateA.edges.some(e => e.source === 'root' || e.source === 'convo'),
  edgesEngine: inst.state.edges.map(e => ({ source: e.source, target: e.target, label: e.label })),
  convoHostId: convoHost.id,
  e1Id: e1Node.id,
  e2Id: e2Node.id,
  hasDanglingRootEngine: inst.state.edges.some(e => e.source === 'root' || e.source === 'convo'),
}));
})().catch(err => { console.error(err); process.exit(1); });
"""
    res = _run_node(script)
    assert res["hasDanglingRootA"] is False
    by_target_a = {e["target"]: e for e in res["edgesA"]}
    assert by_target_a[res["t1IdA"]]["source"] == res["convoIdA"]
    assert by_target_a[res["t1IdA"]]["label"] == "spawns"
    assert by_target_a[res["t2IdA"]]["source"] == res["convoIdA"]
    assert by_target_a[res["t2IdA"]]["label"] == "notes"
    assert len(res["edgesA"]) == 2

    assert res["hasDanglingRootEngine"] is False
    by_target_e = {e["target"]: e for e in res["edgesEngine"]}
    assert by_target_e[res["e1Id"]]["source"] == res["convoHostId"]
    assert by_target_e[res["e1Id"]]["label"] == "spawns"
    assert by_target_e[res["e2Id"]]["source"] == res["convoHostId"]
    assert by_target_e[res["e2Id"]]["label"] == "notes"
    assert len(res["edgesEngine"]) == 2


# ---------------------------------------------------------------------------
# Defect 4: Node & Frame Color Rendering
# ---------------------------------------------------------------------------


def test_frontend_node_and_frame_color_rendering() -> None:
    """Nodes and frames render JSON Canvas preset 1-6, named, and #RRGGBB colors safely."""
    script = _full_harness() + r"""
global.apiFetch = async () => ({ ok: true, status: 200, json: async () => ({ sessions: [], active_session_id: null }) });

const host = createCanvasDom('');
window.SemPKMCanvas.mount(host);

window.SemPKMCanvas.importState({
  nodes: [
    { id: 'n-preset', title: 'Preset 1', uri: 'urn:test:p1', x: 48, y: 48, color: '1', typeColor: '#0d9488' },
    { id: 'n-hex', title: 'Hex Node', nodeType: 'draft', x: 360, y: 48, color: '#336699' },
    { id: 'n-unsafe', title: 'Unsafe', nodeType: 'draft', x: 648, y: 48, color: 'red; url(javascript:alert(1))' },
  ],
  edges: [],
  frames: [
    { id: 'f-preset', title: 'Preset Frame', x: 24, y: 24, width: 400, height: 300, color: '4' },
    { id: 'f-hex', title: 'Hex Frame', x: 500, y: 24, width: 400, height: 300, color: '#ff5500' },
    { id: 'f-unsafe', title: 'Unsafe Frame', x: 960, y: 24, width: 300, height: 200, color: 'expression(alert(1))' },
  ],
});

const exported = window.SemPKMCanvas.exportState();
const nodePresetEl = host.querySelector('.spatial-node[data-node-id="n-preset"]');
const nodeHexEl = host.querySelector('.spatial-node[data-node-id="n-hex"]');
const nodeUnsafeEl = host.querySelector('.spatial-node[data-node-id="n-unsafe"]');

const framePresetEl = host.querySelector('.spatial-frame[data-frame-id="f-preset"]');
const frameHexEl = host.querySelector('.spatial-frame[data-frame-id="f-hex"]');
const frameUnsafeEl = host.querySelector('.spatial-frame[data-frame-id="f-unsafe"]');

console.log(JSON.stringify({
  exportedPresetColor: exported.nodes.find(n => n.id === 'n-preset').color,
  nodePresetAttr: nodePresetEl.getAttribute('data-node-color'),
  nodePresetClass: nodePresetEl.classList.contains('has-node-color'),
  nodePresetCssVar: nodePresetEl.style.getPropertyValue('--node-color'),
  nodeHexClass: nodeHexEl.classList.contains('has-node-color'),
  nodeHexCssVar: nodeHexEl.style.getPropertyValue('--node-color'),
  nodeUnsafeClass: nodeUnsafeEl.classList.contains('has-node-color'),
  framePresetAttr: framePresetEl.getAttribute('data-frame-color'),
  framePresetClass: framePresetEl.classList.contains('has-frame-color'),
  framePresetCssVar: framePresetEl.style.getPropertyValue('--frame-color'),
  frameHexClass: frameHexEl.classList.contains('has-frame-color'),
  frameHexCssVar: frameHexEl.style.getPropertyValue('--frame-color'),
  frameUnsafeClass: frameUnsafeEl.classList.contains('has-frame-color'),
}));
"""
    res = _run_node(script)
    assert res["exportedPresetColor"] == "1"
    assert res["nodePresetAttr"] == "1"
    assert res["nodePresetClass"] is True
    assert res["nodePresetCssVar"] == "var(--canvas-color-1)"
    assert res["nodeHexClass"] is True
    assert res["nodeHexCssVar"] == "#336699"
    assert res["nodeUnsafeClass"] is False
    assert res["framePresetAttr"] == "4"
    assert res["framePresetClass"] is True
    assert res["framePresetCssVar"] == "var(--canvas-color-4)"
    assert res["frameHexClass"] is True
    assert res["frameHexCssVar"] == "#ff5500"
    assert res["frameUnsafeClass"] is False


# ---------------------------------------------------------------------------
# Defect 5: User-Scoped Canvas Resource IRIs & Legacy Fallback
# ---------------------------------------------------------------------------


def test_rdf_sync_user_scoping_and_legacy_fallback() -> None:
    """canvas_resource_iri scopes per user while candidate_canvas_iris falls back to legacy."""
    u1 = uuid.UUID("11111111-1111-1111-1111-111111111111")
    u2 = uuid.UUID("22222222-2222-2222-2222-222222222222")

    iri_u1 = canvas_resource_iri("default", u1)
    iri_u2 = canvas_resource_iri("default", u2)
    assert iri_u1 == "urn:sempkm:canvas:11111111-1111-1111-1111-111111111111:default"
    assert iri_u2 == "urn:sempkm:canvas:22222222-2222-2222-2222-222222222222:default"
    assert iri_u1 != iri_u2
    assert legacy_canvas_resource_iri("default") == "urn:sempkm:canvas:default"

    candidates_default = candidate_canvas_iris("default", u1)
    assert candidates_default == [iri_u1, "urn:sempkm:canvas:default"]

    sparql_sync = build_sync_canvas_sparql(
        "default",
        "Default Canvas",
        {"nodes": [{"id": "urn:test:note1", "uri": "urn:test:note1", "x": 0, "y": 0}]},
        user_id=u1,
    )
    assert f"<{iri_u1}>" in sparql_sync
    assert "<urn:sempkm:canvas:default>" not in sparql_sync

    read_sparql = build_read_canvas_sparql("default", user_id=u1)
    assert f"<{iri_u1}>" in read_sparql
    assert "<urn:sempkm:canvas:default>" in read_sparql

    # Deleting default canvas cleans up user-scoped IRI only (does not wipe shared legacy default)
    del_default = build_delete_canvas_sparql("default", user_id=u1)
    assert f"<{iri_u1}>" in del_default
    assert "<urn:sempkm:canvas:default>" not in del_default

    # Deleting a non-default named session cleans up both scoped and legacy session IRI
    del_named = build_delete_canvas_sparql("sess-42", user_id=u1)
    assert f"<{canvas_resource_iri('sess-42', u1)}>" in del_named
    assert "<urn:sempkm:canvas:sess-42>" in del_named


@pytest.mark.asyncio
async def test_two_users_saving_default_canvas_use_separate_rdf_iris() -> None:
    """Two users saving 'default' issue SPARQL updates targeting distinct user-scoped canvas IRIs."""
    user_a = _make_user("user-a@example.com", uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"))
    user_b = _make_user("user-b@example.com", uuid.UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"))

    ts_a = MagicMock()
    ts_a.update = AsyncMock(return_value=None)
    app_a, db_a, eng_a, _ = await _make_test_app(user_a, ts_a)

    ts_b = MagicMock()
    ts_b.update = AsyncMock(return_value=None)
    app_b, db_b, eng_b, _ = await _make_test_app(user_b, ts_b)

    try:
        async with AsyncClient(transport=ASGITransport(app=app_a), base_url="http://test") as c_a:
            r_a = await c_a.put(
                "/api/canvas/default",
                json={"document": {"nodes": [{"id": "urn:n:a", "uri": "urn:n:a", "x": 0, "y": 0}], "edges": []}},
            )
            assert r_a.status_code == 200

        async with AsyncClient(transport=ASGITransport(app=app_b), base_url="http://test") as c_b:
            r_b = await c_b.put(
                "/api/canvas/default",
                json={"document": {"nodes": [{"id": "urn:n:b", "uri": "urn:n:b", "x": 0, "y": 0}], "edges": []}},
            )
            assert r_b.status_code == 200

        sparql_a = ts_a.update.call_args_list[0].args[0]
        sparql_b = ts_b.update.call_args_list[0].args[0]
        assert f"<{canvas_resource_iri('default', user_a.id)}>" in sparql_a
        assert f"<{canvas_resource_iri('default', user_b.id)}>" in sparql_b
        assert sparql_a != sparql_b
    finally:
        await db_a.close()
        await eng_a.dispose()
        await db_b.close()
        await eng_b.dispose()


# ---------------------------------------------------------------------------
# Defects 6 & 7: JSON Canvas 1.0 Import/Export Fidelity & Color Normalization
# ---------------------------------------------------------------------------


def test_jsoncanvas_color_normalization_and_round_trip_fidelity() -> None:
    """Preserves file/image/link nodes, edge metadata, annotation edgeKind, and strict colors."""
    assert normalize_jsoncanvas_color("slate") is None
    assert normalize_jsoncanvas_color("amber") == "3"
    assert normalize_jsoncanvas_color("#abc") == "#aabbcc"
    assert normalize_jsoncanvas_color("#12AB89") == "#12ab89"
    assert normalize_jsoncanvas_color("6") == "6"

    incoming = {
        "nodes": [
            {"id": "n-file", "type": "file", "file": "notes/roadmap.md", "subpath": "#phase-1", "x": 48, "y": 48, "width": 260, "height": 140, "color": "2"},
            {"id": "n-img", "type": "file", "file": "assets/arch.png", "x": 360, "y": 48, "width": 300, "height": 200, "color": "#224466"},
            {"id": "n-link", "type": "link", "url": "https://sempkm.org/docs", "x": 720, "y": 48, "width": 260, "height": 120},
            {"id": "n-text", "type": "text", "text": "Plain Idea", "x": 48, "y": 300, "width": 240, "height": 120},
        ],
        "edges": [
            {
                "id": "e-draft",
                "fromNode": "n-file",
                "toNode": "n-link",
                "fromSide": "right",
                "toSide": "left",
                "fromEnd": "none",
                "toEnd": "arrow",
                "color": "5",
                "label": "references",
            }
        ],
    }

    doc, summary = jsoncanvas_to_canvas_document(incoming)
    assert summary["node_count"] == 4
    assert summary["edge_count"] == 1
    by_id = {n["id"]: n for n in doc["nodes"]}
    assert by_id["n-file"]["nodeType"] == "file"
    assert by_id["n-file"]["file"] == "notes/roadmap.md"
    assert by_id["n-file"]["subpath"] == "#phase-1"
    assert by_id["n-img"]["nodeType"] == "image"
    assert by_id["n-img"]["imageSrc"] == "assets/arch.png"
    assert by_id["n-link"]["nodeType"] == "link"
    assert by_id["n-link"]["url"] == "https://sempkm.org/docs"

    edge = doc["edges"][0]
    assert edge["edgeKind"] == "annotation"
    assert edge["fromSide"] == "right"
    assert edge["toSide"] == "left"
    assert edge["fromEnd"] == "none"
    assert edge["toEnd"] == "arrow"
    assert edge["color"] == "5"

    # Inject a SemPKM internal 'slate' color on a node before exporting back
    doc["nodes"].append({"id": "n-slate", "nodeType": "draft", "title": "Slate", "x": 48, "y": 500, "color": "slate"})
    exported = canvas_document_to_jsoncanvas(doc)
    exp_by_id = {n["id"]: n for n in exported["nodes"]}
    assert exp_by_id["n-file"]["type"] == "file"
    assert exp_by_id["n-file"]["file"] == "notes/roadmap.md"
    assert exp_by_id["n-file"]["subpath"] == "#phase-1"
    assert exp_by_id["n-img"]["type"] == "file"
    assert exp_by_id["n-img"]["file"] == "assets/arch.png"
    assert exp_by_id["n-link"]["type"] == "link"
    assert exp_by_id["n-link"]["url"] == "https://sempkm.org/docs"
    assert "color" not in exp_by_id["n-slate"]

    exp_edge = exported["edges"][0]
    assert exp_edge["fromSide"] == "right"
    assert exp_edge["toSide"] == "left"
    assert exp_edge["fromEnd"] == "none"
    assert exp_edge["toEnd"] == "arrow"
    assert exp_edge["color"] == "5"


# ---------------------------------------------------------------------------
# Input Ergonomics (Wheel-pan vs Ctrl+Zoom, Right-click Guard, Multi-select Nudge)
# ---------------------------------------------------------------------------


def test_frontend_input_ergonomics_wheel_rightclick_and_multiselect_nudge() -> None:
    """Two-finger wheel pans, Ctrl+wheel zooms, right-click does not pan, multi-select arrows move all selected."""
    script = _full_harness() + r"""
global.apiFetch = async () => ({ ok: true, status: 200, json: async () => ({ sessions: [], active_session_id: null }) });

const host = createCanvasDom('');
const inst = window.SemPKMCanvas.mount(host);
window.SemPKMCanvas.importState({
  nodes: [
    { id: 'n1', title: 'One', uri: 'urn:test:1', x: 120, y: 120 },
    { id: 'n2', title: 'Two', uri: 'urn:test:2', x: 360, y: 240 },
  ],
  edges: [],
});

const viewport = host.querySelector('.spatial-canvas-viewport');

// 1. Two-finger wheel (no ctrlKey/metaKey) -> pans without changing scale
const tx0 = inst.state.translateX;
const ty0 = inst.state.translateY;
const scale0 = inst.state.scale;
viewport.dispatchEvent({
  type: 'wheel',
  deltaX: 30,
  deltaY: 45,
  ctrlKey: false,
  metaKey: false,
  clientX: 400,
  clientY: 300,
});
const txAfterWheelPan = inst.state.translateX;
const tyAfterWheelPan = inst.state.translateY;
const scaleAfterWheelPan = inst.state.scale;

// 2. Ctrl + wheel -> zooms scale
viewport.dispatchEvent({
  type: 'wheel',
  deltaX: 0,
  deltaY: -120,
  ctrlKey: true,
  metaKey: false,
  clientX: 400,
  clientY: 300,
});
const scaleAfterCtrlZoom = inst.state.scale;

// 3. Right-click pointerdown on empty viewport -> must NOT start panning
viewport.dispatchEvent({
  type: 'pointerdown',
  button: 2,
  clientX: 200,
  clientY: 200,
  target: viewport,
});
const isPanningAfterRightClick = inst.state.isPanning;
const hasPanningClassAfterRightClick = viewport.classList.contains('is-panning');

// 4. Multi-select arrow key nudging moves ALL selected cards (Grid=24, Shift=120, Alt=1)
inst.state.selectedNodeId = 'n1';
inst.state.selectedNodeIds.clear();
inst.state.selectedNodeIds.add('n1');
inst.state.selectedNodeIds.add('n2');

document.dispatchEvent({ type: 'keydown', key: 'ArrowRight', shiftKey: false, altKey: false, target: viewport });
const afterArrowRight = {
  n1x: inst.state.nodes.find(n => n.id === 'n1').x,
  n2x: inst.state.nodes.find(n => n.id === 'n2').x,
};

document.dispatchEvent({ type: 'keydown', key: 'ArrowDown', shiftKey: true, altKey: false, target: viewport });
const afterShiftDown = {
  n1y: inst.state.nodes.find(n => n.id === 'n1').y,
  n2y: inst.state.nodes.find(n => n.id === 'n2').y,
};

document.dispatchEvent({ type: 'keydown', key: 'ArrowLeft', shiftKey: false, altKey: true, target: viewport });
const afterAltLeft = {
  n1x: inst.state.nodes.find(n => n.id === 'n1').x,
  n2x: inst.state.nodes.find(n => n.id === 'n2').x,
};

console.log(JSON.stringify({
  dx: txAfterWheelPan - tx0,
  dy: tyAfterWheelPan - ty0,
  scale0,
  scaleAfterWheelPan,
  scaleAfterCtrlZoom,
  isPanningAfterRightClick,
  hasPanningClassAfterRightClick,
  afterArrowRight,
  afterShiftDown,
  afterAltLeft,
}));
"""
    res = _run_node(script)
    assert res["dx"] == -30
    assert res["dy"] == -45
    assert res["scaleAfterWheelPan"] == res["scale0"]
    assert res["scaleAfterCtrlZoom"] > res["scaleAfterWheelPan"]
    assert res["isPanningAfterRightClick"] is False
    assert res["hasPanningClassAfterRightClick"] is False
    assert res["afterArrowRight"] == {"n1x": 144, "n2x": 384}
    assert res["afterShiftDown"] == {"n1y": 240, "n2y": 360}
    assert res["afterAltLeft"] == {"n1x": 143, "n2x": 383}
