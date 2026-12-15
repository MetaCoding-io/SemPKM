"""Spatial Canvas v3.0-5 Sources, Tentative AI Ops, Lens Frames, Nudges,
Generated Diagrams, Macro Cluster Aggregation, Timeline Scrubber & Ink Layer tests
(GH #152 / Pillar F + NG-5 Later).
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
from app.canvas.convo import sanitize_canvas_op
from app.canvas.jsoncanvas import canvas_document_to_jsoncanvas, jsoncanvas_to_canvas_document
from app.canvas.router import (
    api_router,
    get_canvas_icon_service,
    get_canvas_prefix_registry,
    get_canvas_service,
    router as canvas_router,
)
from app.canvas.schemas import CanvasDocument, CanvasEdge, CanvasFrame, CanvasNode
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
from app.services.shapes import NodeShapeForm, PropertyShape
from tests.test_stage2_canvas_frontend import DOM_HARNESS_JS, _run_node

REPO_ROOT = Path(__file__).resolve().parents[2]

NG5_HARNESS_JS = (
    DOM_HARNESS_JS
    + r"""
require(path.join(jsDir, 'canvas/canvas-state.js'));
require(path.join(jsDir, 'canvas/canvas-viewport.js'));
require(path.join(jsDir, 'canvas/canvas-edges.js'));
require(path.join(jsDir, 'canvas/canvas-nodes.js'));
require(path.join(jsDir, 'canvas/canvas-lod.js'));
require(path.join(jsDir, 'canvas/canvas-vocab.js'));
require(path.join(jsDir, 'canvas/canvas-convo.js'));
require(path.join(jsDir, 'canvas/canvas-sources-ai.js'));
"""
)


def _make_user(email: str = "ng5@example.com", role: str = "owner") -> User:
    return User(id=uuid.uuid4(), email=email, role=role)


async def _make_test_app(
    user: User,
    db_session: AsyncSession,
    canvas_svc: CanvasService,
    *,
    sparql_side_effect=None,
    shapes=None,
    labels=None,
):
    ts = MagicMock()
    ts.update = AsyncMock(return_value=None)
    if sparql_side_effect is not None:
        ts.query = AsyncMock(side_effect=sparql_side_effect)
    else:
        ts.query = AsyncMock(return_value={"results": {"bindings": []}})

    app = FastAPI()
    app.state.triplestore_client = ts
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
        m.resolve_batch = AsyncMock(return_value=labels or {})
        return m

    async def _ov_shapes():
        m = MagicMock()
        m.get_node_shapes = AsyncMock(return_value=shapes or [])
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
    return app, ts


# ---------------------------------------------------------------------------
# 1. Schema, Route Ordering, Module Registration & JSON Canvas Round-Trip
# ---------------------------------------------------------------------------


def test_ng5_schema_v1_omission_and_jsoncanvas_roundtrip() -> None:
    """NG-5 fields validate cleanly while preserving v1 optional-key omission and lossless JSON Canvas round-trip."""
    v1_node = CanvasNode(id="urn:ex:note-1", title="Plain RDF", x=24, y=48)
    dumped = v1_node.model_dump(exclude_none=True)
    for absent in ("sourcePointer", "sectionHeading", "tentative", "provenance", "tentativeBatchId"):
        assert absent not in dumped

    v1_edge = CanvasEdge(source="urn:ex:a", target="urn:ex:b")
    edge_dumped = v1_edge.model_dump(exclude_none=True)
    for absent in ("tentative", "provenance", "batchId"):
        assert absent not in edge_dumped

    v1_frame = CanvasFrame(id="f1", title="Group")
    frame_dumped = v1_frame.model_dump(exclude_none=True)
    for absent in ("tentative", "provenance", "lensMode"):
        assert absent not in frame_dumped

    original = {
        "schemaVersion": "2.0",
        "nodes": [
            {
                "id": "excerpt_1",
                "storage": "ephemeral",
                "nodeType": "draft",
                "title": "Highlighted Claim",
                "markdown": "> Spatial locality reduces cognitive load.",
                "x": 48,
                "y": 72,
                "sectionHeading": "Spatial Locality",
                "tentative": True,
                "provenance": "ai",
                "sourcePointer": {
                    "sourceUri": "https://example.org/paper",
                    "selectorExact": "Spatial locality reduces cognitive load.",
                    "selectorPrefix": "Empirical results show ",
                    "selectorSuffix": " across tasks.",
                    "pageNumber": 4,
                    "annotationIri": "urn:sempkm:Annotation/hyp-1",
                },
            }
        ],
        "edges": [
            {
                "id": "e_tent_1",
                "source": "excerpt_1",
                "target": "urn:ex:note-1",
                "edgeKind": "annotation",
                "label": "informs",
                "tentative": True,
                "provenance": "ai",
                "batchId": "batch_9",
            }
        ],
        "frames": [
            {
                "id": "f_lens_1",
                "title": "Claims Lens",
                "mode": "group",
                "x": 24,
                "y": 24,
                "width": 360,
                "height": 260,
                "tentative": True,
                "provenance": "ai",
                "lensMode": "extract_claims",
            }
        ],
        "inkStrokes": [
            {
                "id": "ink_1",
                "tool": "highlighter",
                "color": "#d97706",
                "width": 14,
                "opacity": 0.38,
                "points": [{"x": 10, "y": 20}, {"x": 80, "y": 40}],
            }
        ],
        "opLog": [
            {
                "opId": "op_1",
                "timestamp": "2026-12-15T12:00:00+00:00",
                "actor": "user",
                "kind": "ink",
                "targetIds": ["ink_1"],
                "summary": "Added highlighter stroke",
            }
        ],
        "dismissedNudges": ["nudge_1"],
    }
    CanvasService.validate_document(original)
    jc = canvas_document_to_jsoncanvas(original, name="NG5 Roundtrip")
    restored, stats = jsoncanvas_to_canvas_document(jc)
    assert stats["node_count"] == 1
    assert stats["edge_count"] == 1
    assert stats["frame_count"] == 1

    rn = restored["nodes"][0]
    assert rn["sourcePointer"]["pageNumber"] == 4
    assert rn["sectionHeading"] == "Spatial Locality"
    assert rn["tentative"] is True
    assert rn["provenance"] == "ai"
    assert restored["edges"][0]["tentative"] is True
    assert restored["edges"][0]["batchId"] == "batch_9"
    assert restored["frames"][0]["lensMode"] == "extract_claims"
    assert restored["inkStrokes"][0]["tool"] == "highlighter"
    assert restored["opLog"][0]["kind"] == "ink"
    assert restored["dismissedNudges"] == ["nudge_1"]


def test_router_places_source_excerpts_before_wildcard_and_registers_module() -> None:
    """/source-excerpts precedes /{canvas_id}; build.js & canvas.js register canvas-sources-ai.js."""
    paths = [getattr(route, "path", "") for route in api_router.routes]
    src_idx = paths.index("/api/canvas/source-excerpts")
    wildcard_idx = min(i for i, p in enumerate(paths) if p == "/api/canvas/{canvas_id}")
    assert src_idx < wildcard_idx

    build_js = (REPO_ROOT / "frontend" / "build.js").read_text(encoding="utf-8")
    canvas_js = (REPO_ROOT / "frontend" / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
    assert "'canvas-sources-ai.js'" in build_js
    assert "'/js/canvas/canvas-sources-ai.js'" in canvas_js
    assert build_js.index("'canvas-sources-ai.js'") < build_js.index("'canvas-engine.js'")
    assert canvas_js.index("'/js/canvas/canvas-sources-ai.js'") < canvas_js.index("'/js/canvas/canvas-engine.js'")


# ---------------------------------------------------------------------------
# 2. Source-Linked Excerpts & Narrow-to-Section
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_source_excerpts_and_narrow_to_section() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async def _sparql_mock(query: str):
        if "oa:Annotation" in query:
            return {
                "results": {
                    "bindings": [
                        {
                            "ann": {"value": "urn:sempkm:Annotation/hyp-abc"},
                            "title": {"value": "Formality Considered Harmful quote"},
                            "bodyValue": {"value": "Key insight on incremental formalization"},
                            "targetUri": {"value": "https://example.org/formality.pdf"},
                            "exact": {"value": "Users skip authoring formal relations early."},
                            "prefix": {"value": "Studies show "},
                            "suffix": {"value": " in practice."},
                            "pageNum": {"value": "7"},
                            "created": {"value": "2026-12-10T10:00:00Z"},
                        }
                    ]
                }
            }
        if "urn:sempkm:body" in query:
            return {
                "results": {
                    "bindings": [
                        {
                            "body": {
                                "value": (
                                    "# Overview\n\nIntro paragraph.\n\n"
                                    "## Findings\n\n### Quantitative\n\nMetric improved by 3x.\n\n"
                                    "## Conclusion\n\nWrap up."
                                )
                            }
                        }
                    ]
                }
            }
        return {"results": {"bindings": []}}

    async with session_factory() as db:
        user = _make_user()
        svc = CanvasService()
        app, _ = await _make_test_app(user, db, svc, sparql_side_effect=_sparql_mock)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_ex = await client.get("/api/canvas/source-excerpts", params={"q": "formal"})
            assert r_ex.status_code == 200
            data_ex = r_ex.json()
            assert data_ex["total"] == 1
            ex = data_ex["excerpts"][0]
            assert ex["annotationIri"] == "urn:sempkm:Annotation/hyp-abc"
            assert ex["sourceUri"] == "https://example.org/formality.pdf"
            assert ex["selectorExact"] == "Users skip authoring formal relations early."
            assert ex["pageNumber"] == 7

            # Narrow-to-section from RDF object body via triplestore lookup
            r_nar = await client.post(
                "/api/canvas/default/narrow-to-section",
                json={
                    "nodeId": "urn:ex:paper-1",
                    "sourceUri": "urn:ex:paper-1",
                    "heading": "Findings",
                },
            )
            assert r_nar.status_code == 200
            nar = r_nar.json()
            assert nar["sectionHeading"] == "Findings"
            assert "Metric improved by 3x." in nar["node"]["markdown"]
            assert "Conclusion" not in nar["node"]["markdown"]
            assert nar["node"]["sourcePointer"]["sourceUri"] == "urn:ex:paper-1"
            assert nar["edge"]["edgeKind"] == "annotation"
            assert "Overview" in nar["availableHeadings"]

            # Missing heading returns 404
            r_miss = await client.post(
                "/api/canvas/default/narrow-to-section",
                json={"sourceUri": "urn:ex:paper-1", "heading": "Nonexistent Heading"},
            )
            assert r_miss.status_code == 404

    await engine.dispose()


# ---------------------------------------------------------------------------
# 3. Wider Tentative <canvas_ops>, Lens Frames & Nudges
# ---------------------------------------------------------------------------


def test_wider_tentative_canvas_ops_sanitization() -> None:
    """sanitize_canvas_op supports existing targetNodeIds, annotation edges, frames & arrangements."""
    raw = json.dumps({
        "op": "propose_ops",
        "targetNodeIds": ["card_a", "card_b"],
        "nodes": [
            {
                "tempId": "c1",
                "nodeType": "shape",
                "shape": "rounded",
                "title": "Bridge Claim",
                "markdown": "Links A and B",
                "discourseRole": "claim",
                "color": "5",
            }
        ],
        "edges": [
            {"from": "c1", "to": "card_a", "edgeKind": "annotation", "label": "supports"},
            {"from": "card_b", "to": "c1", "edgeKind": "annotation", "label": "informs"},
            {"from": "c1", "to": "unknown_id", "edgeKind": "annotation", "label": "drop_me"},
        ],
        "frames": [
            {
                "tempId": "f1",
                "title": "Synthesis Cluster",
                "mode": "group",
                "nodeIds": ["c1", "card_a", "card_b"],
                "color": "5",
            }
        ],
        "arrangements": [
            {"nodeId": "card_a", "dx": 48, "dy": 0},
            {"nodeId": "not_allowed", "dx": 999},
        ],
    })
    op = sanitize_canvas_op(raw)
    assert op is not None
    assert op["op"] == "propose_ops"
    assert op["tentative"] is True
    assert op["provenance"] == "ai"
    assert op["targetNodeIds"] == ["card_a", "card_b"]
    assert len(op["nodes"]) == 1
    assert op["nodes"][0]["tentative"] is True
    assert len(op["edges"]) == 2
    assert op["edges"][0]["edgeKind"] == "annotation"
    assert len(op["frames"]) == 1
    assert op["frames"][0]["tentative"] is True
    assert len(op["arrangements"]) == 1
    assert op["arrangements"][0]["nodeId"] == "card_a"


@pytest.mark.asyncio
async def test_lens_frames_commit_then_reveal_and_nudges() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with session_factory() as db:
        user = _make_user()
        svc = CanvasService()
        doc = {
            "nodes": [
                {
                    "id": "src_1",
                    "title": "Field Study",
                    "markdown": "- Local-first tools cut latency.\n- Explicit schemas slow early capture.",
                    "x": 48,
                    "y": 48,
                    "width": 260,
                    "height": 140,
                    "sourcePointer": {"sourceUri": "https://example.org/study"},
                },
                {
                    "id": "claim_1",
                    "title": "Unopposed Claim",
                    "discourseRole": "claim",
                    "x": 96,
                    "y": 240,
                    "width": 260,
                    "height": 140,
                },
                {
                    "id": "cluster_b1",
                    "title": "Cluster B1",
                    "x": 384,
                    "y": 240,
                    "width": 240,
                    "height": 120,
                },
                {
                    "id": "cluster_b2",
                    "title": "Cluster B2",
                    "x": 384,
                    "y": 408,
                    "width": 240,
                    "height": 120,
                },
            ],
            "edges": [
                {"id": "eb", "source": "cluster_b1", "target": "cluster_b2", "label": "related", "edgeKind": "annotation"}
            ],
            "frames": [
                {"id": "f_lens", "title": "Study Lens", "mode": "group", "x": 24, "y": 24, "width": 320, "height": 200}
            ],
            "dismissedNudges": [],
        }
        await svc.save_document_with_meta(user.id, "c_lens", doc, db)
        app, _ = await _make_test_app(user, db, svc)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. extract_claims with commit_then_reveal=True
            r_ext = await client.post(
                "/api/canvas/c_lens/lens-frames/run",
                json={
                    "frameId": "f_lens",
                    "lensKind": "extract_claims",
                    "commit_then_reveal": True,
                    "userEdges": [
                        {"source": "src_1", "target": "claim_1", "label": "informs"},
                        {"source": "src_1", "target": "cluster_b1", "label": "custom"},
                    ],
                },
            )
            assert r_ext.status_code == 200
            ext_data = r_ext.json()
            assert len(ext_data["nodes"]) >= 1
            assert all(n["tentative"] is True and n["provenance"] == "ai" for n in ext_data["nodes"])
            assert ext_data["commitThenReveal"] is True
            diff = ext_data["comparisonDiff"]
            assert diff is not None
            assert len(diff["matched"]) >= 1
            assert len(diff["userOnly"]) == 1

            # 2. find_counter_evidence
            r_cnt = await client.post(
                "/api/canvas/c_lens/lens-frames/run",
                json={"lensKind": "find_counter_evidence", "nodeIds": ["claim_1"]},
            )
            assert r_cnt.status_code == 200
            cnt_data = r_cnt.json()
            assert len(cnt_data["nodes"]) == 1
            assert cnt_data["edges"][0]["label"] == "opposes"

            # 3. Nudges endpoint returns claim_no_opposing_evidence, source_no_derived_claims, unlinked_adjacent_clusters
            r_nudges = await client.get("/api/canvas/c_lens/nudges")
            assert r_nudges.status_code == 200
            nudges = r_nudges.json()["nudges"]
            kinds = {n["kind"] for n in nudges}
            assert "claim_no_opposing_evidence" in kinds
            assert "source_no_derived_claims" in kinds
            assert "unlinked_adjacent_clusters" in kinds

            # Dismiss one nudge via query param
            dismiss_id = nudges[0]["id"]
            r_nudges2 = await client.get("/api/canvas/c_lens/nudges", params={"dismissed": dismiss_id})
            assert all(n["id"] != dismiss_id for n in r_nudges2.json()["nudges"])

    await engine.dispose()


# ---------------------------------------------------------------------------
# 4. Generated Diagrams & Operation-Log Timeline
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_generate_diagrams_and_timeline_oplog() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async def _tree_sparql(query: str):
        if "VALUES ?src { <urn:ex:root> }" in query:
            return {
                "results": {
                    "bindings": [
                        {"src": {"value": "urn:ex:root"}, "tgt": {"value": "urn:ex:child1"}},
                        {"src": {"value": "urn:ex:root"}, "tgt": {"value": "urn:ex:child2"}},
                    ]
                }
            }
        return {"results": {"bindings": []}}

    shapes = [
        NodeShapeForm(
            shape_iri="urn:bpkm:NoteShape",
            target_class="urn:bpkm:Note",
            label="Note",
            properties=[
                PropertyShape(path="urn:bpkm:about", name="About", target_class="urn:bpkm:Project"),
            ],
        ),
        NodeShapeForm(
            shape_iri="urn:bpkm:ProjectShape",
            target_class="urn:bpkm:Project",
            label="Project",
            properties=[],
        ),
    ]
    labels = {
        "urn:ex:root": "Root Concept",
        "urn:ex:child1": "Child One",
        "urn:ex:child2": "Child Two",
        "urn:bpkm:Note": "Note",
        "urn:bpkm:Project": "Project",
    }

    async with session_factory() as db:
        user = _make_user()
        svc = CanvasService()
        app, _ = await _make_test_app(
            user, db, svc, sparql_side_effect=_tree_sparql, shapes=shapes, labels=labels
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Invalid predicate IRI rejected cleanly by safe_iri()
            r_bad = await client.post(
                "/api/canvas/default/generate-diagram",
                json={"mode": "transitive_tree", "rootIri": "urn:ex:root", "predicateIri": "not a valid <iri>"},
            )
            assert r_bad.status_code == 400

            # 2. Transitive tree
            r_tree = await client.post(
                "/api/canvas/default/generate-diagram",
                json={
                    "mode": "transitive_tree",
                    "rootIri": "urn:ex:root",
                    "predicateIri": "http://www.w3.org/2004/02/skos/core#narrower",
                },
            )
            assert r_tree.status_code == 200
            tree = r_tree.json()
            assert len(tree["nodes"]) == 3
            assert len(tree["edges"]) == 2

            # 3. SHACL class diagram
            r_shacl = await client.post(
                "/api/canvas/default/generate-diagram",
                json={"mode": "shacl_class_diagram"},
            )
            assert r_shacl.status_code == 200
            shacl_d = r_shacl.json()
            assert len(shacl_d["nodes"]) == 2
            assert len(shacl_d["edges"]) == 1
            assert shacl_d["edges"][0]["label"] == "About"

            # 4. Brain layout (N/S/E/W quadrants)
            brain_doc = {
                "nodes": [
                    {"id": "center", "title": "Center", "x": 480, "y": 360},
                    {"id": "parent_n", "title": "Parent", "x": 48, "y": 48},
                    {"id": "child_s", "title": "Child", "x": 48, "y": 144},
                    {"id": "source_w", "title": "Source", "x": 48, "y": 240},
                    {"id": "rel_e", "title": "Related", "x": 48, "y": 336},
                ],
                "edges": [
                    {"id": "e1", "source": "center", "target": "parent_n", "predicate": "skos:broader", "label": "broader"},
                    {"id": "e2", "source": "center", "target": "child_s", "predicate": "skos:narrower", "label": "narrower"},
                    {"id": "e3", "source": "center", "target": "source_w", "predicate": "prov:wasDerivedFrom", "label": "derivedFrom"},
                    {"id": "e4", "source": "center", "target": "rel_e", "predicate": "rdfs:seeAlso", "label": "seeAlso"},
                ],
            }
            r_brain = await client.post(
                "/api/canvas/default/generate-diagram",
                json={"mode": "brain_layout", "rootIri": "center", "document": brain_doc},
            )
            assert r_brain.status_code == 200
            pos = r_brain.json()["nodePositions"]
            assert pos["parent_n"]["y"] < pos["center"]["y"]
            assert pos["child_s"]["y"] > pos["center"]["y"]
            assert pos["source_w"]["x"] < pos["center"]["x"]
            assert pos["rel_e"]["x"] > pos["center"]["x"]

            # 5. Operation-log timeline across saves (placed -> moved -> promoted -> ink)
            doc1 = {
                "nodes": [
                    {"id": "d1", "storage": "ephemeral", "nodeType": "draft", "title": "Draft 1", "x": 48, "y": 48}
                ],
                "edges": [],
                "viewport": {"x": 0, "y": 0, "zoom": 1},
            }
            r_put1 = await client.put("/api/canvas/tl_board", json={"document": doc1})
            assert r_put1.status_code == 200

            doc2 = {
                "nodes": [
                    {"id": "d1", "uri": "urn:ex:promoted-1", "title": "Draft 1", "x": 240, "y": 144, "color": "5"}
                ],
                "edges": [],
                "inkStrokes": [{"id": "s1", "tool": "pen", "color": "#0d9488", "points": [{"x": 0, "y": 0}, {"x": 20, "y": 20}]}],
                "viewport": {"x": 0, "y": 0, "zoom": 1},
            }
            r_put2 = await client.put("/api/canvas/tl_board", json={"document": doc2})
            assert r_put2.status_code == 200

            r_tl = await client.get("/api/canvas/tl_board/timeline")
            assert r_tl.status_code == 200
            tl = r_tl.json()
            kinds = [e["kind"] for e in tl["entries"]]
            assert "placed" in kinds
            assert "promoted" in kinds
            assert "moved" in kinds
            assert "styled" in kinds
            assert "ink" in kinds

            r_tl_node = await client.get("/api/canvas/tl_board/timeline", params={"node_id": "d1"})
            assert r_tl_node.status_code == 200
            assert r_tl_node.json()["totalOps"] >= 3

    await engine.dispose()


# ---------------------------------------------------------------------------
# 5. Frontend Node VM Tests (Macro Clusters, Tentative Batch, Ink & SVG Export)
# ---------------------------------------------------------------------------


def test_frontend_sources_ai_macro_clusters_and_ink() -> None:
    """canvas-sources-ai.js + canvas-lod.js + canvas-vocab.js handle Macro clusters, tentative batch, ink & SVG export."""
    res = _run_node(
        NG5_HARNESS_JS
        + r"""
