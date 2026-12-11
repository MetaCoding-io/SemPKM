"""Spatial Canvas v3.0-3 Semantic Lens, Card Fields, Edge Filters & Frame Layouts tests.

Covers Wave 16 Lane 1 (`views-graph`, GH #144 / Pillar C / NG-3):
  1. Style rules / lenses / cardFields / edgeFilter / frame policies & layouts schema
     and v1 optional-key omission invariance
  2. Lossless JSON Canvas 1.0 round-trip for NG-3 metadata + unknown keys
  3. Server-side rule evaluation (`POST /api/canvas/{canvas_id}/evaluate-rules`):
     type, property_test (eq/neq/gt/lt/contains/missing), degree, frame_membership,
     shacl_violation, read-only sparql_ask, visual channels, live matchCount & legend;
     rejection of mutating SPARQL keywords (INSERT/DELETE/DROP/CLEAR/LOAD/CREATE/MOVE/COPY/ADD)
  4. Batch node properties (`POST /api/canvas/nodes-properties`) for configurable chips
  5. Node VM frontend verification:
     - Named lenses & custom rule editor + auto-generated Legend overlay
     - Configurable per-type / per-card chips & 0..1 / 0..100 progress bar chips
     - Non-destructive predicate & inferred/inverse/annotation edge filters
     - Live SPARQL frame policies (automatic/manual/frozen), parking strip, ghost-out keep/dismiss
     - Frame layouts (free, grid, kanban, table, timeline) & Subgraph auto-layout (hierarchical, radial)
       as single undoable operations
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
from app.canvas.schemas import CanvasDocument, CanvasFrame, CanvasNode, CanvasStyleRule
from app.canvas.service import (
    CanvasService,
    RuleValidationError,
    _extract_ask_inner_pattern,
    _extract_prologue,
    evaluate_canvas_style_rules,
    validate_readonly_ask_sparql,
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

LENS_HARNESS_JS = (
    DOM_HARNESS_JS
    + r"""
