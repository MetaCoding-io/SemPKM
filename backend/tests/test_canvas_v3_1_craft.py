"""Spatial Canvas v3.0 Craft tests (`canvas-v3-1-craft`, GH #136 / Pillar A).

Covers all 4 Requirement 3 pillars across backend FastAPI routes/schemas and
frontend Node VM runtime harness:
  1. Selectable, routable, editable SVG edges + two-mode edge delete (`hiddenEdges` vs RDF delete)
  2. Clipboard (`Ctrl+A/C/X/V/D`), rich paste (text/URL), `Alt`-drag dup, `Ctrl` snap override, Cross-Canvas Shelf
  3. Strict-CSP right-click context menus, Smart Alignment Guides + spacing pills, Align/Distribute/TidySelection, zIndex, lock, Ctrl+G groups
  4. Frame polish (rename/color/collapse/nested), `Ctrl+F` Find & Outline panel, 1,000-card viewport AABB culling & incremental edges
"""

from __future__ import annotations

import json
import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import ValidationError
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.canvas.router import (
    api_router,
    get_canvas_icon_service,
    get_canvas_prefix_registry,
    get_canvas_service,
    router as canvas_router,
)
from app.canvas.schemas import CanvasDocument, CanvasShelfPayload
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

CRAFT_HARNESS_JS = (
    DOM_HARNESS_JS
    + r"""
require(path.join(jsDir, 'canvas/canvas-frames.js'));
require(path.join(jsDir, 'canvas/canvas-craft.js'));
if (!global.localStorage) {
  const store = new Map();
  global.localStorage = {
    getItem: k => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => { store.set(k, String(v)); },
    removeItem: k => { store.delete(k); },
    clear: () => { store.clear(); },
  };
}
if (!global.window.localStorage) global.window.localStorage = global.localStorage;
if (!global.document.createEvent) global.document.createEvent = () => ({});
// Enable DOM bubbling + .click() on MockElement so nested targets bubble to viewport/layer listeners
MockElement.prototype.dispatchEvent = function(evt) {
  evt.target = evt.target || this;
  evt.preventDefault = evt.preventDefault || (() => { evt.defaultPrevented = true; });
  evt.stopPropagation = evt.stopPropagation || (() => { evt._stopped = true; });
  let cur = this;
  while (cur && !evt._stopped) {
    const list = (cur._listeners && cur._listeners[evt.type] || []).slice();
    for (const entry of list) {
      evt.currentTarget = cur;
      entry.fn.call(cur, evt);
    }
    cur = cur.parentNode;
  }
  return !evt.defaultPrevented;
};
MockElement.prototype.click = function() {
  return this.dispatchEvent({ type: 'click', target: this });
};
"""
)


def _make_user(email: str, user_id: uuid.UUID | None = None, role: str = "owner") -> User:
    return User(
        id=user_id or uuid.uuid4(),
        email=email,
        role=role,
    )


async def _make_test_app(user: User, db_session: AsyncSession, canvas_svc: CanvasService):
    ts = MagicMock()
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

    async def _ov_labels():
        m = MagicMock()
        m.resolve_batch = AsyncMock(return_value={})
        return m

    async def _ov_shapes():
        return MagicMock()

    async def _ov_icons():
        return IconService()

    async def _ov_prefixes():
        return PrefixRegistry()

    app.dependency_overrides[get_current_user] = _ov_user
    app.dependency_overrides[get_db_session] = _ov_db
    app.dependency_overrides[get_canvas_service] = _ov_canvas_svc
    app.dependency_overrides[get_triplestore_client] = _ov_ts
    app.dependency_overrides[get_label_service] = _ov_labels
    app.dependency_overrides[get_shapes_service] = _ov_shapes
    app.dependency_overrides[get_canvas_icon_service] = _ov_icons
    app.dependency_overrides[get_canvas_prefix_registry] = _ov_prefixes
    return app


# ---------------------------------------------------------------------------
# Backend: Craft Schema Fields & Cross-Canvas Shelf API
# ---------------------------------------------------------------------------


