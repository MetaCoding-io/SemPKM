"""Spatial Canvas v3.0-2 Freeform Vocabulary, Media, Annotation Arrows & Export tests.

Covers Wave 15 Milestone 2 (`views-graph` lane, GH #140 / Pillar B):
  1. 8 shapes (`rectangle`, `rounded`, `ellipse`, `diamond`, `pill`, `parallelogram`, `cylinder`, `document`),
     bare `text`, `link`, `file`, `image` schema + v1 optional-key omission invariance
  2. Shapes-as-Proto-Types (`GET /api/canvas/proto-shapes` reading `urn:sempkm:vocab:canvasShape` + heuristics,
     `POST /api/canvas/suggest-promotion` pre-selection, 3+ unpromoted pattern detection)
  3. Media attachments (`POST /api/canvas/attachments` & `GET /api/canvas/attachments/{attachment_id}`):
     MIME whitelist, magic bytes validation, >10MB rejection, ID sanitization & path traversal rejection
  4. Upgradeable annotation arrows (`edgeKind: "annotation"`, `predicate: null`), label-first predicate ranking
  5. Lossless Advanced Canvas `styleAttributes`, `zIndex`, `locked`, `collapsed`, `metadata`, & unknown keys round-trip
  6. Mermaid flowchart (`TD`/`TB`/`LR`/`RL`) parser/importer & client-side SVG export + module wiring
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.canvas.jsoncanvas import canvas_document_to_jsoncanvas, jsoncanvas_to_canvas_document
from app.canvas.router import (
    api_router,
    get_canvas_icon_service,
    get_canvas_prefix_registry,
    get_canvas_service,
    router as canvas_router,
)
from app.canvas.schemas import CanvasDocument, CanvasNode
from app.canvas.service import (
    CANVAS_ATTACHMENTS_DIR_ENV,
    MAX_CANVAS_ATTACHMENT_BYTES,
    CanvasService,
    load_canvas_attachment,
    resolve_contained_attachment_path,
    sanitize_attachment_id,
    save_canvas_attachment,
)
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

REPO_ROOT = Path(__file__).resolve().parents[2]
ALL_SHAPES: tuple[str, ...] = (
    "rectangle",
    "rounded",
    "ellipse",
    "diamond",
    "pill",
    "parallelogram",
    "cylinder",
    "document",
)

VOCAB_HARNESS_JS = (
    DOM_HARNESS_JS
    + r"""