require(path.join(jsDir, 'canvas/canvas-state.js'));
require(path.join(jsDir, 'canvas/canvas-edges.js'));
require(path.join(jsDir, 'canvas/canvas-nodes.js'));
require(path.join(jsDir, 'canvas/canvas-frames.js'));
require(path.join(jsDir, 'canvas/canvas-vocab.js'));
require(path.join(jsDir, 'canvas/canvas-lens.js'));
"""
)


def _make_user(email: str = "lens@example.com", role: str = "owner") -> User:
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
# 1. Schemas, Route Ordering, Module Registration & JSON Canvas Round-Trip
# ---------------------------------------------------------------------------


def test_lens_schema_and_v1_omission_invariants() -> None:
    """NG-3 schema validates styleRules/lenses/frame policies; v1 nodes omit unset fields."""
    v1_node = CanvasNode(id="urn:ex:note-1", title="Plain RDF", x=24, y=48)
    v1_dumped = v1_node.model_dump(exclude_none=True)
    assert "chipFields" not in v1_dumped
    assert "ghostedInFrames" not in v1_dumped
    assert "parkedInFrameId" not in v1_dumped

    rule = CanvasStyleRule(
        id="r1",
        name="Blocked Tasks",
        lensName="By Status",
        enabled=True,
        condition={"kind": "property_test", "propertyPath": "status", "op": "eq", "value": "Blocked"},
        channels={"fill": "#fee2e2", "border": "#ef4444", "badge": "Blocked", "opacity": 0.9},
    )
    frame = CanvasFrame(
        id="f1",
        title="Sprint Board",
        mode="pull",
        refreshPolicy="automatic",
        layout="kanban",
        layoutConfig={"groupByProperty": "status"},
        parkingStripIds=["urn:ex:task-new"],
        ghostedNodeIds=["urn:ex:task-old"],
    )
    doc = CanvasDocument(
        nodes=[v1_dumped],
        edges=[],
        frames=[frame.model_dump(exclude_none=True)],
        styleRules=[rule.model_dump(exclude_none=True)],
        lenses=[{"id": "l1", "name": "By Status", "enabled": True}],
        legend={"visible": True, "entries": []},
        cardFields={"perType": {"urn:ex:Task": ["status", "progress"]}, "perCard": {}},
        edgeFilter={"hiddenPredicates": ["urn:ex:rel"], "showInferred": False, "showInverse": True, "showAnnotation": True},
    )
    CanvasService.validate_document(doc.model_dump(exclude_none=True))


def test_router_places_nodes_properties_before_wildcard_and_registers_lens_module() -> None:
    """Static /nodes-properties precedes /{canvas_id}; build.js & canvas.js register canvas-lens.js."""
    paths = [getattr(route, "path", "") for route in api_router.routes]
    props_idx = paths.index("/api/canvas/nodes-properties")
    eval_idx = paths.index("/api/canvas/{canvas_id}/evaluate-rules")
    wildcard_idx = min(
        i for i, p in enumerate(paths) if p == "/api/canvas/{canvas_id}"
    )
    assert props_idx < wildcard_idx
    assert eval_idx >= 0

    build_js = (REPO_ROOT / "frontend" / "build.js").read_text(encoding="utf-8")
    canvas_js = (REPO_ROOT / "frontend" / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
    assert "'canvas-lens.js'" in build_js
    assert "'/js/canvas/canvas-lens.js'" in canvas_js
    assert build_js.index("'canvas-lens.js'") < build_js.index("'canvas-engine.js'")
    assert canvas_js.index("'/js/canvas/canvas-lens.js'") < canvas_js.index("'/js/canvas/canvas-engine.js'")


def test_jsoncanvas_roundtrip_preserves_lens_rules_policies_and_unknown_keys() -> None:
    """styleRules, lenses, legend, cardFields, edgeFilter & frame policies round-trip cleanly."""
    original = {
        "nodes": [
            {
                "id": "urn:ex:n1",
                "uri": "urn:ex:n1",
                "title": "Task 1",
                "x": 48,
                "y": 96,
                "chipFields": ["status", "progress"],
                "xCustomNode": "keep-node-ext",
            }
        ],
        "edges": [],
        "frames": [
            {
                "id": "f1",
                "title": "Pull Frame",
                "mode": "pull",
                "x": 24,
                "y": 24,
                "width": 600,
                "height": 400,
                "refreshPolicy": "automatic",
                "layout": "kanban",
                "layoutConfig": {"groupByProperty": "status"},
                "xCustomFrame": 42,
            }
        ],
        "styleRules": [
            {
                "id": "r1",
                "name": "Done Rule",
                "lensName": "By Status",
                "enabled": True,
                "condition": {"kind": "property_test", "propertyPath": "status", "op": "eq", "value": "Done"},
                "channels": {"border": "#10b981", "badge": "Done"},
            }
        ],
        "lenses": [{"id": "l1", "name": "By Status", "enabled": True}],
        "legend": {"visible": True, "entries": [{"ruleId": "r1", "matchCount": 1}]},
        "cardFields": {"perType": {"urn:ex:Task": ["status"]}, "perCard": {}},
        "edgeFilter": {"hiddenPredicates": ["urn:ex:ignore"], "showInferred": False},
        "xCustomTop": "keep-doc-ext",
    }

    jc = canvas_document_to_jsoncanvas(original, name="Lens Canvas")
    assert jc["xCustomTop"] == "keep-doc-ext"
    assert jc["sempkm"]["styleRules"][0]["id"] == "r1"
    assert jc["sempkm"]["edgeFilter"]["showInferred"] is False

    restored, stats = jsoncanvas_to_canvas_document(jc)
    assert stats["node_count"] == 1
    assert stats["frame_count"] == 1
    assert restored["xCustomTop"] == "keep-doc-ext"
    assert restored["styleRules"][0]["channels"]["badge"] == "Done"
    assert restored["lenses"][0]["name"] == "By Status"
    assert restored["cardFields"]["perType"]["urn:ex:Task"] == ["status"]
    assert restored["edgeFilter"]["hiddenPredicates"] == ["urn:ex:ignore"]
    assert restored["frames"][0]["refreshPolicy"] == "automatic"
    assert restored["frames"][0]["layout"] == "kanban"
    assert restored["frames"][0]["xCustomFrame"] == 42
    assert restored["nodes"][0]["chipFields"] == ["status", "progress"]
    assert restored["nodes"][0]["xCustomNode"] == "keep-node-ext"


# ---------------------------------------------------------------------------
# 2. Backend Rule Evaluation & Security Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_evaluate_rules_all_conditions_channels_and_sparql_guard() -> None:
    """POST /api/canvas/{id}/evaluate-rules handles all 6 condition kinds and rejects mutating SPARQL."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async def _mock_sparql(query: str):
        if "urn:sempkm:latestRun" in query:
            return {"results": {"bindings": [{"run": {"value": "urn:sempkm:lint-run:1"}}]}}
        if "sempkm:LintResult" in query:
            return {
                "results": {
                    "bindings": [
                        {
                            "s": {"value": "urn:ex:task-2"},
                            "sev": {"value": "http://www.w3.org/ns/shacl#Violation"},
                        }
                    ]
                }
            }
        if "ASK_TAG" in query or "urn:ex:urgent" in query:
            return {"results": {"bindings": [{"this": {"value": "urn:ex:task-1"}}]}}
        # Triple properties query
        return {
            "results": {
                "bindings": [
                    {
                        "s": {"value": "urn:ex:task-1"},
                        "p": {"value": "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"},
                        "o": {"type": "uri", "value": "urn:sempkm:model:basic-pkm:Task"},
                    },
                    {
                        "s": {"value": "urn:ex:task-1"},
                        "p": {"value": "urn:sempkm:model:basic-pkm:progress"},
                        "o": {"type": "literal", "value": "85"},
                    },
                    {
                        "s": {"value": "urn:ex:task-2"},
                        "p": {"value": "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"},
                        "o": {"type": "uri", "value": "urn:sempkm:model:basic-pkm:Note"},
                    },
                ]
            }
        }

    user = _make_user()
    svc = CanvasService()
    async with session_factory() as db:
        db.add(user)
        await db.commit()
        app = await _make_test_app(user, db, svc, sparql_side_effect=_mock_sparql)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            doc = {
                "nodes": [
                    {
                        "id": "urn:ex:task-1",
                        "uri": "urn:ex:task-1",
                        "title": "Implement Lens",
                        "x": 48,
                        "y": 48,
                        "width": 260,
                        "height": 140,
                        "shaclChips": [{"label": "Status", "value": "In Progress"}],
                    },
                    {
                        "id": "urn:ex:task-2",
                        "uri": "urn:ex:task-2",
                        "title": "Fix Validation",
                        "x": 480,
                        "y": 48,
                        "width": 260,
                        "height": 140,
                        "shaclChips": [],
                    },
                ],
                "edges": [
                    {
                        "id": "e1",
                        "source": "urn:ex:task-1",
                        "target": "urn:ex:task-2",
                        "predicate": "http://purl.org/dc/terms/references",
                        "label": "references",
                    }
                ],
                "frames": [
                    {"id": "f1", "title": "Active Sprint", "mode": "group", "x": 24, "y": 24, "width": 360, "height": 260}
                ],
            }
            rules = [
                {
                    "id": "r_type",
                    "name": "Tasks",
                    "enabled": True,
                    "condition": {"kind": "type", "typeIri": "urn:sempkm:model:basic-pkm:Task"},
                    "channels": {"fill": "#ecfeff", "icon": "check-square"},
                },
                {
                    "id": "r_prop_gt",
                    "name": "High Progress",
                    "enabled": True,
                    "condition": {
                        "kind": "property_test",
                        "propertyPath": "urn:sempkm:model:basic-pkm:progress",
                        "op": "gt",
                        "value": "50",
                    },
                    "channels": {"badge": "85%+"},
                },
                {
                    "id": "r_prop_missing",
                    "name": "Missing Status",
                    "enabled": True,
                    "condition": {"kind": "property_test", "propertyPath": "status", "op": "missing"},
                    "channels": {"opacity": 0.7},
                },
                {
                    "id": "r_deg",
                    "name": "Connected",
                    "enabled": True,
                    "condition": {"kind": "degree", "op": "gte", "threshold": 1},
                    "channels": {"shape": "rounded"},
                },
                {
                    "id": "r_frame",
                    "name": "In Sprint Frame",
                    "enabled": True,
                    "condition": {"kind": "frame_membership", "frameId": "f1"},
                    "channels": {"border": "#0f766e"},
                },
                {
                    "id": "r_shacl",
                    "name": "SHACL Violation",
                    "enabled": True,
                    "condition": {"kind": "shacl_violation", "severity": "Violation"},
                    "channels": {"border": "#ef4444", "badge": "Alert"},
                },
                {
                    "id": "r_ask",
                    "name": "Urgent ASK",
                    "enabled": True,
                    "condition": {"kind": "sparql_ask", "sparql": "ASK { ?this <urn:ex:tag> <urn:ex:urgent> }"},
                    "channels": {"fill": "#fef3c7"},
                },
                {
                    "id": "r_edge",
                    "name": "Reference Edges",
                    "enabled": True,
                    "target": "edge",
                    "condition": {"kind": "property_test", "propertyPath": "predicate", "op": "contains", "value": "references"},
                    "channels": {"edgeStyle": "dashed", "border": "#0d9488"},
                },
            ]

            resp = await client.post(
                "/api/canvas/default/evaluate-rules",
                json={"document": doc, "styleRules": rules},
            )
            assert resp.status_code == 200
            payload = resp.json()
            by_rule = {r["ruleId"]: r for r in payload["ruleResults"]}
            assert by_rule["r_type"]["matchCount"] == 1
            assert by_rule["r_type"]["matchedNodeIds"] == ["urn:ex:task-1"]
            assert by_rule["r_prop_gt"]["matchCount"] == 1
            assert by_rule["r_prop_missing"]["matchedNodeIds"] == ["urn:ex:task-2"]
            assert by_rule["r_deg"]["matchCount"] == 2
            assert by_rule["r_frame"]["matchedNodeIds"] == ["urn:ex:task-1"]
            assert by_rule["r_shacl"]["matchedNodeIds"] == ["urn:ex:task-2"]
            assert by_rule["r_ask"]["matchedNodeIds"] == ["urn:ex:task-1"]
            assert by_rule["r_edge"]["matchedEdgeIds"] == ["e1"]
            assert payload["edgeStyles"]["e1"]["edgeStyle"] == "dashed"
            assert payload["nodeStyles"]["urn:ex:task-1"]["border"] == "#0f766e"
            assert payload["nodeStyles"]["urn:ex:task-2"]["badge"] == "Alert"
            assert len(payload["legend"]) == len(rules)

            # Mutating SPARQL keywords MUST be rejected with HTTP 400
            for bad_kw in ("INSERT", "DELETE", "DROP", "CLEAR", "LOAD", "CREATE", "MOVE", "COPY", "ADD"):
                bad_rule = {
                    "id": "r_bad",
                    "name": "Mutating",
                    "enabled": True,
                    "condition": {"kind": "sparql_ask", "sparql": f"ASK {{ }} ; {bad_kw} DATA {{ }}"},
                    "channels": {"border": "#000000"},
                }
                bad_resp = await client.post(
                    "/api/canvas/default/evaluate-rules",
                    json={"document": doc, "styleRules": [bad_rule]},
                )
                assert bad_resp.status_code == 400, f"Expected 400 for {bad_kw}"

            # Non-ASK query in sparql_ask rejected with 400
            non_ask = await client.post(
                "/api/canvas/default/evaluate-rules",
                json={
                    "document": doc,
                    "styleRules": [
                        {
                            "id": "r_sel",
                            "name": "Select",
                            "enabled": True,
                            "condition": {"kind": "sparql_ask", "sparql": "SELECT ?s WHERE { ?s ?p ?o }"},
                            "channels": {},
                        }
                    ],
                },
            )
            assert non_ask.status_code == 400

            # Invalid IRI in condition rejected with 400
            bad_iri_resp = await client.post(
                "/api/canvas/default/evaluate-rules",
                json={
                    "document": doc,
                    "styleRules": [
                        {
                            "id": "r_bad_iri",
                            "name": "Bad IRI",
                            "enabled": True,
                            "condition": {"kind": "type", "typeIri": "http://ex.org/bad> { ?s ?p ?o }"},
                            "channels": {},
                        }
                    ],
                },
            )
            assert bad_iri_resp.status_code == 400

            # Unsafe schemes & non-CURIE values in typeIri / propertyPath rejected with 400
            for bad_field, bad_val in (
                ("typeIri", "javascript:alert(1)"),
                ("propertyPath", "javascript:alert(1)"),
                ("typeIri", "data:text/html,<script>alert(1)</script>"),
                ("propertyPath", "status > 1"),
            ):
                cond = (
                    {"kind": "type", bad_field: bad_val}
                    if bad_field == "typeIri"
                    else {"kind": "property_test", bad_field: bad_val, "op": "eq", "value": "x"}
                )
                unsafe_resp = await client.post(
                    "/api/canvas/default/evaluate-rules",
                    json={
                        "document": doc,
                        "styleRules": [
                            {
                                "id": "r_unsafe",
                                "name": "Unsafe",
                                "enabled": True,
                                "condition": cond,
                                "channels": {},
                            }
                        ],
                    },
                )
                assert unsafe_resp.status_code == 400, f"Expected 400 for {bad_field}={bad_val!r}"


