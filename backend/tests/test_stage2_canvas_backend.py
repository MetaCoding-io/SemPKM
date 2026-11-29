"""Stage 2 Track 2A tests: Spatial Canvas M-C1 Backend Enrichments & CANVASES Explorer.

Covers:
1. Semantic node metadata enrichment (typeIri, typeLabel, typeIcon, typeColor) on
   GET /api/canvas/subgraph, POST /api/canvas/nodes-meta, and GET /api/canvas/properties.
2. Edge provenance flags (inferred, mirrored) on GET /api/canvas/subgraph and
   POST /api/canvas/batch-edges with asserted > inferred > mirrored deduplication.
3. Session rename (PATCH /api/canvas/sessions/{session_id}) + route ordering before /{canvas_id}.
4. Additive M-C1 document schema round-trip (marginNotes, showProperties, storage, frames,
   revision) and strict v1 backward compatibility (omitted optional fields stay omitted).
5. GET /browser/canvas?session_id=... multi-tab context passing.
6. GET /browser/canvas/explorer rendering (sorted by updated_at desc, node count badge,
   Lucide icons without inline styles, openCanvasTab wiring, rename/delete/new controls).
"""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from jinja2_fragments.fastapi import Jinja2Blocks
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.auth.dependencies import get_current_user
from app.auth.models import User, UserSetting
from app.browser.pages import pages_router
from app.canvas.router import (
    RDF_TYPE,
    enrich_node_with_type_meta,
    get_canvas_icon_service,
    get_canvas_service,
    router as canvas_router,
)
from app.canvas.schemas import CanvasDocument, CanvasNode
from app.canvas.service import CanvasService
from app.db.base import Base
from app.db.session import get_db_session
from app.dependencies import (
    get_label_service,
    get_shapes_service,
    get_triplestore_client,
    get_view_spec_service,
)
from app.services.icons import IconService

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"


def _make_user(role: str = "owner") -> User:
    return User(
        id=uuid.uuid4(),
        email="canvas-stage2@example.com",
        role=role,
    )


def _make_icon_service(custom_icons: dict[str, dict] | None = None) -> IconService:
    svc = IconService(models_dir=None)
    svc.set_user_type_icons(
        custom_icons
        or {
            "urn:sempkm:model:basic-pkm:Note": {
                "icon": "file-text",
                "color": "#0d9488",
            },
            "urn:sempkm:model:basic-pkm:Project": {
                "icon": "folder-kanban",
                "color": "#2563eb",
            },
            "urn:sempkm:model:basic-pkm:ActionItem": {
                "icon": "check-square",
                "color": "#d97706",
            },
        }
    )
    return svc