require(path.join(jsDir, 'canvas/canvas-state.js'));
require(path.join(jsDir, 'canvas/canvas-edges.js'));
require(path.join(jsDir, 'canvas/canvas-nodes.js'));
require(path.join(jsDir, 'canvas/canvas-vocab.js'));
require(path.join(jsDir, 'canvas/canvas-interop.js'));
"""
)


def _make_user(email: str = "vocab@example.com", role: str = "owner") -> User:
    return User(id=uuid.uuid4(), email=email, role=role)


async def _make_test_app(
    user: User,
    db_session: AsyncSession,
    canvas_svc: CanvasService,
    *,
    sparql_side_effect=None,
):
    ts = MagicMock()
    ts.update = AsyncMock(return_value=None)
    if sparql_side_effect is not None:
        ts.query = AsyncMock(side_effect=sparql_side_effect)
    else:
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
        m = MagicMock()
        m.get_node_shapes = AsyncMock(return_value=[])
        m.get_form_for_type = AsyncMock(return_value=None)
        return m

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
# 1. Schemas, Route Ordering & v1 Key Omission Invariants
# ---------------------------------------------------------------------------


def test_vocab_schema_accepts_all_8_shapes_and_omits_unset_on_v1_rdf() -> None:
    """All 8 shapes + style + media fields serialize cleanly; unset v1 keys are omitted."""
    v1_node = CanvasNode(id="urn:ex:note-1", title="Plain RDF", x=24, y=48)
    v1_dumped = v1_node.model_dump(exclude_none=True)
    assert "shape" not in v1_dumped
    assert "style" not in v1_dumped
    assert "mimeType" not in v1_dumped
    assert "attachmentId" not in v1_dumped

    nodes = [
        CanvasNode(
            id=f"shape-{s}",
            title=s.title(),
            storage="ephemeral",
            nodeType="shape",
            shape=s,
            style={"fill": "#fef3c7", "border": "#d97706", "textAlign": "center", "fontSize": 14},
            x=idx * 240,
            y=48,
        )
        for idx, s in enumerate(ALL_SHAPES)
    ]
    doc = CanvasDocument(nodes=[n.model_dump(exclude_none=True) for n in nodes], edges=[])
    dumped = doc.model_dump(exclude_none=True)
    assert [n["shape"] for n in dumped["nodes"]] == list(ALL_SHAPES)
    assert dumped["nodes"][0]["style"]["textAlign"] == "center"


def test_router_places_vocab_and_attachment_routes_above_wildcard_canvas_id() -> None:
    """Static /proto-shapes and /attachments routes must precede /{canvas_id} wildcard routes."""
    paths = [getattr(route, "path", "") for route in api_router.routes]
    proto_idx = paths.index("/api/canvas/proto-shapes")
    attach_post_idx = paths.index("/api/canvas/attachments")
    attach_get_idx = paths.index("/api/canvas/attachments/{attachment_id}")
    wildcard_idx = min(
        i for i, p in enumerate(paths) if p.startswith("/api/canvas/{canvas_id}")
    )
    assert proto_idx < wildcard_idx
    assert attach_post_idx < wildcard_idx
    assert attach_get_idx < wildcard_idx


def test_frontend_module_registration_contains_vocab() -> None:
    """build.js CANVAS_MODULE_ORDER and canvas.js SUBMODULE_PATHS both include canvas-vocab.js."""
    build_js = (REPO_ROOT / "frontend" / "build.js").read_text(encoding="utf-8")
    canvas_js = (REPO_ROOT / "frontend" / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
    assert "'canvas-vocab.js'" in build_js
    assert "'/js/canvas/canvas-vocab.js'" in canvas_js
    assert build_js.index("'canvas-vocab.js'") < build_js.index("'canvas-engine.js'")
    assert canvas_js.index("'/js/canvas/canvas-vocab.js'") < canvas_js.index("'/js/canvas/canvas-engine.js'")


# ---------------------------------------------------------------------------
# 2. Shapes-as-Proto-Types API + Suggestion Pre-Selection
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_proto_shapes_and_suggest_promotion_read_vocab_and_heuristics() -> None:
    """GET /api/canvas/proto-shapes and POST /api/canvas/suggest-promotion combine ontology annotations + heuristics."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async def _mock_sparql(query: str):
        if "urn:sempkm:vocab:canvasShape" in query:
            return {
                "results": {
                    "bindings": [
                        {
                            "target": {"value": "urn:ex:CustomRisk"},
                            "tc": {"value": "urn:ex:CustomRisk"},
                            "shape": {"value": "diamond"},
                        }
                    ]
                }
            }
        return {"results": {"bindings": []}}

    user = _make_user()
    svc = CanvasService()
    async with session_factory() as db:
        db.add(user)
        await db.commit()
        app = await _make_test_app(user, db, svc, sparql_side_effect=_mock_sparql)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_proto = await client.get("/api/canvas/proto-shapes")
            assert r_proto.status_code == 200
            entries = r_proto.json()["shapes"]
            by_shape = {e["shape"]: e for e in entries}
            assert set(by_shape.keys()) >= set(ALL_SHAPES)
            assert by_shape["diamond"]["source"] == "ontology"
            assert by_shape["diamond"]["typeIri"] == "urn:ex:CustomRisk"
            assert by_shape["cylinder"]["source"] == "heuristic"
            assert by_shape["cylinder"]["typeLabel"] == "Dataset"

            r_sug = await client.post(
                "/api/canvas/suggest-promotion",
                json={"title": "Untyped Gate", "markdown": "", "shape": "diamond"},
            )
            assert r_sug.status_code == 200
            sug = r_sug.json()
            assert sug["suggestedType"]["iri"] == "urn:ex:CustomRisk"


