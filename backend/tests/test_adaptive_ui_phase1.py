"""Unit & API integration tests for Self-Adapting UI Phase 1 (GH #135).

Covers:
1. SpecOracle missing-OPTIONAL-join semantic gap detector & OPTIONAL rewrite
2. Storyboard 2: POST /api/adaptive/proposals, PATCH refinements ("Group by company
   instead", "Include them"), GET /browser/adaptive/preview/{id}, POST .../keep
   with ProvenanceService (actor="ai_copilot") & dashboard view-embed pinning,
   plus Copilot create_view/propose_view action detection.
3. Storyboard 6: Honest fallback — underspecified prompt -> outcome="clarify"
   with generic table fallback & SHACL-derived chips; missing property ->
   outcome="refusal_with_schema_diff" + approve-schema-diff via OntologyService
   with ProvenanceService undo record.
4. Storyboard 1: GET /api/adaptive/suggestions mining EventStore & usage telemetry
   to propose at most 1 ViewSpec with "Why?" evidence, GET /browser/adaptive/suggestion-strip,
   and per-user dismissal persistence in user_settings.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from jinja2_fragments.fastapi import Jinja2Blocks
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import OWL, RDF, RDFS, SH, XSD
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.adaptive.models  # noqa: F401
import app.auth.models  # noqa: F401
import app.context.rules_models  # noqa: F401
import app.dashboard.models  # noqa: F401
import app.workflow.models  # noqa: F401
from app.adaptive.oracle import (
    SpecOracle,
    extract_schema_terms_from_graphs,
    rewrite_sparql_with_optional,
)
from app.adaptive.proposals import _PROPOSAL_CACHE, ProposalService
from app.adaptive.provenance import ProvenanceService
from app.adaptive.router import api_router as adaptive_api_router
from app.adaptive.router import browser_router as adaptive_browser_router
from app.adaptive.telemetry import TelemetryService
from app.api.copilot import _detect_view_action_blocks
from app.auth.dependencies import get_current_user, get_current_user_or_api
from app.auth.models import User
from app.dashboard.service import DashboardService
from app.db.base import Base
from app.ontology.service import OntologyService
from app.services.shapes import NodeShapeForm, PropertyShape


@pytest_asyncio.fixture
async def db_factory(tmp_path):
    db_file = tmp_path / "adaptive_phase1_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory, engine
    await engine.dispose()


@pytest_asyncio.fixture
async def users(db_factory):
    factory, _ = db_factory
    u1 = User(
        id=uuid.uuid4(),
        username="phase1_owner",
        email="owner@example.com",
        display_name="Owner",
        role="owner",
    )
    u2 = User(
        id=uuid.uuid4(),
        username="phase1_other",
        email="other@example.com",
        display_name="Other",
        role="member",
    )
    async with factory() as session:
        session.add_all([u1, u2])
        await session.commit()
        await session.refresh(u1)
        await session.refresh(u2)
    return u1, u2


class FakeTriplestoreClient:
    """In-memory mock triplestore supporting adaptive ViewSpecs, user-types, and seed probes."""

    def __init__(self, *, event_bindings: list[dict] | None = None) -> None:
        self.updates: list[str] = []
        self.adaptive_views: dict[str, str] = {}
        self.event_bindings = event_bindings or []

    async def query(self, sparql: str) -> dict:
        low = sparql.lower()
        if "urn:sempkm:models" in sparql:
            return {"results": {"bindings": [{"modelId": {"value": "crm"}}]}}

        if "urn:sempkm:event:" in sparql and "sempkm:operationtype" in low:
            return {"results": {"bindings": self.event_bindings}}

        if "count(distinct" in low and "crm:contact" in low:
            if "withcontact" in low:
                # Inner join excludes 1 of 4 contacts
                return {"results": {"bindings": [{"cnt": {"value": "3"}}]}}
            return {"results": {"bindings": [{"cnt": {"value": "4"}}]}}

        if "urn:sempkm:adaptive:views" in sparql:
            return {"results": {"bindings": []}}

        if "crm:contact" in low:
            rows = [
                {
                    "s": {"type": "uri", "value": "urn:data:c1"},
                    "firstName": {"type": "literal", "value": "Ana"},
                    "lastName": {"type": "literal", "value": "Ruiz"},
                    "interactionDate": {"type": "literal", "value": "2026-03-10"},
                    "company": {"type": "literal", "value": "Northwind"},
                },
                {
                    "s": {"type": "uri", "value": "urn:data:c2"},
                    "firstName": {"type": "literal", "value": "Ben"},
                    "lastName": {"type": "literal", "value": "Okafor"},
                    "interactionDate": {"type": "literal", "value": "2026-03-15"},
                    "company": {"type": "literal", "value": "Lumen Co"},
                },
            ]
            if "optional" in low and "withcontact" in low:
                rows.append({
                    "s": {"type": "uri", "value": "urn:data:c3"},
                    "firstName": {"type": "literal", "value": "Marcus"},
                    "lastName": {"type": "literal", "value": "Cole"},
                    "company": {"type": "literal", "value": "DataFlow Inc"},
                })
            return {
                "head": {"vars": ["s", "firstName", "lastName", "interactionDate", "company"]},
                "results": {"bindings": rows},
            }

        if "urn:sempkm:model:test:book" in low:
            return {
                "head": {"vars": ["s", "title", "status"]},
                "results": {
                    "bindings": [
                        {
                            "s": {"type": "uri", "value": "urn:data:b1"},
                            "title": {"type": "literal", "value": "The Dispossessed"},
                            "status": {"type": "literal", "value": "reading"},
                        }
                    ]
                },
            }

        return {"head": {"vars": []}, "results": {"bindings": []}}

    async def update(self, sparql: str) -> None:
        self.updates.append(sparql)


def _build_phase1_shapes_and_schema():
    CRM = Namespace("urn:sempkm:model:crm:")
    TEST = Namespace("urn:sempkm:model:test:")
    DCTERMS = Namespace("http://purl.org/dc/terms/")

    ont = Graph()
    for cls, lbl in [
        (CRM.Contact, "Contact"),
        (CRM.Company, "Company"),
        (CRM.Interaction, "Interaction"),
        (TEST.Book, "Book"),
    ]:
        ont.add((cls, RDF.type, OWL.Class))
        ont.add((cls, RDFS.label, Literal(lbl)))

    for prop, lbl in [
        (CRM.firstName, "First Name"),
        (CRM.lastName, "Last Name"),
        (CRM.worksAt, "Works At"),
        (CRM.withContact, "With Contact"),
        (CRM.interactionDate, "Date"),
        (TEST.status, "Status"),
        (TEST.topic, "Topic"),
        (DCTERMS.title, "Title"),
    ]:
        ont.add((prop, RDF.type, OWL.DatatypeProperty))
        ont.add((prop, RDFS.label, Literal(lbl)))

    schema = extract_schema_terms_from_graphs(
        ontology=ont,
        prefixes={"crm": str(CRM), "test": str(TEST), "dcterms": str(DCTERMS)},
    )

    shapes = [
        NodeShapeForm(
            shape_iri=str(CRM.ContactShape),
            target_class=str(CRM.Contact),
            label="Contact Shape",
            properties=[
                PropertyShape(path=str(CRM.firstName), name="First Name", datatype=str(XSD.string), min_count=1),
                PropertyShape(path=str(CRM.lastName), name="Last Name", datatype=str(XSD.string), min_count=1),
                PropertyShape(path=str(CRM.worksAt), name="Works At", target_class=str(CRM.Company)),
            ],
        ),
        NodeShapeForm(
            shape_iri=str(CRM.InteractionShape),
            target_class=str(CRM.Interaction),
            label="Interaction Shape",
            properties=[
                PropertyShape(path=str(CRM.withContact), name="With Contact", target_class=str(CRM.Contact)),
                PropertyShape(path=str(CRM.interactionDate), name="Date", datatype=str(XSD.date)),
            ],
        ),
        NodeShapeForm(
            shape_iri=str(TEST.BookShape),
            target_class=str(TEST.Book),
            label="Book Shape",
            properties=[
                PropertyShape(path=str(DCTERMS.title), name="Title", datatype=str(XSD.string), min_count=1),
                PropertyShape(
                    path=str(TEST.status),
                    name="Status",
                    datatype=str(XSD.string),
                    in_values=["to-read", "reading", "finished"],
                ),
                PropertyShape(path=str(TEST.topic), name="Topic", datatype=str(XSD.string)),
            ],
        ),
    ]
    return schema, shapes


def _build_test_app(db_factory, active_user_holder: dict, client: FakeTriplestoreClient):
    factory, _ = db_factory
    schema, shapes = _build_phase1_shapes_and_schema()

    shapes_service = AsyncMock()
    shapes_service.get_node_shapes = AsyncMock(return_value=shapes)
    shapes_service.clear_cache = lambda: None

    oracle = SpecOracle(triplestore_client=client, shapes_service=shapes_service)
    oracle.load_live_schema = AsyncMock(return_value=schema)  # type: ignore[method-assign]

    dash_svc = DashboardService(factory)
    prov_svc = ProvenanceService(
        factory,
        dashboard_service=dash_svc,
        triplestore_client=client,
    )
    telem_svc = TelemetryService(factory)
    ont_svc = OntologyService(client)

    proposal_svc = ProposalService(
        session_factory=factory,
        oracle=oracle,
        provenance_service=prov_svc,
        telemetry_service=telem_svc,
        shapes_service=shapes_service,
        ontology_service=ont_svc,
        dashboard_service=dash_svc,
        triplestore_client=client,
    )

    app = FastAPI()
    templates_dir = Path(__file__).resolve().parents[1] / "app" / "templates"
    app.state.templates = Jinja2Blocks(directory=templates_dir)
    from app.template_helpers import init_template_helpers
    init_template_helpers(app)
    app.state.async_session_factory = factory
    app.state.triplestore_client = client
    app.state.spec_oracle = oracle
    app.state.provenance_service = prov_svc
    app.state.telemetry_service = telem_svc
    app.state.dashboard_service = dash_svc
    app.state.shapes_service = shapes_service
    app.state.ontology_service = ont_svc
    app.state.proposal_service = proposal_svc

    app.include_router(adaptive_api_router)
    app.include_router(adaptive_browser_router)

    async def _user():
        return active_user_holder["user"]

    app.dependency_overrides[get_current_user] = _user
    app.dependency_overrides[get_current_user_or_api] = _user
    return app, proposal_svc, prov_svc, dash_svc


@pytest.mark.asyncio
async def test_oracle_missing_optional_join_detector_and_rewrite():
    schema, _ = _build_phase1_shapes_and_schema()
    client = FakeTriplestoreClient()
    oracle = SpecOracle(triplestore_client=client)

    inner_sparql = (
        "SELECT ?s ?firstName ?interactionDate WHERE {\n"
        "  ?s a <urn:sempkm:model:crm:Contact> .\n"
        "  OPTIONAL { ?s <urn:sempkm:model:crm:firstName> ?firstName }\n"
        "  ?interaction <urn:sempkm:model:crm:withContact> ?s .\n"
        "  ?interaction <urn:sempkm:model:crm:interactionDate> ?interactionDate .\n"
        '  FILTER(?interactionDate < "2026-10-12"^^<http://www.w3.org/2001/XMLSchema#date>)\n'
        "}"
    )

    res = await oracle.validate_view_spec(
        {
            "label": "Stale contacts",
            "target_class": "urn:sempkm:model:crm:Contact",
            "renderer_type": "card",
            "columns": ["firstName", "interactionDate"],
            "sparql_query": inner_sparql,
        },
        schema=schema,
        dry_run=True,
    )
    assert res.valid is True
    assert len(res.semantic_gaps) == 1
    gap = res.semantic_gaps[0]
    assert gap["code"] == "missing_optional_join"
    assert gap["action_label"] == "Include them"
    assert gap["excluded_count"] == 1
    assert "OPTIONAL" in gap["rewritten_sparql"]

    # Re-validating rewritten query has zero missing_optional_join gaps
    res_opt = await oracle.validate_view_spec(
        {
            "label": "Stale contacts",
            "target_class": "urn:sempkm:model:crm:Contact",
            "renderer_type": "card",
            "columns": ["firstName", "interactionDate"],
            "sparql_query": gap["rewritten_sparql"],
        },
        schema=schema,
        dry_run=True,
    )
    assert res_opt.valid is True
    assert res_opt.semantic_gaps == []

    # Direct helper smoke test with semicolon shorthand
    rewritten_semi = rewrite_sparql_with_optional(
        "SELECT ?s ?title ?status WHERE { ?s a <urn:sempkm:model:test:Book> ; "
        "<http://purl.org/dc/terms/title> ?title ; <urn:sempkm:model:test:status> ?status . }",
        predicate_iri="urn:sempkm:model:test:status",
    )
    assert "OPTIONAL" in rewritten_semi


@pytest.mark.asyncio
async def test_storyboard2_ask_refine_preview_and_keep_with_pin(db_factory, users):
    _PROPOSAL_CACHE.clear()
    u1, u2 = users
    client = FakeTriplestoreClient()
    holder = {"user": u1}
    app, _, prov_svc, dash_svc = _build_test_app(db_factory, holder, client)

    dash = await dash_svc.create(user_id=u1.id, name="CRM Home", layout="gridstack", blocks=[])

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1. Propose view
        r1 = await ac.post(
            "/api/adaptive/proposals",
            json={"prompt": "Show me people I haven't contacted in 60 days, as cards"},
        )
        assert r1.status_code == 201
        p1 = r1.json()
        assert p1["outcome"] == "proposal"
        assert p1["spec"]["renderer_type"] == "card"
        assert p1["plain_language_reading"]
        assert len(p1["semantic_gaps"]) == 1
        assert p1["semantic_gaps"][0]["action_label"] == "Include them"
        pid = p1["proposal_id"]

        # 2. Refine: Group by company instead
        r2 = await ac.patch(
            f"/api/adaptive/proposals/{pid}",
            json={"prompt": "Group by company instead"},
        )
        assert r2.status_code == 200
        p2 = r2.json()
        assert p2["spec"]["group_by"] == "company"
        assert "company" in p2["spec"]["columns"]

        # 3. Refine: Include them (OPTIONAL rewrite)
        r3 = await ac.patch(
            f"/api/adaptive/proposals/{pid}",
            json={"include_optional": True, "prompt": "Include them"},
        )
        assert r3.status_code == 200
        p3 = r3.json()
        assert p3["semantic_gaps"] == []
        assert "OPTIONAL" in p3["spec"]["sparql_query"]
        assert len(p3["preview_rows"]) == 3  # includes Marcus Cole from mock

        # 4. Browser preview renders dashed-amber shell with zero inline handlers
        prev_resp = await ac.get(
            f"/browser/adaptive/preview/{pid}",
            headers={"HX-Request": "true"},
        )
        assert prev_resp.status_code == 200
        assert "adaptive-ai-dashed" in prev_resp.text
        assert "onclick=" not in prev_resp.text.lower()

        # 5. Cross-user isolation
        holder["user"] = u2
        r_forbid = await ac.get(f"/api/adaptive/proposals/{pid}")
        assert r_forbid.status_code == 403
        holder["user"] = u1

        # 6. Keep with actor="ai_copilot" and pin_to_dashboard_id
        r_keep = await ac.post(
            f"/api/adaptive/proposals/{pid}/keep",
            json={"label": "Stale Contacts", "pin_to_dashboard_id": dash.id},
        )
        assert r_keep.status_code == 200
        kept = r_keep.json()
        assert kept["outcome"] == "kept"
        assert kept["kept_spec_iri"].startswith("urn:sempkm:adaptive:view:")
        assert kept["pinned_dashboard_id"] == dash.id

    history = await prov_svc.list_history(u1.id)
    assert any(h.actor == "ai_copilot" and h.spec_kind == "view_spec" for h in history)
    assert any(h.actor == "ai_copilot" and h.spec_kind == "dashboard_spec" for h in history)

    updated_dash = await dash_svc.get(uuid.UUID(dash.id))
    assert updated_dash is not None
    assert len(updated_dash.blocks) == 1
    assert updated_dash.blocks[0]["type"] == "view-embed"
    assert updated_dash.blocks[0]["config"]["spec_iri"] == kept["kept_spec_iri"]


@pytest.mark.asyncio
async def test_storyboard6_clarify_and_refusal_with_schema_diff(db_factory, users):
    _PROPOSAL_CACHE.clear()
    u1, _ = users
    client = FakeTriplestoreClient()
    holder = {"user": u1}
    app, _, prov_svc, _ = _build_test_app(db_factory, holder, client)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1. Underspecified board prompt -> outcome="clarify"
        r_clarify = await ac.post(
            "/api/adaptive/proposals",
            json={"prompt": "a board for my reading"},
        )
        assert r_clarify.status_code == 201
        c_data = r_clarify.json()
        assert c_data["outcome"] == "clarify"
        assert c_data["spec"] is None
        assert c_data["fallback_view"]["spec_iri"] == "urn:sempkm:view:generic-table"
        assert c_data["fallback_view"]["target_class"] == "urn:sempkm:model:test:Book"
        chip_labels = [ch["label"] for ch in c_data["clarify_chips"]]
        assert "Group by Status" in chip_labels
        assert "Group by Topic" in chip_labels

        # 2. Clicking a clarifying chip turns it into a validated kanban ViewSpec
        status_chip = next(ch for ch in c_data["clarify_chips"] if ch["label"] == "Group by Status")
        r_board = await ac.patch(
            f"/api/adaptive/proposals/{c_data['proposal_id']}",
            json={
                "clarify_property_path": status_chip["property_path"],
                "renderer_type": "kanban",
            },
        )
        assert r_board.status_code == 200
        b_data = r_board.json()
        assert b_data["outcome"] == "proposal"
        assert b_data["spec"]["renderer_type"] == "kanban"
        assert b_data["spec"]["group_by"] == "status"

        # 3. Missing property -> outcome="refusal_with_schema_diff", no fabricated spec
        r_refuse = await ac.post(
            "/api/adaptive/proposals",
            json={
                "prompt": "now a timeline by date finished",
                "target_class": "urn:sempkm:model:test:Book",
            },
        )
        assert r_refuse.status_code == 201
        ref_data = r_refuse.json()
        assert ref_data["outcome"] == "refusal_with_schema_diff"
        assert ref_data["spec"] is None
        assert ref_data["schema_diff"] is not None
        assert "dateFinished" in ref_data["schema_diff"]["turtle_diff"]
        assert "owl:DatatypeProperty" in ref_data["schema_diff"]["turtle_diff"]
        assert "sh:property" in ref_data["schema_diff"]["turtle_diff"]

        # 4. Approve schema diff -> adds OWL+SHACL property via OntologyService + ProvenanceService
        r_approve = await ac.post(
            f"/api/adaptive/proposals/{ref_data['proposal_id']}/approve-schema-diff",
            json={},
        )
        assert r_approve.status_code == 200
        app_data = r_approve.json()
        assert app_data["schema_diff"]["approved"] is True
        assert app_data["schema_diff"]["created_property_iri"].startswith("urn:sempkm:user-types:")
        assert app_data["outcome"] == "proposal"
        assert app_data["spec"]["renderer_type"] == "timeline"

    # Verify triplestore received both OWL property and SHACL property shape inserts
    assert any("owl:DatatypeProperty" in u or "2002/07/owl#DatatypeProperty" in u for u in client.updates)
    assert any("ns/shacl#NodeShape" in u for u in client.updates)

    # Verify ProvenanceService recorded undoable entry
    history = await prov_svc.list_history(u1.id)
    assert any(h.undo_patch.get("op") == "delete_user_property" for h in history)


@pytest.mark.asyncio
async def test_storyboard1_elective_suggestion_and_per_user_dismissal(db_factory, users):
    _PROPOSAL_CACHE.clear()
    u1, u2 = users
    event_bindings = [
        {
            "event": {"value": "urn:sempkm:event:ev-1"},
            "ts": {"value": "2026-12-11T05:00:00+00:00"},
            "op": {"value": "object.patch"},
            "desc": {"value": "Updated Book status to reading"},
            "affected": {"value": "urn:data:b1"},
            "type": {"value": "urn:sempkm:model:test:Book"},
            "objLabel": {"value": "The Dispossessed"},
        },
        {
            "event": {"value": "urn:sempkm:event:ev-2"},
            "ts": {"value": "2026-12-11T05:05:00+00:00"},
            "op": {"value": "object.patch"},
            "desc": {"value": "Updated Book status to finished"},
            "affected": {"value": "urn:data:b2"},
            "type": {"value": "urn:sempkm:model:test:Book"},
            "objLabel": {"value": "Piranesi"},
        },
    ]
    client = FakeTriplestoreClient(event_bindings=event_bindings)
    holder = {"user": u1}
    app, _, _, _ = _build_test_app(db_factory, holder, client)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1. User 1 sees at most 1 additive ViewSpec with concrete "Why?" event evidence
        r1 = await ac.get("/api/adaptive/suggestions")
        assert r1.status_code == 200
        sug = r1.json()["suggestion"]
        assert sug is not None
        assert sug["spec"]["renderer_type"] == "table"
        assert len(sug["evidence"]) == 2
        assert sug["evidence"][0]["event_iri"] == "urn:sempkm:event:ev-1"
        assert sug["evidence"][0]["timestamp"] == "2026-12-11T05:00:00+00:00"
        assert "Book" in sug["evidence"][0]["summary"]

        # 2. Browser suggestion strip partial renders cleanly under strict CSP
        strip_resp = await ac.get("/browser/adaptive/suggestion-strip")
        assert strip_resp.status_code == 200
        assert "adaptive-suggestion-card" in strip_resp.text
        assert "Why?" in strip_resp.text
        assert "onclick=" not in strip_resp.text.lower()

        # 3. Dismiss persists per user in user_settings
        r_dis = await ac.post(f"/api/adaptive/suggestions/{sug['suggestion_id']}/dismiss")
        assert r_dis.status_code == 200
        assert r_dis.json()["status"] == "dismissed"

        r_after = await ac.get("/api/adaptive/suggestions")
        assert r_after.status_code == 200
        assert r_after.json()["suggestion"] is None

        # 4. Different user still sees their suggestion
        holder["user"] = u2
        r_u2 = await ac.get("/api/adaptive/suggestions")
        assert r_u2.status_code == 200
        assert r_u2.json()["suggestion"] is not None


def test_copilot_detects_propose_view_and_create_view_blocks():
    text = (
        "Here is your view.\n\n"
        "```json\n"
        '{"action": "create_view", "prompt": "stale contacts", "view": {"label": "Stale", "renderer_type": "card", "sparql_query": "SELECT ?s WHERE { ?s ?p ?o }"}}\n'
        "```\n"
    )
    blocks = _detect_view_action_blocks(text)
    assert len(blocks) == 1
    assert blocks[0][0]["action"] == "create_view"
    assert blocks[0][0]["view"]["renderer_type"] == "card"


@pytest.mark.asyncio
async def test_revert_approved_schema_diff_deletes_user_property(db_factory, users):
    _PROPOSAL_CACHE.clear()
    u1, _ = users
    client = FakeTriplestoreClient()
    holder = {"user": u1}
    app, _, prov_svc, _ = _build_test_app(db_factory, holder, client)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        r_refuse = await ac.post(
            "/api/adaptive/proposals",
            json={
                "prompt": "now a timeline by date finished",
                "target_class": "urn:sempkm:model:test:Book",
            },
        )
        assert r_refuse.status_code == 201
        ref_data = r_refuse.json()

        r_approve = await ac.post(
            f"/api/adaptive/proposals/{ref_data['proposal_id']}/approve-schema-diff",
            json={},
        )
        assert r_approve.status_code == 200
        app_data = r_approve.json()
        prop_iri = app_data["schema_diff"]["created_property_iri"]
        shape_iri = app_data["schema_diff"]["created_shape_iri"]

    history = await prov_svc.list_history(u1.id)
    record = next(h for h in history if h.undo_patch.get("op") == "delete_user_property")
    assert record.reverted_at is None

    updates_before = len(client.updates)
    outcome = await prov_svc.revert(uuid.UUID(record.id), u1.id)
    assert outcome is not None
    reverted, compensating = outcome
    assert reverted.reverted_at is not None
    assert compensating.operation == "revert"

    revert_updates = client.updates[updates_before:]
    assert len(revert_updates) == 3
    # 1. Remove sh:property blank node on shape_iri with sh:path prop_iri
    assert f"<{shape_iri}>" in revert_updates[0]
    assert "http://www.w3.org/ns/shacl#property" in revert_updates[0]
    assert "http://www.w3.org/ns/shacl#path" in revert_updates[0]
    assert f"<{prop_iri}>" in revert_updates[0]
    assert "urn:sempkm:user-types" in revert_updates[0]
    # 2. Remove <prop_iri> ?p ?o and ?s ?p <prop_iri> from urn:sempkm:user-types
    assert any(
        "DELETE WHERE" in u and f"<{prop_iri}> ?p ?o" in u and "urn:sempkm:user-types" in u
        for u in revert_updates
    )
    assert any(
        "DELETE WHERE" in u and f"?s ?p <{prop_iri}>" in u and "urn:sempkm:user-types" in u
        for u in revert_updates
    )


@pytest.mark.asyncio
async def test_unconditional_safe_iri_validation_in_schema_diff_and_oracle(db_factory, users):
    _PROPOSAL_CACHE.clear()
    u1, _ = users
    client = FakeTriplestoreClient()
    holder = {"user": u1}
    app, proposal_svc, _, _ = _build_test_app(db_factory, holder, client)

    # Create a schema-diff proposal with empty target_class (domain_iri=None)
    from app.adaptive.proposals import ProposalRecord

    pid = "unsafe-iri-test"
    rec = ProposalRecord(
        proposal_id=pid,
        user_id=str(u1.id),
        prompt="test",
        outcome="refusal_with_schema_diff",
        status="refused",
        schema_diff={
            "target_class": "",
            "property_name": "Custom Field",
            "prop_type": "datatype",
            "datatype_iri": "http://www.w3.org/2001/XMLSchema#string",
        },
    )
    await proposal_svc._save_proposal(rec)

    # Injecting invalid datatype_iri must raise ValueError (HTTP 400) BEFORE OntologyService runs
    updates_before = len(client.updates)
    with pytest.raises(ValueError):
        await proposal_svc.approve_schema_diff(
            proposal_id=pid,
            user_id=u1.id,
            datatype_iri="http://evil.example/x> . } ; DROP ALL ; #",
        )
    assert len(client.updates) == updates_before

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        r_bad = await ac.post(
            f"/api/adaptive/proposals/{pid}/approve-schema-diff",
            json={"datatype_iri": "not-a-valid-iri"},
        )
        assert r_bad.status_code == 400
    assert len(client.updates) == updates_before

    # Oracle _detect_missing_optional_joins must validate effective_target_class with safe_iri
    recorded_queries: list[str] = []

    class SpyClient:
        async def query(self, sparql: str) -> dict:
            recorded_queries.append(sparql)
            return {"results": {"bindings": []}}

    oracle = SpecOracle(triplestore_client=SpyClient())
    res = await oracle.validate_view_spec(
        {
            "label": "Test",
            "target_class": "http://evil.example/Class> . } ; SELECT * WHERE { ?x ?y ?z",
            "renderer_type": "table",
            "columns": ["title"],
            "sparql_query": "SELECT ?s ?title WHERE { ?s <http://purl.org/dc/terms/title> ?title . }",
        },
        dry_run=False,
    )
    assert res is not None
    assert not any("evil.example" in q for q in recorded_queries)


@pytest.mark.asyncio
async def test_proposal_cache_bound_compact_persistence_and_whitespace_prompt(db_factory, users):
    from collections import OrderedDict
    from sqlalchemy import select
    from app.adaptive.proposals import ProposalRecord, _MAX_PROPOSAL_CACHE_SIZE
    from app.auth.models import UserSetting

    _PROPOSAL_CACHE.clear()
    u1, _ = users
    client = FakeTriplestoreClient()
    holder = {"user": u1}
    app, proposal_svc, _, _ = _build_test_app(db_factory, holder, client)
    factory, _ = db_factory

    # 1. _PROPOSAL_CACHE is a bounded OrderedDict evicting oldest above 500
    assert isinstance(_PROPOSAL_CACHE, OrderedDict)
    for i in range(_MAX_PROPOSAL_CACHE_SIZE + 5):
        await proposal_svc._save_proposal(
            ProposalRecord(
                proposal_id=f"p-{i:04d}",
                user_id=str(u1.id),
                prompt=f"prompt {i}",
            )
        )
    assert len(_PROPOSAL_CACHE) == _MAX_PROPOSAL_CACHE_SIZE
    assert "p-0000" not in _PROPOSAL_CACHE
    assert f"p-{_MAX_PROPOSAL_CACHE_SIZE + 4:04d}" in _PROPOSAL_CACHE

    # 2. _save_proposal trims progressively without mid-JSON slicing
    huge_rec = ProposalRecord(
        proposal_id="huge-prop-1",
        user_id=str(u1.id),
        prompt="A" * 2000,
        plain_language_reading="R" * 1000,
        spec={
            "label": "Contacts",
            "renderer_type": "table",
            "target_class": "urn:sempkm:model:crm:Contact",
            "columns": ["firstName"],
            "sparql_query": "SELECT ?s ?firstName WHERE { ?s a <urn:sempkm:model:crm:Contact> . OPTIONAL { ?s <urn:sempkm:model:crm:firstName> ?firstName } }",
        },
        preview_rows=[{"s": f"urn:data:{i}", "firstName": "X" * 200} for i in range(25)],
        history=[{"event": "step", "detail": "H" * 300} for _ in range(15)],
        oracle={"valid": True, "issues": [{"message": "M" * 400} for _ in range(10)]},
    )
    await proposal_svc._save_proposal(huge_rec)

    async with factory() as session:
        row = (
            await session.execute(
                select(UserSetting).where(
                    UserSetting.user_id == u1.id,
                    UserSetting.key == "adaptive.proposal.huge-prop-1",
                )
            )
        ).scalar_one()
        assert len(row.value.encode("utf-8")) <= 4096
        parsed = json.loads(row.value)
        assert parsed["proposal_id"] == "huge-prop-1"
        assert parsed["spec"]["sparql_query"] == huge_rec.spec["sparql_query"]

    _PROPOSAL_CACHE.clear()
    loaded = await proposal_svc.get_proposal("huge-prop-1", u1.id)
    assert loaded is not None
    assert loaded.spec is not None
    assert loaded.spec["sparql_query"] == huge_rec.spec["sparql_query"]

    # If still > 4096 bytes even after trimming non-essential fields, ValueError is raised
    impossible_rec = ProposalRecord(
        proposal_id="impossible-prop",
        user_id=str(u1.id),
        prompt="valid prompt",
        spec={
            "label": "Huge",
            "renderer_type": "table",
            "sparql_query": "SELECT ?s WHERE { ?s ?p ?o . # " + ("x" * 5000) + "\n}",
        },
    )
    with pytest.raises(ValueError):
        await proposal_svc._save_proposal(impossible_rec)

    # 3. Whitespace-only or empty prompt rejected with HTTP 422
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        r_ws = await ac.post("/api/adaptive/proposals", json={"prompt": "   \t\n  "})
        assert r_ws.status_code == 422
        r_empty = await ac.post("/api/adaptive/proposals", json={"prompt": ""})
        assert r_empty.status_code == 422
        r_blank_body = await ac.post("/api/adaptive/proposals", json={})
        assert r_blank_body.status_code == 422
        # Explicit spec without prompt remains valid
        r_spec = await ac.post(
            "/api/adaptive/proposals",
            json={
                "spec": {
                    "label": "Explicit Contacts",
                    "target_class": "urn:sempkm:model:crm:Contact",
                    "renderer_type": "table",
                    "columns": ["firstName"],
                    "sparql_query": "SELECT ?s ?firstName WHERE { ?s a <urn:sempkm:model:crm:Contact> . OPTIONAL { ?s <urn:sempkm:model:crm:firstName> ?firstName } }",
                }
            },
        )
        assert r_spec.status_code == 201