(async () => {
  const stateMod = require(path.join(jsDir, 'canvas/canvas-state.js'));
  const lodMod = require(path.join(jsDir, 'canvas/canvas-lod.js'));
  const vocabMod = require(path.join(jsDir, 'canvas/canvas-vocab.js'));
  const saMod = require(path.join(jsDir, 'canvas/canvas-sources-ai.js'));

  const hostEl = document.createElement('div');
  const rootEl = document.createElement('div');
  const viewport = document.createElement('div');
  viewport._rect = { left: 0, top: 0, width: 1000, height: 700 };
  rootEl.appendChild(viewport);
  hostEl.appendChild(rootEl);

  const state = stateMod.createState('test-ng5');
  state.hostEl = hostEl;
  state.rootEl = rootEl;
  state.viewport = viewport;
  state.nodes = [
    { id: 'n1', uri: 'urn:n1', title: 'Note A', typeIri: 'urn:Note', typeLabel: 'Note', typeColor: '#0d9488', x: 48, y: 48, width: 260, height: 140 },
    { id: 'n2', uri: 'urn:n2', title: 'Note B', typeIri: 'urn:Note', typeLabel: 'Note', typeColor: '#0d9488', x: 360, y: 48, width: 260, height: 140 },
    { id: 'p1', uri: 'urn:p1', title: 'Proj 1', typeIri: 'urn:Project', typeLabel: 'Project', typeColor: '#2563eb', x: 48, y: 312, width: 260, height: 140 },
    { id: 'p2', uri: 'urn:p2', title: 'Proj 2', typeIri: 'urn:Project', typeLabel: 'Project', typeColor: '#2563eb', x: 360, y: 312, width: 260, height: 140 },
  ];
  state.edges = [
    { id: 'e1', source: 'n1', target: 'p1', label: 'partOf' },
    { id: 'e2', source: 'n2', target: 'p2', label: 'partOf' },
  ];

  // 1. Macro-zoom < 0.35 triggers cluster aggregation
  state.scale = 0.28;
  lodMod.updateLod(state, rootEl);
  const clustersAt028 = saMod.computeMacroClusters(state);
  const clusterNodeCount = viewport.querySelectorAll('.spatial-macro-cluster-node').length;
  const clusterLabels = clustersAt028.clusters.map(c => c.label);

  // Step back down in forced macro mode expands only Note cluster (Project cluster stays);
  // in zoom-driven (< 0.35) mode, step-down zooms back into meso/normal scale
  saMod.toggleMacroClusters(state, true, null);
  saMod.stepDownMacroCluster(state, 'urn:Note', null);
  const afterStepDownForced = saMod.computeMacroClusters(state);
  saMod.toggleMacroClusters(state, null, null);
  state.scale = 0.28;
  saMod.stepDownMacroCluster(state, 'urn:Project', null);
  const afterStepDownZoom = saMod.computeMacroClusters(state);

  // 2. Tentative AI batch apply -> accept & dismiss with arrangement rollback
  const batchRes = saMod.applyTentativeCanvasOp(state, null, {
    op: 'propose_ops',
    batchId: 'b_test',
    targetNodeIds: ['n1'],
    nodes: [{ tempId: 't1', nodeType: 'mindmap', title: 'Tentative Card', markdown: 'Hello' }],
    edges: [{ from: 't1', to: 'n1', edgeKind: 'annotation', label: 'informs' }],
    frames: [{ tempId: 'f1', title: 'AI Frame', mode: 'group', nodeIds: ['t1', 'n1'] }],
    arrangements: [{ nodeId: 'n1', dx: 72, dy: 0 }],
  });
  const n1MovedX = state.nodes[0].x;
  saMod.dismissTentativeBatch(state, 'b_test');
  const n1RestoredX = state.nodes[0].x;
  const afterDismissCount = state.nodes.length;

  const batchRes2 = saMod.applyTentativeCanvasOp(state, null, {
    op: 'propose_ops',
    batchId: 'b_acc',
    nodes: [{ tempId: 't2', nodeType: 'sticky', title: 'Accepted Sticky', markdown: 'Keep me' }],
  });
  const acceptedCount = saMod.acceptTentativeBatch(state, 'b_acc');
  const acceptedNode = state.nodes.find(n => n.id === batchRes2.nodes[0].id);

  // 3. Ink layer add + erase + SVG export inclusion
  saMod.toggleInkMode(state, true);
  saMod.setInkTool(state, 'highlighter');
  const s1 = saMod.addInkStroke(state, { tool: 'highlighter', color: '#d97706', points: [{ x: 10, y: 10 }, { x: 100, y: 100 }] });
  const s2 = saMod.addInkStroke(state, { tool: 'pen', color: '#0d9488', points: [{ x: 500, y: 500 }, { x: 540, y: 540 }] });
  const svgOut = vocabMod.buildCanvasSvgExport(state, { scope: 'all' });
  const erased = saMod.eraseInkNearPoint(state, 500, 500, 20);

  // 4. Document serialization round-trip preserves inkStrokes & opLog while omitting unset v1 keys
  const doc = stateMod.getDocument(state);

  console.log(JSON.stringify({
    clusterActive: clustersAt028.active,
    clusterCount: clustersAt028.clusters.length,
    clusterNodeCount,
    clusterLabels,
    bundledEdgeCount: clustersAt028.bundledEdges.length,
    bundledCountVal: clustersAt028.bundledEdges[0] ? clustersAt028.bundledEdges[0].count : 0,
    remainingClustersForced: afterStepDownForced.clusters.length,
    remainingClustersZoomed: afterStepDownZoom.clusters.length,
    scaleAfterStepDown: state.scale,
    n1MovedX,
    n1RestoredX,
    afterDismissCount,
    acceptedCount,
    acceptedIsNotTentative: !acceptedNode.tentative,
    svgIncludesInk: svgOut.svg.indexOf('spatial-export-ink') !== -1 && svgOut.svg.indexOf('#d97706') !== -1,
    erasedCount: erased,
    remainingInkStrokes: state.inkStrokes.length,
    serializedHasInk: Array.isArray(doc.inkStrokes) && doc.inkStrokes.length === 1,
    serializedHasOpLog: Array.isArray(doc.opLog) && doc.opLog.length >= 2,
  }));
})();
"""
    )
    assert res["clusterActive"] is True
    assert res["clusterCount"] == 2
    assert res["clusterNodeCount"] == 2
    assert "2 × Note" in res["clusterLabels"]
    assert "2 × Project" in res["clusterLabels"]
    assert res["bundledEdgeCount"] == 1
    assert res["bundledCountVal"] == 2
    assert res["remainingClustersForced"] == 1
    assert res["remainingClustersZoomed"] == 0
    assert res["scaleAfterStepDown"] >= 0.35
    assert res["n1MovedX"] == 120
    assert res["n1RestoredX"] == 48
    assert res["afterDismissCount"] == 4
    assert res["acceptedCount"] == 1
    assert res["acceptedIsNotTentative"] is True
    assert res["svgIncludesInk"] is True
    assert res["erasedCount"] == 1
    assert res["remainingInkStrokes"] == 1
    assert res["serializedHasInk"] is True
    assert res["serializedHasOpLog"] is True


def test_verify_w18_regressions_backend() -> None:
    """Regressions 1-4: repeated opLog moves, targetNodeIds filtering, SHACL ID dedup, malformed JSON Canvas."""
    from app.canvas.service import build_shacl_class_diagram, merge_canvas_op_log

    # 1. merge_canvas_op_log records repeated moves on the same node when incoming_log echoes history,
    #    and safely handles entries missing targetIds.
    doc_v1 = {"nodes": [{"id": "n1", "x": 48, "y": 48}], "edges": []}
    doc_v2 = {"nodes": [{"id": "n1", "x": 120, "y": 48}], "edges": []}
    log_after_move1 = merge_canvas_op_log(doc_v1, doc_v2)
    assert [e["kind"] for e in log_after_move1] == ["moved"]

    # Client echoes log_after_move1 (including an entry missing targetIds) and moves n1 a second time
    malformed_hist = list(log_after_move1) + [{"opId": "op_no_targets", "kind": "styled"}]
    doc_v2_with_hist = {"nodes": [{"id": "n1", "x": 120, "y": 48}], "edges": [], "opLog": malformed_hist}
    doc_v3 = {"nodes": [{"id": "n1", "x": 240, "y": 96}], "edges": [], "opLog": malformed_hist}
    log_after_move2 = merge_canvas_op_log(doc_v2_with_hist, doc_v3)
    moved_ops = [e for e in log_after_move2 if e["kind"] == "moved"]
    assert len(moved_ops) == 2

    # 2. sanitize_canvas_op rejects nonexistent targetNodeIds when existing_node_ids is supplied
    op_block = json.dumps({
        "op": "propose_ops",
        "targetNodeIds": ["real_1", "ghost_999"],
        "edges": [{"from": "real_1", "to": "ghost_999", "edgeKind": "annotation"}],
        "arrangements": [{"nodeId": "ghost_999", "dx": 24}, {"nodeId": "real_1", "dx": 48}],
    })
    sanitized = sanitize_canvas_op(op_block, existing_node_ids={"real_1"})
    assert sanitized is not None
    assert sanitized["targetNodeIds"] == ["real_1"]
    assert sanitized["edges"] == []
    assert len(sanitized["arrangements"]) == 1
    assert sanitized["arrangements"][0]["nodeId"] == "real_1"

    # 3. build_shacl_class_diagram deduplicates node IDs when distinct target_class IRIs share a label
    forms = [
        NodeShapeForm(shape_iri="urn:shape:a", target_class="urn:ns1:Item", label="Item", properties=[]),
        NodeShapeForm(shape_iri="urn:shape:b", target_class="urn:ns2:Item", label="Item", properties=[]),
    ]
    diag = build_shacl_class_diagram(forms, labels_map={"urn:ns1:Item": "Item", "urn:ns2:Item": "Item"})
    diag_ids = [n["id"] for n in diag["nodes"]]
    assert len(diag_ids) == 2
    assert len(set(diag_ids)) == 2

    # 4. jsoncanvas_to_canvas_document ignores malformed non-list inkStrokes / opLog / dismissedNudges
    malformed_jc = {
        "nodes": [],
        "edges": [],
        "sempkm": {
            "schemaVersion": "2.0",
            "inkStrokes": "not-a-list",
            "opLog": {"broken": True},
            "dismissedNudges": 123,
        },
    }
    parsed_doc, _ = jsoncanvas_to_canvas_document(malformed_jc)
    assert "inkStrokes" not in parsed_doc
    assert "opLog" not in parsed_doc
    assert "dismissedNudges" not in parsed_doc
    CanvasService.validate_document(parsed_doc)


def test_verify_w18_regressions_frontend() -> None:
    """Regressions 5-8: SVG XSS/NaN/null-point ink safety, macro step-down re-collapse + ctx, arrangement-only dismiss."""
    res = _run_node(
        NG5_HARNESS_JS
        + r"""
