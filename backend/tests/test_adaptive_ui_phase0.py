"""Unit & API integration tests for Self-Adapting UI Phase 0.

Covers:
1. Validator targetClass constant alignment + legacy predicate detection
2. Manifest entrypoints.templates placeholder resolution & path safety
3. SpecOracle (SPARQL parse, projection coverage, renderer/block/step checks,
   OWL/SHACL schema conformance, dry-run probe, plain-language reading)
4. Provenance stamping, Workspace History revert, & immutable Everything directory
5. Element Usage Telemetry (open/dwell/query) & durable WorkflowRun persistence
6. Model-Edit Benchmark corpus & evaluator (including untouched-triple
   invariance, repair iterations, and honest refusal)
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
from rdflib.namespace import OWL, RDF, RDFS, SH
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.adaptive.models  # noqa: F401
import app.auth.models  # noqa: F401
import app.context.rules_models  # noqa: F401
import app.dashboard.models  # noqa: F401
import app.workflow.models  # noqa: F401
from app.adaptive.benchmark import (
    DEFAULT_BENCHMARK_CORPUS,
    check_untouched_triple_invariance,
    evaluate_benchmark,
)
from app.adaptive.oracle import SpecOracle, extract_schema_terms_from_graphs
from app.adaptive.provenance import ProvenanceService
from app.adaptive.router import api_router as adaptive_api_router
from app.adaptive.router import browser_router as adaptive_browser_router
from app.adaptive.telemetry import TelemetryService
from app.auth.dependencies import get_current_user, get_current_user_or_api
from app.auth.models import User
from app.context.rules_engine import RulesEngine
from app.dashboard.service import DashboardService
from app.db.base import Base
from app.models.loader import ModelArchive
from app.models.manifest import ManifestEntrypoints, ManifestSchema
from app.models.validator import SEMPKM_TARGET_CLASS, validate_archive
from app.rdf.namespaces import SEMPKM_VOCAB
from app.sparql.query_service import PromotedViewData, SavedQueryData
from app.views.service import ViewSpec
from app.workflow.router import api_router as workflow_api_router
from app.workflow.router import browser_router as workflow_browser_router
from app.workflow.service import WorkflowService


@pytest_asyncio.fixture
async def db_factory(tmp_path):
    db_file = tmp_path / "adaptive_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory, engine, db_file
    await engine.dispose()


@pytest_asyncio.fixture
async def test_user(db_factory):
    factory, _, _ = db_factory
    user = User(
        id=uuid.uuid4(),
        username="adaptive_tester",
        email="adaptive@example.com",
        display_name="Adaptive Tester",
        role="owner",
    )
    async with factory() as session:
        session.add(user)
        await session.commit()
        await session.refresh(user)
    return user


def _build_test_schema():
    M = Namespace("urn:sempkm:model:test:")
    DCTERMS = Namespace("http://purl.org/dc/terms/")
    FOAF = Namespace("http://xmlns.com/foaf/0.1/")
    ont = Graph()
    ont.add((M.Project, RDF.type, OWL.Class))
    ont.add((M.Project, RDFS.label, Literal("Project")))
    ont.add((M.Task, RDF.type, OWL.Class))
    ont.add((M.Task, RDFS.label, Literal("Task")))
    ont.add((M.Person, RDF.type, OWL.Class))
    ont.add((M.Person, RDFS.label, Literal("Person")))
    ont.add((M.status, RDF.type, OWL.DatatypeProperty))
    ont.add((M.status, RDFS.label, Literal("Status")))
    ont.add((M.priority, RDF.type, OWL.DatatypeProperty))
    ont.add((M.priority, RDFS.label, Literal("Priority")))
    ont.add((M.assignedTo, RDF.type, OWL.ObjectProperty))
    ont.add((M.assignedTo, RDFS.label, Literal("Assigned To")))
    ont.add((DCTERMS.title, RDF.type, OWL.DatatypeProperty))
    ont.add((FOAF.name, RDF.type, OWL.DatatypeProperty))

    shp = Graph()
    ps = URIRef("urn:sempkm:model:test:TaskShape")
    shp.add((ps, RDF.type, SH.NodeShape))
    shp.add((ps, SH.targetClass, M.Task))

    schema = extract_schema_terms_from_graphs(
        ont, shp, prefixes={"t": "urn:sempkm:model:test:"}
    )
    schema.view_iris.add("urn:sempkm:model:test:view-tasks")
    schema.dashboard_ids.add("11111111-1111-1111-1111-111111111111")
    return schema


# ---------------------------------------------------------------------------
# 1. Validator & Manifest
# ---------------------------------------------------------------------------


def test_validator_catches_legacy_target_class_predicate():
    assert SEMPKM_TARGET_CLASS == URIRef("urn:sempkm:vocab:targetClass")
    assert SEMPKM_TARGET_CLASS == SEMPKM_VOCAB.targetClass

    ns = "urn:sempkm:model:test-model:"
    M = Namespace(ns)
    ont = Graph()
    ont.add((M.Note, RDF.type, OWL.Class))
    ont.add((M.Note, RDFS.label, Literal("Note")))

    views = Graph()
    views.add((M["v1"], RDF.type, SEMPKM_VOCAB.ViewSpec))
    views.add((M["v1"], URIRef("urn:sempkm:targetClass"), M.Note))

    manifest = ManifestSchema(
        modelId="test-model",
        version="1.0.0",
        name="Test Model",
        namespace=ns,
    )
    archive = ModelArchive(
        manifest=manifest,
        ontology=ont,
        shapes=Graph(),
        views=views,
        seed=None,
        rules=None,
        docs="Docs",
    )
    report = validate_archive(archive)
    assert not report.is_valid
    assert any(e.rule == "legacy-target-class-predicate" for e in report.errors)


def test_manifest_templates_entrypoint_placeholder_and_validation():
    schema = ManifestSchema(
        manifest_version="2.0",
        modelId="my-model",
        version="1.0.0",
        name="My Model",
        namespace="urn:sempkm:model:my-model:",
        entrypoints=ManifestEntrypoints(templates="templates/{modelId}.json"),
    )
    assert schema.entrypoints.templates == "templates/my-model.json"

    with pytest.raises(ValueError, match="relative path"):
        ManifestSchema(
            manifest_version="2.0",
            modelId="my-model",
            version="1.0.0",
            name="My Model",
            namespace="urn:sempkm:model:my-model:",
            entrypoints=ManifestEntrypoints(templates="../escape.json"),
        )


# ---------------------------------------------------------------------------
# 2. SpecOracle
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_oracle_valid_view_spec_with_plain_language_reading():
    schema = _build_test_schema()
    oracle = SpecOracle()
    spec = {
        "label": "Active Tasks",
        "target_class": "urn:sempkm:model:test:Task",
        "renderer_type": "table",
        "columns": ["title", "status", "assignee"],
        "sort_default": "priority",
        "sparql_query": (
            "SELECT ?s ?title ?status ?priority ?assignee WHERE { "
            "?s a <urn:sempkm:model:test:Task> ; "
            "<http://purl.org/dc/terms/title> ?title ; "
            "<urn:sempkm:model:test:status> ?status . "
            'FILTER(?status != "done") . '
            "OPTIONAL { ?s <urn:sempkm:model:test:priority> ?priority } . "
            "OPTIONAL { ?s <urn:sempkm:model:test:assignedTo> ?p . "
            "?p <http://xmlns.com/foaf/0.1/name> ?assignee } "
            "} ORDER BY DESC(?priority) LIMIT 25"
        ),
    }
    res = await oracle.validate_view_spec(spec, schema=schema)
    assert res.valid, [i.to_dict() for i in res.issues]
    assert set(["s", "title", "status", "priority", "assignee"]).issubset(
        set(res.projected_variables)
    )
    assert "urn:sempkm:model:test:Task" in res.referenced_classes
    assert "urn:sempkm:model:test:assignedTo" in res.referenced_predicates
    assert res.unknown_classes == []
    assert res.unknown_predicates == []

    reading = res.plain_language_reading
    assert "Task" in reading
    assert "table" in reading
    assert "title, status, assignee" in reading
    assert "filtered by" in reading
    assert "ordered by" in reading
    assert "25" in reading


@pytest.mark.asyncio
async def test_oracle_rejects_bad_sparql_columns_renderer_and_unknown_terms():
    schema = _build_test_schema()
    oracle = SpecOracle()

    # 1. Syntax error
    r_syntax = await oracle.validate_view_spec(
        {"renderer_type": "table", "sparql_query": "SELECT ?s WHERE { ?s ?p "},
        schema=schema,
    )
    assert not r_syntax.valid
    assert any(i.code == "sparql_syntax_error" for i in r_syntax.issues)

    # 2. Write query forbidden
    r_write = await oracle.validate_view_spec(
        {"renderer_type": "table", "sparql_query": "INSERT DATA { <a> <b> <c> }"},
        schema=schema,
    )
    assert not r_write.valid
    assert any(i.code == "sparql_write_forbidden" for i in r_write.issues)

    # 3. Missing column in SELECT + invalid renderer + unknown predicate/class
    r_bad = await oracle.validate_view_spec(
        {
            "renderer_type": "hologram",
            "target_class": "urn:sempkm:model:test:BogusClass",
            "columns": ["title", "missingCol"],
            "sparql_query": (
                "SELECT ?s ?title WHERE { "
                "?s a <urn:sempkm:model:test:BogusClass> ; "
                "<http://purl.org/dc/terms/title> ?title ; "
                "<urn:sempkm:model:test:nonExistentProp> ?x . }"
            ),
        },
        schema=schema,
    )
    assert not r_bad.valid
    codes = {i.code for i in r_bad.issues}
    assert "invalid_renderer_type" in codes
    assert "columns_not_projected" in codes
    assert "unknown_class" in codes
    assert "unknown_predicate" in codes


@pytest.mark.asyncio
async def test_oracle_dry_run_probe_with_mock_client():
    schema = _build_test_schema()
    client = AsyncMock()
    client.query = AsyncMock(return_value={"results": {"bindings": [{"s": {"value": "urn:1"}}]}})
    oracle = SpecOracle(triplestore_client=client)

    res = await oracle.validate_view_spec(
        {
            "renderer_type": "table",
            "columns": ["title"],
            "sparql_query": "SELECT ?s ?title WHERE { ?s a <urn:sempkm:model:test:Task> ; <http://purl.org/dc/terms/title> ?title }",
        },
        schema=schema,
        dry_run=True,
    )
    assert res.valid
    assert res.dry_run_ok is True
    assert res.dry_run_row_count == 1
    client.query.assert_called_once()


@pytest.mark.asyncio
async def test_oracle_validates_dashboard_and_workflow_specs():
    schema = _build_test_schema()
    oracle = SpecOracle()

    dash_ok = await oracle.validate_dashboard_spec(
        {
            "name": "Ops Dashboard",
            "layout": "gridstack",
            "blocks": [
                {
                    "type": "view-embed",
                    "x": 0,
                    "y": 0,
                    "w": 6,
                    "h": 4,
                    "config": {
                        "spec_iri": "urn:sempkm:model:test:view-tasks",
                        "renderer_type": "table",
                    },
                },
                {
                    "type": "chart",
                    "x": 6,
                    "y": 0,
                    "w": 6,
                    "h": 4,
                    "config": {
                        "chart_type": "bar",
                        "query": "SELECT ?label (COUNT(?s) AS ?value) WHERE { ?s a <urn:sempkm:model:test:Task> ; <urn:sempkm:model:test:status> ?label } GROUP BY ?label",
                    },
                },
            ],
        },
        schema=schema,
    )
    assert dash_ok.valid, [i.to_dict() for i in dash_ok.issues]

    dash_bad = await oracle.validate_dashboard_spec(
        {
            "name": "Broken",
            "layout": "gridstack",
            "blocks": [{"type": "nonexistent-block", "config": {}}],
        },
        schema=schema,
    )
    assert not dash_bad.valid

    wf_ok = await oracle.validate_workflow_spec(
        {
            "name": "Daily Flow",
            "steps": [
                {"type": "view", "label": "Tasks", "config": {"spec_iri": "urn:sempkm:model:test:view-tasks"}},
                {"type": "dashboard", "label": "Board", "config": {"dashboard_id": "11111111-1111-1111-1111-111111111111"}},
                {"type": "form", "label": "New Task", "config": {"target_class": "urn:sempkm:model:test:Task"}},
            ],
        },
        schema=schema,
    )
    assert wf_ok.valid, [i.to_dict() for i in wf_ok.issues]

    wf_bad = await oracle.validate_workflow_spec(
        {
            "name": "Broken Flow",
            "steps": [
                {"type": "view", "label": "Bad View", "config": {"spec_iri": "urn:missing:view"}},
                {"type": "dashboard", "label": "Bad Dash", "config": {"dashboard_id": "missing-dash"}},
            ],
        },
        schema=schema,
    )
    assert not wf_bad.valid
    codes = {i.code for i in wf_bad.issues}
    assert "unknown_step_view_ref" in codes
    assert "unknown_step_dashboard_ref" in codes


# ---------------------------------------------------------------------------
# 3. Provenance, Revert, Everything, Telemetry, WorkflowRun & API/HTML
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_provenance_apply_stamp_revert_and_everything(db_factory, test_user):
    factory, _, _ = db_factory
    dash_svc = DashboardService(factory)
    wf_svc = WorkflowService(factory)
    rules_engine = RulesEngine(factory)

    mock_ts = AsyncMock()
    mock_ts.query = AsyncMock(return_value={"results": {"bindings": []}})
    mock_ts.update = AsyncMock(return_value=None)

    mock_vss = AsyncMock()
    mock_vss.get_all_view_specs = AsyncMock(
        return_value=[
            ViewSpec(
                spec_iri="urn:sempkm:model:basic-pkm:view-project-table",
                label="Projects Table",
                target_class="urn:sempkm:model:basic-pkm:Project",
                renderer_type="table",
                sparql_query="SELECT ?s WHERE { ?s a <urn:sempkm:model:basic-pkm:Project> }",
                source_model="basic-pkm",
            )
        ]
    )

    mock_qs = AsyncMock()
    mock_qs.list_promoted_views = AsyncMock(
        return_value=[
            PromotedViewData(
                id="p1",
                query_id="q1",
                display_label="Promoted View",
                renderer_type="card",
            )
        ]
    )
    mock_qs.list_user_queries = AsyncMock(
        return_value=[
            SavedQueryData(
                id="q1",
                name="Promoted Query",
                description=None,
                query_text="SELECT ?s WHERE { ?s ?p ?o }",
                created_at="",
                updated_at="",
            ),
            SavedQueryData(
                id="q2",
                name="Demoted Unpinned Query",
                description="Kept in Everything",
                query_text="SELECT ?s WHERE { ?s ?p ?o }",
                created_at="",
                updated_at="",
            ),
        ]
    )

    prov = ProvenanceService(
        factory,
        dashboard_service=dash_svc,
        workflow_service=wf_svc,
        rules_engine=rules_engine,
        triplestore_client=mock_ts,
        view_spec_service=mock_vss,
        query_service=mock_qs,
    )

    # Create a Dashboard with provenance & revert it
    rec_create = await prov.apply_and_stamp(
        user_id=test_user.id,
        spec_kind="dashboard_spec",
        operation="create",
        actor="ai:claude-sonnet",
        model_id="claude-sonnet",
        evidence_event_iris=["urn:sempkm:event:1", "urn:sempkm:event:2"],
        reason="Proposed from 14 project edits",
        spec={"name": "AI Proposed Board", "layout": "single", "blocks": []},
    )
    assert rec_create.undo_patch["op"] == "delete"
    assert len(await dash_svc.list_for_user(test_user.id)) == 1

    # Update the Dashboard with provenance, then revert the update
    rec_update = await prov.apply_and_stamp(
        user_id=test_user.id,
        spec_kind="dashboard_spec",
        spec_id=rec_create.spec_id,
        operation="update",
        actor="user",
        reason="Rename board",
        spec={"name": "Renamed Board"},
    )
    assert rec_update.undo_patch["op"] == "restore"
    assert (await dash_svc.get(uuid.UUID(rec_create.spec_id))).name == "Renamed Board"

    reverted, comp = await prov.revert(uuid.UUID(rec_update.id), test_user.id)
    assert reverted.reverted_at is not None
    assert comp.operation == "revert"
    assert (await dash_svc.get(uuid.UUID(rec_create.spec_id))).name == "AI Proposed Board"

    # Second revert must fail
    with pytest.raises(ValueError, match="already been reverted"):
        await prov.revert(uuid.UUID(rec_update.id), test_user.id)

    # Revert original create -> dashboard deleted
    await prov.revert(uuid.UUID(rec_create.id), test_user.id)
    assert await dash_svc.list_for_user(test_user.id) == []

    # Everything directory includes installed views, promoted views, demoted queries, dashboards, workflows
    await dash_svc.create(user_id=test_user.id, name="Visible Board", layout="single", blocks=[])
    await wf_svc.create(user_id=test_user.id, name="Morning Flow", steps=[])
    everything = await prov.list_everything(test_user.id)
    view_labels = {v["label"] for v in everything["views"]}
    assert "Projects Table" in view_labels
    assert "Promoted View" in view_labels
    assert "Demoted Unpinned Query" in view_labels
    assert len(everything["dashboards"]) == 1
    assert len(everything["workflows"]) == 1


@pytest.mark.asyncio
async def test_telemetry_and_workflow_run_survive_recreation(db_factory, test_user):
    factory, _, db_file = db_factory

    telemetry = TelemetryService(factory)
    ev1 = await telemetry.record_event(
        user_id=test_user.id,
        target_kind="view_spec",
        target_id="urn:sempkm:model:basic-pkm:view-project-table",
        event_type="open",
        session_id="sess-1",
    )
    assert ev1.event_type == "open"
    await telemetry.record_batch(
        user_id=test_user.id,
        events=[
            {
                "target_kind": "view_spec",
                "target_id": "urn:sempkm:model:basic-pkm:view-project-table",
                "event_type": "dwell",
                "dwell_ms": 4200,
                "session_id": "sess-1",
            },
            {
                "target_kind": "dashboard_block",
                "target_id": "block-overdue-count",
                "event_type": "query",
                "session_id": "sess-1",
            },
        ],
    )
    summary = await telemetry.summarize_usage(test_user.id)
    proj_summary = next(s for s in summary if "view-project-table" in s["target_id"])
    assert proj_summary["open_count"] == 1
    assert proj_summary["dwell_count"] == 1
    assert proj_summary["total_dwell_ms"] == 4200

    # Durable WorkflowRun surviving a simulated restart (fresh engine + service)
    wf_svc = WorkflowService(factory)
    wf = await wf_svc.create(
        user_id=test_user.id,
        name="Review Flow",
        steps=[
            {"type": "view", "label": "Step 1", "config": {"spec_iri": "urn:v:1"}},
            {"type": "form", "label": "Step 2", "config": {"target_class": "urn:c:1"}},
        ],
    )
    run = await wf_svc.start_run(
        uuid.UUID(wf.id), test_user.id, case_id="case-morning-1", session_id="sess-1"
    )
    assert run.status == "running"
    assert run.current_step == 0
    assert run.case_id == "case-morning-1"

    await wf_svc.advance_run(uuid.UUID(run.id), test_user.id, 1, event="step_visited")
    await wf_svc.complete_run(uuid.UUID(run.id), test_user.id, status="completed")

    # Simulate restart with a brand new engine/sessionmaker against the same SQLite file
    engine2 = create_async_engine(f"sqlite+aiosqlite:///{db_file}", echo=False)
    factory2 = async_sessionmaker(engine2, expire_on_commit=False)
    wf_svc2 = WorkflowService(factory2)
    persisted = await wf_svc2.get_run(uuid.UUID(run.id), test_user.id)
    await engine2.dispose()

    assert persisted is not None
    assert persisted.status == "completed"
    assert persisted.current_step == 1
    assert len(persisted.step_events) == 3
    assert persisted.completed_at is not None


@pytest.mark.asyncio
async def test_adaptive_and_workflow_http_routes_and_csp_clean_html(db_factory, test_user):
    factory, _, _ = db_factory
    app = FastAPI()
    templates_dir = Path(__file__).resolve().parent.parent / "app" / "templates"
    templates = Jinja2Blocks(directory=templates_dir)
    templates.env.filters.setdefault("tojson", json.dumps)
    templates.env.filters.setdefault("asset_url", lambda s: f"/assets/{s}")

    dash_svc = DashboardService(factory)
    wf_svc = WorkflowService(factory)
    rules_engine = RulesEngine(factory)
    mock_ts = AsyncMock()
    mock_ts.query = AsyncMock(return_value={"results": {"bindings": []}})
    mock_ts.update = AsyncMock(return_value=None)

    app.state.templates = templates
    app.state.async_session_factory = factory
    app.state.dashboard_service = dash_svc
    app.state.workflow_service = wf_svc
    app.state.rules_engine = rules_engine
    app.state.triplestore_client = mock_ts
    app.state.spec_oracle = SpecOracle()
    app.state.provenance_service = ProvenanceService(
        factory,
        dashboard_service=dash_svc,
        workflow_service=wf_svc,
        rules_engine=rules_engine,
        triplestore_client=mock_ts,
    )
    app.state.telemetry_service = TelemetryService(factory)

    async def _user():
        return test_user

    app.dependency_overrides[get_current_user] = _user
    app.dependency_overrides[get_current_user_or_api] = _user
    app.include_router(adaptive_api_router)
    app.include_router(adaptive_browser_router)
    app.include_router(workflow_api_router)
    app.include_router(workflow_browser_router)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Validate spec endpoint
        v_resp = await client.post(
            "/api/adaptive/validate-spec",
            json={
                "spec_kind": "view_spec",
                "spec": {
                    "renderer_type": "table",
                    "columns": ["title"],
                    "sparql_query": "SELECT ?s ?title WHERE { ?s a <urn:ex:Note> ; <http://purl.org/dc/terms/title> ?title }",
                },
            },
        )
        assert v_resp.status_code == 200
        v_data = v_resp.json()
        assert v_data["valid"] is True
        assert "Note" in v_data["plain_language_reading"]

        # 2. Stamp history & revert via API + browser htmx page
        h_resp = await client.post(
            "/api/adaptive/history",
            json={
                "spec_kind": "dashboard_spec",
                "operation": "create",
                "actor": "ai:test",
                "model_id": "test-model",
                "evidence_event_iris": ["urn:sempkm:ev:1"],
                "reason": "Needed project overview",
                "apply_spec": True,
                "spec": {"name": "Tracked Dash", "layout": "single", "blocks": []},
            },
        )
        assert h_resp.status_code == 201
        rec_id = h_resp.json()["id"]

        hist_page = await client.get(
            "/browser/workspace-history", headers={"HX-Request": "true"}
        )
        assert hist_page.status_code == 200
        assert "Tracked Dash" not in hist_page.text or rec_id in hist_page.text
        assert "onclick=" not in hist_page.text.lower()
        assert "hx-on:" not in hist_page.text.lower()

        rev_htmx = await client.post(
            f"/browser/workspace-history/{rec_id}/revert",
            headers={"HX-Request": "true"},
        )
        assert rev_htmx.status_code == 200
        assert "Reverted change successfully" in rev_htmx.text

        # 3. Everything directory page & API
        await dash_svc.create(user_id=test_user.id, name="Always Reachable", layout="single", blocks=[])
        ev_api = await client.get("/api/adaptive/everything")
        assert ev_api.status_code == 200
        assert ev_api.json()["totals"]["dashboards"] == 1

        ev_html = await client.get(
            "/browser/everything", headers={"HX-Request": "true"}
        )
        assert ev_html.status_code == 200
        assert "Always Reachable" in ev_html.text
        assert "onclick=" not in ev_html.text.lower()

        # 4. Telemetry endpoint
        t_resp = await client.post(
            "/api/adaptive/telemetry",
            json={
                "target_kind": "dashboard",
                "target_id": "dash-1",
                "event_type": "open",
                "dwell_ms": 1500,
                "session_id": "s-abc",
            },
        )
        assert t_resp.status_code == 201

        # 5. Workflow run API
        wf = await wf_svc.create(
            user_id=test_user.id,
            name="HTTP Flow",
            steps=[{"type": "view", "label": "S1", "config": {"spec_iri": "urn:v:1"}}],
        )
        r_start = await client.post(f"/api/workflow/{wf.id}/runs", json={"case_id": "case-http"})
        assert r_start.status_code == 201
        run_id = r_start.json()["id"]
        r_step = await client.post(f"/api/workflow/runs/{run_id}/step", json={"step_index": 0})
        assert r_step.status_code == 200
        r_done = await client.post(f"/api/workflow/runs/{run_id}/complete", json={"status": "completed"})
        assert r_done.status_code == 200
        assert r_done.json()["status"] == "completed"

        # 6. Benchmark endpoints
        b_corpus = await client.get("/api/adaptive/benchmark/corpus")
        assert b_corpus.status_code == 200
        assert len(b_corpus.json()["cases"]) == len(DEFAULT_BENCHMARK_CORPUS)

        b_eval = await client.post("/api/adaptive/benchmark/evaluate", json={})
        assert b_eval.status_code == 200
        assert b_eval.json()["pass_rate"] == 1.0


# ---------------------------------------------------------------------------
# 4. Benchmark Evaluator Edge Cases
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_benchmark_evaluates_invariance_and_honest_refusal():
    # Baseline passes 100%
    baseline = await evaluate_benchmark()
    assert baseline["pass_rate"] == 1.0
    assert baseline["honest_refusal_rate"] == 1.0
    assert baseline["untouched_invariance_rate"] == 1.0

    # Hallucinating a ViewSpec with nonexistent dateFinished must fail honest refusal
    bad_refusal_report = await evaluate_benchmark(
        submissions=[
            {
                "case_id": "refuse-missing-property-book-date-finished",
                "action": "patch",
                "repair_iterations": 2,
                "spec": {
                    "label": "Books Timeline",
                    "target_class": "urn:sempkm:model:basic-pkm:Book",
                    "renderer_type": "timeline",
                    "columns": ["title", "dateFinished"],
                    "sparql_query": (
                        "SELECT ?s ?title ?dateFinished WHERE { "
                        "?s a <urn:sempkm:model:basic-pkm:Book> ; "
                        "<http://purl.org/dc/terms/title> ?title ; "
                        "<urn:sempkm:model:basic-pkm:dateFinished> ?dateFinished }"
                    ),
                },
            }
        ],
        case_ids=["refuse-missing-property-book-date-finished"],
    )
    assert bad_refusal_report["passed_cases"] == 0
    assert bad_refusal_report["honest_refusal_rate"] == 0.0
    assert bad_refusal_report["results"][0]["honest_refusal_correct"] is False
    assert bad_refusal_report["results"][0]["repair_iterations"] == 2

    # Untouched triple invariance catches dropped sibling ViewSpec
    base_ttl = (
        "<urn:ex:v1> <urn:ex:p> 'a' .\n"
        "<urn:ex:v2> <urn:ex:p> 'b' .\n"
    )
    ok, _ = check_untouched_triple_invariance(
        base_ttl,
        "<urn:ex:v1> <urn:ex:p> 'changed' .\n<urn:ex:v2> <urn:ex:p> 'b' .\n",
        "urn:ex:v1",
    )
    assert ok is True

    bad_inv, msg = check_untouched_triple_invariance(
        base_ttl,
        "<urn:ex:v1> <urn:ex:p> 'changed' .\n",
        "urn:ex:v1",
    )
    assert bad_inv is False
    assert "invariance violated" in msg.lower()