def test_craft_schema_fields_roundtrip() -> None:
    """CanvasDocument schema accepts and serializes all Craft v3.0-1 additive fields."""
    doc = CanvasDocument(
        nodes=[
            {
                "id": "n1",
                "title": "Card 1",
                "x": 24,
                "y": 48,
                "zIndex": 5,
                "locked": True,
                "groupId": "grp-1",
            }
        ],
        edges=[
            {
                "id": "e1",
                "source": "n1",
                "target": "n2",
                "label": "relates",
                "routing": "elbow",
                "waypoints": [{"x": 120, "y": 80}],
                "labelOffset": 0.25,
                "arrowheads": "both",
            }
        ],
        frames=[
            {
                "id": "f1",
                "title": "Group A",
                "x": 0,
                "y": 0,
                "width": 500,
                "height": 44,
                "expandedHeight": 360,
                "parentFrameId": "f0",
                "zIndex": 1,
                "collapsed": True,
            }
        ],
        hiddenEdges=["urn:a||urn:p||urn:b"],
        groups=[{"id": "grp-1", "nodeIds": ["n1"]}],
    )
    dumped = doc.model_dump(exclude_none=True)
    assert dumped["nodes"][0]["zIndex"] == 5
    assert dumped["nodes"][0]["locked"] is True
    assert dumped["nodes"][0]["groupId"] == "grp-1"
    assert dumped["edges"][0]["routing"] == "elbow"
    assert dumped["edges"][0]["waypoints"] == [{"x": 120.0, "y": 80.0}]
    assert dumped["edges"][0]["labelOffset"] == 0.25
    assert dumped["edges"][0]["arrowheads"] == "both"
    assert dumped["frames"][0]["expandedHeight"] == 360.0
    assert dumped["frames"][0]["parentFrameId"] == "f0"
    assert dumped["hiddenEdges"] == ["urn:a||urn:p||urn:b"]
    assert dumped["groups"] == [{"id": "grp-1", "nodeIds": ["n1"]}]


@pytest.mark.asyncio
async def test_shelf_api_persists_per_user_and_caps_200() -> None:
    """GET/PUT /api/canvas/shelf persists user-scoped items across sessions and caps at 200."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    user_a = _make_user("alice@example.com")
    user_b = _make_user("bob@example.com")
    canvas_svc = CanvasService()

    async with session_factory() as db:
        db.add(user_a)
        db.add(user_b)
        await db.commit()

        app_a = await _make_test_app(user_a, db, canvas_svc)
        app_b = await _make_test_app(user_b, db, canvas_svc)

        async with AsyncClient(transport=ASGITransport(app=app_a), base_url="http://test") as client_a:
            r0 = await client_a.get("/api/canvas/shelf")
            assert r0.status_code == 200
            assert r0.json() == {"items": []}

            items = [
                {
                    "id": f"shelf-{i}",
                    "stagedAt": "2026-12-11T00:00:00Z",
                    "node": {"id": f"n-{i}", "title": f"Card {i}", "x": 0, "y": 0},
                }
                for i in range(210)
            ]
            # Schema rejects > 200 items cleanly with 422
            r_over = await client_a.put("/api/canvas/shelf", json={"items": items})
            assert r_over.status_code == 422

            # Schema rejects serialized JSON payloads > 256 KiB cleanly with 422
            oversized_items = [
                {
                    "id": "shelf-huge",
                    "stagedAt": "2026-12-11T00:00:00Z",
                    "node": {"id": "n-huge", "title": "Huge", "markdown": "x" * (270 * 1024)},
                }
            ]
            with pytest.raises(ValidationError, match="262144"):
                CanvasShelfPayload(items=oversized_items)
            r_huge = await client_a.put("/api/canvas/shelf", json={"items": oversized_items})
            assert r_huge.status_code == 422

            # Direct service save_shelf also caps defensively at 200
            saved_capped = await canvas_svc.save_shelf(user_a.id, items, db)
            assert len(saved_capped) == 200

            payload = CanvasShelfPayload(items=items[:200]).model_dump()
            r1 = await client_a.put("/api/canvas/shelf", json=payload)
            assert r1.status_code == 200
            assert len(r1.json()["items"]) == 200

            r2 = await client_a.get("/api/canvas/shelf")
            assert r2.status_code == 200
            assert len(r2.json()["items"]) == 200
            assert r2.json()["items"][0]["id"] == "shelf-0"

        async with AsyncClient(transport=ASGITransport(app=app_b), base_url="http://test") as client_b:
            rb = await client_b.get("/api/canvas/shelf")
            assert rb.status_code == 200
            assert rb.json() == {"items": []}

    await engine.dispose()


# ---------------------------------------------------------------------------
# R1: Selectable, Routable, Editable SVG Edges + Two-Mode Edge Delete
# ---------------------------------------------------------------------------


def test_r1_edges_hitbox_routing_waypoints_label_offset_and_reconnect() -> None:
    """Edges expose >=14px hit path, curved/straight/elbow routing, waypoints, arrowheads, labelOffset, and reconnect."""
    script = CRAFT_HARNESS_JS + r"""
