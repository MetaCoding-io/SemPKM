"""Unit & API integration tests for Self-Adapting UI Phase 2 (GH #139).

Covers:
1. Storyboard 4 (Weekly Sunday Digest):
   - DigestService synthesizes add-block (view-embed), demote-block (untouched >=30d
     with "It stays reachable under Everything"), and add-stat-block (stat-card)
   - All proposals default to selected=False (Off) in API and HTML checkboxes
   - Selective POST /api/adaptive/digest/apply validates via SpecOracle, stamps
     ProvenanceService(actor="ai_sunday_digest"), supports 1-click Revert,
     keeps demoted views reachable in /api/adaptive/everything, and rejects
     empty/invalid/unowned proposal IDs cleanly
   - POST /api/adaptive/digest/dismiss persists in UserSetting (<= 4096 bytes)
2. Storyboard 5 (Mined Routine-to-Workflow & BPMN 2.0 / SemanticSeams Export):
   - Session segmentation by >30-min idle gaps across EventStore, Telemetry, and
     WorkflowRuns
   - Classical contiguous sequence mining (2-5 steps, support >= 3) strictly
     grounded in VALID_STEP_TYPES and validated by SpecOracle
   - POST /api/adaptive/routines/{id}/accept creates persisted WorkflowSpec +
     ProvenanceService record; POST .../dismiss persists in UserSetting
   - GET /api/adaptive/workflows/{id}/export-bpmn (?format=bpmn & ?format=turtle)
     produces valid BPMN 2.0 XML and RDF/Turtle with seam:completedOn
   - GET /browser/adaptive/digest, /browser/adaptive/routines/{id}, and
     /browser/adaptive/workflows/{id}/preview render inline <svg> with zero inline
     event handlers.
"""

from __future__ import annotations

import json
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from jinja2_fragments.fastapi import Jinja2Blocks
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import OWL, RDF, RDFS, XSD
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.adaptive.models  # noqa: F401
import app.auth.models  # noqa: F401
import app.context.rules_models  # noqa: F401
import app.dashboard.models  # noqa: F401
import app.workflow.models  # noqa: F401
from app.adaptive.digest import _DIGEST_CACHE, DigestService, _serialize_digest_for_setting
from app.adaptive.mining import (
    BPMN_NS,
    SEAM_NS,
    _ROUTINE_CACHE,
    RawActivityEvent,
    RoutineMiningService,
    export_workflow_bpmn,
    mine_frequent_sequences,
    segment_events_into_sittings,
)
from app.adaptive.models import ViewUsageEvent
from app.adaptive.oracle import SpecOracle, extract_schema_terms_from_graphs
from app.adaptive.provenance import ProvenanceService
from app.adaptive.router import api_router as adaptive_api_router
from app.adaptive.router import browser_router as adaptive_browser_router
from app.adaptive.telemetry import TelemetryService
from app.auth.dependencies import get_current_user, get_current_user_or_api
from app.auth.models import User, UserSetting
from app.dashboard.models import DashboardSpec
from app.dashboard.service import DashboardService
from app.db.base import Base
from app.views.service import ViewSpec
from app.workflow.router import api_router as workflow_api_router
from app.workflow.service import WorkflowService


@pytest_asyncio.fixture
async def db_factory(tmp_path):
    db_file = tmp_path / "adaptive_phase2_test.db"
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
        username="phase2_owner",
        email="owner2@example.com",
        display_name="Owner 2",
        role="owner",
    )
    u2 = User(
        id=uuid.uuid4(),
        username="phase2_other",
        email="other2@example.com",
        display_name="Other 2",
        role="member",
    )
    async with factory() as session:
        session.add_all([u1, u2])
        await session.commit()
        await session.refresh(u1)
        await session.refresh(u2)
    return u1, u2


class FakeTriplestoreClient:
    def __init__(self, event_bindings: list[dict] | None = None) -> None:
        self.event_bindings = event_bindings or []
        self.updates: list[str] = []

    async def query(self, sparql: str) -> dict:
        low = sparql.lower()
        if "urn:sempkm:event:" in low:
            return {"results": {"bindings": self.event_bindings}}
        return {"head": {"vars": []}, "results": {"bindings": []}}

    async def update(self, sparql: str) -> None:
        self.updates.append(sparql)


