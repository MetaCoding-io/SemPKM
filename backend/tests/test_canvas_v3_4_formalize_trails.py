"""Spatial Canvas v3.0-4 Formalize & Narrate tests (GH #149 / Pillars D & E / NG-4).

Covers:
  1. Schema & v1 optional-key omission invariants + JSON Canvas round-trip
  2. Route ordering (/presets/discourse before /{canvas_id}) & module registration
  3. Structure Lens detection (read-only) & atomic EventStore batch acceptance
  4. Tentative Membership border overlap classification
  5. Batch Promote (single atomic EventStore batch) & Extract Property (keeps card draft)
  6. Assert-vs-Graph Diff (GET/POST + selective commit)
  7. Discourse Synthesis Canvas preset & Stamp Recurring Pattern detection
  8. Named RDF Trails CRUD + urn:sempkm:vocab:Trail RDF sync
  9. Linearize to Markdown ([[wikilinks]] + IRI back-refs + Save as Draft Note) & Outline-to-Tree
 10. Named Snapshots capture/restore + Since-Last-Visit diff
 11. Canvas Embed (/api/canvas/{id}/embed & /browser/canvas/{id}/embed, strict CSP)
 12. Node VM runtime tests for canvas-formalize.js & canvas-frames.js
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.templating import Jinja2Templates
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.canvas.jsoncanvas import canvas_document_to_jsoncanvas, jsoncanvas_to_canvas_document
from app.canvas.rdf_sync import (
    SEMPKM_BRANCH_TO_TRAIL,
    SEMPKM_HAS_TRAIL,
    SEMPKM_TRAIL_STOP_TYPE,
    SEMPKM_TRAIL_TYPE,
    build_sync_trails_sparql,
)
from app.canvas.router import (
    api_router,
    get_canvas_icon_service,
    get_canvas_prefix_registry,
    get_canvas_service,
    get_optional_event_store,
    get_optional_validation_queue,
    router as canvas_router,
)
from app.canvas.schemas import CanvasDocument, CanvasNode
from app.canvas.service import (
    CanvasService,
    build_discourse_synthesis_document,
    classify_frame_overlap,
    detect_canvas_structures,
    detect_recurring_patterns,
    linearize_canvas_to_markdown,
    parse_outline_to_tree,
)
from app.db.base import Base
from app.db.session import get_db_session
from app.dependencies import (
    get_label_service,
    get_shapes_service,
    get_triplestore_client,
)
from app.events.store import EventResult
from app.services.icons import IconService
from app.services.prefixes import PrefixRegistry
from tests.test_stage2_canvas_frontend import DOM_HARNESS_JS, _run_node

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"

FORMALIZE_HARNESS_JS = (
    DOM_HARNESS_JS
    + r"""