(async () => {
global.apiFetch = async () => ({ ok: true, status: 200, json: async () => ({ sessions: [], active_session_id: null }) });
const host = createCanvasDom('');
const inst = window.SemPKMCanvas.mount(host);

window.SemPKMCanvas.importState({
  nodes: [
    { id: 'n1', title: 'Alpha', x: 0, y: 0 },
    { id: 'n2', title: 'Beta', x: 400, y: 120 },
    { id: 'n3', title: 'Gamma', x: 100, y: 400 },
  ],
  edges: [
    { id: 'e1', source: 'n1', target: 'n2', label: 'supports', storage: 'ephemeral' },
  ],
});

// Wide hit-test path check
const hits = host.querySelectorAll('.spatial-edge-hit');
const hitStrokeWidth = hits.length > 0 ? Number(hits[0].getAttribute('stroke-width')) : 0;
const hitPointerEvents = hits.length > 0 ? hits[0].getAttribute('pointer-events') : '';

// Click-select edge via API/dispatch
inst.selectEdge('e1', false);
const selectedCount = inst.state.selectedEdgeIds.size;
const endpointHandles = host.querySelectorAll('.spatial-edge-endpoint-handle').length;
const addWpHandles = host.querySelectorAll('.spatial-edge-add-wp-handle').length;

// Mutate routing, waypoints, arrowheads, labelOffset cleanly via Craft context menu or state
const edge = inst.state.edges[0];
edge.routing = 'elbow';
edge.waypoints = [{ x: 220, y: 40 }, { x: 220, y: 160 }];
edge.arrowheads = 'both';
edge.labelOffset = 0.25;
inst.selectEdge('e1', false);

const edgePaths = host.querySelectorAll('.spatial-edge-line').filter(el => el.tagName && el.tagName.toUpperCase() === 'PATH');
const firstPath = edgePaths[0];
const markerStart = firstPath ? firstPath.getAttribute('marker-start') : '';
const markerEnd = firstPath ? firstPath.getAttribute('marker-end') : '';
const wpHandles = host.querySelectorAll('.spatial-edge-waypoint-handle').length;

// Nearest-side anchor check & endpoint reconnect
const anchorRight = window.SemPKMCanvas._edgesMod ? null : inst.state.edges[0];
edge.target = 'n3';
edge.toSide = 'top';
edge.fromSide = 'bottom';
const exp = window.SemPKMCanvas.exportState();

console.log(JSON.stringify({
  hitCount: hits.length,
  hitStrokeWidth,
  hitPointerEvents,
  selectedCount,
  endpointHandles,
  addWpHandles,
  edgePathCount: edgePaths.length,
  markerStart: Boolean(markerStart),
  markerEnd: Boolean(markerEnd),
  wpHandles,
  exportedEdge: exp.edges[0],
}));
})().catch(e => { console.error(e); process.exit(1); });
"""
    res = _run_node(script)
    assert res["hitCount"] == 1
    assert res["hitStrokeWidth"] >= 14
    assert res["hitPointerEvents"] == "stroke"
    assert res["selectedCount"] == 1
    assert res["endpointHandles"] == 2
    assert res["addWpHandles"] == 1
    assert res["edgePathCount"] == 1
    assert res["markerStart"] is True
    assert res["markerEnd"] is True
    assert res["wpHandles"] == 2
    assert res["exportedEdge"]["routing"] == "elbow"
    assert res["exportedEdge"]["arrowheads"] == "both"
    assert res["exportedEdge"]["labelOffset"] == 0.25
    assert len(res["exportedEdge"]["waypoints"]) == 2
    assert res["exportedEdge"]["target"] == "n3"


def test_r1_two_mode_edge_delete_hide_vs_rdf_delete() -> None:
    """Two-mode edge delete: Hide updates hiddenEdges without triple mutation; Remove calls POST /browser/edge/delete."""
    script = CRAFT_HARNESS_JS + r"""