def _build_phase2_schema_and_views():
    BPKM = Namespace("urn:sempkm:model:basic-pkm:")
    DCTERMS = Namespace("http://purl.org/dc/terms/")

    ont = Graph()
    for cls, lbl in [
        (BPKM.Task, "Task"),
        (BPKM.Project, "Project"),
        (BPKM.Note, "Note"),
    ]:
        ont.add((cls, RDF.type, OWL.Class))
        ont.add((cls, RDFS.label, Literal(lbl)))

    for prop, lbl in [
        (BPKM.taskStatus, "Task Status"),
        (BPKM.dueDate, "Due Date"),
        (DCTERMS.title, "Title"),
    ]:
        ont.add((prop, RDF.type, OWL.DatatypeProperty))
        ont.add((prop, RDFS.label, Literal(lbl)))

    schema = extract_schema_terms_from_graphs(
        ontology=ont,
        prefixes={"bpkm": str(BPKM), "dcterms": str(DCTERMS)},
    )
    views = [
        ViewSpec(
            spec_iri="urn:sempkm:view:action-kanban",
            label="Action Kanban",
            target_class=str(BPKM.Task),
            renderer_type="kanban",
            sparql_query="SELECT ?s ?title WHERE { ?s a bpkm:Task ; dcterms:title ?title }",
            source_model="basic-pkm",
        ),
        ViewSpec(
            spec_iri="urn:sempkm:view:active-projects",
            label="Active Projects",
            target_class=str(BPKM.Project),
            renderer_type="table",
            sparql_query="SELECT ?s ?title WHERE { ?s a bpkm:Project ; dcterms:title ?title }",
            source_model="basic-pkm",
        ),
        ViewSpec(
            spec_iri="urn:sempkm:view:quotes",
            label="Quotes",
            target_class=str(BPKM.Note),
            renderer_type="card",
            sparql_query="SELECT ?s ?title WHERE { ?s a bpkm:Note ; dcterms:title ?title }",
            source_model="basic-pkm",
        ),
    ]
    schema.view_iris = {v.spec_iri for v in views}
    return schema, views, BPKM


def _build_test_app(
    db_factory,
    active_user_holder: dict,
    *,
    event_bindings: list[dict] | None = None,
):
    factory, _ = db_factory
    schema, views, BPKM = _build_phase2_schema_and_views()
    client = FakeTriplestoreClient(event_bindings=event_bindings)

    view_spec_service = AsyncMock()
    view_spec_service.get_all_view_specs = AsyncMock(return_value=views)

    dashboard_service = DashboardService(factory)
    workflow_service = WorkflowService(factory)
    telemetry_service = TelemetryService(factory)
    oracle = SpecOracle(
        triplestore_client=client,
        view_spec_service=view_spec_service,
        dashboard_service=dashboard_service,
    )
    oracle.load_live_schema = AsyncMock(return_value=schema)  # type: ignore[method-assign]

    provenance_service = ProvenanceService(
        factory,
        dashboard_service=dashboard_service,
        workflow_service=workflow_service,
        view_spec_service=view_spec_service,
        triplestore_client=client,
    )

    app = FastAPI()
    templates_dir = Path(__file__).resolve().parents[1] / "app" / "templates"
    app.state.templates = Jinja2Blocks(directory=templates_dir)
    from app.template_helpers import init_template_helpers
    init_template_helpers(app)

    app.state.async_session_factory = factory
    app.state.triplestore_client = client
    app.state.view_spec_service = view_spec_service
    app.state.dashboard_service = dashboard_service
    app.state.workflow_service = workflow_service
    app.state.telemetry_service = telemetry_service
    app.state.spec_oracle = oracle
    app.state.provenance_service = provenance_service

    async def _fake_user():
        return active_user_holder["user"]

    app.dependency_overrides[get_current_user] = _fake_user
    app.dependency_overrides[get_current_user_or_api] = _fake_user

    app.include_router(adaptive_api_router)
    app.include_router(adaptive_browser_router)
    app.include_router(workflow_api_router)
    return app, dashboard_service, workflow_service, telemetry_service, provenance_service, BPKM