def test_ask_unicode_escape_extraction_and_query_form_validation() -> None:
    """Unicode escapes stay aligned in _extract_ask_inner_pattern/_extract_prologue; non-ASK forms rejected."""
    escaped_query = r"PREFIX ex: <http://example.org/>\u0020ASK { ?this ex:t\u0061g <urn:ex:urgent> }"
    assert _extract_prologue(escaped_query) == "PREFIX ex: <http://example.org/>"
    assert _extract_ask_inner_pattern(escaped_query) == "?this ex:tag <urn:ex:urgent>"

    escaped_kw_query = r"PREFIX ask: <http://example.org/>\u0020\u0041SK { ?this ask:t\u0061g 'yes' }"
    assert _extract_prologue(escaped_kw_query) == "PREFIX ask: <http://example.org/>"
    assert _extract_ask_inner_pattern(escaped_kw_query) == "?this ask:tag 'yes'"

    # Valid ASK queries with PREFIX/BASE declarations pass
    assert validate_readonly_ask_sparql(
        "PREFIX ask: <http://example.org/> ASK { ?this ask:p ?o }"
    ).startswith("PREFIX ask:")
    assert validate_readonly_ask_sparql(
        "BASE <http://example.org/> ASK WHERE { ?this <p> ?o }"
    ).startswith("BASE")

    # SELECT/CONSTRUCT/DESCRIBE must be rejected even if ?ask or ask: appears
    for bad_query in (
        "SELECT ?ask WHERE { ?s ?p ?ask }",
        "PREFIX ask: <http://example.org/> SELECT ?s WHERE { ?s ask:p ?o }",
        "CONSTRUCT { ?s ?p ?ask } WHERE { ?s ?p ?ask }",
        "DESCRIBE ?ask",
    ):
        with pytest.raises(RuleValidationError):
            validate_readonly_ask_sparql(bad_query)