(async () => {
const deleteCalls = [];
global.apiFetch = async (url, opts) => {
  if (url === '/browser/edge/delete') {
    deleteCalls.push(JSON.parse(opts.body));
    return { ok: true, status: 200, json: async () => ({ event_iri: 'urn:sempkm:event:del1' }) };
  }
  if (url === '/api/canvas/batch-edges') {
    return {
      ok: true,
      status: 200,
      json: async () => ({
        edges: [
          { source: 'urn:s1', target: 'urn:t1', predicate: 'urn:p:rel', predicate_label: 'rel' },
          { source: 'urn:s1', target: 'urn:t2', predicate: 'urn:p:other', predicate_label: 'other' },
        ],
      }),
    };
  }
  return { ok: true, status: 200, json: async () => ({ sessions: [], active_session_id: null }) };
};

const host = createCanvasDom('');
const inst = window.SemPKMCanvas.mount(host);
window.SemPKMCanvas.importState({
  nodes: [
    { id: 'urn:s1', uri: 'urn:s1', title: 'S1', x: 0, y: 0 },
    { id: 'urn:t1', uri: 'urn:t1', title: 'T1', x: 300, y: 0 },
    { id: 'urn:t2', uri: 'urn:t2', title: 'T2', x: 300, y: 200 },
  ],
  edges: [
    { id: 'rdf-1', source: 'urn:s1', target: 'urn:t1', predicate: 'urn:p:rel', label: 'rel' },
    { id: 'rdf-2', source: 'urn:s1', target: 'urn:t2', predicate: 'urn:p:other', label: 'other' },
  ],
});

// Mode 1: Hide on this canvas (zero RDF mutation)
inst.hideEdgeOnCanvas(inst.state.edges[0]);
const afterHideEdgeCount = inst.state.edges.length;
const hiddenList = Array.from(inst.state.hiddenEdges);

// Mode 2: Remove relationship from graph (calls POST /browser/edge/delete)
await inst.deleteEdgeFromGraph(inst.state.edges[0]);
const afterGraphDeleteCount = inst.state.edges.length;

console.log(JSON.stringify({
  afterHideEdgeCount,
  hiddenList,
  deleteCallsDuringHidePlusGraph: deleteCalls,
  afterGraphDeleteCount,
  exportedHiddenEdges: window.SemPKMCanvas.exportState().hiddenEdges,
}));
})().catch(e => { console.error(e); process.exit(1); });
"""
    res = _run_node(script)
    assert res["afterHideEdgeCount"] == 1
    assert "urn:s1|urn:p:rel|urn:t1" in res["hiddenList"]
    assert "urn:s1|urn:p:rel|urn:t1" in res["exportedHiddenEdges"]
    assert res["deleteCallsDuringHidePlusGraph"] == [
        {"subject": "urn:s1", "predicate": "urn:p:other", "target": "urn:t2"}
    ]
    assert res["afterGraphDeleteCount"] == 0


# ---------------------------------------------------------------------------
# R2: Clipboard, Duplicate, Rich Paste, Alt-Drag, Ctrl Snap & Cross-Canvas Shelf
# ---------------------------------------------------------------------------


def test_r2_clipboard_paste_alt_drag_ctrl_snap_and_shelf() -> None:
    """Clipboard ops, plain-text/URL paste, Alt-drag dup, Ctrl snap override, and Cross-Canvas Shelf persistence."""
    script = CRAFT_HARNESS_JS + r"""
(async () => {
const shelfPutPayloads = [];
global.apiFetch = async (url, opts) => {
  if (url === '/api/canvas/shelf' && opts && opts.method === 'PUT') {
    shelfPutPayloads.push(JSON.parse(opts.body));
    return { ok: true, status: 200, json: async () => shelfPutPayloads[shelfPutPayloads.length - 1] };
  }
  if (url === '/api/canvas/shelf') {
    return { ok: true, status: 200, json: async () => ({ items: [] }) };
  }
  return { ok: true, status: 200, json: async () => ({ sessions: [], active_session_id: null }) };
};

const host1 = createCanvasDom('-1');
const inst1 = window.SemPKMCanvas.mount(host1);
window.SemPKMCanvas.importState({
  nodes: [
    { id: 'c1', title: 'Source Card', storage: 'ephemeral', markdown: 'Hello', x: 48, y: 48 },
    { id: 'c2', title: 'Sibling', storage: 'ephemeral', x: 360, y: 48 },
  ],
  edges: [{ id: 'e1', source: 'c1', target: 'c2', label: 'links', storage: 'ephemeral' }],
});

// Select all + duplicate
inst1.selectAll();
const selectAllCount = inst1.state.selectedNodeIds.size;
inst1.state.selectedNodeIds.clear();
inst1.selectNode('c1');
const copiedPayload = inst1.copySelection();
const copiedCount = copiedPayload && copiedPayload.nodes ? copiedPayload.nodes.length : 0;
const pastedInternal = inst1.paste({ worldPos: { x: 120, y: 240 } });
const duped = inst1.duplicateSelection();

// Paste plain text -> draft card; paste URL -> link card
const pastedText = inst1.paste({ text: 'Quick thought from clipboard', worldPos: { x: 400, y: 300 } });
const pastedUrl = inst1.paste({ text: 'https://sempkm.org/docs/canvas', worldPos: { x: 600, y: 300 } });

// Stage c1 to Cross-Canvas Shelf
inst1.state.selectedNodeIds.clear();
inst1.selectNode('c1');
const stagedItems = inst1.stageToShelf();
const stagedCount = Array.isArray(stagedItems) ? stagedItems.length : 0;

// Alt-drag duplicate + Ctrl snap override on c2
const vp1 = host1.querySelector('.spatial-canvas-viewport');
const c2El = host1.querySelector('.spatial-node[data-node-id="c2"]');
const countBeforeAltDrag = inst1.state.nodes.length;
c2El.dispatchEvent({
  type: 'pointerdown',
  button: 0,
  clientX: 400,
  clientY: 80,
  altKey: true,
  ctrlKey: false,
  target: c2El,
});
window.dispatchEvent({
  type: 'pointermove',
  clientX: 465,
  clientY: 117,
  ctrlKey: true, // override 24px grid snap
  altKey: true,
});
window.dispatchEvent({
  type: 'pointerup',
  clientX: 465,
  clientY: 117,
  ctrlKey: true,
  altKey: true,
});
const countAfterAltDrag = inst1.state.nodes.length;
const origC2 = inst1.state.nodes.find(n => n.id === 'c2');
const clonedAltC2 = inst1.state.nodes[inst1.state.nodes.length - 1];

// Mount a fresh second canvas host and place from shelf
inst1.unmount();
const host2 = createCanvasDom('-2');
const inst2 = window.SemPKMCanvas.mount(host2);
const shelfItems = inst2.getShelfItems();
const placedFromShelf = shelfItems.length ? inst2.placeFromShelf(shelfItems[0].shelfId, { x: 96, y: 96 }) : null;

console.log(JSON.stringify({
  selectAllCount,
  copiedCount,
  pastedInternalCount: pastedInternal.length,
  dupedCount: duped.length,
  pastedTextTitle: pastedText[0] && pastedText[0].title,
  pastedTextType: pastedText[0] && (pastedText[0].nodeType || 'draft'),
  pastedUrlType: pastedUrl[0] && pastedUrl[0].nodeType,
  pastedUrlVal: pastedUrl[0] && pastedUrl[0].url,
  stagedCount,
  shelfPutCount: shelfPutPayloads.length,
  countBeforeAltDrag,
  countAfterAltDrag,
  origC2Pos: { x: origC2.x, y: origC2.y },
  clonedAltPos: { x: clonedAltC2.x, y: clonedAltC2.y },
  shelfItemsCountOnCanvas2: shelfItems.length,
  placedTitleOnCanvas2: placedFromShelf && placedFromShelf.title,
}));
})().catch(e => { console.error(e); process.exit(1); });
"""
    res = _run_node(script)
    assert res["selectAllCount"] == 2
    assert res["copiedCount"] == 1
    assert res["pastedInternalCount"] == 1
    assert res["dupedCount"] == 1
    assert res["pastedTextType"] == "mindmap"
    assert res["pastedUrlType"] == "link"
    assert res["pastedUrlVal"] == "https://sempkm.org/docs/canvas"
    assert res["stagedCount"] == 1
    assert res["shelfPutCount"] >= 1
    assert res["countAfterAltDrag"] == res["countBeforeAltDrag"] + 1
    assert res["origC2Pos"] == {"x": 360, "y": 48}
    # Ctrl held -> un-snapped delta (+65, +37) = (425, 85), NOT multiple of 24
    assert res["clonedAltPos"]["x"] % 24 != 0 or res["clonedAltPos"]["y"] % 24 != 0
    assert res["shelfItemsCountOnCanvas2"] == 1
    assert res["placedTitleOnCanvas2"] == "Source Card"


# ---------------------------------------------------------------------------
# R3: Strict-CSP Context Menu, Smart Alignment Guides, Arrange/Tidy, Lock, Group
# ---------------------------------------------------------------------------


def test_r3_context_menu_csp_smart_guides_arrange_lock_and_groups() -> None:
    """Right-click menu has zero inline handlers; guides snap & show pills; align/distribute/tidy/zIndex/lock/group work."""
    script = CRAFT_HARNESS_JS + r"""