# ---------------------------------------------------------------------------
# 1. Storyboard 4: Weekly Sunday Digest Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_digest_proposals_off_by_default_apply_revert_and_everything(db_factory, users):
    _DIGEST_CACHE.clear()
    u1, u2 = users
    factory, _ = db_factory
    holder = {"user": u1}
    app, dash_svc, _wf_svc, _tel_svc, _prov_svc, _BPKM = _build_test_app(db_factory, holder)

    # Create a Home dashboard with an unused Quotes block (untouched for 35 days)
    dash = await dash_svc.create(
        user_id=u1.id,
        name="Home",
        layout="gridstack",
        blocks=[
            {
                "type": "view-embed",
                "config": {
                    "spec_iri": "urn:sempkm:view:quotes",
                    "renderer_type": "card",
                    "title": "Quotes",
                },
                "x": 0,
                "y": 0,
                "w": 6,
                "h": 4,
            }
        ],
    )

    now = datetime.now(timezone.utc)
    async with factory() as session:
        # 1. Repeated morning opens of Action Kanban (4 times) -> add-block
        for d in range(4):
            ts = (now - timedelta(days=d)).replace(hour=8, minute=30)
            session.add(
                ViewUsageEvent(
                    id=uuid.uuid4(),
                    user_id=u1.id,
                    target_kind="view_spec",
                    target_id="urn:sempkm:view:action-kanban",
                    event_type="open",
                    created_at=ts,
                    metadata_json=json.dumps({"label": "Action Kanban", "renderer_type": "kanban"}),
                )
            )
        # 2. Stale Quotes block last opened 35 days ago -> demote-block
        session.add(
            ViewUsageEvent(
                id=uuid.uuid4(),
                user_id=u1.id,
                target_kind="dashboard_block",
                target_id="urn:sempkm:view:quotes",
                event_type="open",
                created_at=now - timedelta(days=35),
                metadata_json=json.dumps({"label": "Quotes"}),
            )
        )
        # 3. Repeated manual query (4 times) -> add-stat-block (stat-card)
        overdue_q = "PREFIX bpkm: <urn:sempkm:model:basic-pkm:> SELECT (COUNT(?s) AS ?count) WHERE { ?s a bpkm:Task }"
        for d in range(4):
            session.add(
                ViewUsageEvent(
                    id=uuid.uuid4(),
                    user_id=u1.id,
                    target_kind="view_spec",
                    target_id="manual-overdue-query",
                    event_type="query",
                    created_at=now - timedelta(hours=d * 3 + 1),
                    metadata_json=json.dumps({"query": overdue_q, "label": "Overdue items"}),
                )
            )
        await session.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/api/adaptive/digest?refresh=true")
        assert resp.status_code == 200
        data = resp.json()
        assert data["has_unreviewed"] is True
        proposals = data["proposals"]
        assert 1 <= len(proposals) <= 5

        by_type = {p["action_type"]: p for p in proposals}
        assert "add-block" in by_type
        assert "demote-block" in by_type
        assert "add-stat-block" in by_type

        # Non-negotiable: ALL proposals default to selected=False (Off)
        for p in proposals:
            assert p["selected"] is False
            assert p["reason"]
            assert p["target_dashboard_id"] == dash.id
            assert p["before_summary"]
            assert p["after_summary"]

        assert by_type["add-block"]["block"]["type"] == "view-embed"
        assert by_type["add-stat-block"]["block"]["type"] == "stat-card"
        assert "It stays reachable under Everything" in by_type["demote-block"]["reason"]

        # HTML page renders unchecked checkboxes & strict CSP (zero inline on*=)
        html_resp = await client.get("/browser/adaptive/digest")
        assert html_resp.status_code == 200
        html_text = html_resp.text
        assert "checked" not in html_text.split('data-testid="digest-proposal-checkbox"')[1].split(">")[0]
        assert "It stays reachable under Everything" in html_text
        assert "onclick=" not in html_text.lower()

        # Empty apply -> 400
        empty_apply = await client.post("/api/adaptive/digest/apply", json={"proposal_ids": []})
        assert empty_apply.status_code == 400

        # Unknown proposal ID -> 404
        bad_apply = await client.post("/api/adaptive/digest/apply", json={"proposal_ids": ["nonexistent-id"]})
        assert bad_apply.status_code == 404

        # Apply ONLY add-stat-block and demote-block (leaving add-block unapplied)
        selected_ids = [
            by_type["demote-block"]["proposal_id"],
            by_type["add-stat-block"]["proposal_id"],
        ]
        apply_resp = await client.post("/api/adaptive/digest/apply", json={"proposal_ids": selected_ids})
        assert apply_resp.status_code == 200
        apply_data = apply_resp.json()
        assert apply_data["applied_count"] == 2

        # Verify updated dashboard blocks
        updated_dash = await dash_svc.get(uuid.UUID(dash.id))
        assert updated_dash is not None
        block_types = [b["type"] for b in updated_dash.blocks]
        assert block_types == ["stat-card"]  # Quotes removed, stat-card added, Action Kanban NOT added

        # Verify provenance stamped with actor="ai_sunday_digest"
        hist_resp = await client.get("/api/adaptive/history")
        assert hist_resp.status_code == 200
        hist = hist_resp.json()
        digest_recs = [r for r in hist if r["actor"] == "ai_sunday_digest"]
        assert len(digest_recs) == 2

        # Demoted view ('Quotes') stays reachable under /api/adaptive/everything
        ev_resp = await client.get("/api/adaptive/everything")
        assert ev_resp.status_code == 200
        ev_ids = {v["id"] for v in ev_resp.json()["views"]}
        assert "urn:sempkm:view:quotes" in ev_ids

        # One-click Revert of the demote-block provenance record restores Quotes!
        demote_prov = next(r for r in digest_recs if "Hide" in r["reason"])
        rev_resp = await client.post(f"/api/adaptive/history/{demote_prov['id']}/revert")
        assert rev_resp.status_code == 200
        reverted_dash = await dash_svc.get(uuid.UUID(dash.id))
        assert reverted_dash is not None
        reverted_specs = [
            (b.get("config") or {}).get("spec_iri") for b in reverted_dash.blocks
        ]
        assert "urn:sempkm:view:quotes" in reverted_specs

        # Dismiss remaining proposal & verify UserSetting persistence (<= 4096 bytes)
        dismiss_resp = await client.post(
            "/api/adaptive/digest/dismiss",
            json={"proposal_ids": [by_type["add-block"]["proposal_id"]]},
        )
        assert dismiss_resp.status_code == 200

        async with factory() as session:
            rows = (
                await session.execute(
                    select(UserSetting).where(UserSetting.user_id == u1.id)
                )
            ).scalars().all()
            assert rows
            for row in rows:
                assert len(row.value.encode("utf-8")) <= 4096

        # Other user cannot see u1's digest or apply u1's proposal IDs
        holder["user"] = u2
        u2_resp = await client.post(
            "/api/adaptive/digest/apply",
            json={"proposal_ids": [by_type["add-block"]["proposal_id"]]},
        )
        assert u2_resp.status_code == 404


