"""Stage 3 Track 3A tests: Spatial Canvas 2.0 + 2.1 Backend APIs & Schema Round-Trip.

Covers all 6 new Stage 3 endpoints, route ordering before /{canvas_id}, and
Stage 3 document schema validation + persistence round-trip:
1. GET  /api/canvas/suggest-predicates
2. GET  /api/canvas/smart-frame/presets
3. POST /api/canvas/smart-frame/query (structured + read-only SELECT + mutation rejection)
4. POST /api/canvas/suggest-promotion (heuristics + Drop-to-Promote targetFrame + edges)
5. GET  /api/canvas/inbound-count (safe two-mode demote confirmation)
6. GET  /api/canvas/expand-facets (1-hop outbound + inbound grouped facets)
7. Stage 3 CanvasDocument / CanvasNode / CanvasEdge / CanvasFrame round-trip & v1 omission
"""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.canvas.router import (
    RDF_TYPE,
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

NOTE_TYPE = "urn:sempkm:model:basic-pkm:Note"
PROJECT_TYPE = "urn:sempkm:model:basic-pkm:Project"
TASK_TYPE = "urn:sempkm:model:basic-pkm:Task"
EVENT_TYPE = "urn:sempkm:model:basic-pkm:Event"
PERSON_TYPE = "urn:sempkm:model:basic-pkm:Person"


def _make_user(role: str = "owner") -> User:
    return User(
        id=uuid.uuid4(),
        email="canvas-stage3@example.com",
        role=role,
    )


def _make_icon_service() -> IconService:
    svc = IconService(models_dir=None)
    svc.set_user_type_icons(
        {
            NOTE_TYPE: {"icon": "file-text", "color": "#0d9488"},
            PROJECT_TYPE: {"icon": "folder-kanban", "color": "#2563eb"},
            TASK_TYPE: {"icon": "check-square", "color": "#d97706"},
            EVENT_TYPE: {"icon": "calendar", "color": "#7c3aed"},
            PERSON_TYPE: {"icon": "user", "color": "#db2777"},
        }
    )
    return svc


def _make_prefix_registry() -> PrefixRegistry:
    reg = PrefixRegistry()
    reg.register_model_prefixes({"bpkm": "urn:sempkm:model:basic-pkm:"})
    return reg


def _make_sample_forms() -> list[NodeShapeForm]:
    return [
        NodeShapeForm(
            shape_iri="urn:sempkm:model:basic-pkm:NoteShape",
            target_class=NOTE_TYPE,
            label="Note Shape",
            properties=[
                PropertyShape(
                    path="http://purl.org/dc/terms/title",
                    name="Title",
                    datatype="http://www.w3.org/2001/XMLSchema#string",
                    order=1.0,
                    min_count=1,
                ),
                PropertyShape(
                    path="urn:sempkm:model:basic-pkm:tags",
                    name="Tags",
                    datatype="http://www.w3.org/2001/XMLSchema#string",
                    order=2.0,
                ),
                PropertyShape(
                    path="urn:sempkm:model:basic-pkm:project",
                    name="Related Project",
                    target_class=PROJECT_TYPE,
                    order=3.0,
                ),
                PropertyShape(
                    path="urn:sempkm:model:basic-pkm:mentions",
                    name="Mentions",
                    target_class=PERSON_TYPE,
                    order=4.0,
                ),
                PropertyShape(
                    path="urn:sempkm:body",
                    name="Body",
                    datatype="http://www.w3.org/2001/XMLSchema#string",
                    order=99.0,
                ),
            ],
        ),
        NodeShapeForm(
            shape_iri="urn:sempkm:model:basic-pkm:TaskShape",
            target_class=TASK_TYPE,
            label="Task Shape",
            properties=[
                PropertyShape(
                    path="http://purl.org/dc/terms/title",
                    name="Title",
                    datatype="http://www.w3.org/2001/XMLSchema#string",
                    order=1.0,
                    min_count=1,
                ),
                PropertyShape(
                    path="urn:sempkm:model:basic-pkm:status",
                    name="Status",
                    datatype="http://www.w3.org/2001/XMLSchema#string",
                    in_values=["Todo", "In Progress", "Done"],
                    default_value="Todo",
                    order=2.0,
                ),
                PropertyShape(
                    path="urn:sempkm:model:basic-pkm:priority",
                    name="Priority",
                    datatype="http://www.w3.org/2001/XMLSchema#string",
                    in_values=["Low", "Medium", "High"],
                    order=3.0,
                ),
                PropertyShape(
                    path="urn:sempkm:model:basic-pkm:dueDate",
                    name="Due Date",
                    datatype="http://www.w3.org/2001/XMLSchema#date",
                    order=4.0,
                ),
                PropertyShape(
                    path="urn:sempkm:model:basic-pkm:partOfProject",
                    name="Part Of Project",
                    target_class=PROJECT_TYPE,
                    order=5.0,
                ),
            ],
        ),
        NodeShapeForm(
            shape_iri="urn:sempkm:model:basic-pkm:ProjectShape",
            target_class=PROJECT_TYPE,
            label="Project Shape",
            properties=[
                PropertyShape(
                    path="http://purl.org/dc/terms/title",
                    name="Title",
                    datatype="http://www.w3.org/2001/XMLSchema#string",
                    order=1.0,
                ),
                PropertyShape(
                    path="urn:sempkm:model:basic-pkm:status",
                    name="Status",
                    in_values=["Active", "Paused", "Archived"],
                    order=2.0,
                ),
            ],
        ),
        NodeShapeForm(
            shape_iri="urn:sempkm:model:basic-pkm:EventShape",
            target_class=EVENT_TYPE,
            label="Event Shape",
            properties=[
                PropertyShape(
                    path="http://purl.org/dc/terms/title",
                    name="Title",
                    datatype="http://www.w3.org/2001/XMLSchema#string",
                    order=1.0,
                ),
            ],
        ),
    ]


@pytest.fixture
async def db_session():
    """Isolated in-memory SQLite AsyncSession for canvas persistence tests."""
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
    label_service=None,
    shapes_service=None,
    icon_service: IconService | None = None,
    prefix_registry: PrefixRegistry | None = None,
) -> FastAPI:
    app = FastAPI()
    app.include_router(canvas_router)

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_canvas_icon_service] = lambda: (
        icon_service or _make_icon_service()
    )
    app.dependency_overrides[get_canvas_prefix_registry] = lambda: (
        prefix_registry or _make_prefix_registry()
    )
    app.dependency_overrides[get_canvas_service] = lambda: CanvasService()

    if db_session is not None:
        async def _override_db():
            yield db_session

        app.dependency_overrides[get_db_session] = _override_db

    if triplestore_client is not None:
        app.dependency_overrides[get_triplestore_client] = lambda: triplestore_client
    if label_service is not None:
        app.dependency_overrides[get_label_service] = lambda: label_service
    if shapes_service is not None:
        app.dependency_overrides[get_shapes_service] = lambda: shapes_service

    return app