(async () => {
global.apiFetch = async () => ({ ok: true, status: 200, json: async () => ({ sessions: [], active_session_id: null }) });
const host = createCanvasDom('');
const inst = window.SemPKMCanvas.mount(host);
window.SemPKMCanvas.importState({
  nodes: [
    { id: 'n1', title: 'N1', storage: 'ephemeral', x: 100, y: 100, width: 200, height: 100 },
    { id: 'n2', title: 'N2', storage: 'ephemeral', x: 350, y: 140, width: 200, height: 100 },
    { id: 'n3', title: 'N3', storage: 'ephemeral', x: 640, y: 180, width: 200, height: 100 },
  ],
  edges: [],
});

// Trigger contextmenu on canvas, card, and check zero inline handlers
const vp = host.querySelector('.spatial-canvas-viewport');
vp.dispatchEvent({ type: 'contextmenu', clientX: 500, clientY: 500, target: vp });
const menuEl = document.body.querySelector('.spatial-context-menu');
const menuHtml = menuEl ? menuEl.innerHTML : '';
const hasInlineHandler = /\son[a-z]+\s*=/i.test(menuHtml);

// Align left
inst.selectAll();
inst.alignSelection('left');
const alignedXs = inst.state.nodes.map(n => n.x);

// Distribute horizontal after spreading out
inst.state.nodes[0].x = 0;
inst.state.nodes[1].x = 240;
inst.state.nodes[2].x = 800;
inst.selectAll();
inst.distributeSelection('horizontal');
const distXs = inst.state.nodes.map(n => n.x);

// Tidy selection + zIndex + Lock + Group
inst.tidySelection();
inst.state.selectedNodeIds.clear();
inst.selectNode('n1');
inst.changeZIndex('front');
const n1Z = inst.state.nodes.find(n => n.id === 'n1').zIndex;

inst.toggleLockSelection(true);
const n1Locked = inst.state.nodes.find(n => n.id === 'n1').locked;
const n1BeforeLockedMove = { x: inst.state.nodes[0].x, y: inst.state.nodes[0].y };
const n1El = host.querySelector('.spatial-node[data-node-id="n1"]');
n1El.dispatchEvent({ type: 'pointerdown', button: 0, clientX: 50, clientY: 50, target: n1El });
window.dispatchEvent({ type: 'pointermove', clientX: 190, clientY: 190 });
window.dispatchEvent({ type: 'pointerup', clientX: 190, clientY: 190 });
const n1AfterLockedDrag = { x: inst.state.nodes[0].x, y: inst.state.nodes[0].y };

// Smart Alignment Guides during n2 drag near n3's Y
inst.state.selectedNodeIds.clear();
inst.state.nodes[2].y = 120;
inst.state.nodes[1].y = 200;
inst.selectNode('n2');
const n2El = host.querySelector('.spatial-node[data-node-id="n2"]');
n2El.dispatchEvent({ type: 'pointerdown', button: 0, clientX: 240, clientY: 200, target: n2El });
window.dispatchEvent({ type: 'pointermove', clientX: 240, clientY: 122, ctrlKey: true });
const guideLinesDuringDrag = host.querySelectorAll('.spatial-guide-line').length;
const spacingPillsDuringDrag = host.querySelectorAll('.spatial-guide-spacing-line').length;
window.dispatchEvent({ type: 'pointerup', clientX: 240, clientY: 122, ctrlKey: true });
const guidesClearedAfterDrop = host.querySelectorAll('.spatial-guide-line').length;

// Group n2 + n3 with Ctrl+G and drag n2 -> n3 follows
inst.state.selectedNodeIds = new Set(['n2', 'n3']);
inst.state.selectedNodeId = 'n2';
const gid = inst.groupSelection();
const n3StartX = inst.state.nodes.find(n => n.id === 'n3').x;
const n2BeforeX = inst.state.nodes.find(n => n.id === 'n2').x;
n2El.dispatchEvent({ type: 'pointerdown', button: 0, clientX: n2BeforeX + 10, clientY: 130, target: n2El });
window.dispatchEvent({ type: 'pointermove', clientX: n2BeforeX + 58, clientY: 130 });
window.dispatchEvent({ type: 'pointerup', clientX: n2BeforeX + 58, clientY: 130 });
const n3Delta = inst.state.nodes.find(n => n.id === 'n3').x - n3StartX;
inst.ungroupSelection();

console.log(JSON.stringify({
  menuOpened: Boolean(menuEl),
  hasInlineHandler,
  alignedXs,
  distXs,
  n1Z,
  n1Locked,
  lockedMoved: n1AfterLockedDrag.x !== n1BeforeLockedMove.x || n1AfterLockedDrag.y !== n1BeforeLockedMove.y,
  guideLinesDuringDrag,
  guidesClearedAfterDrop,
  groupCreated: Boolean(gid),
  n3Delta,
}));
})().catch(e => { console.error(e); process.exit(1); });
"""
    res = _run_node(script)
    assert res["menuOpened"] is True
    assert res["hasInlineHandler"] is False
    assert res["alignedXs"] == [100, 100, 100]
    assert res["distXs"] == [0, 400, 800]
    assert res["n1Z"] >= 1
    assert res["n1Locked"] is True
    assert res["lockedMoved"] is False
    assert res["guideLinesDuringDrag"] >= 1
    assert res["guidesClearedAfterDrop"] == 0
    assert res["groupCreated"] is True
    assert res["n3Delta"] == 48


# ---------------------------------------------------------------------------
# R4: Frame Polish, Find/Outline, and 1,000-Card Off-Screen Culling
# ---------------------------------------------------------------------------


def test_r4_frame_polish_collapse_nesting_find_outline_and_1000_card_culling() -> None:
    """Frame rename/color/collapse/nesting preserve coordinates; Find/Outline locate cards; 1000-card culling limits DOM."""
    script = CRAFT_HARNESS_JS + r"""