def test_digest_setting_serialization_respects_4096_cap():
    huge_payload = {
        "digest_id": "d-1",
        "generated_at": "2026-12-11T00:00:00Z",
        "lookback_days": 7,
        "proposals": [
            {
                "proposal_id": f"p-{i}",
                "action_type": "add-stat-block",
                "title": f"Proposal {i} " + ("x" * 300),
                "reason": "y" * 1200,
                "target_dashboard_id": str(uuid.uuid4()),
                "target_dashboard_name": "Home",
                "before_summary": "z" * 400,
                "after_summary": "w" * 400,
                "evidence_event_iris": [f"urn:sempkm:event:{j}" for j in range(10)],
            }
            for i in range(5)
        ],
    }
    raw = _serialize_digest_for_setting(huge_payload)
    assert len(raw.encode("utf-8")) <= 4096
    parsed = json.loads(raw)
    assert parsed["digest_id"] == "d-1"


# ---------------------------------------------------------------------------
# 2. Storyboard 5: Classical Routine Mining, Acceptance & BPMN Export
# ---------------------------------------------------------------------------


def test_sitting_segmentation_and_sequence_mining():
    t0 = datetime(2026, 12, 1, 8, 30, tzinfo=timezone.utc)
    events: list[RawActivityEvent] = []
    # 3 distinct sittings separated by 24h (> 30 min gap), each doing form:Task -> view:projects -> form:Note
    for day in range(3):
        base = t0 + timedelta(days=day)
        events.append(RawActivityEvent(base, "form:Task", "form", "New Task", {"target_class": "urn:Task"}))
        # Immediate duplicate within sitting should collapse
        events.append(RawActivityEvent(base + timedelta(minutes=2), "form:Task", "form", "New Task", {"target_class": "urn:Task"}))
        events.append(RawActivityEvent(base + timedelta(minutes=8), "view:projects", "view", "Projects", {"spec_iri": "urn:Projects"}))
        events.append(RawActivityEvent(base + timedelta(minutes=16), "form:Note", "form", "New Note", {"target_class": "urn:Note"}))

    # Add a 4th sitting separated by 31 minutes with a different action that shouldn't reach support 3
    late = t0 + timedelta(days=2, minutes=48)
    events.append(RawActivityEvent(late, "view:other", "view", "Other", {"spec_iri": "urn:Other"}))

    sittings = segment_events_into_sittings(events)
    assert len(sittings) == 4
    assert [e.step_key for e in sittings[0]] == ["form:Task", "view:projects", "form:Note"]

    mined = mine_frequent_sequences(sittings, min_support=3)
    assert len(mined) == 1
    assert mined[0]["keys"] == ("form:Task", "view:projects", "form:Note")
    assert mined[0]["support"] == 3