# ---------------------------------------------------------------------------
# 3. Attachments API & Security (MIME, Magic Bytes, Size, Path Traversal)
# ---------------------------------------------------------------------------


def test_attachment_containment_and_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Attachment helper enforces MIME whitelist, magic bytes, 10MB cap, ID sanitization & confinement."""
    attach_dir = tmp_path / "canvas-attachments"
    monkeypatch.setenv(CANVAS_ATTACHMENTS_DIR_ENV, str(attach_dir))

    # Traversal rejection
    with pytest.raises(ValueError):
        sanitize_attachment_id("../../etc/passwd")
    with pytest.raises(ValueError):
        resolve_contained_attachment_path(attach_dir, "../escape.png")

    # Spoofed magic bytes (EXE MZ claiming image/png)
    with pytest.raises(ValueError):
        save_canvas_attachment(b"MZ\x90\x00not-a-png", filename="bad.png", declared_mime="image/png")

    # Oversized rejection (> 10MB)
    valid_png_header = b"\x89PNG\r\n\x1a\n" + (b"\x00" * (MAX_CANVAS_ATTACHMENT_BYTES + 16))
    with pytest.raises(ValueError):
        save_canvas_attachment(valid_png_header, filename="huge.png", declared_mime="image/png")

    # Valid PNG saves & resolves inside attach_dir
    saved = save_canvas_attachment(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR",
        filename="diagram.png",
        declared_mime="image/png",
    )
    loaded_path, loaded_meta = load_canvas_attachment(saved["attachmentId"])
    assert loaded_meta["mimeType"] == "image/png"
    assert loaded_path.resolve().is_relative_to(attach_dir.resolve())


@pytest.mark.asyncio
async def test_attachments_upload_and_fetch_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """POST/GET /api/canvas/attachments round-trip PNG & PDF and reject invalid uploads."""
    monkeypatch.setenv(CANVAS_ATTACHMENTS_DIR_ENV, str(tmp_path / "attachments"))
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    user = _make_user()
    svc = CanvasService()
    async with session_factory() as db:
        db.add(user)
        await db.commit()
        app = await _make_test_app(user, db, svc)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Valid PDF upload
            pdf_bytes = b"%PDF-1.4\n1 0 obj<<>>endobj\n%%EOF"
            r_up = await client.post(
                "/api/canvas/attachments",
                files={"file": ("whitepaper.pdf", pdf_bytes, "application/pdf")},
            )
            assert r_up.status_code in (200, 201)
            payload = r_up.json()
            assert payload["mimeType"] == "application/pdf"
            assert payload["filename"] == "whitepaper.pdf"
            assert payload["url"] == f"/api/canvas/attachments/{payload['attachmentId']}"

            r_get = await client.get(payload["url"])
            assert r_get.status_code == 200
            assert r_get.content == pdf_bytes
            assert r_get.headers["content-type"].startswith("application/pdf")

            # Valid SVG upload
            svg_bytes = b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"></svg>'
            r_svg = await client.post(
                "/api/canvas/attachments",
                files={"file": ("icon.svg", svg_bytes, "image/svg+xml")},
            )
            assert r_svg.status_code in (200, 201)
            assert r_svg.json()["mimeType"] == "image/svg+xml"

            # Reject unsupported MIME / invalid magic bytes
            r_bad_mime = await client.post(
                "/api/canvas/attachments",
                files={"file": ("script.sh", b"#!/bin/sh\necho hi", "application/x-sh")},
            )
            assert r_bad_mime.status_code in (400, 415)

            # Reject unsupported MIME even with valid PNG magic bytes
            r_bad_declared = await client.post(
                "/api/canvas/attachments",
                files={"file": ("good.png", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR", "application/x-sh")},
            )
            assert r_bad_declared.status_code == 415

            # Reject magic mismatch (PNG MIME with PDF bytes)
            r_spoof = await client.post(
                "/api/canvas/attachments",
                files={"file": ("fake.png", pdf_bytes, "image/png")},
            )
            assert r_spoof.status_code == 400

            # Path traversal ID check
            r_trav = await client.get("/api/canvas/attachments/..%2Fetc%2Fpasswd")
            assert r_trav.status_code in (400, 404)


# ---------------------------------------------------------------------------
# 4. Annotation Arrow Predicate Ranking & Advanced JSON Canvas Round-Trip
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_suggest_predicates_ranks_label_matches_first() -> None:
    """GET /api/canvas/suggest-predicates?label=... ranks matching predicates ahead of unrelated ones."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    user = _make_user()
    svc = CanvasService()
    async with session_factory() as db:
        db.add(user)
        await db.commit()
        app = await _make_test_app(user, db, svc)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r = await client.get(
                "/api/canvas/suggest-predicates",
                params={
                    "source_iri": "urn:ex:a",
                    "target_iri": "urn:ex:b",
                    "label": "reference",
                },
            )
            assert r.status_code == 200
            preds = r.json()["predicates"]
            assert len(preds) >= 2
            top_label = (preds[0].get("label") or preds[0].get("qname") or "").lower()
            assert "reference" in top_label