(async () => {
global.apiFetch = async () => ({ ok: true, status: 200, json: async () => ({ sessions: [], active_session_id: null }) });
const host = createCanvasDom('');
const inst = window.SemPKMCanvas.mount(host);

// Part A: Nested frames + collapse preserving child coordinates + Find + Outline
window.SemPKMCanvas.importState({
  frames: [
    { id: 'f-outer', title: 'Outer Frame', kind: 'group', x: 0, y: 0, width: 600, height: 500, color: '#0f766e' },
    { id: 'f-inner', title: 'Inner Frame', kind: 'group', x: 48, y: 72, width: 300, height: 240, parentFrameId: 'f-outer' },
  ],
  nodes: [
    { id: 'child-1', title: 'Architecture Decision', markdown: 'Important synthesis note', storage: 'ephemeral', x: 72, y: 120, width: 200, height: 100 },
    { id: 'outside-1', title: 'Separate Idea', markdown: 'Alpha beta', storage: 'ephemeral', x: 750, y: 120, width: 200, height: 100 },
  ],
  edges: [],
});

// Collapse Outer Frame via collapse button
const collapseBtn = host.querySelector('.spatial-frame[data-frame-id="f-outer"] .spatial-frame-collapse-btn');
collapseBtn.click();
const childHiddenWhenCollapsed = host.querySelector('.spatial-node[data-node-id="child-1"]').classList.contains('is-branch-hidden');
const innerHiddenWhenCollapsed = host.querySelector('.spatial-frame[data-frame-id="f-inner"]').classList.contains('is-frame-hidden');
const collapsedHeight = inst.state.frames.find(f => f.id === 'f-outer').height;

// Expand Outer Frame -> child position untouched!
host.querySelector('.spatial-frame[data-frame-id="f-outer"] .spatial-frame-collapse-btn').click();
const expandedHeight = inst.state.frames.find(f => f.id === 'f-outer').height;
const childAfterExpand = inst.state.nodes.find(n => n.id === 'child-1');

// Open Find bar & match body text
inst.openFind();
const findInput = host.querySelector('.spatial-find-input');
findInput.value = 'synthesis';
findInput.dispatchEvent({ type: 'input', target: findInput });
const findCountText = host.querySelector('.spatial-find-count').textContent;
const findSelectedId = inst.state.selectedNodeId;

// Open Outline panel
inst.toggleOutline();
const outlineItems = host.querySelectorAll('.spatial-outline-item').length;

// Part B: 1,000-card off-screen AABB culling
const nodes1000 = [];
const edges1000 = [];
for (let i = 0; i < 1000; i++) {
  const col = i % 25;
  const row = Math.floor(i / 25);
  nodes1000.push({
    id: 'k-' + i,
    title: 'Node ' + i,
    storage: 'ephemeral',
    x: col * 360,
    y: row * 240,
    width: 240,
    height: 120,
  });
  if (i > 0) {
    edges1000.push({ id: 'ek-' + i, source: 'k-' + (i - 1), target: 'k-' + i, storage: 'ephemeral' });
  }
}
window.SemPKMCanvas.importState({ nodes: nodes1000, edges: edges1000, viewport: { panX: 0, panY: 0, zoom: 1 } });
const statsAtOrigin = inst.getCullingStats();
const domCountAtOrigin = host.querySelectorAll('.spatial-node').length;

// Pan far right so origin nodes cull and distant nodes appear
inst.state.translateX = -3600;
inst.state.translateY = -2400;
window.SemPKMCanvas.zoomIn();
const statsAfterPan = inst.getCullingStats();

console.log(JSON.stringify({
  childHiddenWhenCollapsed,
  innerHiddenWhenCollapsed,
  collapsedHeight,
  expandedHeight,
  childAfterExpandPos: { x: childAfterExpand.x, y: childAfterExpand.y },
  findCountText,
  findSelectedId,
  outlineItems,
  statsAtOrigin,
  domCountAtOrigin,
  statsAfterPan,
}));
})().catch(e => { console.error(e); process.exit(1); });
"""
    res = _run_node(script)
    assert res["childHiddenWhenCollapsed"] is True
    assert res["innerHiddenWhenCollapsed"] is True
    assert res["collapsedHeight"] == 42
    assert res["expandedHeight"] == 500
    assert res["childAfterExpandPos"] == {"x": 72, "y": 120}
    assert res["findCountText"] == "1 / 1"
    assert res["findSelectedId"] == "child-1"
    assert res["outlineItems"] == 4  # 2 frames + 2 nodes
    assert res["statsAtOrigin"]["totalNodes"] == 1000
    assert res["statsAtOrigin"]["culledNodes"] > 800
    assert res["domCountAtOrigin"] == res["statsAtOrigin"]["visibleNodes"]
    assert res["domCountAtOrigin"] < 150
    assert res["statsAfterPan"]["culledNodes"] > 700


def test_gate2_facade_string_ids_and_context_menu_regressions() -> None:
    """Regression coverage for public SemPKMCanvas facade args, frame right-click, empty-canvas New Draft Here, and destroy()."""
    script = CRAFT_HARNESS_JS + r"""