@pytest.mark.asyncio
async def test_routine_mining_accept_dismiss_and_bpmn_export(db_factory, users):
    _ROUTINE_CACHE.clear()
    u1, u2 = users
    factory, _ = db_factory
    holder = {"user": u1}

    now = datetime.now(timezone.utc)
    # 3 sittings in EventStore + Telemetry separated by > 1 day (> 30m idle gap):
    # Each sitting: form:Task -> view:active-projects -> form:Note
    event_bindings: list[dict] = []
    for day in (4, 3, 2):
        base = (now - timedelta(days=day)).replace(hour=9, minute=0, second=0, microsecond=0)
        event_bindings.append({
            "event": {"value": f"urn:sempkm:event:task-{day}"},
            "ts": {"value": base.isoformat()},
            "op": {"value": "object.create"},
            "affected": {"value": f"urn:data:task-{day}"},
            "type": {"value": "urn:sempkm:model:basic-pkm:Task"},
            "typeLabel": {"value": "Task"},
        })
        event_bindings.append({
            "event": {"value": f"urn:sempkm:event:note-{day}"},
            "ts": {"value": (base + timedelta(minutes=14)).isoformat()},
            "op": {"value": "object.create"},
            "affected": {"value": f"urn:data:note-{day}"},
            "type": {"value": "urn:sempkm:model:basic-pkm:Note"},
            "typeLabel": {"value": "Note"},
        })

    app, _dash_svc, wf_svc, _tel_svc, _prov_svc, _BPKM = _build_test_app(
        db_factory, holder, event_bindings=event_bindings
    )

    async with factory() as session:
        for day in (4, 3, 2):
            mid = (now - timedelta(days=day)).replace(hour=9, minute=7, second=0, microsecond=0)
            session.add(
                ViewUsageEvent(
                    id=uuid.uuid4(),
                    user_id=u1.id,
                    target_kind="view_spec",
                    target_id="urn:sempkm:view:active-projects",
                    event_type="open",
                    created_at=mid,
                    metadata_json=json.dumps({"label": "Active Projects", "renderer_type": "table"}),
                )
            )
        await session.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_resp = await client.get("/api/adaptive/routines")
        assert r_resp.status_code == 200
        routines = r_resp.json()["routines"]
        assert len(routines) >= 1

        top = routines[0]
        assert top["support"] == 3
        assert top["oracle_valid"] is True
        assert [s["type"] for s in top["steps"]] == ["form", "view", "form"]
        assert "<svg" in top["svg_preview"]
        assert "completedOn:" in top["svg_preview"]

        # Browser preview page renders inline <svg> cleanly with strict CSP
        preview_resp = await client.get(f"/browser/adaptive/routines/{top['routine_id']}")
        assert preview_resp.status_code == 200
        assert "<svg" in preview_resp.text
        assert "onclick=" not in preview_resp.text.lower()

        # Accept mined routine -> creates persisted WorkflowSpec + Provenance record
        acc_resp = await client.post(
            f"/api/adaptive/routines/{top['routine_id']}/accept",
            json={"name": "Morning routine"},
        )
        assert acc_resp.status_code == 201
        acc_data = acc_resp.json()
        wf_id = acc_data["workflow_id"]
        assert acc_data["workflow"]["name"] == "Morning routine"
        assert len(acc_data["workflow"]["steps"]) == 3

        # Start and complete a WorkflowRun to verify seam:completedOn timestamp on export
        run = await wf_svc.start_run(uuid.UUID(wf_id), u1.id, case_id="case-morning-1")
        assert run is not None
        completed_run = await wf_svc.complete_run(uuid.UUID(run.id), u1.id, status="completed")
        assert completed_run is not None and completed_run.completed_at is not None

        # Export BPMN 2.0 XML
        bpmn_resp = await client.get(f"/api/adaptive/workflows/{wf_id}/export-bpmn")
        assert bpmn_resp.status_code == 200
        assert "xml" in bpmn_resp.headers["content-type"]
        root = ET.fromstring(bpmn_resp.text)
        assert root.tag == f"{{{BPMN_NS}}}definitions"
        proc = root.find(f"{{{BPMN_NS}}}process")
        assert proc is not None
        assert proc.attrib.get(f"{{{SEAM_NS}}}completedOn") is not None
        assert proc.find(f"{{{BPMN_NS}}}startEvent") is not None
        assert proc.find(f"{{{BPMN_NS}}}endEvent") is not None
        tasks = proc.findall(f"{{{BPMN_NS}}}userTask")
        assert len(tasks) == 3
        for t in tasks:
            assert t.attrib.get(f"{{{SEAM_NS}}}completedOn")
        flows = proc.findall(f"{{{BPMN_NS}}}sequenceFlow")
        assert len(flows) == 4  # start -> t1 -> t2 -> t3 -> end

        # Also accessible via /api/workflow/{id}/export-bpmn
        wf_bpmn_resp = await client.get(f"/api/workflow/{wf_id}/export-bpmn?format=bpmn")
        assert wf_bpmn_resp.status_code == 200
        assert "userTask" in wf_bpmn_resp.text

        # Export RDF/Turtle
        ttl_resp = await client.get(f"/api/adaptive/workflows/{wf_id}/export-bpmn?format=turtle")
        assert ttl_resp.status_code == 200
        assert "text/turtle" in ttl_resp.headers["content-type"]
        g = Graph().parse(data=ttl_resp.text, format="turtle")
        SEAM = Namespace(SEAM_NS)
        seam_triples = list(g.triples((None, SEAM.completedOn, None)))
        assert len(seam_triples) >= 4  # process + 3 tasks

        # Workflow SVG preview page
        wf_prev = await client.get(f"/browser/adaptive/workflows/{wf_id}/preview")
        assert wf_prev.status_code == 200
        assert "<svg" in wf_prev.text
        assert "Export BPMN" in wf_prev.text

        # Unauthorized user gets 404 on export
        holder["user"] = u2
        unauth_resp = await client.get(f"/api/adaptive/workflows/{wf_id}/export-bpmn")
        assert unauth_resp.status_code == 404

        # Dismiss routine persistence
        holder["user"] = u1
        dis_resp = await client.post(f"/api/adaptive/routines/{top['routine_id']}/dismiss")
        assert dis_resp.status_code == 200
        after_list = await client.get("/api/adaptive/routines")
        assert after_list.status_code == 200
        assert all(r["routine_id"] != top["routine_id"] for r in after_list.json()["routines"])