require(path.join(jsDir, 'canvas/canvas-state.js'));
require(path.join(jsDir, 'canvas/canvas-edges.js'));
require(path.join(jsDir, 'canvas/canvas-nodes.js'));
require(path.join(jsDir, 'canvas/canvas-frames.js'));
require(path.join(jsDir, 'canvas/canvas-vocab.js'));
require(path.join(jsDir, 'canvas/canvas-lens.js'));
require(path.join(jsDir, 'canvas/canvas-formalize.js'));
"""
)


def _make_user(email: str = "formalize@example.com", role: str = "owner") -> User:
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

    committed_batches: list[list] = []
    mock_event_store = MagicMock()

    async def _mock_commit(operations, **kwargs):
        committed_batches.append(list(operations))
        return EventResult(
            event_iri=f"urn:sempkm:event:test-{len(committed_batches)}",
            timestamp="2026-12-11T20:00:00Z",
            affected_iris=[iri for op in operations for iri in op.affected_iris],
            sequence=len(committed_batches),
        )

    mock_event_store.commit = AsyncMock(side_effect=_mock_commit)

    mock_vq = MagicMock()
    mock_vq.enqueue = AsyncMock(return_value=None)

    app = FastAPI()
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.filters["asset_url"] = lambda name: f"/static/{name}"
    app.state.templates = templates
    app.state.triplestore_client = ts
    app.state.event_store = mock_event_store
    app.state.validation_queue = mock_vq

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

    async def _ov_event_store():
        return mock_event_store

    async def _ov_vq():
        return mock_vq

    app.dependency_overrides[get_current_user] = _ov_user
    app.dependency_overrides[get_db_session] = _ov_db
    app.dependency_overrides[get_canvas_service] = _ov_canvas_svc
    app.dependency_overrides[get_triplestore_client] = _ov_ts
    app.dependency_overrides[get_label_service] = _ov_labels
    app.dependency_overrides[get_shapes_service] = _ov_shapes
    app.dependency_overrides[get_canvas_icon_service] = _ov_icons
    app.dependency_overrides[get_canvas_prefix_registry] = _ov_prefixes
    app.dependency_overrides[get_optional_event_store] = _ov_event_store
    app.dependency_overrides[get_optional_validation_queue] = _ov_vq
    return app, ts, committed_batches


# ---------------------------------------------------------------------------
# 1. Schema, Route Ordering, Module Registration & JSON Canvas Round-Trip
# ---------------------------------------------------------------------------


def test_formalize_schema_and_v1_omission_invariants() -> None:
    """NG-4 fields validate cleanly while preserving v1 optional-key omission on RDF nodes."""
    v1_node = CanvasNode(id="urn:ex:note-1", title="Plain RDF", x=24, y=48)
    dumped = v1_node.model_dump(exclude_none=True)
    assert "tentativeFrameIds" not in dumped
    assert "extractedProperties" not in dumped
    assert "pinned" not in dumped
    assert "discourseRole" not in dumped

    doc = CanvasDocument(
        nodes=[dumped],
        edges=[],
        trails=[
            {
                "id": "trail_1",
                "title": "Synthesis Walkthrough",
                "stops": [
                    {
                        "id": "stop_1",
                        "targetNodeOrFrameId": "urn:ex:note-1",
                        "targetType": "node",
                        "viewport": {"x": 0, "y": 0, "zoom": 1},
                        "narration": "Start here",
                        "branchToTrailId": "trail_2",
                    }
                ],
            }
        ],
        focusQuestion="How does formalization stay incremental?",
    )
    CanvasService.validate_document(doc.model_dump(exclude_none=True))


def test_router_places_discourse_preset_before_wildcard_and_registers_module() -> None:
    """/presets/discourse precedes /{canvas_id}; build.js & canvas.js register canvas-formalize.js."""
    paths = [getattr(route, "path", "") for route in api_router.routes]
    preset_idx = paths.index("/api/canvas/presets/discourse")
    wildcard_idx = min(i for i, p in enumerate(paths) if p == "/api/canvas/{canvas_id}")
    assert preset_idx < wildcard_idx

    build_js = (REPO_ROOT / "frontend" / "build.js").read_text(encoding="utf-8")
    canvas_js = (REPO_ROOT / "frontend" / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
    assert "'canvas-formalize.js'" in build_js
    assert "'/js/canvas/canvas-formalize.js'" in canvas_js
    assert build_js.index("'canvas-formalize.js'") < build_js.index("'canvas-engine.js'")
    assert canvas_js.index("'/js/canvas/canvas-formalize.js'") < canvas_js.index("'/js/canvas/canvas-engine.js'")


def test_jsoncanvas_roundtrip_preserves_trails_and_extracted_properties() -> None:
    """trails, focusQuestion, extractedProperties, discourseRole & unknown keys round-trip cleanly."""
    original = {
        "nodes": [
            {
                "id": "draft_1",
                "storage": "ephemeral",
                "nodeType": "shape",
                "shape": "rounded",
                "title": "Claim A",
                "x": 48,
                "y": 96,
                "discourseRole": "claim",
                "extractedProperties": [
                    {
                        "path": "urn:sempkm:model:basic-pkm:status",
                        "label": "Status",
                        "value": "Drafting",
                        "datatype": "xsd:string",
                        "extractedFromText": "Drafting",
                    }
                ],
                "xCustom": "keep",
            }
        ],
        "edges": [],
        "trails": [
            {
                "id": "t1",
                "title": "Demo Trail",
                "stops": [{"id": "s1", "targetNodeOrFrameId": "draft_1", "narration": "Intro"}],
            }
        ],
        "focusQuestion": "Core synthesis question?",
        "xTopExt": 123,
    }
    jc = canvas_document_to_jsoncanvas(original, name="NG-4 Board")
    restored, stats = jsoncanvas_to_canvas_document(jc)
    assert stats["node_count"] == 1
    assert restored["xTopExt"] == 123
    assert restored["focusQuestion"] == "Core synthesis question?"
    assert restored["trails"][0]["id"] == "t1"
    assert restored["nodes"][0]["discourseRole"] == "claim"
    assert restored["nodes"][0]["extractedProperties"][0]["value"] == "Drafting"
    assert restored["nodes"][0]["xCustom"] == "keep"


# ---------------------------------------------------------------------------
# 2. Pure Geometry, Discourse, Linearize & Outline Helpers
# ---------------------------------------------------------------------------


def test_structure_lens_and_tentative_overlap_helpers() -> None:
    """detect_canvas_structures finds vertical stacks and clusters; classify_frame_overlap detects border straddling."""
    doc = {
        "nodes": [
            {"id": "n1", "x": 48, "y": 48, "width": 260, "height": 140, "title": "Item 1"},
            {"id": "n2", "x": 48, "y": 216, "width": 260, "height": 140, "title": "Item 2"},
            {"id": "n3", "x": 48, "y": 384, "width": 260, "height": 140, "title": "Item 3"},
            {"id": "c1", "x": 600, "y": 96, "width": 260, "height": 140, "title": "Cluster A"},
            {"id": "c2", "x": 912, "y": 120, "width": 260, "height": 140, "title": "Cluster B"},
        ],
        "edges": [],
    }
    cands = detect_canvas_structures(doc)
    kinds = {c["kind"] for c in cands}
    assert "vertical_stack" in kinds
    assert "proximity_cluster" in kinds

    frame = {"id": "f1", "mode": "push", "x": 100, "y": 100, "width": 500, "height": 400}
    inside_node = {"id": "in1", "x": 140, "y": 140, "width": 260, "height": 140}
    border_node = {"id": "bd1", "x": 20, "y": 140, "width": 260, "height": 140}
    outside_node = {"id": "out1", "x": 800, "y": 800, "width": 260, "height": 140}
    assert classify_frame_overlap(inside_node, frame) == "inside"
    assert classify_frame_overlap(border_node, frame) == "tentative"
    assert classify_frame_overlap(outside_node, frame) == "outside"


def test_discourse_pack_patterns_linearize_and_outline_to_tree() -> None:
    """Discourse starter, recurring pattern detection, Markdown linearize, and outline-to-tree all work cleanly."""
    doc = build_discourse_synthesis_document("How should we formalize spatial clusters?")
    assert any(n.get("pinned") and n.get("discourseRole") == "focus-question" for n in doc["nodes"])
    assert any(f.get("title") == "Parking Lot" for f in doc["frames"])
    pack = doc["metadata"]["discoursePack"]
    assert {p["role"] for p in pack["protoShapes"]} == {"question", "claim", "evidence", "source"}
    assert {a["id"] for a in pack["arrowPresets"]} == {"supports", "opposes", "informs"}

    # Repeated Claim + 2 Evidence pattern detection
    pattern_doc = {
        "nodes": [
            {"id": "c1", "discourseRole": "claim", "shape": "rounded", "x": 100, "y": 100},
            {"id": "e1", "discourseRole": "evidence", "shape": "rectangle", "x": 100, "y": 280},
            {"id": "e2", "discourseRole": "evidence", "shape": "rectangle", "x": 400, "y": 280},
            {"id": "c2", "discourseRole": "claim", "shape": "rounded", "x": 800, "y": 100},
            {"id": "e3", "discourseRole": "evidence", "shape": "rectangle", "x": 800, "y": 280},
            {"id": "e4", "discourseRole": "evidence", "shape": "rectangle", "x": 1100, "y": 280},
        ],
        "edges": [
            {"id": "ed1", "source": "e1", "target": "c1", "label": "supports"},
            {"id": "ed2", "source": "e2", "target": "c1", "label": "supports"},
            {"id": "ed3", "source": "e3", "target": "c2", "label": "supports"},
            {"id": "ed4", "source": "e4", "target": "c2", "label": "supports"},
        ],
    }
    patterns = detect_recurring_patterns(pattern_doc)
    assert len(patterns) == 1
    assert patterns[0]["occurrences"] == 2

    # Outline-to-Tree
    outline = "- Root Topic\n  - Subtopic A\n    - Detail 1\n  - Subtopic B"
    tree = parse_outline_to_tree(outline, origin_x=96, origin_y=96, edge_kind="annotation")
    assert len(tree["nodes"]) == 4
    assert len(tree["edges"]) == 3
    assert all(e["edgeKind"] == "annotation" for e in tree["edges"])
    assert len(tree["rootIds"]) == 1

    # Linearize
    lin_doc = {
        "nodes": [
            {"id": "urn:ex:n1", "uri": "urn:ex:n1", "title": "Alpha Note", "markdown": "Body A", "x": 48, "y": 48},
            {"id": "d1", "storage": "ephemeral", "title": "Draft Idea", "markdown": "Body B", "x": 48, "y": 240},
        ],
        "edges": [],
        "trails": [
            {
                "id": "t_walk",
                "title": "Alpha Trail",
                "stops": [
                    {"id": "s1", "targetNodeOrFrameId": "urn:ex:n1", "narration": "First stop"},
                    {"id": "s2", "targetNodeOrFrameId": "d1", "narration": "Second stop"},
                ],
            }
        ],
    }
    lin = linearize_canvas_to_markdown(lin_doc, source_type="trail", trail_id="t_walk")
    assert "# Alpha Trail" in lin["markdown"]
    assert "[[Alpha Note]]" in lin["markdown"]
    assert "[[urn:" not in lin["markdown"]
    assert "> First stop" in lin["markdown"]
    assert len(lin["backReferences"]) == 2


# ---------------------------------------------------------------------------
# 3. Backend API Endpoints & Atomic EventStore Integration Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_backend_formalize_trails_snapshots_and_embed_endpoints() -> None:
    """End-to-end FastAPI tests for all NG-4 routes, RDF sync, atomic EventStore batches, and CSP embed."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    user = _make_user()
    svc = CanvasService()
    async with session_factory() as db:
        db.add(user)
        await db.commit()
        app, ts, committed_batches = await _make_test_app(user, db, svc)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Discourse Pack preset
            p_resp = await client.post(
                "/api/canvas/presets/discourse",
                json={"name": "Climate Synthesis", "focusQuestion": "What drives adoption?"},
            )
            assert p_resp.status_code == 200
            p_data = p_resp.json()
            sid = p_data["session_id"]
            assert any(n.get("pinned") for n in p_data["document"]["nodes"])
            assert ts.update.await_count >= 1

            # 2. Structure Lens (read-only: zero EventStore commits)
            struct_doc = {
                "nodes": [
                    {"id": "urn:ex:a", "uri": "urn:ex:a", "title": "A", "x": 48, "y": 48},
                    {"id": "urn:ex:b", "uri": "urn:ex:b", "title": "B", "x": 48, "y": 216},
                    {"id": "urn:ex:c", "uri": "urn:ex:c", "title": "C", "x": 48, "y": 384},
                    {"id": "draft_1", "storage": "ephemeral", "title": "Draft One", "markdown": "Deadline: 2026-12-31", "x": 480, "y": 48},
                    {"id": "draft_2", "storage": "ephemeral", "title": "Draft Two", "markdown": "Second note", "x": 480, "y": 240},
                ],
                "edges": [
                    {"id": "ann_1", "source": "urn:ex:a", "target": "urn:ex:b", "edgeKind": "annotation", "label": "supports"}
                ],
                "frames": [
                    {"id": "f_push", "title": "In Progress", "mode": "push", "x": 400, "y": 20, "width": 360, "height": 300,
                     "assertConfig": {"property": "urn:sempkm:model:basic-pkm:status", "value": "In Progress"}}
                ],
            }
            await client.put(f"/api/canvas/{sid}", json={"document": struct_doc})
            commits_before = len(committed_batches)

            sl_resp = await client.post(f"/api/canvas/{sid}/structure-lens", json={"document": struct_doc})
            assert sl_resp.status_code == 200
            sl_json = sl_resp.json()
            assert len(sl_json["candidates"]) >= 1
            assert len(committed_batches) == commits_before  # zero writes until accepted!

            cand = sl_json["candidates"][0]
            acc_resp = await client.post(
                f"/api/canvas/{sid}/structure-lens/accept",
                json={
                    "candidateId": cand["id"],
                    "action": "all",
                    "nodeIds": cand["nodeIds"],
                    "bounds": cand["bounds"],
                    "frameTitle": "Ordered Stack",
                    "edges": cand["proposedEdges"],
                    "document": struct_doc,
                },
            )
            assert acc_resp.status_code == 200
            acc_json = acc_resp.json()
            assert acc_json["frame"]["title"] == "Ordered Stack"
            assert acc_json["event_iri"] is not None
            assert len(committed_batches) == commits_before + 1  # single atomic EventStore batch

            # 3. Extract Property (keeps card ephemeral, no promotion)
            ep_resp = await client.post(
                f"/api/canvas/{sid}/extract-property",
                json={
                    "nodeId": "draft_1",
                    "selectedText": "2026-12-31",
                    "propertyPath": "http://purl.org/dc/terms/date",
                    "propertyLabel": "Date",
                    "datatype": "xsd:date",
                },
            )
            assert ep_resp.status_code == 200
            ep_json = ep_resp.json()
            assert ep_json["promoted"] is False
            assert ep_json["chip"]["value"] == "2026-12-31"

            # 4. Assert-vs-Graph Diff (GET + POST)
            gd_resp = await client.get(f"/api/canvas/{sid}/graph-diff")
            assert gd_resp.status_code == 200
            gd_json = gd_resp.json()
            kinds = {it["diffKind"] for it in gd_json["items"]}
            assert "unpromoted_node" in kinds
            assert "untyped_edge" in kinds

            # 5. Batch Promote (single atomic EventStore commit for multiple drafts)
            commits_before_bp = len(committed_batches)
            bp_resp = await client.post(
                f"/api/canvas/{sid}/batch-promote",
                json={
                    "nodeIds": ["draft_1", "draft_2"],
                    "typeIri": "urn:sempkm:model:basic-pkm:Note",
                    "defaultProperties": {"urn:sempkm:model:basic-pkm:status": "Active"},
                    "document": struct_doc,
                },
            )
            assert bp_resp.status_code == 200
            bp_json = bp_resp.json()
            assert bp_json["count"] == 2
            assert bp_json["event_iri"] is not None
            assert len(committed_batches) == commits_before_bp + 1

            # 6. Named RDF Trails CRUD + RDF sync
            ts.update.reset_mock()
            tr_create = await client.post(
                f"/api/canvas/{sid}/trails",
                json={
                    "id": "trail_main",
                    "title": "Main Walkthrough",
                    "stops": [
                        {
                            "id": "s1",
                            "targetNodeOrFrameId": "urn:ex:a",
                            "targetType": "node",
                            "viewport": {"x": 10, "y": 20, "zoom": 1.1},
                            "narration": "Start at A",
                            "branchToTrailId": "trail_branch",
                        }
                    ],
                },
            )
            assert tr_create.status_code == 200
            tr_data = tr_create.json()
            assert tr_data["rdfSynced"] is True
            assert len(tr_data["trails"]) == 1
            trail_sparql = build_sync_trails_sparql(sid, {"trails": tr_data["trails"]}, user_id=user.id)
            assert SEMPKM_TRAIL_TYPE in trail_sparql
            assert SEMPKM_TRAIL_STOP_TYPE in trail_sparql
            assert SEMPKM_HAS_TRAIL in trail_sparql
            assert SEMPKM_BRANCH_TO_TRAIL in trail_sparql

            tr_patch = await client.patch(
                f"/api/canvas/{sid}/trails/trail_main",
                json={"title": "Updated Walkthrough"},
            )
            assert tr_patch.status_code == 200
            assert tr_patch.json()["trail"]["title"] == "Updated Walkthrough"

            tr_list = await client.get(f"/api/canvas/{sid}/trails")
            assert tr_list.status_code == 200
            assert len(tr_list.json()["trails"]) == 1

            # 7. Linearize (including saveAsDraftNote=True) & Outline-to-Tree
            lin_resp = await client.post(
                f"/api/canvas/{sid}/linearize",
                json={"sourceType": "trail", "trailId": "trail_main", "saveAsDraftNote": True},
            )
            assert lin_resp.status_code == 200
            lin_json = lin_resp.json()
            assert "# Updated Walkthrough" in lin_json["markdown"]
            assert lin_json["savedNoteIri"] is not None
            assert lin_json["event_iri"] is not None

            ot_resp = await client.post(
                f"/api/canvas/{sid}/outline-to-tree",
                json={"markdown": "- Hub\n  - Branch 1\n  - Branch 2"},
            )
            assert ot_resp.status_code == 200
            assert len(ot_resp.json()["nodes"]) == 3
            assert len(ot_resp.json()["edges"]) == 2

            # 8. Named Snapshots + Restore + Since-Last-Visit Diff
            vis_resp = await client.post(f"/api/canvas/{sid}/visit")
            assert vis_resp.status_code == 200

            snap_resp = await client.post(
                f"/api/canvas/{sid}/snapshots",
                json={"name": "v1 Milestone"},
            )
            assert snap_resp.status_code == 200
            snap_id = snap_resp.json()["snapshot"]["id"]

            # Mutate document after visit
            mutated_doc = json.loads(json.dumps(struct_doc))
            mutated_doc["nodes"][0]["x"] = 240  # moved urn:ex:a
            mutated_doc["nodes"].append({"id": "new_card", "storage": "ephemeral", "title": "New Card", "x": 900, "y": 900})
            await client.put(f"/api/canvas/{sid}", json={"document": mutated_doc})

            slv_resp = await client.get(f"/api/canvas/{sid}/since-last-visit")
            assert slv_resp.status_code == 200
            slv_json = slv_resp.json()
            assert slv_json["hasBaseline"] is True
            assert "new_card" in slv_json["addedNodeIds"]
            assert any(m["id"] == "urn:ex:a" for m in slv_json["movedNodes"])

            rest_get = await client.get(f"/api/canvas/{sid}/snapshots/{snap_id}/restore")
            assert rest_get.status_code == 200
            rest_post = await client.post(f"/api/canvas/{sid}/snapshots/{snap_id}/restore")
            assert rest_post.status_code == 200
            assert rest_post.json()["previous_document"] is not None
            assert all(n["id"] != "new_card" for n in rest_post.json()["document"]["nodes"])

            # Delete trail
            tr_del = await client.delete(f"/api/canvas/{sid}/trails/trail_main")
            assert tr_del.status_code == 200
            assert tr_del.json()["trails"] == []

            # 9. Canvas Embed (/api/canvas/{id}/embed & /browser/canvas/{id}/embed)
            emb_api = await client.get(f"/api/canvas/{sid}/embed?node=urn:ex:a")
            assert emb_api.status_code == 200
            assert "canvas-embed-shell" in emb_api.text
            assert 'data-embed-mode="readonly"' in emb_api.text
            assert 'data-focus-node="urn:ex:a"' in emb_api.text
            assert "onclick=" not in emb_api.text.lower()

            emb_browser = await client.get(f"/browser/canvas/{sid}/embed?interactive=true&frame=f_push")
            assert emb_browser.status_code == 200
            assert 'data-embed-mode="interactive"' in emb_browser.text
            assert 'data-focus-frame="f_push"' in emb_browser.text