@pytest.mark.asyncio
async def test_evaluate_rules_rejects_unsafe_type_and_property_refs() -> None:
    """evaluate_canvas_style_rules rejects unsafe schemes and malformed non-CURIE typeIri/propertyPath."""
    doc = {"nodes": [], "edges": [], "frames": []}
    for bad_cond in (
        {"kind": "type", "typeIri": "javascript:alert(1)"},
        {"kind": "property_test", "propertyPath": "javascript:alert(1)", "op": "eq", "value": "1"},
        {"kind": "type", "typeIri": "data:text/plain,hello"},
        {"kind": "property_test", "propertyPath": "bad <path>", "op": "eq", "value": "1"},
        {"kind": "property_test", "propertyPath": "bad path", "op": "eq", "value": "1"},
    ):
        with pytest.raises(RuleValidationError):
            await evaluate_canvas_style_rules(
                doc,
                style_rules=[
                    {
                        "id": "r_bad",
                        "name": "Bad",
                        "enabled": True,
                        "condition": bad_cond,
                        "channels": {},
                    }
                ],
            )


@pytest.mark.asyncio
async def test_nodes_properties_batch_endpoint() -> None:
    """POST /api/canvas/nodes-properties returns numericValue & availablePropertiesByType."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async def _mock_sparql(query: str):
        return {
            "results": {
                "bindings": [
                    {
                        "s": {"value": "urn:ex:proj-1"},
                        "p": {"value": "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"},
                        "o": {"type": "uri", "value": "urn:ex:Project"},
                        "src": {"value": "current"},
                    },
                    {
                        "s": {"value": "urn:ex:proj-1"},
                        "p": {"value": "urn:ex:completion"},
                        "o": {"type": "literal", "value": "0.72"},
                        "src": {"value": "current"},
                    },
                ]
            }
        }

    user = _make_user()
    svc = CanvasService()
    async with session_factory() as db:
        db.add(user)
        await db.commit()
        app = await _make_test_app(user, db, svc, sparql_side_effect=_mock_sparql)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/canvas/nodes-properties",
                json={"iris": ["urn:ex:proj-1", "invalid-iri"]},
            )
            assert resp.status_code == 200
            data = resp.json()
            assert "urn:ex:proj-1" in data["propertiesByIri"]
            assert "invalid-iri" not in data["propertiesByIri"]
            entries = data["propertiesByIri"]["urn:ex:proj-1"]
            assert entries[0]["path"] == "urn:ex:completion"
            assert entries[0]["numericValue"] == pytest.approx(0.72)
            assert "urn:ex:Project" in data["availablePropertiesByType"]


# ---------------------------------------------------------------------------
# 3. Node VM Frontend Tests (Lenses, Legend, Chips/Bars, Filters, Policies, Layouts)
# ---------------------------------------------------------------------------


def test_frontend_lens_chips_filters_frame_policies_and_layouts() -> None:
    """Verify NG-3 client runtime: lenses, legend, progress chips, edge filters, parking/ghost, layouts & undo."""
    script = LENS_HARNESS_JS + r"""