(async () => {
  const stateMod = require(path.join(jsDir, 'canvas/canvas-state.js'));
  const lodMod = require(path.join(jsDir, 'canvas/canvas-lod.js'));
  const vocabMod = require(path.join(jsDir, 'canvas/canvas-vocab.js'));
  const saMod = require(path.join(jsDir, 'canvas/canvas-sources-ai.js'));

  const rootEl = document.createElement('div');
  const viewport = document.createElement('div');
  viewport._rect = { left: 0, top: 0, width: 1000, height: 700 };
  rootEl.appendChild(viewport);

  const state = stateMod.createState('verify-w18');
  state.rootEl = rootEl;
  state.viewport = viewport;
  state.nodes = [
    { id: 'n1', uri: 'urn:n1', title: 'Note A', typeIri: 'urn:Note', typeLabel: 'Note', x: 48, y: 48, width: 260, height: 140 },
    { id: 'n2', uri: 'urn:n2', title: 'Note B', typeIri: 'urn:Note', typeLabel: 'Note', x: 360, y: 48, width: 260, height: 140 },
  ];

  // 5 & 6. SVG export sanitizes XSS color, NaN/Infinity width/opacity/coords, and null points (both with and without sourcesAi)
  state.inkStrokes = [
    { id: 's_xss', color: '"><script>alert(1)</script>', width: 'NaN', opacity: Infinity, points: [null, { x: 10, y: 20 }, { x: NaN, y: 30 }, { x: 50, y: 60 }] },
  ];
  const svgWithSa = vocabMod.buildCanvasSvgExport(state, { scope: 'all' });
  const savedSa = window.SemPKMCanvasSourcesAi;
  const savedModSa = window.__SemPKMCanvasModules.sourcesAi;
  delete window.SemPKMCanvasSourcesAi;
  delete window.__SemPKMCanvasModules.sourcesAi;
  const svgFallback = vocabMod.buildCanvasSvgExport(state, { scope: 'all' });
  window.SemPKMCanvasSourcesAi = savedSa;
  window.__SemPKMCanvasModules.sourcesAi = savedModSa;

  // 7. Macro cluster step-down re-collapses when zooming >= 0.35 and back < 0.35, and click uses _sourcesAiCtx
  let ctxRenderCount = 0;
  state._sourcesAiCtx = { render: () => { ctxRenderCount += 1; } };
  state.scale = 0.28;
  lodMod.updateLod(state, rootEl);
  const initialClusterCount = saMod.computeMacroClusters(state).clusters.length;
  const clusterBtn = viewport.querySelector('.spatial-macro-cluster-node');
  if (clusterBtn && state.macroClustersLayer) {
    state.macroClustersLayer.dispatchEvent({
      type: 'click',
      target: { closest: (sel) => (sel === '.spatial-macro-cluster-node' ? clusterBtn : null) },
      stopPropagation: () => {},
    });
  }
  // Simulate zooming back in (>= 0.35) then back out (< 0.35)
  state.scale = 0.8;
  lodMod.updateLod(state, rootEl);
  state.scale = 0.25;
  lodMod.updateLod(state, rootEl);
  const recollapsedClusterCount = saMod.computeMacroClusters(state).clusters.length;

  // 8. Arrangement-only tentative batch dismiss returns count > 0 and triggers commitMutation
  let commitCalls = 0;
  const arrCtx = { commitMutation: () => { commitCalls += 1; }, render: () => {} };
  saMod.applyTentativeCanvasOp(state, null, {
    op: 'propose_ops',
    batchId: 'arr_only_1',
    targetNodeIds: ['n1'],
    arrangements: [{ nodeId: 'n1', dx: 48, dy: 24 }],
  }, arrCtx);
  const movedX = state.nodes[0].x;
  const dismissCount = saMod.dismissTentativeBatch(state, 'arr_only_1', arrCtx);
  const restoredX = state.nodes[0].x;

  console.log(JSON.stringify({
    saHasNoScript: svgWithSa.svg.indexOf('<script>') === -1 && svgWithSa.svg.indexOf('NaN') === -1 && svgWithSa.svg.indexOf('Infinity') === -1,
    fbHasNoScript: svgFallback.svg.indexOf('<script>') === -1 && svgFallback.svg.indexOf('NaN') === -1 && svgFallback.svg.indexOf('Infinity') === -1,
    saHasInk: svgWithSa.svg.indexOf('spatial-export-ink') !== -1,
    fbHasInk: svgFallback.svg.indexOf('spatial-export-ink') !== -1,
    initialClusterCount,
    ctxRenderCount,
    recollapsedClusterCount,
    movedX,
    dismissCount,
    restoredX,
    commitCalls,
  }));
})();
"""
    )
    assert res["saHasNoScript"] is True
    assert res["fbHasNoScript"] is True
    assert res["saHasInk"] is True
    assert res["fbHasInk"] is True
    assert res["initialClusterCount"] == 1
    assert res["ctxRenderCount"] >= 1
    assert res["recollapsedClusterCount"] == 1
    assert res["movedX"] == 96
    assert res["dismissCount"] == 1
    assert res["restoredX"] == 48
    assert res["commitCalls"] == 2