def test_advanced_jsoncanvas_style_attributes_and_unknown_keys_lossless_roundtrip() -> None:
    """import_json_canvas + export_json_canvas round-trips styleAttributes, zIndex, locked, collapsed, metadata, and unknown keys."""
    incoming = {
        "metadata": {"version": "1.0", "generator": "Obsidian-AdvancedCanvas"},
        "xTopCustomFlag": {"nested": [1, 2, 3]},
        "nodes": [
            {
                "id": "group-1",
                "type": "group",
                "x": 0,
                "y": 0,
                "width": 600,
                "height": 420,
                "label": "Architecture",
                "collapsed": True,
                "zIndex": 2,
                "customGroupField": "keep-group",
            },
            {
                "id": "shape-node-1",
                "type": "text",
                "x": 48,
                "y": 72,
                "width": 192,
                "height": 96,
                "text": "Decision Gate",
                "color": "3",
                "zIndex": 7,
                "locked": True,
                "styleAttributes": {
                    "shape": "diamond",
                    "border": "dashed",
                    "textAlign": "center",
                    "customStyleKey": "keep-style",
                },
                "xPluginData": {"rating": 5},
            },
            {
                "id": "rdf-node-2",
                "type": "text",
                "x": 360,
                "y": 72,
                "width": 260,
                "height": 120,
                "text": "# Note",
                "sempkm": {"uri": "urn:ex:note-2", "storage": "rdf", "title": "Note 2"},
            },
        ],
        "edges": [
            {
                "id": "ann-edge-1",
                "fromNode": "shape-node-1",
                "toNode": "rdf-node-2",
                "label": "evaluates",
                "fromEnd": "none",
                "toEnd": "arrow",
                "styleAttributes": {"path": "dashed", "arrow": "stealth", "pathfindingMethod": "a-star"},
                "xEdgeExtra": "keep-edge",
            }
        ],
    }

    doc, stats = jsoncanvas_to_canvas_document(incoming)
    assert stats["node_count"] == 2
    assert stats["frame_count"] == 1
    assert stats["edge_count"] == 1
    assert doc["metadata"]["generator"] == "Obsidian-AdvancedCanvas"
    assert doc["xTopCustomFlag"] == {"nested": [1, 2, 3]}
    assert doc["frames"][0]["collapsed"] is True
    assert doc["frames"][0]["customGroupField"] == "keep-group"

    shape_node = next(n for n in doc["nodes"] if n["id"] == "shape-node-1")
    assert shape_node["nodeType"] == "shape"
    assert shape_node["shape"] == "diamond"
    assert shape_node["style"]["borderStyle"] == "dashed"
    assert shape_node["style"]["textAlign"] == "center"
    assert shape_node["zIndex"] == 7
    assert shape_node["locked"] is True
    assert shape_node["styleAttributes"]["customStyleKey"] == "keep-style"
    assert shape_node["xPluginData"] == {"rating": 5}

    ann_edge = doc["edges"][0]
    assert ann_edge["edgeKind"] == "annotation"
    assert ann_edge["predicate"] is None
    assert ann_edge["styleAttributes"]["pathfindingMethod"] == "a-star"
    assert ann_edge["xEdgeExtra"] == "keep-edge"

    exported = canvas_document_to_jsoncanvas(doc)
    assert exported["xTopCustomFlag"] == {"nested": [1, 2, 3]}
    assert exported["metadata"]["generator"] == "Obsidian-AdvancedCanvas"
    exp_group = next(n for n in exported["nodes"] if n["id"] == "group-1")
    assert exp_group["collapsed"] is True
    assert exp_group["customGroupField"] == "keep-group"
    exp_shape = next(n for n in exported["nodes"] if n["id"] == "shape-node-1")
    assert exp_shape["styleAttributes"]["shape"] == "diamond"
    assert exp_shape["styleAttributes"]["border"] == "dashed"
    assert exp_shape["styleAttributes"]["textAlign"] == "center"
    assert exp_shape["styleAttributes"]["customStyleKey"] == "keep-style"
    assert exp_shape["xPluginData"] == {"rating": 5}
    assert exp_shape["zIndex"] == 7
    assert exp_shape["locked"] is True
    exp_edge = exported["edges"][0]
    assert exp_edge["styleAttributes"]["pathfindingMethod"] == "a-star"
    assert exp_edge["xEdgeExtra"] == "keep-edge"