@pytest.mark.asyncio
async def test_digest_apply_rejects_dismissed_proposal_while_cached(db_factory, users):
    """Regression: apply_digest must reject dismissed proposal IDs even when _DIGEST_CACHE is warm."""
    _DIGEST_CACHE.clear()
    u1, _u2 = users
    factory, _ = db_factory
    holder = {"user": u1}
    app, dash_svc, _wf_svc, _tel_svc, _prov_svc, _BPKM = _build_test_app(db_factory, holder)

    await dash_svc.create(user_id=u1.id, name="Home", layout="gridstack", blocks=[])
    now = datetime.now(timezone.utc)
    async with factory() as session:
        for d in range(4):
            session.add(
                ViewUsageEvent(
                    id=uuid.uuid4(),
                    user_id=u1.id,
                    target_kind="view_spec",
                    target_id="urn:sempkm:view:action-kanban",
                    event_type="open",
                    created_at=(now - timedelta(days=d)).replace(hour=8, minute=30),
                    metadata_json=json.dumps({"label": "Action Kanban", "renderer_type": "kanban"}),
                )
            )
        await session.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        dig = (await client.get("/api/adaptive/digest?refresh=true")).json()
        pid = dig["proposals"][0]["proposal_id"]

        dis_resp = await client.post("/api/adaptive/digest/dismiss", json={"proposal_ids": [pid]})
        assert dis_resp.status_code == 200

        # With warm _DIGEST_CACHE, applying a dismissed proposal must still be rejected (404/400), not applied
        apply_resp = await client.post("/api/adaptive/digest/apply", json={"proposal_ids": [pid]})
        assert apply_resp.status_code in (400, 404)