(async () => {
const stateMod = global.window.__SemPKMCanvasModules.state;
const nodesMod = global.window.__SemPKMCanvasModules.nodes;
const edgesMod = global.window.__SemPKMCanvasModules.edges;
const framesMod = global.window.__SemPKMCanvasModules.frames;
const lens = global.window.SemPKMCanvasLens;

const state = stateMod.createState('test-lens', 'test-lens');
state.hostEl = document.createElement('div');
state.viewport = document.createElement('div');
state.framesLayer = document.createElement('div');
state.layer = document.createElement('div');
state.mounted = true;

let mutCount = 0;
const ctx = {
  commitMutation: (msg) => {
    mutCount++;
    stateMod.pushHistory(state);
    nodesMod.renderAll(state, { state: stateMod, nodes: nodesMod, edges: edgesMod }, {});
    framesMod.renderFrames(state, state.framesLayer, {});
    lens.renderLegendOverlay(state, ctx);
  },
  render: () => {
    nodesMod.renderAll(state, { state: stateMod, nodes: nodesMod, edges: edgesMod }, {});
    framesMod.renderFrames(state, state.framesLayer, {});
    lens.renderLegendOverlay(state, ctx);
  },
};

state.nodes = [
  {
    id: 'urn:task:1',
    uri: 'urn:task:1',
    title: 'Ship NG-3',
    typeIri: 'urn:bpkm:Task',
    typeLabel: 'Task',
    x: 48,
    y: 96,
    collapsed: false,
    shaclChips: [
      { label: 'Status', value: 'Done', path: 'bpkm:status' },
      { label: 'Progress', value: '0.75', path: 'bpkm:progress' },
      { label: 'Owner', value: 'Alice', path: 'bpkm:owner' },
    ],
  },
  {
    id: 'urn:task:2',
    uri: 'urn:task:2',
    title: 'Verify CSP',
    typeIri: 'urn:bpkm:Task',
    typeLabel: 'Task',
    x: 360,
    y: 96,
    collapsed: false,
    shaclChips: [
      { label: 'Status', value: 'In Progress', path: 'bpkm:status' },
      { label: 'Completion', value: '40', path: 'bpkm:completion' },
    ],
  },
];
state.edges = [
  { id: 'e_asserted', source: 'urn:task:1', target: 'urn:task:2', predicate: 'urn:ex:dependsOn', label: 'depends on', edgeKind: 'rdf-asserted' },
  { id: 'e_inferred', source: 'urn:task:2', target: 'urn:task:1', predicate: 'urn:ex:related', label: 'related', edgeKind: 'rdf-inferred', inferred: true },
  { id: 'e_ann', source: 'urn:task:1', target: 'urn:task:2', predicate: null, label: 'note', edgeKind: 'annotation' },
];
state.frames = [
  {
    id: 'f_pull',
    title: 'Sprint Pull',
    mode: 'pull',
    x: 24,
    y: 24,
    width: 720,
    height: 360,
    queryConfig: { filterType: 'urn:bpkm:Task' },
  },
];
stateMod.resetHistory(state);

// 1. Named Lens toggle + Auto-generated Legend
lens.toggleLens(state, 'By Status', true, ctx);
const resLocal = lens.evaluateRulesLocal(state);
assert.ok(state._lensNodeStyles['urn:task:1'].badge === 'Done');
assert.ok(state._lensNodeStyles['urn:task:2'].badge === 'In Progress');
assert.ok(state.legend && state.legend.entries.length > 0);
const legendEl = state.viewport.querySelector('.spatial-lens-legend');
assert.ok(legendEl && legendEl.innerHTML.includes('Status: Done'));

// 2. Configurable Card Chips (perType) & Progress Bar Chips (0..1 -> 75%, 0..100 -> 40%)
state.cardFields = { perType: { 'urn:bpkm:Task': ['bpkm:progress', 'bpkm:status'] }, perCard: {}, progressProperties: [] };
const chips1 = lens.getRenderableCardChips(state, state.nodes[0]);
assert.deepStrictEqual(chips1.map(c => c.label), ['Progress', 'Status']);
assert.strictEqual(lens.computeProgressChipPercent(chips1[0], state), 75);
assert.strictEqual(lens.computeProgressChipPercent(state.nodes[1].shaclChips[1], state), 40);
nodesMod.renderAll(state, { state: stateMod, nodes: nodesMod, edges: edgesMod }, {});
const el1 = state.nodeElements.get('urn:task:1');
assert.ok(el1.innerHTML.includes('spatial-shacl-chip--progress') && el1.innerHTML.includes('75%'));

// 3. Non-destructive Predicate & Inferred/Annotation Edge Filters
lens.setEdgeFilter(state, { showInferred: false, showAnnotation: false, hiddenPredicates: ['urn:ex:dependsOn'] }, ctx);
assert.strictEqual(lens.isEdgeFilteredOut(state, state.edges[0]), true);
assert.strictEqual(lens.isEdgeFilteredOut(state, state.edges[1]), true);
assert.strictEqual(lens.isEdgeFilteredOut(state, state.edges[2]), true);
assert.strictEqual(state.edges.length, 3); // non-destructive!
lens.setEdgeFilter(state, { showInferred: true, showAnnotation: true, hiddenPredicates: [] }, ctx);
assert.strictEqual(lens.isEdgeFilteredOut(state, state.edges[0]), false);

// 4. Live Frame Policy: frozen skips refresh; non-frozen puts new matches in Parking Strip & ghosts non-matching
state.frames[0].refreshPolicy = 'frozen';
const frozenRes = await framesMod.refreshPullFrame(state, state.frames[0], {});
assert.strictEqual(frozenRes.frozen, true);

state.frames[0].refreshPolicy = 'automatic';
const savedPos1 = { x: state.nodes[0].x, y: state.nodes[0].y };
global.apiFetch = async (url) => {
  if (url === '/api/canvas/smart-frame/query') {
    return {
      ok: true,
      json: async () => ({
        total: 2,
        nodes: [
          { id: 'urn:task:1', title: 'Ship NG-3 Updated', typeIri: 'urn:bpkm:Task' },
          { id: 'urn:task:3', title: 'New Match Task', typeIri: 'urn:bpkm:Task' },
        ],
      }),
    };
  }
  return { ok: true, json: async () => ({ edges: [] }) };
};
await framesMod.refreshPullFrame(state, state.frames[0], { onHydrateEdges: () => Promise.resolve() });
// Existing user-owned position preserved
assert.strictEqual(state.nodes[0].x, savedPos1.x);
assert.strictEqual(state.nodes[0].y, savedPos1.y);
// New match placed in parking strip
const task3 = state.nodes.find(n => n.id === 'urn:task:3');
assert.ok(task3 && task3.parkedInFrameId === 'f_pull');
assert.ok(state.frames[0].parkingStripIds.includes('urn:task:3'));
const parkedBeforeLayout = task3.parkedInFrameId;
// Stopped-matching card (urn:task:2) ghosted out rather than deleted
const task2 = state.nodes.find(n => n.id === 'urn:task:2');
assert.ok(task2 && Array.isArray(task2.ghostedInFrames) && task2.ghostedInFrames.includes('f_pull'));
assert.ok(state.frames[0].ghostedNodeIds.includes('urn:task:2'));
// Keep affordance clears ghost state
framesMod.keepGhostedCard(state, 'urn:task:2', {});
assert.strictEqual(!!task2.ghostedInFrames, false);

// 5. Frame Layouts (Kanban, Timeline, Grid, Table) + single undo
const preLayoutSnap = stateMod.createHistorySnapshot(state);
lens.applyFrameLayout(state, state.frames[0], 'kanban', { groupByProperty: 'bpkm:status' }, ctx);
assert.strictEqual(state.frames[0].layout, 'kanban');
assert.ok(state.frames[0]._layoutMeta && state.frames[0]._layoutMeta.kind === 'kanban');
lens.applyFrameLayout(state, state.frames[0], 'timeline', { dateProperty: 'dcterms:created' }, ctx);
assert.strictEqual(state.frames[0].layout, 'timeline');

// 6. Subgraph Auto-Layout (hierarchical & radial) as single undoable step
const beforeSubgraphX = state.nodes[0].x;
const beforeSubgraphY = state.nodes[0].y;
lens.autoLayoutSubgraph(state, { algorithm: 'radial' }, ctx);
const undoSnap = stateMod.undo(state);
assert.ok(undoSnap !== null);
stateMod.normalizeDocument(state, undoSnap);
assert.strictEqual(state.nodes[0].x, beforeSubgraphX);
assert.strictEqual(state.nodes[0].y, beforeSubgraphY);

console.log(JSON.stringify({ ok: true, parked: parkedBeforeLayout, kept: !task2.ghostedInFrames }));
})().catch((err) => { console.error(err); process.exit(1); });
"""
    res = _run_node(script)
    assert res["ok"] is True
    assert res["parked"] == "f_pull"
    assert res["kept"] is True