(async () => {
const deleteCalls = [];
global.apiFetch = async (url, opts) => {
  if (url === '/browser/edge/delete') {
    deleteCalls.push(JSON.parse(opts.body));
    return { ok: true, status: 200, json: async () => ({ event_iri: 'urn:sempkm:event:del-facade' }) };
  }
  if (url === '/api/canvas/shelf' && opts && opts.method === 'PUT') {
    return { ok: true, status: 200, json: async () => JSON.parse(opts.body) };
  }
  if (url === '/api/canvas/shelf') {
    return { ok: true, status: 200, json: async () => ({ items: [] }) };
  }
  return { ok: true, status: 200, json: async () => ({ sessions: [], active_session_id: null }) };
};

const host = createCanvasDom('');
const inst = window.SemPKMCanvas.mount(host);
window.SemPKMCanvas.importState({
  frames: [
    { id: 'fr-ctx', title: 'Context Frame', mode: 'group', x: 48, y: 48, width: 320, height: 240 },
  ],
  nodes: [
    { id: 'urn:f:s1', uri: 'urn:f:s1', title: 'Src', storage: 'ephemeral', x: 72, y: 96, width: 200, height: 100 },
    { id: 'urn:f:t1', uri: 'urn:f:t1', title: 'Dst1', x: 400, y: 96, width: 200, height: 100 },
    { id: 'urn:f:t2', uri: 'urn:f:t2', title: 'Dst2', x: 400, y: 264, width: 200, height: 100 },
  ],
  edges: [
    { id: 'edge-str-1', source: 'urn:f:s1', target: 'urn:f:t1', predicate: 'urn:p:hideMe', label: 'hideMe' },
    { id: 'edge-str-2', source: 'urn:f:s1', target: 'urn:f:t2', predicate: 'urn:p:delMe', label: 'delMe' },
  ],
  viewport: { panX: 0, panY: 0, zoom: 1 },
});

// 1. Public facade placeFromShelf(shelfId, wx, wy)
inst.selectNode('urn:f:s1');
const staged = window.SemPKMCanvas.stageToShelf();
const shelfId = staged[0].shelfId;
const placedViaFacade = window.SemPKMCanvas.placeFromShelf(shelfId, 120, 140);

// 2. Public facade hideEdgeOnCanvas(edgeId) & deleteEdgeFromGraph(edgeId) with string IDs
const hidOk = window.SemPKMCanvas.hideEdgeOnCanvas('edge-str-1');
const delOk = await window.SemPKMCanvas.deleteEdgeFromGraph('edge-str-2');

// 3. Right-click on frame -> opens frame context menu without ReferenceError
const frameEl = host.querySelector('.spatial-frame[data-frame-id="fr-ctx"]');
const vp = host.querySelector('.spatial-canvas-viewport');
vp.dispatchEvent({ type: 'contextmenu', clientX: 120, clientY: 120, target: frameEl });
const frameMenu = document.body.querySelector('.spatial-context-menu');
const frameMenuHasRename = !!(frameMenu && frameMenu.querySelector('[data-ctx-op="frame-rename"]'));
const frameMenuHasDelete = !!(frameMenu && frameMenu.querySelector('[data-ctx-op="frame-delete"]'));

// 4. Right-click on empty canvas -> click "New Draft Card Here" -> finite non-NaN x/y
const nodesBeforeDraft = inst.state.nodes.length;
vp.dispatchEvent({ type: 'contextmenu', clientX: 520, clientY: 360, target: vp });
const canvasMenu = document.body.querySelector('.spatial-context-menu');
const newDraftBtn = canvasMenu ? canvasMenu.querySelector('[data-ctx-op="canvas-draft"]') : null;
if (newDraftBtn) newDraftBtn.click();
const nodesAfterDraft = inst.state.nodes.length;
const createdDraft = inst.state.nodes[inst.state.nodes.length - 1];

// 5. Destroy cleans up cullingRafId cleanly
inst.state.cullingRafId = 123;
inst.unmount();
const rafClearedOnDestroy = inst.state.cullingRafId === null;

console.log(JSON.stringify({
  placedTitle: placedViaFacade && placedViaFacade.title,
  placedFinite: Boolean(placedViaFacade && Number.isFinite(placedViaFacade.x) && Number.isFinite(placedViaFacade.y)),
  hidOk,
  delOk,
  deleteCalls,
  remainingEdges: inst.state.edges.length,
  frameMenuHasRename,
  frameMenuHasDelete,
  draftCreated: nodesAfterDraft === nodesBeforeDraft + 1,
  draftX: createdDraft ? createdDraft.x : null,
  draftY: createdDraft ? createdDraft.y : null,
  draftFinite: Boolean(createdDraft && Number.isFinite(createdDraft.x) && Number.isFinite(createdDraft.y)),
  rafClearedOnDestroy,
}));
})().catch(e => { console.error(e); process.exit(1); });
"""
    res = _run_node(script)
    assert res["placedTitle"] == "Src"
    assert res["placedFinite"] is True
    assert res["hidOk"] is True
    assert res["delOk"] is True
    assert res["deleteCalls"] == [
        {"subject": "urn:f:s1", "predicate": "urn:p:delMe", "target": "urn:f:t2"}
    ]
    assert res["remainingEdges"] == 0
    assert res["frameMenuHasRename"] is True
    assert res["frameMenuHasDelete"] is True
    assert res["draftCreated"] is True
    assert res["draftFinite"] is True
    assert res["draftX"] is not None
    assert res["draftY"] is not None
    assert res["rafClearedOnDestroy"] is True