# ---------------------------------------------------------------------------
# 5. Frontend Node VM Tests: Shapes, Text/Link/File, Mermaid, SVG Export & Upgrades
# ---------------------------------------------------------------------------


def test_frontend_vocab_shapes_mermaid_proto_upgrade_and_svg_export() -> None:
    """Verify all 8 shapes, bare text/link/file, 3+ proto proposal, Mermaid parser, SVG export, and v1 omission."""
    script = VOCAB_HARNESS_JS + r"""
const stateMod = global.window.SemPKMCanvasState || global.window.__SemPKMCanvasModules.state;
const vocab = global.window.SemPKMCanvasVocab;
const nodesMod = global.window.__SemPKMCanvasModules.nodes;
const edgesMod = global.window.__SemPKMCanvasModules.edges;

const state = stateMod.createState();
state.hostEl = document.createElement('div');
state.viewport = document.createElement('div');
state.layer = document.createElement('div');

// 1. v1 omission invariants on regular RDF node
state.nodes = [
  { id: 'urn:ex:1', uri: 'urn:ex:1', title: 'Alpha', x: 24, y: 24, collapsed: false },
  { id: 'urn:ex:2', uri: 'urn:ex:2', title: 'Beta', x: 360, y: 24, collapsed: false },
];
const doc = stateMod.getDocument(state);
assert.strictEqual('shape' in doc.nodes[0], false);
assert.strictEqual('style' in doc.nodes[0], false);
assert.strictEqual('mimeType' in doc.nodes[0], false);
assert.strictEqual('attachmentId' in doc.nodes[0], false);

// 2. All 8 shapes + SVG geometry + DOM element rendering
const shapes = ['rectangle', 'rounded', 'ellipse', 'diamond', 'pill', 'parallelogram', 'cylinder', 'document'];
for (const sh of shapes) {
  const sn = vocab.createShapeNode(state, { shape: sh, title: sh, color: 'blue' });
  assert.strictEqual(sn.nodeType, 'shape');
  assert.strictEqual(sn.shape, sh);
  const svg = vocab.buildShapeSvgMarkup(sh, 192, 96, {});
  assert.ok(svg.includes('<svg') && svg.includes('</svg>'), 'missing SVG for ' + sh);
  const el = nodesMod.createNodeElement(state, sn);
  nodesMod.updateNodeElement(state, el, sn, {});
  assert.strictEqual(el.dataset.renderKind, 'shape');
  assert.ok(el.innerHTML.length > 0 || el.children.length > 0);
}

// 3. 3+ recurring unpromoted shape pattern detector (distinct shapes should not trigger before 3 identical pairs exist)
const initialGroups = vocab.findRecurringUnpromotedShapeGroups(state, 3);
assert.strictEqual(initialGroups.length, 0);
// Create 3 identical (diamond, amber) unpromoted shapes
for (let i = 0; i < 3; i++) {
  vocab.createShapeNode(state, { shape: 'diamond', color: 'amber', title: 'Gate ' + i });
}
const matchingGroups = vocab.findRecurringUnpromotedShapeGroups(state, 3);
const diamondGroup = matchingGroups.find(g => g.shape === 'diamond' && g.color === 'amber');
assert.ok(diamondGroup && diamondGroup.count === 3);

// 4. Bare text, link, file cards
const txt = vocab.createTextNode(state, { title: 'Section Header', markdown: 'Subtext' });
assert.strictEqual(txt.nodeType, 'text');
const txtEl = nodesMod.createNodeElement(state, txt);
nodesMod.updateNodeElement(state, txtEl, txt, {});
assert.strictEqual(txtEl.dataset.renderKind, 'text');

const lnk = vocab.createLinkNode(state, { url: 'https://docs.sempkm.org/canvas', title: 'Docs' });
assert.strictEqual(lnk.nodeType, 'link');
assert.strictEqual(vocab.deriveHostname(lnk.url), 'docs.sempkm.org');

const fNode = vocab.createFileNode(state, {
  attachmentId: 'att-1',
  mimeType: 'application/pdf',
  file: '/api/canvas/attachments/att-1',
  title: 'Spec.pdf',
  fileSize: 2048,
});
assert.strictEqual(fNode.nodeType, 'file');
assert.strictEqual(vocab.formatBytes(fNode.fileSize), '2 KB');

// 5. Annotation edge upgradeability check
const annRdf = { id: 'ann-rdf', source: 'urn:ex:1', target: 'urn:ex:2', edgeKind: 'annotation', predicate: null, label: 'cites' };
const annMixed = { id: 'ann-mix', source: 'urn:ex:1', target: txt.id, edgeKind: 'annotation', predicate: null, label: 'note' };
assert.strictEqual(edgesMod.canUpgradeAnnotationEdge(state, annRdf, stateMod), true);
assert.strictEqual(edgesMod.canUpgradeAnnotationEdge(state, annMixed, stateMod), false);

// 6. Mermaid parser & grid importer
const mermaidSrc = `flowchart LR
  A[Input Spec] --> B(Normalize)
  B -->|decision| C{Valid?}
  C -.->|yes| D[(Triplestore)]
  C --> E[/Report/]
  D --> F([Done])
  F --> G((Circle))
`;
assert.strictEqual(vocab.isMermaidDiagramText(mermaidSrc), true);
const parsed = vocab.parseMermaidFlowchart(mermaidSrc);
assert.strictEqual(parsed.direction, 'LR');
assert.strictEqual(parsed.nodes.length, 7);
const byId = Object.fromEntries(parsed.nodes.map(n => [n.id, n]));
assert.strictEqual(byId.A.shape, 'rectangle');
assert.strictEqual(byId.B.shape, 'rounded');
assert.strictEqual(byId.C.shape, 'diamond');
assert.strictEqual(byId.D.shape, 'cylinder');
assert.strictEqual(byId.E.shape, 'parallelogram');
assert.strictEqual(byId.F.shape, 'pill');
assert.strictEqual(byId.G.shape, 'ellipse');
assert.strictEqual(parsed.edges.find(e => e.source === 'B').label, 'decision');
assert.strictEqual(parsed.edges.find(e => e.source === 'C' && e.target === 'D').lineStyle, 'dashed');

const merState = stateMod.createState();
const merImport = vocab.importMermaidToCanvas(merState, mermaidSrc, { originX: 48, originY: 48, stateMod });
assert.strictEqual(merImport.nodes.length, 7);
assert.strictEqual(merImport.edges.length, 6);
assert.ok(merImport.edges.every(e => e.edgeKind === 'annotation' && e.predicate === null));
// Layered LR placement puts source to the left of target on 24px grid
const impA = merImport.nodes.find(n => n.title === 'Input Spec');
const impD = merImport.nodes.find(n => n.title === 'Triplestore');
assert.ok(impA.x < impD.x);
assert.strictEqual(impA.x % 24, 0);
assert.strictEqual(impA.y % 24, 0);

// 7. Standalone SVG export (full + scoped)
merState.edges[0].label = 'flows to';
const svgFull = vocab.buildCanvasSvgExport(merState, { scope: 'all' });
assert.ok(svgFull.svg.includes('<svg xmlns="http://www.w3.org/2000/svg"') && svgFull.svg.includes('</svg>'));
assert.ok(svgFull.svg.includes('Input Spec'));
assert.ok(svgFull.svg.includes('Triplestore'));
assert.ok(svgFull.svg.includes('flows to'));

merState.selectedNodeId = impA.id;
merState.selectedNodeIds = new Set([impA.id]);
const svgSel = vocab.buildCanvasSvgExport(merState, { scope: 'selection' });
assert.ok(svgSel.svg.includes('Input Spec'));
assert.ok(!svgSel.svg.includes('Triplestore'));

console.log(JSON.stringify({ ok: true, shapesCount: shapes.length, mermaidNodes: merImport.nodes.length }));
"""
    data = _run_node(script)
    assert data == {"ok": True, "shapesCount": 8, "mermaidNodes": 7}