# ---------------------------------------------------------------------------
# 4. Node VM Frontend Runtime Tests
# ---------------------------------------------------------------------------


def test_frontend_formalize_trails_tentative_and_patterns() -> None:
    """Verify NG-4 JS modules: Structure Lens, Tentative overlap, Trail Player, Badges, Outline & Deep Link."""
    script = FORMALIZE_HARNESS_JS + r"""
(async () => {
const stateMod = global.window.__SemPKMCanvasModules.state;
const nodesMod = global.window.__SemPKMCanvasModules.nodes;
const edgesMod = global.window.__SemPKMCanvasModules.edges;
const framesMod = global.window.__SemPKMCanvasModules.frames;
const formalize = global.window.SemPKMCanvasFormalize;

const state = stateMod.createState('ng4-test', 'ng4-test');
state.hostEl = document.createElement('div');
state.viewport = document.createElement('div');
state.framesLayer = document.createElement('div');
state.layer = document.createElement('div');
state.mounted = true;

const ctx = {
  commitMutation: (msg) => {
    stateMod.pushHistory(state);
    framesMod.syncTentativeMembership(state);
    nodesMod.renderAll(state, { state: stateMod, nodes: nodesMod, edges: edgesMod }, {});
    framesMod.renderFrames(state, state.framesLayer, {});
    formalize.renderStructureOverlay(state, ctx);
    formalize.renderTrailPlayerBar(state, ctx);
  },
  render: () => {
    framesMod.syncTentativeMembership(state);
    nodesMod.renderAll(state, { state: stateMod, nodes: nodesMod, edges: edgesMod }, {});
    framesMod.renderFrames(state, state.framesLayer, {});
    formalize.renderStructureOverlay(state, ctx);
    formalize.renderTrailPlayerBar(state, ctx);
  },
  selectNode: (id) => { state.selectedNodeId = id; },
  getViewportCenterWorld: () => ({ x: 400, y: 300 }),
};

// 1. Tentative border overlap on Drop-to-Assert frame
state.frames = [
  { id: 'f_push', title: 'Done Frame', mode: 'push', x: 500, y: 100, width: 480, height: 320,
    assertConfig: { property: 'urn:bpkm:status', value: 'Done' } }
];
state.nodes = [
  { id: 'n1', storage: 'ephemeral', title: 'Border Card', x: 380, y: 140, width: 260, height: 140 },
  { id: 'n2', storage: 'ephemeral', title: 'Stack 2', x: 380, y: 300, width: 260, height: 140 },
  { id: 'n3', storage: 'ephemeral', title: 'Stack 3', x: 380, y: 460, width: 260, height: 140 },
];
stateMod.resetHistory(state);
ctx.render();

assert.deepStrictEqual(state.nodes[0].tentativeFrameIds, ['f_push']);
const el1 = state.nodeElements.get('n1');
assert.ok(el1.classList.contains('is-tentative-candidate'));
assert.ok(el1.innerHTML.includes('Tentative Border Candidate'));

// 2. Structure Lens overlay & accept
global.fetch = async (url) => {
  if (String(url).endsWith('/structure-lens')) {
    return {
      ok: true,
      json: async () => ({
        candidates: formalize.detectStructuresLocal(state),
      }),
    };
  }
  return { ok: false, status: 503, json: async () => ({}) };
};
await formalize.toggleStructureLens(state, true, ctx);
assert.ok(state.structureLensActive === true);
assert.ok(state.structureCandidates.length >= 1);
const structEl = state.viewport.querySelector('.spatial-structure-candidate');
assert.ok(structEl !== null);

await formalize.acceptStructureCandidate(state, state.structureCandidates[0].id, 'all', ctx);
assert.ok(state.frames.length >= 2);
assert.ok(state.edges.length >= 2);

// 3. Extract Property chip onto ephemeral draft without promoting
const chip = await formalize.extractPropertyToChip(state, {
  nodeId: 'n1',
  selectedText: '2026-12-31',
  propertyPath: 'http://purl.org/dc/terms/date',
  propertyLabel: 'Date',
  datatype: 'xsd:date',
}, ctx);
assert.strictEqual(chip.value, '2026-12-31');
assert.strictEqual(state.nodes[0].storage, 'ephemeral');
assert.ok(state.nodeElements.get('n1').innerHTML.includes('2026-12-31'));

// 4. Narrative Trails + Presentation Player + Branching + Per-Card Trail Badges
state.trails = [
  {
    id: 'tr_1',
    title: 'Main Trail',
    stops: [
      { id: 's1', targetNodeOrFrameId: 'n1', targetType: 'node', viewport: { x: 0, y: 0, zoom: 1 }, narration: 'First stop', branchToTrailId: 'tr_2' },
      { id: 's2', targetNodeOrFrameId: 'n2', targetType: 'node', viewport: { x: 0, y: 0, zoom: 1 }, narration: 'Second stop' },
    ],
  },
  {
    id: 'tr_2',
    title: 'Side Branch',
    stops: [
      { id: 's3', targetNodeOrFrameId: 'n3', targetType: 'node', viewport: { x: 0, y: 0, zoom: 1 }, narration: 'Branched!' },
    ],
  },
];
ctx.render();
assert.ok(state.nodeElements.get('n1').innerHTML.includes('Main Trail #1'));
assert.ok(formalize.playTrail(state, 'tr_1', 0, ctx));
const player = state.viewport.querySelector('.spatial-trail-player');
assert.ok(player && player.innerHTML.includes('First stop'));
assert.ok(player.innerHTML.includes('spatial-trail-branch-btn'));
formalize.stepTrail(state, 1, ctx);
assert.ok(state.viewport.querySelector('.spatial-trail-player').innerHTML.includes('Second stop'));
formalize.stopTrailPlayer(state, ctx);
assert.strictEqual(state.viewport.querySelector('.spatial-trail-player'), null);

// 5. Deep Link focus
assert.ok(formalize.focusDeepLinkTarget(state, { nodeId: 'n3' }, ctx));
assert.strictEqual(state.selectedNodeId, 'n3');
assert.ok(state.nodeElements.get('n3').classList.contains('is-deep-link-focus'));

// 6. Outline-to-Tree local fallback & Stamp Recurring Pattern
const treeRes = await formalize.importOutlineToTree(state, '- Root\n  - Child A\n  - Child B', {}, ctx);
assert.strictEqual(treeRes.nodes.length, 3);
assert.strictEqual(treeRes.edges.length, 2);

const stamped = formalize.stampPattern(state, {
  name: 'Claim + Evidence',
  nodes: [
    { ref: 'hub', title: 'New Claim', dx: 0, dy: 0, shape: 'rounded', discourseRole: 'claim' },
    { ref: 's1', title: 'Evidence 1', dx: 0, dy: 168, shape: 'rectangle', discourseRole: 'evidence' },
  ],
  edges: [{ sourceRef: 's1', targetRef: 'hub', label: 'supports' }],
}, { x: 960, y: 960 }, ctx);
assert.strictEqual(stamped.length, 2);

console.log(JSON.stringify({ ok: true }));
})().catch(e => { console.error(e); process.exit(1); });
"""
    res = _run_node(script)
    assert res == {"ok": True}