# ---------------------------------------------------------------------------
# 1. GET /api/canvas/suggest-predicates
# ---------------------------------------------------------------------------


class TestSuggestPredicates:
    @pytest.mark.asyncio
    async def test_ranks_shacl_target_match_first_and_deduplicates(self):
        user = _make_user()
        note_iri = "urn:sempkm:obj:note-1"
        proj_iri = "urn:sempkm:obj:proj-1"
        forms = _make_sample_forms()
        note_form = forms[0]
        # Add dcterms:references to SHACL to verify deduplication against common fallbacks
        note_form.properties.append(
            PropertyShape(
                path="http://purl.org/dc/terms/references",
                name="References",
                order=10.0,
            )
        )

        client = AsyncMock()
        client.query = AsyncMock(
            side_effect=[
                # 1. rdf:type query for source & target
                {
                    "results": {
                        "bindings": [
                            {
                                "s": {"type": "uri", "value": note_iri},
                                "type": {"type": "uri", "value": NOTE_TYPE},
                                "src": {"type": "literal", "value": "current"},
                            },
                            {
                                "s": {"type": "uri", "value": proj_iri},
                                "type": {"type": "uri", "value": PROJECT_TYPE},
                                "src": {"type": "literal", "value": "current"},
                            },
                        ]
                    }
                },
                # 2. RBOX predicates query from current graph
                {
                    "results": {
                        "bindings": [
                            {
                                "p": {
                                    "type": "uri",
                                    "value": "urn:sempkm:model:basic-pkm:dependsOn",
                                }
                            },
                            # Duplicate of SHACL predicate should not duplicate or demote
                            {
                                "p": {
                                    "type": "uri",
                                    "value": "urn:sempkm:model:basic-pkm:project",
                                }
                            },
                        ]
                    }
                },
            ]
        )

        shapes_svc = AsyncMock()
        shapes_svc.get_form_for_type = AsyncMock(return_value=note_form)
        shapes_svc.get_node_shapes = AsyncMock(return_value=forms)

        label_svc = AsyncMock()
        label_svc.resolve_batch = AsyncMock(
            return_value={"urn:sempkm:model:basic-pkm:dependsOn": "Depends On"}
        )

        app = _build_test_app(
            user=user,
            triplestore_client=client,
            shapes_service=shapes_svc,
            label_service=label_svc,
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.get(
                "/api/canvas/suggest-predicates",
                params={"source_iri": note_iri, "target_iri": proj_iri},
            )

        assert resp.status_code == 200
        preds = resp.json()["predicates"]
        assert len(preds) >= 6

        # SHACL sh:class match for Project MUST be ranked #1
        assert preds[0] == {
            "predicate": "urn:sempkm:model:basic-pkm:project",
            "label": "Related Project",
            "qname": "bpkm:project",
            "source": "shacl",
            "targetClass": PROJECT_TYPE,
            "targetClassLabel": "Project",
        }

        # All SHACL items appear before RBOX, and RBOX before common
        sources_order = [p["source"] for p in preds]
        first_rbox = sources_order.index("rbox")
        first_common = sources_order.index("common")
        assert all(s == "shacl" for s in sources_order[:first_rbox])
        assert all(s == "rbox" for s in sources_order[first_rbox:first_common])
        assert all(s == "common" for s in sources_order[first_common:])

        # No duplicate predicate IRIs (dcterms:references kept as shacl, not duplicated in common)
        pred_iris = [p["predicate"] for p in preds]
        assert len(pred_iris) == len(set(pred_iris))
        refs_entry = next(p for p in preds if p["predicate"] == "http://purl.org/dc/terms/references")
        assert refs_entry["source"] == "shacl"
        assert refs_entry["qname"] == "dcterms:references"

        # RBOX predicate from current graph is included with humanized label
        rbox_entry = next(p for p in preds if p["predicate"] == "urn:sempkm:model:basic-pkm:dependsOn")
        assert rbox_entry["source"] == "rbox"
        assert rbox_entry["label"] == "Depends On"

        # Curated common fallbacks present
        assert "http://www.w3.org/2000/01/rdf-schema#seeAlso" in pred_iris
        assert "http://www.w3.org/2004/02/skos/core#related" in pred_iris
        assert "http://purl.org/dc/terms/isPartOf" in pred_iris
        assert "http://www.w3.org/ns/prov#wasDerivedFrom" in pred_iris

    @pytest.mark.asyncio
    async def test_invalid_source_or_target_iri_returns_400(self):
        user = _make_user()
        app = _build_test_app(
            user=user,
            triplestore_client=AsyncMock(),
            shapes_service=AsyncMock(),
            label_service=AsyncMock(),
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r1 = await ac.get("/api/canvas/suggest-predicates", params={"source_iri": "bad-iri"})
            r2 = await ac.get(
                "/api/canvas/suggest-predicates",
                params={"source_iri": "urn:sempkm:obj:1", "target_iri": "not valid"},
            )
        assert r1.status_code == 400
        assert r2.status_code == 400


# ---------------------------------------------------------------------------
# 2. GET /api/canvas/smart-frame/presets
# ---------------------------------------------------------------------------


class TestSmartFramePresets:
    @pytest.mark.asyncio
    async def test_returns_installed_types_with_enums_icons_and_clean_labels(self):
        user = _make_user()
        forms = _make_sample_forms()

        shapes_svc = AsyncMock()
        shapes_svc.get_node_shapes = AsyncMock(return_value=forms)

        label_svc = AsyncMock()
        label_svc.resolve_batch = AsyncMock(
            return_value={
                NOTE_TYPE: "Note Shape",
                TASK_TYPE: "bpkm:Task",
                PROJECT_TYPE: "Project",
                EVENT_TYPE: "Event",
            }
        )

        app = _build_test_app(
            user=user,
            shapes_service=shapes_svc,
            label_service=label_svc,
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.get("/api/canvas/smart-frame/presets")

        assert resp.status_code == 200
        types = resp.json()["types"]
        assert len(types) == 4
        by_iri = {t["iri"]: t for t in types}

        # Shape suffix stripped & QName humanized
        assert by_iri[NOTE_TYPE]["label"] == "Note"
        assert by_iri[NOTE_TYPE]["icon"] == "file-text"
        assert by_iri[NOTE_TYPE]["color"] == "#0d9488"
        # Body property excluded
        note_paths = [p["path"] for p in by_iri[NOTE_TYPE]["properties"]]
        assert "urn:sempkm:body" not in note_paths

        # Task enum properties (Status, Priority) ranked before non-enum properties
        task_preset = by_iri[TASK_TYPE]
        assert task_preset["label"] == "Task"
        assert task_preset["icon"] == "check-square"
        assert task_preset["color"] == "#d97706"
        assert task_preset["properties"][0] == {
            "path": "urn:sempkm:model:basic-pkm:status",
            "label": "Status",
            "values": ["Todo", "In Progress", "Done"],
        }
        assert task_preset["properties"][1] == {
            "path": "urn:sempkm:model:basic-pkm:priority",
            "label": "Priority",
            "values": ["Low", "Medium", "High"],
        }


# ---------------------------------------------------------------------------
# 3. POST /api/canvas/smart-frame/query
# ---------------------------------------------------------------------------


class TestSmartFrameQuery:
    @pytest.mark.asyncio
    async def test_structured_filter_returns_enriched_nodes_with_top3_shacl_chips(self):
        user = _make_user()
        t1 = "urn:sempkm:obj:task-1"
        t2 = "urn:sempkm:obj:task-2"
        t3 = "urn:sempkm:obj:task-3"
        forms = _make_sample_forms()
        task_form = forms[1]

        client = AsyncMock()
        client.query = AsyncMock(
            side_effect=[
                # 1. Structured filter returns 3 matches; limit=2 should slice to 2 with total=3
                {
                    "results": {
                        "bindings": [
                            {"s": {"type": "uri", "value": t1}},
                            {"s": {"type": "uri", "value": t2}},
                            {"s": {"type": "uri", "value": t3}},
                        ]
                    }
                },
                # 2. Details hydration for t1 and t2
                {
                    "results": {
                        "bindings": [
                            {"s": {"type": "uri", "value": t1}, "p": {"type": "uri", "value": RDF_TYPE}, "o": {"type": "uri", "value": TASK_TYPE}},
                            {"s": {"type": "uri", "value": t1}, "p": {"type": "uri", "value": "http://purl.org/dc/terms/title"}, "o": {"type": "literal", "value": "Ship Stage 3"}},
                            {"s": {"type": "uri", "value": t1}, "p": {"type": "uri", "value": "urn:sempkm:model:basic-pkm:status"}, "o": {"type": "literal", "value": "In Progress"}},
                            {"s": {"type": "uri", "value": t1}, "p": {"type": "uri", "value": "urn:sempkm:model:basic-pkm:priority"}, "o": {"type": "literal", "value": "High"}},
                            {"s": {"type": "uri", "value": t1}, "p": {"type": "uri", "value": "urn:sempkm:model:basic-pkm:dueDate"}, "o": {"type": "literal", "value": "2026-12-01"}},
                            {"s": {"type": "uri", "value": t1}, "p": {"type": "uri", "value": "urn:sempkm:model:basic-pkm:extraField"}, "o": {"type": "literal", "value": "Fourth Value Should Be Capped"}},
                            {"s": {"type": "uri", "value": t1}, "p": {"type": "uri", "value": "urn:sempkm:model:basic-pkm:partOfProject"}, "o": {"type": "uri", "value": "urn:sempkm:obj:proj-1"}},
                            {"s": {"type": "uri", "value": t2}, "p": {"type": "uri", "value": RDF_TYPE}, "o": {"type": "uri", "value": TASK_TYPE}},
                        ]
                    }
                },
            ]
        )

        shapes_svc = AsyncMock()
        shapes_svc.get_form_for_type = AsyncMock(return_value=task_form)

        label_svc = AsyncMock()
        label_svc.resolve_batch = AsyncMock(
            return_value={
                t1: "Ship Stage 3",
                t2: "Write Docs",
                TASK_TYPE: "Task",
            }
        )

        app = _build_test_app(
            user=user,
            triplestore_client=client,
            shapes_service=shapes_svc,
            label_service=label_svc,
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.post(
                "/api/canvas/smart-frame/query",
                json={
                    "filterType": TASK_TYPE,
                    "filterProperty": "urn:sempkm:model:basic-pkm:status",
                    "filterValue": "In Progress",
                    "limit": 2,
                },
            )

        assert resp.status_code == 200
        payload = resp.json()
        assert payload["total"] == 3
        assert len(payload["nodes"]) == 2

        # Verify first SPARQL query targeted urn:sempkm:current
        executed_sparql = client.query.call_args_list[0].args[0]
        assert "GRAPH <urn:sempkm:current>" in executed_sparql
        assert f"<{TASK_TYPE}>" in executed_sparql

        n1 = payload["nodes"][0]
        assert n1["id"] == t1
        assert n1["title"] == "Ship Stage 3"
        assert n1["typeIri"] == TASK_TYPE
        assert n1["typeLabel"] == "Task"
        assert n1["typeIcon"] == "check-square"
        assert n1["typeColor"] == "#d97706"
        # Top 3 scalar chips in SHACL enum-first order (Status, Priority, Due Date)
        assert n1["shaclChips"] == [
            {"label": "Status", "value": "In Progress"},
            {"label": "Priority", "value": "High"},
            {"label": "Due Date", "value": "2026-12-01"},
        ]

    @pytest.mark.asyncio
    async def test_custom_select_sparql_is_scoped_to_current_graph_and_allows_keywords_in_literals(self):
        user = _make_user()
        note_iri = "urn:sempkm:obj:note-del"

        client = AsyncMock()
        client.query = AsyncMock(
            side_effect=[
                {
                    "head": {"vars": ["item"]},
                    "results": {
                        "bindings": [
                            {"item": {"type": "uri", "value": note_iri}},
                        ]
                    },
                },
                {
                    "results": {
                        "bindings": [
                            {"s": {"type": "uri", "value": note_iri}, "p": {"type": "uri", "value": RDF_TYPE}, "o": {"type": "uri", "value": NOTE_TYPE}},
                        ]
                    }
                },
            ]
        )

        shapes_svc = AsyncMock()
        shapes_svc.get_form_for_type = AsyncMock(return_value=None)
        label_svc = AsyncMock()
        label_svc.resolve_batch = AsyncMock(
            return_value={note_iri: "How to DELETE old notes", NOTE_TYPE: "Note"}
        )

        app = _build_test_app(
            user=user,
            triplestore_client=client,
            shapes_service=shapes_svc,
            label_service=label_svc,
        )

        # Keyword "DELETE" inside a quoted literal must NOT trigger a false-positive rejection
        custom_query = 'SELECT ?item WHERE { ?item dcterms:title "How to DELETE old notes" }'
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.post(
                "/api/canvas/smart-frame/query",
                json={"sparql": custom_query, "limit": 10},
            )

        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 1
        assert data["nodes"][0]["id"] == note_iri

        # Verify scope_to_current_graph injected FROM <urn:sempkm:current>
        scoped_query = client.query.call_args_list[0].args[0]
        assert "FROM <urn:sempkm:current>" in scoped_query

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "malicious_sparql",
        [
            "INSERT DATA { <urn:a> <urn:b> <urn:c> }",
            "DELETE WHERE { ?s ?p ?o }",
            "DROP GRAPH <urn:sempkm:current>",
            "CLEAR ALL",
            "LOAD <http://evil.example/payload.ttl>",
            "SELECT ?s WHERE { ?s a <urn:X> } ; DELETE { ?s ?p ?o }",
            "CONSTRUCT { ?s ?p ?o } WHERE { ?s ?p ?o }",
            "ASK { ?s ?p ?o }",
        ],
    )
    async def test_rejects_sparql_mutations_and_non_select_with_http_400(self, malicious_sparql):
        user = _make_user()
        client = AsyncMock()
        app = _build_test_app(
            user=user,
            triplestore_client=client,
            shapes_service=AsyncMock(),
            label_service=AsyncMock(),
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.post(
                "/api/canvas/smart-frame/query",
                json={"sparql": malicious_sparql},
            )

        assert resp.status_code == 400
        client.query.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_rejects_empty_filters_and_out_of_bounds_limit(self):
        user = _make_user()
        app = _build_test_app(
            user=user,
            triplestore_client=AsyncMock(),
            shapes_service=AsyncMock(),
            label_service=AsyncMock(),
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r_empty = await ac.post("/api/canvas/smart-frame/query", json={})
            r_limit = await ac.post(
                "/api/canvas/smart-frame/query",
                json={"filterType": NOTE_TYPE, "limit": 99},
            )
            r_bad_iri = await ac.post(
                "/api/canvas/smart-frame/query",
                json={"filterType": "not-a-valid-iri"},
            )

        assert r_empty.status_code == 400
        assert r_limit.status_code == 422
        assert r_bad_iri.status_code == 400


# ---------------------------------------------------------------------------
# 4. POST /api/canvas/suggest-promotion
# ---------------------------------------------------------------------------


class TestSuggestPromotion:
    @pytest.mark.asyncio
    async def test_heuristics_suggest_task_properties_and_shacl_matched_edges(self):
        user = _make_user()
        proj_iri = "urn:sempkm:obj:proj-alpha"
        other_iri = "urn:sempkm:obj:misc-1"
        forms = _make_sample_forms()

        client = AsyncMock()
        client.query = AsyncMock(
            return_value={
                "results": {
                    "bindings": [
                        {
                            "s": {"type": "uri", "value": proj_iri},
                            "type": {"type": "uri", "value": PROJECT_TYPE},
                            "src": {"type": "literal", "value": "current"},
                        },
                    ]
                }
            }
        )

        shapes_svc = AsyncMock()
        shapes_svc.get_node_shapes = AsyncMock(return_value=forms)
        shapes_svc.get_form_for_type = AsyncMock(return_value=forms[1])

        label_svc = AsyncMock()
        label_svc.resolve_batch = AsyncMock(
            side_effect=[
                {
                    NOTE_TYPE: "Note",
                    TASK_TYPE: "Task",
                    PROJECT_TYPE: "Project",
                    EVENT_TYPE: "Event",
                },
                {
                    proj_iri: "Alpha Launch",
                    other_iri: "Reference Doc",
                },
            ]
        )

        app = _build_test_app(
            user=user,
            triplestore_client=client,
            shapes_service=shapes_svc,
            label_service=label_svc,
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.post(
                "/api/canvas/suggest-promotion",
                json={
                    "title": "Finalize API endpoints",
                    "markdown": "- [ ] Implement suggest-promotion\nStatus is In Progress and priority High",
                    "connectedRdfIris": [proj_iri, other_iri],
                },
            )

        assert resp.status_code == 200
        data = resp.json()
        assert data["suggestedType"]["iri"] == TASK_TYPE
        assert data["suggestedType"]["label"] == "Task"
        assert data["suggestedType"]["icon"] == "check-square"
        assert len(data["availableTypes"]) == 4

        props_by_path = {p["path"]: p for p in data["suggestedProperties"]}
        assert props_by_path["http://purl.org/dc/terms/title"]["value"] == "Finalize API endpoints"
        assert props_by_path["urn:sempkm:model:basic-pkm:status"]["value"] == "In Progress"
        assert props_by_path["urn:sempkm:model:basic-pkm:status"]["options"] == [
            "Todo",
            "In Progress",
            "Done",
        ]
        assert props_by_path["urn:sempkm:model:basic-pkm:priority"]["value"] == "High"

        # Project neighbor gets SHACL-matched partOfProject; untyped neighbor falls back to references
        edges_by_target = {e["targetIri"]: e for e in data["suggestedEdges"]}
        assert edges_by_target[proj_iri] == {
            "targetIri": proj_iri,
            "targetLabel": "Alpha Launch",
            "predicate": "urn:sempkm:model:basic-pkm:partOfProject",
            "predicateLabel": "Part Of Project",
        }
        assert edges_by_target[other_iri] == {
            "targetIri": other_iri,
            "targetLabel": "Reference Doc",
            "predicate": "http://purl.org/dc/terms/references",
            "predicateLabel": "References",
        }

    @pytest.mark.asyncio
    async def test_honors_drop_to_promote_target_frame_override(self):
        user = _make_user()
        forms = _make_sample_forms()

        shapes_svc = AsyncMock()
        shapes_svc.get_node_shapes = AsyncMock(return_value=forms)
        shapes_svc.get_form_for_type = AsyncMock(return_value=forms[1])

        label_svc = AsyncMock()
        label_svc.resolve_batch = AsyncMock(
            return_value={
                NOTE_TYPE: "Note",
                TASK_TYPE: "Task",
                PROJECT_TYPE: "Project",
                EVENT_TYPE: "Event",
            }
        )

        app = _build_test_app(
            user=user,
            triplestore_client=AsyncMock(),
            shapes_service=shapes_svc,
            label_service=label_svc,
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.post(
                "/api/canvas/suggest-promotion",
                json={
                    "title": "Plain brainstorming card",
                    "markdown": "Just some loose ideas without checkboxes",
                    "connectedRdfIris": [],
                    "targetFrame": {
                        "typeIri": TASK_TYPE,
                        "property": "urn:sempkm:model:basic-pkm:status",
                        "value": "Done",
                    },
                },
            )

        assert resp.status_code == 200
        data = resp.json()
        # Even though text looks like a Note, targetFrame forces Task + Status=Done
        assert data["suggestedType"]["iri"] == TASK_TYPE
        props_by_path = {p["path"]: p for p in data["suggestedProperties"]}
        assert props_by_path["urn:sempkm:model:basic-pkm:status"]["value"] == "Done"


# ---------------------------------------------------------------------------
# 5. GET /api/canvas/inbound-count
# ---------------------------------------------------------------------------


class TestInboundCount:
    @pytest.mark.asyncio
    async def test_counts_distinct_subjects_and_caps_sample_sources_at_five(self):
        user = _make_user()
        target_iri = "urn:sempkm:obj:hub-1"
        sources = [f"urn:sempkm:obj:src-{i}" for i in range(1, 8)]  # 7 distinct inbound sources

        client = AsyncMock()
        client.query = AsyncMock(
            return_value={
                "results": {
                    "bindings": [
                        {"s": {"type": "uri", "value": s}} for s in sources
                    ]
                    + [
                        # Self-reference must be ignored even if returned
                        {"s": {"type": "uri", "value": target_iri}},
                    ]
                }
            }
        )

        label_svc = AsyncMock()
        label_svc.resolve_batch = AsyncMock(
            return_value={s: f"Source Note {idx}" for idx, s in enumerate(sources[:5], start=1)}
        )

        app = _build_test_app(
            user=user,
            triplestore_client=client,
            label_service=label_svc,
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.get("/api/canvas/inbound-count", params={"iri": target_iri})

        assert resp.status_code == 200
        data = resp.json()
        assert data["iri"] == target_iri
        assert data["inboundCount"] == 7
        assert len(data["sampleSources"]) == 5
        assert data["sampleSources"][0] == {
            "iri": "urn:sempkm:obj:src-1",
            "label": "Source Note 1",
        }

    @pytest.mark.asyncio
    async def test_invalid_iri_returns_400(self):
        user = _make_user()
        app = _build_test_app(
            user=user,
            triplestore_client=AsyncMock(),
            label_service=AsyncMock(),
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.get("/api/canvas/inbound-count", params={"iri": "invalid"})
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# 6. GET /api/canvas/expand-facets
# ---------------------------------------------------------------------------


class TestExpandFacets:
    @pytest.mark.asyncio
    async def test_groups_outbound_and_inbound_neighbors_with_inferred_dedup(self):
        user = _make_user()
        root_iri = "urn:sempkm:obj:root-1"
        n_proj = "urn:sempkm:obj:proj-1"
        n_note = "urn:sempkm:obj:note-2"
        n_task = "urn:sempkm:obj:task-9"
        pred_refs = "http://purl.org/dc/terms/references"
        pred_part = "http://purl.org/dc/terms/isPartOf"

        client = AsyncMock()
        client.query = AsyncMock(
            side_effect=[
                # 1. 1-hop neighbor query across current & inferred graphs
                {
                    "results": {
                        "bindings": [
                            # Outbound references -> n_proj in BOTH current & inferred => inferred=False
                            {
                                "p": {"type": "uri", "value": pred_refs},
                                "neighbor": {"type": "uri", "value": n_proj},
                                "dir": {"type": "literal", "value": "out"},
                                "src": {"type": "literal", "value": "inferred"},
                            },
                            {
                                "p": {"type": "uri", "value": pred_refs},
                                "neighbor": {"type": "uri", "value": n_proj},
                                "dir": {"type": "literal", "value": "out"},
                                "src": {"type": "literal", "value": "current"},
                            },
                            # Outbound references -> n_note ONLY in inferred => inferred=True
                            {
                                "p": {"type": "uri", "value": pred_refs},
                                "neighbor": {"type": "uri", "value": n_note},
                                "dir": {"type": "literal", "value": "out"},
                                "src": {"type": "literal", "value": "inferred"},
                            },
                            # Inbound isPartOf <- n_task in current => inferred=False
                            {
                                "p": {"type": "uri", "value": pred_part},
                                "neighbor": {"type": "uri", "value": n_task},
                                "dir": {"type": "literal", "value": "in"},
                                "src": {"type": "literal", "value": "current"},
                            },
                        ]
                    }
                },
                # 2. rdf:type query for unique neighbors
                {
                    "results": {
                        "bindings": [
                            {"s": {"type": "uri", "value": n_proj}, "type": {"type": "uri", "value": PROJECT_TYPE}, "src": {"type": "literal", "value": "current"}},
                            {"s": {"type": "uri", "value": n_note}, "type": {"type": "uri", "value": NOTE_TYPE}, "src": {"type": "literal", "value": "current"}},
                            {"s": {"type": "uri", "value": n_task}, "type": {"type": "uri", "value": TASK_TYPE}, "src": {"type": "literal", "value": "current"}},
                        ]
                    }
                },
            ]
        )

        shapes_svc = AsyncMock()
        shapes_svc.get_labels_for_predicates = AsyncMock(
            return_value={pred_refs: "References", pred_part: "Is Part Of"}
        )

        label_svc = AsyncMock()
        label_svc.resolve_batch = AsyncMock(
            return_value={
                n_proj: "Canvas Roadmap",
                n_note: "Design Memo",
                n_task: "Build Facets",
                PROJECT_TYPE: "Project",
                NOTE_TYPE: "Note",
                TASK_TYPE: "Task",
            }
        )

        app = _build_test_app(
            user=user,
            triplestore_client=client,
            shapes_service=shapes_svc,
            label_service=label_svc,
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.get("/api/canvas/expand-facets", params={"iri": root_iri})

        assert resp.status_code == 200
        data = resp.json()
        assert data["iri"] == root_iri
        assert data["total"] == 3
        assert len(data["facets"]) == 2

        # Sorted by count desc: outbound references (2) before inbound isPartOf (1)
        f0 = data["facets"][0]
        assert f0["predicate"] == pred_refs
        assert f0["label"] == "References"
        assert f0["direction"] == "out"
        assert f0["count"] == 2
        items_by_iri = {item["iri"]: item for item in f0["items"]}
        assert items_by_iri[n_proj] == {
            "iri": n_proj,
            "label": "Canvas Roadmap",
            "typeIri": PROJECT_TYPE,
            "typeLabel": "Project",
            "typeIcon": "folder-kanban",
            "typeColor": "#2563eb",
            "inferred": False,
        }
        assert items_by_iri[n_note] == {
            "iri": n_note,
            "label": "Design Memo",
            "typeIri": NOTE_TYPE,
            "typeLabel": "Note",
            "typeIcon": "file-text",
            "typeColor": "#0d9488",
            "inferred": True,
        }

        f1 = data["facets"][1]
        assert f1["predicate"] == pred_part
        assert f1["direction"] == "in"
        assert f1["count"] == 1
        assert f1["items"][0]["iri"] == n_task
        assert f1["items"][0]["inferred"] is False

    @pytest.mark.asyncio
    async def test_invalid_iri_returns_400(self):
        user = _make_user()
        app = _build_test_app(
            user=user,
            triplestore_client=AsyncMock(),
            shapes_service=AsyncMock(),
            label_service=AsyncMock(),
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.get("/api/canvas/expand-facets", params={"iri": "not-an-iri"})
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# 7. Route Ordering Non-Shadowing & Stage 3 Document Round-Trip
# ---------------------------------------------------------------------------


class TestRouteOrderingAndStage3RoundTrip:
    def test_all_stage3_routes_registered_before_canvas_id(self):
        from app.main import app as main_app

        route_paths = [getattr(r, "path", "") for r in main_app.routes]
        assert "/api/canvas/{canvas_id}" in route_paths
        canvas_id_idx = route_paths.index("/api/canvas/{canvas_id}")

        stage3_routes = [
            "/api/canvas/suggest-predicates",
            "/api/canvas/smart-frame/presets",
            "/api/canvas/smart-frame/query",
            "/api/canvas/suggest-promotion",
            "/api/canvas/inbound-count",
            "/api/canvas/expand-facets",
        ]
        for path in stage3_routes:
            assert path in route_paths, f"Missing route: {path}"
            assert route_paths.index(path) < canvas_id_idx, (
                f"Route {path} is registered AFTER /api/canvas/{{canvas_id}} and would be shadowed!"
            )

    @pytest.mark.asyncio
    async def test_stage3_document_full_round_trip_and_v1_omission_invariant(self, db_session):
        user = _make_user()
        app = _build_test_app(user=user, db_session=db_session)

        stage3_doc = {
            "schemaVersion": "2.1",
            "nodes": [
                # Plain v1 RDF node — optional Stage 3 keys omitted and MUST stay omitted
                {
                    "id": "urn:sempkm:obj:plain-1",
                    "title": "Legacy RDF Card",
                    "uri": "urn:sempkm:obj:plain-1",
                    "x": 48,
                    "y": 48,
                },
                # Stage 3 enriched RDF node with shaclChips + marginNotes
                {
                    "id": "urn:sempkm:obj:task-1",
                    "title": "Ship Stage 3",
                    "uri": "urn:sempkm:obj:task-1",
                    "x": 360,
                    "y": 48,
                    "storage": "rdf",
                    "collapsed": False,
                    "shaclChips": [{"label": "Status", "value": "In Progress"}],
                    "marginNotes": "Blocked on review",
                },
                # Ephemeral mind-map root + detached draft + sticky note
                {
                    "id": "eph_root_1",
                    "title": "Brainstorm Root",
                    "uri": "",
                    "x": 48,
                    "y": 312,
                    "storage": "ephemeral",
                    "nodeType": "mindmap",
                    "collapsed": True,
                    "color": "slate",
                    "detachedFromUri": "urn:sempkm:obj:old-note-7",
                    "marginNotes": "Detached locally",
                },
                {
                    "id": "eph_child_1",
                    "title": "Child Sticky",
                    "uri": "",
                    "x": 408,
                    "y": 312,
                    "storage": "ephemeral",
                    "nodeType": "sticky",
                    "parentId": "eph_root_1",
                    "collapsed": False,
                    "color": "amber",
                },
            ],
            "edges": [
                {
                    "id": "e-rdf",
                    "source": "urn:sempkm:obj:plain-1",
                    "target": "urn:sempkm:obj:task-1",
                    "predicate": "http://purl.org/dc/terms/references",
                    "label": "References",
                    "edgeKind": "rdf-asserted",
                },
                {
                    "id": "e-inf",
                    "source": "urn:sempkm:obj:task-1",
                    "target": "urn:sempkm:obj:plain-1",
                    "label": "inferred",
                    "inferred": True,
                    "edgeKind": "rdf-inferred",
                },
                {
                    "id": "e-wiki",
                    "source": "urn:sempkm:obj:plain-1",
                    "target": "urn:sempkm:obj:task-1",
                    "edgeKind": "wikilink",
                },
                {
                    "id": "e-mm",
                    "source": "eph_root_1",
                    "target": "eph_child_1",
                    "edgeKind": "mindmap-branch",
                },
                {
                    "id": "e-eph",
                    "source": "eph_child_1",
                    "target": "urn:sempkm:obj:task-1",
                    "edgeKind": "ephemeral-link",
                },
            ],
            "frames": [
                {
                    "id": "frame-group",
                    "title": "Cluster",
                    "mode": "group",
                    "x": 0,
                    "y": 0,
                    "width": 500,
                    "height": 400,
                    "color": "#0d9488",
                    "collapsed": False,
                },
                {
                    "id": "frame-pull",
                    "title": "Active Tasks",
                    "mode": "pull",
                    "x": 540,
                    "y": 0,
                    "width": 520,
                    "height": 420,
                    "color": "#2563eb",
                    "queryConfig": {
                        "filterType": TASK_TYPE,
                        "filterProperty": "urn:sempkm:model:basic-pkm:status",
                        "filterValue": "In Progress",
                    },
                    "collapsed": False,
                },
                {
                    "id": "frame-push",
                    "title": "Mark Done",
                    "mode": "push",
                    "x": 1100,
                    "y": 0,
                    "width": 460,
                    "height": 380,
                    "color": "#16a34a",
                    "assertConfig": {
                        "typeIri": TASK_TYPE,
                        "property": "urn:sempkm:model:basic-pkm:status",
                        "value": "Done",
                    },
                    "collapsed": True,
                },
            ],
            "viewport": {"x": 10, "y": -20, "zoom": 0.75},
        }

        # Validate explicitly via Pydantic models and CanvasService.validate_document
        validated = CanvasService.validate_document(stage3_doc)
        assert isinstance(validated, CanvasDocument)
        assert len(validated.frames or []) == 3
        for frame_dict in stage3_doc["frames"]:
            f_model = CanvasFrame.model_validate(frame_dict)
            assert f_model.mode in ("group", "pull", "push")
        for node_dict in stage3_doc["nodes"]:
            CanvasNode.model_validate(node_dict)
        for edge_dict in stage3_doc["edges"]:
            CanvasEdge.model_validate(edge_dict)

        # Persist and reload via API endpoints
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            create_resp = await ac.post(
                "/api/canvas/sessions",
                json={"name": "Stage 3 Board", "document": stage3_doc},
            )
            assert create_resp.status_code == 200
            sid = create_resp.json()["session_id"]

            get_resp = await ac.get(f"/api/canvas/{sid}")
            assert get_resp.status_code == 200
            loaded_doc = get_resp.json()["document"]

            # Put back updated doc and verify revision increments cleanly
            put_resp = await ac.put(
                f"/api/canvas/{sid}",
                json={"document": loaded_doc, "revision": 1},
            )
            assert put_resp.status_code == 200
            assert put_resp.json()["revision"] == 2

        # Exact round-trip fidelity on all Stage 3 fields
        assert loaded_doc == stage3_doc

        # Plain v1 RDF node did NOT acquire any absent Stage 3 keys
        plain = loaded_doc["nodes"][0]
        for absent in (
            "storage",
            "nodeType",
            "parentId",
            "collapsed",
            "color",
            "detachedFromUri",
            "shaclChips",
            "marginNotes",
        ):
            assert absent not in plain

        # Pydantic model_dump(exclude_none=True) also preserves v1 omission invariant
        dumped_plain = CanvasNode.model_validate(plain).model_dump(exclude_none=True)
        for absent in (
            "storage",
            "nodeType",
            "parentId",
            "collapsed",
            "color",
            "detachedFromUri",
            "shaclChips",
            "marginNotes",
        ):
            assert absent not in dumped_plain


# ---------------------------------------------------------------------------
# 8. Stage 3 Polish: suggest-predicates targetClass + edge.create Undo flow
# ---------------------------------------------------------------------------


class TestStage3PolishBackend:
    @pytest.mark.asyncio
    async def test_suggest_predicates_includes_shacl_target_class(self):
        """GET /api/canvas/suggest-predicates enriches SHACL predicates with targetClass & label."""
        user = _make_user()
        note_iri = "urn:sempkm:obj:note-1"
        forms = _make_sample_forms()

        client = AsyncMock()
        client.query = AsyncMock(
            side_effect=[
                {
                    "results": {
                        "bindings": [
                            {
                                "s": {"type": "uri", "value": note_iri},
                                "type": {"type": "uri", "value": NOTE_TYPE},
                                "src": {"type": "literal", "value": "current"},
                            },
                        ]
                    }
                },
                {"results": {"bindings": []}},
            ]
        )

        shapes_service = AsyncMock()
        shapes_service.get_form_for_type = AsyncMock(return_value=forms[0])
        shapes_service.get_node_shapes = AsyncMock(return_value=forms)

        label_service = AsyncMock()
        label_service.resolve_batch = AsyncMock(
            return_value={
                PROJECT_TYPE: "Project",
                PERSON_TYPE: "Person",
            }
        )

        app = _build_test_app(
            user=user,
            triplestore_client=client,
            shapes_service=shapes_service,
            label_service=label_service,
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.get(
                "/api/canvas/suggest-predicates",
                params={"source_iri": note_iri},
            )
        assert resp.status_code == 200
        preds = resp.json()["predicates"]
        by_iri = {p["predicate"]: p for p in preds}
        assert by_iri["urn:sempkm:model:basic-pkm:project"]["targetClass"] == PROJECT_TYPE
        assert by_iri["urn:sempkm:model:basic-pkm:project"]["targetClassLabel"] == "Project"
        assert by_iri["urn:sempkm:model:basic-pkm:mentions"]["targetClass"] == PERSON_TYPE
        assert by_iri["urn:sempkm:model:basic-pkm:mentions"]["targetClassLabel"] == "Person"
        # Common fallbacks omit targetClass
        assert by_iri["http://purl.org/dc/terms/references"]["targetClass"] is None

    @pytest.mark.asyncio
    async def test_edge_create_undo_endpoint_compensates_edge_triples_and_logs_undo_event(self):
        """edge.create -> POST /browser/events/{encoded_event_iri}/undo deletes all
        sempkm:Edge triples from urn:sempkm:current and appends an edge.create.undo event."""
        from urllib.parse import quote
        from rdflib import URIRef
        from app.browser.events import events_router
        from app.commands.handlers.edge_create import handle_edge_create
        from app.commands.schemas import EdgeCreateParams
        from app.dependencies import get_event_store
        from app.events.store import EventStore

        user = _make_user("owner")
        source_iri = "urn:sempkm:obj:note-a"
        target_iri = "urn:sempkm:obj:note-b"
        pred_iri = "http://purl.org/dc/terms/references"

        # Step 1: Produce real edge.create Operation via command handler
        edge_op = await handle_edge_create(
            EdgeCreateParams(source=source_iri, target=target_iri, predicate=pred_iri),
            base_namespace="urn:sempkm:data:",
        )
        edge_iri = edge_op.affected_iris[0]
        event_iri = "urn:sempkm:event:edge-undo-test-1"

        # Step 2: Simulate triplestore holding the edge.create event graph
        executed_updates: list[str] = []

        async def mock_query(sparql: str) -> dict:
            if "prov:startedAtTime ?timestamp" in sparql and f"GRAPH <{event_iri}>" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {
                                "timestamp": {"type": "literal", "value": "2026-11-29T00:00:00+00:00"},
                                "opType": {"type": "literal", "value": "edge.create"},
                                "affectedIRI": {"type": "uri", "value": iri},
                            }
                            for iri in edge_op.affected_iris
                        ]
                    }
                }
            if "SELECT ?s ?p ?o" in sparql and f"GRAPH <{event_iri}>" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {
                                "s": {"type": "uri", "value": str(s)},
                                "p": {"type": "uri", "value": str(p)},
                                "o": (
                                    {"type": "uri", "value": str(o)}
                                    if isinstance(o, URIRef)
                                    else {"type": "literal", "value": str(o)}
                                ),
                            }
                            for (s, p, o) in edge_op.data_triples
                        ]
                    }
                }
            return {"results": {"bindings": []}}

        client = AsyncMock()
        client.query = AsyncMock(side_effect=mock_query)
        client.begin_transaction = AsyncMock(return_value="http://rdf4j/txn/1")
        client.transaction_update = AsyncMock(
            side_effect=lambda _txn, sparql: executed_updates.append(sparql)
        )
        client.commit_transaction = AsyncMock()
        client.rollback_transaction = AsyncMock()

        label_service = AsyncMock()
        label_service.invalidate = lambda iris: None
        event_store = EventStore(client)

        app = FastAPI()
        app.include_router(events_router, prefix="/browser")
        app.dependency_overrides[get_current_user] = lambda: user
        app.dependency_overrides[get_triplestore_client] = lambda: client
        app.dependency_overrides[get_event_store] = lambda: event_store
        app.dependency_overrides[get_label_service] = lambda: label_service

        encoded_iri = quote(event_iri, safe="")
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.post(f"/browser/events/{encoded_iri}/undo")

        assert resp.status_code == 200, resp.text
        payload = resp.json()
        assert payload["status"] == "ok"
        assert payload["undone_event_iri"] == event_iri
        assert payload["undo_event_iri"].startswith("urn:sempkm:event:")

        # Verify EventStore committed the compensating event + DELETE WHERE for every edge triple
        assert client.commit_transaction.await_count == 1
        assert len(executed_updates) == 1 + len(edge_op.data_triples)

        # First SPARQL update creates the compensating edge.create.undo event graph
        event_insert_sparql = executed_updates[0]
        assert '"edge.create.undo"' in event_insert_sparql
        assert f"<{edge_iri}>" in event_insert_sparql
        assert f"Undo edge.create: {event_iri}" in event_insert_sparql

        # Subsequent SPARQL updates delete all 4 sempkm:Edge triples from urn:sempkm:current
        deletes_joined = "\n".join(executed_updates[1:])
        assert "DELETE WHERE" in deletes_joined
        assert "<urn:sempkm:current>" in deletes_joined
        assert f"<{edge_iri}> <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> <urn:sempkm:Edge>" in deletes_joined
        assert f"<{edge_iri}> <urn:sempkm:source> <{source_iri}>" in deletes_joined
        assert f"<{edge_iri}> <urn:sempkm:target> <{target_iri}>" in deletes_joined
        assert f"<{edge_iri}> <urn:sempkm:predicate> <{pred_iri}>" in deletes_joined

    @pytest.mark.asyncio
    async def test_compound_object_and_edge_create_compensation_preserves_datatypes(self):
        """Undoing an atomic [object.create, edge.create] batch preserves xsd:dateTime
        literal datatypes so RDF4J DELETE WHERE actually removes typed literals."""
        from rdflib import Literal, URIRef
        from rdflib.namespace import XSD
        from app.events.query import EventQueryService

        event_iri = "urn:sempkm:event:cc-batch-1"
        obj_iri = "urn:sempkm:data:Note/new-1"
        edge_iri = "urn:sempkm:data:Edge/e-1"

        client = AsyncMock()
        client.query = AsyncMock(
            side_effect=[
                {
                    "results": {
                        "bindings": [
                            {
                                "timestamp": {"type": "literal", "value": "2026-11-29T00:00:00+00:00"},
                                "opType": {"type": "literal", "value": "edge.create,object.create"},
                                "affectedIRI": {"type": "uri", "value": obj_iri},
                            },
                            {
                                "timestamp": {"type": "literal", "value": "2026-11-29T00:00:00+00:00"},
                                "opType": {"type": "literal", "value": "edge.create,object.create"},
                                "affectedIRI": {"type": "uri", "value": edge_iri},
                            },
                        ]
                    }
                },
                {
                    "results": {
                        "bindings": [
                            {
                                "s": {"type": "uri", "value": obj_iri},
                                "p": {"type": "uri", "value": "http://purl.org/dc/terms/created"},
                                "o": {
                                    "type": "literal",
                                    "value": "2026-11-29T00:00:00+00:00",
                                    "datatype": str(XSD.dateTime),
                                },
                            },
                            {
                                "s": {"type": "uri", "value": edge_iri},
                                "p": {"type": "uri", "value": "urn:sempkm:target"},
                                "o": {"type": "uri", "value": obj_iri},
                            },
                        ]
                    }
                },
            ]
        )

        svc = EventQueryService(client)
        detail = await svc.get_event_detail(event_iri)
        assert detail is not None
        comp = await svc.build_compensation(event_iri, detail)
        assert comp is not None
        assert comp.operation_type == "object.create.undo"
        assert (
            URIRef(obj_iri),
            URIRef("http://purl.org/dc/terms/created"),
            Literal("2026-11-29T00:00:00+00:00", datatype=XSD.dateTime),
        ) in comp.materialize_deletes
        assert (
            URIRef(edge_iri),
            URIRef("urn:sempkm:target"),
            URIRef(obj_iri),
        ) in comp.materialize_deletes