def test_mermaid_parser_preserves_special_labels_with_dashes_arrows_and_ampersands() -> None:
    """Regression: Mermaid parser must not split on '--', '-->', or '&' inside bracketed/quoted node labels."""
    script = VOCAB_HARNESS_JS + r"""
const vocab = global.window.SemPKMCanvasVocab;

const pDashes = vocab.parseMermaidFlowchart('flowchart LR\n  A["foo -- bar"] --> B["baz | qux"]');
assert.strictEqual(pDashes.nodes.length, 2);
assert.strictEqual(pDashes.edges.length, 1);
assert.strictEqual(pDashes.nodes[0].label, 'foo -- bar');

const pArrows = vocab.parseMermaidFlowchart('flowchart LR\n  A["a --> b"] --> B["c"]');
assert.strictEqual(pArrows.nodes.length, 2);
assert.strictEqual(pArrows.edges.length, 1);
assert.strictEqual(pArrows.nodes[0].label, 'a --> b');

const pAmp = vocab.parseMermaidFlowchart('flowchart LR\n  A & B --> F[/Input & Output/]');
assert.strictEqual(pAmp.nodes.length, 3);
assert.strictEqual(pAmp.edges.length, 2);
assert.strictEqual(pAmp.nodes.find(n => n.id === 'F').label, 'Input & Output');

console.log(JSON.stringify({ ok: true }));
"""
    data = _run_node(script)
    assert data == {"ok": True}