@pytest.fixture
async def db_session():
    """Provide an isolated in-memory SQLite AsyncSession with auth/user_settings tables."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        yield session
    await engine.dispose()


def _build_test_app(
    *,
    user: User,
    db_session: AsyncSession | None = None,
    triplestore_client=None,
    view_spec_service=None,
    label_service=None,
    shapes_service=None,
    icon_service: IconService | None = None,
) -> FastAPI:
    app = FastAPI()
    templates = Jinja2Blocks(directory=TEMPLATES_DIR)
    app.state.templates = templates

    app.include_router(canvas_router)
    app.include_router(pages_router, prefix="/browser")

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_canvas_icon_service] = lambda: (
        icon_service or _make_icon_service()
    )
    app.dependency_overrides[get_canvas_service] = lambda: CanvasService()

    if db_session is not None:
        async def _override_db():
            yield db_session

        app.dependency_overrides[get_db_session] = _override_db

    if triplestore_client is not None:
        app.dependency_overrides[get_triplestore_client] = lambda: triplestore_client
    if view_spec_service is not None:
        app.dependency_overrides[get_view_spec_service] = lambda: view_spec_service
    if label_service is not None:
        app.dependency_overrides[get_label_service] = lambda: label_service
    if shapes_service is not None:
        app.dependency_overrides[get_shapes_service] = lambda: shapes_service

    return app


# ---------------------------------------------------------------------------
# 1. Node Metadata Enrichment (subgraph, nodes-meta, properties)
# ---------------------------------------------------------------------------


class TestNodeMetadataEnrichment:
    @pytest.mark.asyncio
    async def test_subgraph_enriches_nodes_and_preserves_legacy_fields(self):
        user = _make_user()
        note_iri = "urn:sempkm:obj:note-1"
        proj_iri = "urn:sempkm:obj:proj-1"
        untyped_iri = "urn:sempkm:obj:raw-1"
        note_type = "urn:sempkm:model:basic-pkm:Note"
        proj_type = "urn:sempkm:model:basic-pkm:Project"

        view_spec_svc = AsyncMock()
        view_spec_svc.expand_neighbors = AsyncMock(
            return_value={
                "nodes": [
                    {
                        "id": note_iri,
                        "label": "Architecture Note",
                        "type": note_type,
                        "type_label": "Note Shape",
                        "properties": {"status": "Active"},
                    },
                    {
                        "id": proj_iri,
                        "label": "Spatial Canvas",
                        "type": proj_type,
                        "type_label": "bpkm:Project",
                        "properties": {},
                    },
                    {
                        "id": untyped_iri,
                        "label": "Loose Resource",
                        "type": "",
                        "type_label": "",
                        "properties": {},
                    },
                ],
                "edges": [
                    {
                        "source": note_iri,
                        "target": proj_iri,
                        "predicate": "urn:sempkm:model:basic-pkm:project",
                        "predicate_label": "project",
                        "inferred": False,
                        "mirrored": False,
                    },
                    {
                        "source": proj_iri,
                        "target": note_iri,
                        "predicate": "urn:sempkm:model:basic-pkm:hasNote",
                        "predicate_label": "hasNote",
                        "inferred": True,
                        "mirrored": False,
                    },
                    {
                        "source": note_iri,
                        "target": untyped_iri,
                        "predicate": "http://purl.org/dc/terms/references",
                        "predicate_label": "references",
                        "inferred": False,
                        "mirrored": True,
                    },
                ],
                "type_colors": {},
            }
        )

        label_svc = AsyncMock()
        label_svc.resolve_batch = AsyncMock(
            return_value={
                note_type: "Note Shape",  # Leaked SHACL suffix must be stripped
                proj_type: "bpkm:Project",  # Raw QName must be humanized
            }
        )

        app = _build_test_app(
            user=user,
            view_spec_service=view_spec_svc,
            label_service=label_svc,
        )

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.get(
                "/api/canvas/subgraph",
                params={"root_uri": note_iri, "depth": 1},
            )

        assert resp.status_code == 200
        data = resp.json()
        assert data["root_uri"] == note_iri
        assert data["depth"] == 1

        nodes_by_id = {n["id"]: n for n in data["nodes"]}
        # Typed note: Shape suffix stripped, icon + color from IconService, legacy fields preserved
        n_note = nodes_by_id[note_iri]
        assert n_note["label"] == "Architecture Note"
        assert n_note["type"] == note_type
        assert n_note["type_label"] == "Note"
        assert n_note["properties"] == {"status": "Active"}
        assert n_note["typeIri"] == note_type
        assert n_note["typeLabel"] == "Note"
        assert n_note["typeIcon"] == "file-text"
        assert n_note["typeColor"] == "#0d9488"

        # Typed project: QName humanized (no colon), icon + color populated
        n_proj = nodes_by_id[proj_iri]
        assert n_proj["typeIri"] == proj_type
        assert n_proj["typeLabel"] == "Project"
        assert ":" not in n_proj["typeLabel"]
        assert n_proj["typeIcon"] == "folder-kanban"
        assert n_proj["typeColor"] == "#2563eb"

        # Untyped resource: semantic fields are cleanly None
        n_raw = nodes_by_id[untyped_iri]
        assert n_raw["typeIri"] is None
        assert n_raw["typeLabel"] is None
        assert n_raw["typeIcon"] is None
        assert n_raw["typeColor"] is None

        # Edge provenance flags preserved
        edges_by_pred = {e["predicate"]: e for e in data["edges"]}
        assert edges_by_pred["urn:sempkm:model:basic-pkm:project"]["inferred"] is False
        assert edges_by_pred["urn:sempkm:model:basic-pkm:project"]["mirrored"] is False
        assert edges_by_pred["urn:sempkm:model:basic-pkm:hasNote"]["inferred"] is True
        assert edges_by_pred["urn:sempkm:model:basic-pkm:hasNote"]["mirrored"] is False
        assert edges_by_pred["http://purl.org/dc/terms/references"]["inferred"] is False
        assert edges_by_pred["http://purl.org/dc/terms/references"]["mirrored"] is True

    @pytest.mark.asyncio
    async def test_nodes_meta_batch_hydration_and_type_precedence(self):
        user = _make_user()
        note_iri = "urn:sempkm:obj:note-1"
        action_iri = "urn:sempkm:obj:action-1"
        untyped_iri = "urn:sempkm:obj:untyped-1"
        note_type = "urn:sempkm:model:basic-pkm:Note"
        action_type = "urn:sempkm:model:basic-pkm:ActionItem"

        client = AsyncMock()
        client.query = AsyncMock(
            return_value={
                "results": {
                    "bindings": [
                        # Generic owl:NamedIndividual should lose to concrete bpkm:Note
                        {
                            "s": {"type": "uri", "value": note_iri},
                            "type": {
                                "type": "uri",
                                "value": "http://www.w3.org/2002/07/owl#NamedIndividual",
                            },
                            "src": {"type": "literal", "value": "current"},
                        },
                        {
                            "s": {"type": "uri", "value": note_iri},
                            "type": {"type": "uri", "value": note_type},
                            "src": {"type": "literal", "value": "current"},
                        },
                        # Inferred type used when no current-graph type exists
                        {
                            "s": {"type": "uri", "value": action_iri},
                            "type": {"type": "uri", "value": action_type},
                            "src": {"type": "literal", "value": "inferred"},
                        },
                    ]
                }
            }
        )

        label_svc = AsyncMock()
        label_svc.resolve_batch = AsyncMock(
            return_value={
                note_type: "Note",
                action_type: "Action Item",
            }
        )

        app = _build_test_app(
            user=user,
            triplestore_client=client,
            label_service=label_svc,
        )

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.post(
                "/api/canvas/nodes-meta",
                json={"iris": [note_iri, action_iri, untyped_iri, "not-a-valid-iri"]},
            )

        assert resp.status_code == 200
        nodes = resp.json()["nodes"]
        assert "not-a-valid-iri" not in nodes
        assert nodes[note_iri] == {
            "iri": note_iri,
            "typeIri": note_type,
            "typeLabel": "Note",
            "typeIcon": "file-text",
            "typeColor": "#0d9488",
        }
        assert nodes[action_iri] == {
            "iri": action_iri,
            "typeIri": action_type,
            "typeLabel": "Action Item",
            "typeIcon": "check-square",
            "typeColor": "#d97706",
        }
        assert nodes[untyped_iri] == {
            "iri": untyped_iri,
            "typeIri": None,
            "typeLabel": None,
            "typeIcon": None,
            "typeColor": None,
        }

    @pytest.mark.asyncio
    async def test_nodes_meta_empty_iris_returns_empty_map(self):
        user = _make_user()
        client = AsyncMock()
        label_svc = AsyncMock()
        app = _build_test_app(
            user=user,
            triplestore_client=client,
            label_service=label_svc,
        )

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.post("/api/canvas/nodes-meta", json={"iris": []})

        assert resp.status_code == 200
        assert resp.json() == {"nodes": {}}
        client.query.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_properties_endpoint_cleans_shape_suffix_and_adds_icon_meta(self):
        user = _make_user()
        obj_iri = "urn:sempkm:obj:note-99"
        note_type = "urn:sempkm:model:basic-pkm:Note"

        client = AsyncMock()
        client.query = AsyncMock(
            side_effect=[
                {
                    "results": {
                        "bindings": [
                            {
                                "p": {"type": "uri", "value": RDF_TYPE},
                                "o": {"type": "uri", "value": note_type},
                            },
                            {
                                "p": {
                                    "type": "uri",
                                    "value": "http://purl.org/dc/terms/title",
                                },
                                "o": {"type": "literal", "value": "My Note"},
                            },
                        ]
                    }
                },
                {"results": {"bindings": []}},
            ]
        )
        shapes_svc = AsyncMock()
        shapes_svc.get_form_for_type = AsyncMock(return_value=None)
        label_svc = AsyncMock()
        label_svc.resolve_batch = AsyncMock(return_value={note_type: "Note Shape"})

        app = _build_test_app(
            user=user,
            triplestore_client=client,
            shapes_service=shapes_svc,
            label_service=label_svc,
        )

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.get("/api/canvas/properties", params={"iri": obj_iri})

        assert resp.status_code == 200
        data = resp.json()
        assert data["type_label"] == "Note"
        assert data["type_iri"] == note_type
        assert data["type_icon"] == "file-text"
        assert data["type_color"] == "#0d9488"
        assert len(data["properties"]) == 1
        assert data["properties"][0]["name"] == "title"

    def test_enrich_node_helper_humanizes_camel_case_fallback(self):
        icon_svc = _make_icon_service()
        enriched = enrich_node_with_type_meta(
            {"id": "urn:x:1", "label": "Item", "type": "urn:sempkm:model:basic-pkm:ActionItem"},
            type_labels={},
            icon_service=icon_svc,
        )
        assert enriched["typeLabel"] == "Action Item"
        assert enriched["typeIcon"] == "check-square"
        assert enriched["typeColor"] == "#d97706"


# ---------------------------------------------------------------------------
# 2. Batch Edges Provenance (inferred / mirrored / asserted dedup)
# ---------------------------------------------------------------------------


class TestBatchEdgesProvenance:
    @pytest.mark.asyncio
    async def test_batch_edges_flags_inferred_mirrored_and_asserted_precedence(self):
        user = _make_user()
        a = "urn:sempkm:obj:a"
        b = "urn:sempkm:obj:b"
        c = "urn:sempkm:obj:c"

        client = AsyncMock()
        client.query = AsyncMock(
            return_value={
                "results": {
                    "bindings": [
                        # Edge A -> B appears in BOTH current and inferred => asserted wins!
                        {
                            "s": {"type": "uri", "value": a},
                            "p": {"type": "uri", "value": "http://example.org/rel/asserted"},
                            "o": {"type": "uri", "value": b},
                            "plabel": {"type": "literal", "value": "Asserted Link"},
                            "graph_src": {"type": "literal", "value": "inferred"},
                        },
                        {
                            "s": {"type": "uri", "value": a},
                            "p": {"type": "uri", "value": "http://example.org/rel/asserted"},
                            "o": {"type": "uri", "value": b},
                            "plabel": {"type": "literal", "value": "Asserted Link"},
                            "graph_src": {"type": "literal", "value": "current"},
                        },
                        # Edge B -> A appears ONLY in inferred => inferred=True, mirrored=False
                        {
                            "s": {"type": "uri", "value": b},
                            "p": {"type": "uri", "value": "http://example.org/rel/inverseOf"},
                            "o": {"type": "uri", "value": a},
                            "graph_src": {"type": "literal", "value": "inferred"},
                        },
                        # Edge B -> C appears ONLY in mirrored => inferred=False, mirrored=True
                        {
                            "s": {"type": "uri", "value": b},
                            "p": {"type": "uri", "value": "http://example.org/rel/federated"},
                            "o": {"type": "uri", "value": c},
                            "plabel": {"type": "literal", "value": "Federated Ref"},
                            "graph_src": {"type": "literal", "value": "mirrored"},
                        },
                    ]
                }
            }
        )

        app = _build_test_app(user=user, triplestore_client=client)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.post("/api/canvas/batch-edges", json={"iris": [a, b, c]})

        assert resp.status_code == 200
        edges = resp.json()["edges"]
        assert len(edges) == 3

        by_pred = {e["predicate"]: e for e in edges}
        assert by_pred["http://example.org/rel/asserted"] == {
            "source": a,
            "target": b,
            "predicate": "http://example.org/rel/asserted",
            "predicate_label": "Asserted Link",
            "inferred": False,
            "mirrored": False,
        }
        assert by_pred["http://example.org/rel/inverseOf"] == {
            "source": b,
            "target": a,
            "predicate": "http://example.org/rel/inverseOf",
            "predicate_label": "inverseOf",
            "inferred": True,
            "mirrored": False,
        }
        assert by_pred["http://example.org/rel/federated"] == {
            "source": b,
            "target": c,
            "predicate": "http://example.org/rel/federated",
            "predicate_label": "Federated Ref",
            "inferred": False,
            "mirrored": True,
        }


# ---------------------------------------------------------------------------
# 3. Session Rename & Route Ordering
# ---------------------------------------------------------------------------


class TestSessionRenameAndRoutes:
    @pytest.mark.asyncio
    async def test_patch_session_rename_happy_path_and_404_and_validation(self, db_session):
        user = _make_user()
        app = _build_test_app(user=user, db_session=db_session)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            create_resp = await ac.post(
                "/api/canvas/sessions",
                json={"name": "Original Map", "document": {"nodes": [], "edges": []}},
            )
            assert create_resp.status_code == 200
            sid = create_resp.json()["session_id"]

            # Rename with surrounding whitespace (trimmed)
            rename_resp = await ac.patch(
                f"/api/canvas/sessions/{sid}",
                json={"name": "  Q3 Architecture Map  "},
            )
            assert rename_resp.status_code == 200
            renamed = rename_resp.json()
            assert renamed["session_id"] == sid
            assert renamed["id"] == sid
            assert renamed["name"] == "Q3 Architecture Map"
            assert renamed["updated_at"] is not None

            # Verify persisted in /sessions/list
            list_resp = await ac.get("/api/canvas/sessions/list")
            assert list_resp.status_code == 200
            sessions = list_resp.json()["sessions"]
            assert len(sessions) == 1
            assert sessions[0]["id"] == sid
            assert sessions[0]["name"] == "Q3 Architecture Map"

            # Blank name rejected with 422
            blank_resp = await ac.patch(
                f"/api/canvas/sessions/{sid}",
                json={"name": "   "},
            )
            assert blank_resp.status_code == 422

            # Unknown session returns 404
            missing_resp = await ac.patch(
                "/api/canvas/sessions/doesnotexist",
                json={"name": "New Name"},
            )
            assert missing_resp.status_code == 404

    def test_main_app_route_ordering_preserves_sessions_before_canvas_id(self):
        from app.main import app as main_app

        route_paths = [getattr(r, "path", "") for r in main_app.routes]
        assert "/api/canvas/sessions/list" in route_paths
        assert "/api/canvas/sessions" in route_paths
        assert "/api/canvas/sessions/{session_id}" in route_paths
        assert "/api/canvas/sessions/{session_id}/activate" in route_paths
        assert "/api/canvas/nodes-meta" in route_paths
        assert "/api/canvas/{canvas_id}" in route_paths
        assert "/browser/canvas" in route_paths
        assert "/browser/canvas/explorer" in route_paths

        canvas_id_idx = route_paths.index("/api/canvas/{canvas_id}")
        assert route_paths.index("/api/canvas/sessions/list") < canvas_id_idx
        assert route_paths.index("/api/canvas/sessions/{session_id}") < canvas_id_idx
        assert route_paths.index("/api/canvas/nodes-meta") < canvas_id_idx


# ---------------------------------------------------------------------------
# 4. Additive M-C1 Schema Round-Trip & v1 Backward Compatibility
# ---------------------------------------------------------------------------


class TestAdditiveSchemaAndBackwardCompat:
    @pytest.mark.asyncio
    async def test_additive_mc1_fields_round_trip_and_v1_omission_preserved(self, db_session):
        user = _make_user()
        app = _build_test_app(user=user, db_session=db_session)

        doc_v2 = {
            "schemaVersion": "2.1",
            "nodes": [
                # Regular v1 RDF node — omitted optional fields MUST remain omitted
                {
                    "id": "urn:test:rdf-1",
                    "title": "Plain RDF Node",
                    "uri": "urn:test:rdf-1",
                    "x": 120,
                    "y": 120,
                },
                # M-C1 enriched RDF node with marginNotes + showProperties
                {
                    "id": "urn:test:rdf-2",
                    "title": "Annotated Node",
                    "uri": "urn:test:rdf-2",
                    "x": 420,
                    "y": 120,
                    "showProperties": True,
                    "marginNotes": "Follow up with design team before Friday.",
                },
                # Ephemeral draft node with storage="ephemeral"
                {
                    "id": "draft-1",
                    "title": "Scratch Idea",
                    "uri": "",
                    "x": 420,
                    "y": 360,
                    "storage": "ephemeral",
                    "marginNotes": "Candidate for promotion",
                },
            ],
            "edges": [
                {
                    "id": "e1",
                    "source": "urn:test:rdf-1",
                    "target": "urn:test:rdf-2",
                    "label": "references",
                    "inferred": False,
                    "mirrored": False,
                }
            ],
            "frames": [
                {
                    "id": "frame-1",
                    "title": "Architecture Cluster",
                    "mode": "group",
                    "x": 60,
                    "y": 60,
                    "width": 680,
                    "height": 420,
                }
            ],
            "viewport": {"x": -40, "y": 20, "zoom": 0.9},
            "expandProvenance": {},
        }

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            create_resp = await ac.post(
                "/api/canvas/sessions",
                json={"name": "M-C1 Roundtrip", "document": doc_v2},
            )
            assert create_resp.status_code == 200
            sid = create_resp.json()["session_id"]

            load_resp = await ac.get(f"/api/canvas/{sid}")
            assert load_resp.status_code == 200
            loaded = load_resp.json()
            assert loaded["revision"] == 1
            loaded_doc = loaded["document"]

            # Regular RDF node did NOT gain absent optional keys
            plain = loaded_doc["nodes"][0]
            assert plain["id"] == "urn:test:rdf-1"
            for absent_key in (
                "nodeType",
                "embedConfig",
                "width",
                "height",
                "showProperties",
                "marginNotes",
                "storage",
            ):
                assert absent_key not in plain

            # Annotated node preserved marginNotes + showProperties
            annotated = loaded_doc["nodes"][1]
            assert annotated["showProperties"] is True
            assert annotated["marginNotes"] == "Follow up with design team before Friday."

            # Ephemeral node preserved storage + marginNotes
            draft = loaded_doc["nodes"][2]
            assert draft["storage"] == "ephemeral"
            assert draft["marginNotes"] == "Candidate for promotion"

            # Frames + schemaVersion preserved
            assert loaded_doc["schemaVersion"] == "2.1"
            assert len(loaded_doc["frames"]) == 1
            assert loaded_doc["frames"][0]["title"] == "Architecture Cluster"

            # Optimistic revision increment on PUT (matching revision succeeds -> rev 2)
            put_ok = await ac.put(
                f"/api/canvas/{sid}",
                json={"document": loaded_doc, "revision": 1},
            )
            assert put_ok.status_code == 200
            assert put_ok.json()["revision"] == 2

            # Stale revision returns 409 Conflict
            put_stale = await ac.put(
                f"/api/canvas/{sid}",
                json={"document": loaded_doc, "revision": 1},
            )
            assert put_stale.status_code == 409

            # Legacy PUT without revision field succeeds unconditionally -> rev 3
            put_legacy = await ac.put(
                f"/api/canvas/{sid}",
                json={"document": loaded_doc},
            )
            assert put_legacy.status_code == 200
            assert put_legacy.json()["revision"] == 3

    @pytest.mark.asyncio
    async def test_legacy_v1_document_without_meta_revision_loads_cleanly(self, db_session):
        user = _make_user()
        legacy_doc = {
            "nodes": [{"id": "n1", "title": "Old Note", "uri": "urn:n1", "x": 24, "y": 48}],
            "edges": [],
            "viewport": {"x": 0, "y": 0, "zoom": 1},
        }
        db_session.add(
            UserSetting(
                user_id=user.id,
                key="canvas.legacy1.document",
                value=json.dumps(legacy_doc),
            )
        )
        db_session.add(
            UserSetting(
                user_id=user.id,
                key="canvas.legacy1.meta",
                value=json.dumps({"updated_at": "2026-01-01T00:00:00+00:00"}),
            )
        )
        await db_session.commit()

        app = _build_test_app(user=user, db_session=db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.get("/api/canvas/legacy1")

        assert resp.status_code == 200
        payload = resp.json()
        assert payload["updated_at"] == "2026-01-01T00:00:00+00:00"
        assert payload["revision"] == 0
        assert payload["document"] == legacy_doc
        assert "frames" not in payload["document"]
        assert "marginNotes" not in payload["document"]["nodes"][0]

    def test_canvas_document_pydantic_models_validate_v1_and_mc1(self):
        v1 = CanvasDocument.model_validate(
            {
                "nodes": [{"id": "a", "x": 0, "y": 0, "title": "A", "uri": "urn:a"}],
                "edges": [],
            }
        )
        assert len(v1.nodes) == 1
        assert v1.frames is None

        node = CanvasNode.model_validate(
            {
                "id": "a",
                "x": 24,
                "y": 48,
                "title": "A",
                "uri": "urn:a",
                "marginNotes": "Hello",
                "showProperties": True,
                "storage": "ephemeral",
            }
        )
        dumped = node.model_dump(exclude_none=True)
        assert dumped["marginNotes"] == "Hello"
        assert dumped["showProperties"] is True
        assert dumped["storage"] == "ephemeral"
        assert "width" not in dumped
        assert "nodeType" not in dumped


# ---------------------------------------------------------------------------
# 5. GET /browser/canvas?session_id=...
# ---------------------------------------------------------------------------


class TestCanvasPageSessionParam:
    @pytest.mark.asyncio
    async def test_browser_canvas_passes_session_id_to_template_context(self):
        user = _make_user()
        app = _build_test_app(user=user)

        captured_contexts: list[dict] = []
        original_template_response = app.state.templates.TemplateResponse

        def _spy_template_response(request, name, context, *args, **kwargs):
            captured_contexts.append(dict(context))
            return original_template_response(request, name, context, *args, **kwargs)

        app.state.templates.TemplateResponse = _spy_template_response  # type: ignore[method-assign]

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp_with = await ac.get("/browser/canvas", params={"session_id": "abc12345"})
            resp_without = await ac.get("/browser/canvas")

        assert resp_with.status_code == 200
        assert resp_without.status_code == 200
        assert captured_contexts[0]["session_id"] == "abc12345"
        assert captured_contexts[1]["session_id"] == ""


# ---------------------------------------------------------------------------
# 6. GET /browser/canvas/explorer & canvases_explorer.html
# ---------------------------------------------------------------------------


class TestCanvasesExplorer:
    @pytest.mark.asyncio
    async def test_explorer_empty_state_renders_new_canvas_button(self, db_session):
        user = _make_user()
        app = _build_test_app(user=user, db_session=db_session)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.get("/browser/canvas/explorer")

        assert resp.status_code == 200
        html = resp.text
        assert "New Canvas" in html
        assert "No saved canvases yet" in html
        assert 'data-lucide="plus"' in html
        # AGENTS.md: NO inline style on any Lucide <i data-lucide="...">
        assert not re.search(r"<i\b[^>]*data-lucide=[^>]*style=", html)

    @pytest.mark.asyncio
    async def test_explorer_lists_sessions_sorted_desc_with_counts_and_actions(self, db_session):
        user = _make_user()

        # Seed two sessions with explicit timestamps so sort order is deterministic
        index = [
            {
                "id": "older001",
                "name": "Older Canvas",
                "updated_at": "2026-05-01T10:00:00+00:00",
            },
            {
                "id": "newer002",
                "name": "Alice's Research Map",
                "updated_at": "2026-05-02T15:30:00+00:00",
            },
        ]
        db_session.add(
            UserSetting(
                user_id=user.id,
                key="canvas.sessions.index",
                value=json.dumps(index),
            )
        )
        db_session.add(
            UserSetting(
                user_id=user.id,
                key="canvas.active_session",
                value="newer002",
            )
        )
        db_session.add(
            UserSetting(
                user_id=user.id,
                key="canvas.older001.document",
                value=json.dumps({"nodes": [{"id": "n1"}], "edges": []}),
            )
        )
        db_session.add(
            UserSetting(
                user_id=user.id,
                key="canvas.newer002.document",
                value=json.dumps(
                    {
                        "nodes": [{"id": "n1"}, {"id": "n2"}, {"id": "n3"}],
                        "edges": [{"source": "n1", "target": "n2"}],
                    }
                ),
            )
        )
        await db_session.commit()

        app = _build_test_app(user=user, db_session=db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.get("/browser/canvas/explorer")

        assert resp.status_code == 200
        html = resp.text

        # Sorted by updated_at desc: newer002 appears before older001
        pos_newer = html.index('data-session-id="newer002"')
        pos_older = html.index('data-session-id="older001"')
        assert pos_newer < pos_older

        # Active session highlighted
        assert 'canvas-explorer-item active' in html

        # Node count badges present
        assert 'title="3 nodes">3</span>' in html
        assert 'title="1 node">1</span>' in html

        # Delegated CSP-safe click wiring for open/create/rename/delete canvas sessions
        assert 'data-action="open-canvas-session"' in html
        assert 'data-action="create-canvas-session"' in html
        assert 'data-action="rename-canvas-session"' in html
        assert 'data-action="delete-canvas-session"' in html

        # Lucide icons present without inline styles
        assert 'data-lucide="layout-dashboard"' in html
        assert 'data-lucide="pencil"' in html
        assert 'data-lucide="trash-2"' in html
        assert not re.search(r"<i\b[^>]*data-lucide=[^>]*style=", html)

        # Apostrophe in session name safely HTML-escaped in attribute
        assert "Alice&#39;s Research Map" in html

    @pytest.mark.asyncio
    async def test_explorer_uses_ui_prompt_and_confirm_dialogs(self, db_session):
        """Regression guard: CANVASES explorer routes prompt/confirm through SemPKM.ui dialogs,
        not Promise.resolve(showInputDialog(...)) or raw window.confirm(...).
        """
        user = _make_user()
        app = _build_test_app(user=user, db_session=db_session)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.get("/browser/canvas/explorer")

        assert resp.status_code == 200
        html = resp.text

        assert "window.SemPKM.ui.prompt(" in html
        assert "window.SemPKM.ui.confirm(" in html
        assert "Promise.resolve(window.SemPKM.showInputDialog" not in html
        assert "window.confirm(" not in html
        # Fallback around callback-based showInputDialog must wrap in a real Promise
        assert "new Promise(" in html
