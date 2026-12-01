"""Tests for GH #115: W3C PROV-O delegated-actor provenance.

Covers:
- Dual-write of ``prov:Activity``, ``prov:wasAssociatedWith``,
  ``prov:actedOnBehalfOf``, and ``prov:hadPlan`` in ``EventStore.commit()``
  and ``EventStore.commit_bulk()``
- Historical event immutability & mixed-era querying in ``EventQueryService``
- ``EventSummary`` / ``EventDetail`` surfacing actor + delegator + plan metadata
- ``EventDetail.data_triples`` and ``build_compensation()`` ignoring PROV-O
  delegation triples cleanly
- ``OperationsLogService`` dual-writing and querying ``prov:actedOnBehalfOf``
  and ``prov:hadPlan`` in ``urn:sempkm:ops-log`` without cross-talk
- End-to-end ``POST /api/commands`` with an ``AgentPrincipal`` + ``CommandGrant``
  producing queryable PROV-O provenance across EventStore, EventQueryService,
  OperationsLogService, and ``GET /api/commands/grants/provenance``
"""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock

import pytest
import rdflib
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from rdflib import BNode, Literal, URIRef
from rdflib.namespace import DCTERMS, RDF, RDFS, XSD
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.auth.models import User, UserSession
from app.auth.service import AuthService
from app.commands.router import reset_idempotency_cache, router as commands_router
from app.db.base import Base
from app.db.session import get_db_session
from app.dependencies import (
    get_triplestore_client,
    get_validation_queue,
    get_webhook_service,
)
from app.events.models import (
    EVENT_AFFECTED,
    EVENT_OPERATION,
    EVENT_PERFORMED_BY,
    EVENT_TIMESTAMP,
    EVENT_TYPE,
)
from app.events.query import EventQueryService
from app.events.store import EventStore, Operation, reset_sequence_counters
from app.rdf.namespaces import OPS_LOG_GRAPH, PROV
from app.services.ops_log import (
    PROV_ACTED_ON_BEHALF_OF,
    PROV_HAD_PLAN,
    OperationsLogService,
)


def _term_to_sparql_binding(term: Any) -> dict[str, str]:
    if isinstance(term, URIRef):
        return {"type": "uri", "value": str(term)}
    if isinstance(term, BNode):
        return {"type": "bnode", "value": str(term)}
    if isinstance(term, Literal):
        cell: dict[str, str] = {"type": "literal", "value": str(term)}
        if term.language:
            cell["xml:lang"] = term.language
        elif term.datatype:
            cell["datatype"] = str(term.datatype)
        return cell
    return {"type": "literal", "value": str(term)}


class InMemoryTriplestoreClient:
    """In-memory rdflib.Dataset triplestore supporting SPARQL queries and transactions."""

    def __init__(self) -> None:
        self.dataset = rdflib.Dataset()
        self._txns: dict[str, list[str]] = {}
        self._txn_counter = 0

    async def query(self, sparql: str) -> dict[str, Any]:
        qres = self.dataset.query(sparql)
        vars_list = [str(v) for v in (qres.vars or [])]
        bindings: list[dict[str, Any]] = []
        for row in qres:
            binding: dict[str, Any] = {}
            for idx, var_name in enumerate(vars_list):
                val = row[idx]
                if val is not None:
                    binding[var_name] = _term_to_sparql_binding(val)
            bindings.append(binding)
        return {"head": {"vars": vars_list}, "results": {"bindings": bindings}}

    async def update(self, sparql: str) -> None:
        self.dataset.update(sparql)

    async def begin_transaction(self) -> str:
        self._txn_counter += 1
        txn_url = f"http://inmem/txn/{self._txn_counter}"
        self._txns[txn_url] = []
        return txn_url

    async def transaction_update(self, txn_url: str, sparql: str) -> None:
        self._txns[txn_url].append(sparql)

    async def commit_transaction(self, txn_url: str) -> None:
        stmts = self._txns.pop(txn_url)
        for sparql in stmts:
            for part in sparql.split(" ;\n"):
                if part.strip():
                    self.dataset.update(part)

    async def rollback_transaction(self, txn_url: str) -> None:
        self._txns.pop(txn_url, None)


@pytest.fixture(autouse=True)
def _reset_state():
    reset_idempotency_cache()
    reset_sequence_counters()
    yield
    reset_idempotency_cache()
    reset_sequence_counters()


@pytest.fixture
def ts_client() -> InMemoryTriplestoreClient:
    return InMemoryTriplestoreClient()


class TestEventStoreAndQueryProvODelegation:
    async def test_commit_dual_writes_provo_triples_and_surfaces_in_query_service(
        self, ts_client: InMemoryTriplestoreClient
    ):
        store = EventStore(ts_client)
        agent_iri = URIRef("urn:sempkm:agent:planner")
        delegator_iri = URIRef("urn:sempkm:user:owner-1")
        plan_iri = URIRef("urn:sempkm:grant:plan-1")
        obj_iri = URIRef("https://example.org/data/Task/t-provo-1")

        op = Operation(
            operation_type="object.create",
            affected_iris=[str(obj_iri)],
            description="Agent created Task",
            data_triples=[
                (obj_iri, RDF.type, URIRef("urn:sempkm:model:basic-pkm:Task")),
                (obj_iri, DCTERMS.title, Literal("Review PROV-O")),
            ],
            materialize_inserts=[
                (obj_iri, RDF.type, URIRef("urn:sempkm:model:basic-pkm:Task")),
                (obj_iri, DCTERMS.title, Literal("Review PROV-O")),
            ],
        )

        res = await store.commit(
            [op],
            performed_by=agent_iri,
            performed_by_role="member",
            acted_on_behalf_of=delegator_iri,
            had_plan=plan_iri,
        )

        # Verify raw RDF triples inside the immutable event named graph
        ev_graph = ts_client.dataset.graph(res.event_iri)
        assert (res.event_iri, RDF.type, EVENT_TYPE) in ev_graph
        assert (res.event_iri, RDF.type, PROV.Activity) in ev_graph
        assert (res.event_iri, PROV.wasAssociatedWith, agent_iri) in ev_graph
        assert (agent_iri, PROV.actedOnBehalfOf, delegator_iri) in ev_graph
        assert (res.event_iri, PROV.hadPlan, plan_iri) in ev_graph

        # Verify EventQueryService.list_events surfaces actor, delegator, and plan
        qsvc = EventQueryService(ts_client)
        events, _ = await qsvc.list_events()
        assert len(events) == 1
        summary = events[0]
        assert summary.event_iri == str(res.event_iri)
        assert summary.performed_by == str(agent_iri)
        assert summary.acted_on_behalf_of == str(delegator_iri)
        assert summary.had_plan == str(plan_iri)

        # Filtering by delegator_iri / plan_iri works
        by_del, _ = await qsvc.list_events(delegator_iri=str(delegator_iri))
        assert len(by_del) == 1
        by_other, _ = await qsvc.list_events(delegator_iri="urn:sempkm:user:other")
        assert len(by_other) == 0
        by_plan, _ = await qsvc.list_events(plan_iri=str(plan_iri))
        assert len(by_plan) == 1

        # Verify EventQueryService.get_event_detail surfaces metadata & excludes it from data_triples
        detail = await qsvc.get_event_detail(str(res.event_iri))
        assert detail is not None
        assert detail.summary.performed_by == str(agent_iri)
        assert detail.summary.acted_on_behalf_of == str(delegator_iri)
        assert detail.summary.had_plan == str(plan_iri)
        assert detail.acted_on_behalf_of == str(delegator_iri)
        assert detail.had_plan == str(plan_iri)
        preds_in_data = {p for _, p, _ in detail.data_triples}
        assert str(PROV.actedOnBehalfOf) not in preds_in_data
        assert str(PROV.hadPlan) not in preds_in_data
        assert str(PROV.wasAssociatedWith) not in preds_in_data

        # Undo compensation still works cleanly without touching PROV-O metadata triples
        comp = await qsvc.build_compensation(str(res.event_iri), detail)
        assert comp is not None
        assert comp.operation_type == "object.create.undo"
        assert all(s == obj_iri for s, _, _ in comp.materialize_deletes)

    async def test_historical_legacy_events_untouched_and_coexist_with_new_events(
        self, ts_client: InMemoryTriplestoreClient
    ):
        # Seed a legacy pre-GH-#115 event directly (NO prov:Activity, NO actedOnBehalfOf, NO hadPlan)
        legacy_ev = URIRef("urn:sempkm:event:legacy-001")
        legacy_user = URIRef("urn:sempkm:user:legacy-human")
        legacy_obj = URIRef("https://example.org/data/Note/legacy")
        g = ts_client.dataset.graph(legacy_ev)
        g.add((legacy_ev, RDF.type, EVENT_TYPE))
        g.add((legacy_ev, EVENT_TIMESTAMP, Literal("2026-01-01T00:00:00+00:00", datatype=XSD.dateTime)))
        g.add((legacy_ev, EVENT_OPERATION, Literal("object.create")))
        g.add((legacy_ev, EVENT_AFFECTED, legacy_obj))
        g.add((legacy_ev, EVENT_PERFORMED_BY, legacy_user))
        g.add((legacy_ev, RDFS.label, Literal("Legacy Note")))
        g.add((legacy_obj, DCTERMS.title, Literal("Legacy Note")))

        legacy_count_before = len(g)

        # Commit a new delegated agent event
        store = EventStore(ts_client)
        agent_iri = URIRef("urn:sempkm:agent:assistant")
        delegator_iri = URIRef("urn:sempkm:user:alice")
        plan_iri = URIRef("urn:sempkm:grant:g-123")
        new_obj = URIRef("https://example.org/data/Note/new")
        new_res = await store.commit(
            [
                Operation(
                    operation_type="object.create",
                    affected_iris=[str(new_obj)],
                    description="Agent Note",
                    data_triples=[(new_obj, DCTERMS.title, Literal("Agent Note"))],
                    materialize_inserts=[(new_obj, DCTERMS.title, Literal("Agent Note"))],
                )
            ],
            performed_by=agent_iri,
            acted_on_behalf_of=delegator_iri,
            had_plan=plan_iri,
        )

        # Legacy graph was NEVER rewritten
        assert len(ts_client.dataset.graph(legacy_ev)) == legacy_count_before
        assert (legacy_ev, RDF.type, PROV.Activity) not in ts_client.dataset.graph(legacy_ev)

        # Query service returns both seamlessly
        qsvc = EventQueryService(ts_client)
        events, _ = await qsvc.list_events()
        assert len(events) == 2
        by_iri = {e.event_iri: e for e in events}
        assert by_iri[str(new_res.event_iri)].performed_by == str(agent_iri)
        assert by_iri[str(new_res.event_iri)].acted_on_behalf_of == str(delegator_iri)
        assert by_iri[str(new_res.event_iri)].had_plan == str(plan_iri)
        assert by_iri[str(legacy_ev)].performed_by == str(legacy_user)
        assert by_iri[str(legacy_ev)].acted_on_behalf_of is None
        assert by_iri[str(legacy_ev)].had_plan is None

        # Fallback query path also surfaces delegated provenance
        fallback_events = await qsvc._list_events_fallback(filter_block="", limit=10)
        fb_by_iri = {e.event_iri: e for e in fallback_events}
        assert fb_by_iri[str(new_res.event_iri)].acted_on_behalf_of == str(delegator_iri)
        assert fb_by_iri[str(new_res.event_iri)].had_plan == str(plan_iri)

    async def test_commit_bulk_writes_provo_delegation_triples(
        self, ts_client: InMemoryTriplestoreClient
    ):
        store = EventStore(ts_client)
        agent_iri = URIRef("urn:sempkm:agent:bulk-importer")
        delegator_iri = URIRef("urn:sempkm:user:owner-1")
        plan_iri = URIRef("urn:sempkm:grant:bulk-plan")
        res = await store.commit_bulk(
            [
                Operation(
                    operation_type="object.create",
                    affected_iris=["https://example.org/data/Note/b1"],
                    description="Bulk 1",
                    data_triples=[],
                    materialize_inserts=[],
                )
            ],
            performed_by=agent_iri,
            summary="Bulk import",
            source="bulk-importer",
            acted_on_behalf_of=delegator_iri,
            had_plan=plan_iri,
        )
        g = ts_client.dataset.graph(res.event_iri)
        assert (res.event_iri, RDF.type, PROV.Activity) in g
        assert (res.event_iri, PROV.wasAssociatedWith, agent_iri) in g
        assert (agent_iri, PROV.actedOnBehalfOf, delegator_iri) in g
        assert (res.event_iri, PROV.hadPlan, plan_iri) in g


class TestOperationsLogProvODelegation:
    async def test_ops_log_dual_writes_and_isolates_per_activity_delegator_and_plan(
        self, ts_client: InMemoryTriplestoreClient
    ):
        ops_log = OperationsLogService(ts_client)
        agent_iri = "urn:sempkm:agent:shared-worker"
        user_a = "urn:sempkm:user:alice"
        user_b = "urn:sempkm:user:bob"
        plan_a = "urn:sempkm:grant:grant-a"
        plan_b = "urn:sempkm:grant:grant-b"

        act1 = await ops_log.log_activity(
            activity_type="agent.command",
            label="Task for Alice",
            started_at="2026-12-01T01:00:00Z",
            ended_at="2026-12-01T01:00:01Z",
            actor=agent_iri,
            acted_on_behalf_of=user_a,
            had_plan=plan_a,
            used_iris=["urn:sempkm:event:e1"],
            status="success",
        )
        act2 = await ops_log.log_activity(
            activity_type="agent.command",
            label="Task for Bob",
            started_at="2026-12-01T02:00:00Z",
            ended_at="2026-12-01T02:00:01Z",
            actor=agent_iri,
            acted_on_behalf_of=user_b,
            had_plan=plan_b,
            used_iris=["urn:sempkm:event:e2"],
            status="success",
        )

        # Verify raw PROV-O triples exist in urn:sempkm:ops-log
        ops_graph = ts_client.dataset.graph(URIRef(OPS_LOG_GRAPH))
        assert (URIRef(agent_iri), URIRef(PROV_ACTED_ON_BEHALF_OF), URIRef(user_a)) in ops_graph
        assert (URIRef(agent_iri), URIRef(PROV_ACTED_ON_BEHALF_OF), URIRef(user_b)) in ops_graph
        assert (URIRef(act1), URIRef(PROV_HAD_PLAN), URIRef(plan_a)) in ops_graph
        assert (URIRef(act2), URIRef(PROV_HAD_PLAN), URIRef(plan_b)) in ops_graph

        # list_activities returns 2 distinct rows with accurate per-activity delegator & plan
        activities, _ = await ops_log.list_activities(activity_type="agent.command")
        assert len(activities) == 2
        by_iri = {a["iri"]: a for a in activities}
        assert by_iri[act1]["actor"] == agent_iri
        assert by_iri[act1]["delegator"] == user_a
        assert by_iri[act1]["plan"] == plan_a
        assert by_iri[act2]["actor"] == agent_iri
        assert by_iri[act2]["delegator"] == user_b
        assert by_iri[act2]["plan"] == plan_b

        # get_activity returns delegator, plan, and used IRIs
        detail1 = await ops_log.get_activity(act1)
        assert detail1 is not None
        assert detail1["delegator"] == user_a
        assert detail1["plan"] == plan_a
        assert detail1["used"] == ["urn:sempkm:event:e1"]


class TestEndToEndAgentCommandProvOProvenance:
    async def test_agent_command_writes_provo_to_eventstore_and_ops_log(
        self, ts_client: InMemoryTriplestoreClient
    ):
        engine = create_async_engine("sqlite+aiosqlite://", echo=False)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)

        async with factory() as db:
            owner = User(id=uuid.uuid4(), email="owner@example.com", role="owner")
            db.add(owner)
            sess = UserSession(
                token=secrets.token_urlsafe(32),
                user_id=owner.id,
                expires_at=datetime.now(UTC).replace(tzinfo=None) + timedelta(days=7),
            )
            db.add(sess)
            await db.commit()

            app = FastAPI()
            app.state.auth_service = AuthService(factory)
            app.state.async_session_factory = factory
            app.state.triplestore_client = ts_client
            app.state.ops_log_service = OperationsLogService(ts_client)
            vq = AsyncMock()
            vq.enqueue = AsyncMock()
            wh = AsyncMock()
            wh.dispatch = AsyncMock()
            app.include_router(commands_router)

            async def override_db():
                yield db

            app.dependency_overrides[get_db_session] = override_db
            app.dependency_overrides[get_triplestore_client] = lambda: ts_client
            app.dependency_overrides[get_validation_queue] = lambda: vq
            app.dependency_overrides[get_webhook_service] = lambda: wh

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                p_resp = await client.post(
                    "/api/commands/grants/principals",
                    json={"agent_iri": "urn:sempkm:agent:e2e-agent", "name": "E2E Agent"},
                    cookies={"sempkm_session": sess.token},
                )
                agent_token = p_resp.json()["token"]
                g_resp = await client.post(
                    "/api/commands/grants",
                    json={
                        "agent_iri": "urn:sempkm:agent:e2e-agent",
                        "plan_iri": "urn:sempkm:behavior:auto-triage",
                        "allowed_commands": ["object.create"],
                        "max_budget": 3,
                    },
                    cookies={"sempkm_session": sess.token},
                )
                assert g_resp.status_code == 201

                cmd_resp = await client.post(
                    "/api/commands",
                    json={
                        "command": "object.create",
                        "params": {
                            "type": "urn:sempkm:model:basic-pkm:Note",
                            "slug": "provo-e2e-note",
                            "properties": {"dcterms:title": "PROV-O Note"},
                        },
                    },
                    headers={"Authorization": f"Bearer {agent_token}"},
                )
                assert cmd_resp.status_code == 200, cmd_resp.text
                ev_iri = cmd_resp.json()["event_iri"]

                # Verify /api/commands/grants/provenance surfaces agent X, user Y, plan Z
                prov_resp = await client.get(
                    "/api/commands/grants/provenance",
                    params={"delegator": f"urn:sempkm:user:{owner.id}"},
                    cookies={"sempkm_session": sess.token},
                )
                assert prov_resp.status_code == 200
                ev_list = prov_resp.json()["events"]
                assert len(ev_list) == 1
                assert ev_list[0]["event_iri"] == ev_iri
                assert ev_list[0]["performed_by"] == "urn:sempkm:agent:e2e-agent"
                assert ev_list[0]["acted_on_behalf_of"] == f"urn:sempkm:user:{owner.id}"
                assert ev_list[0]["had_plan"] == "urn:sempkm:behavior:auto-triage"

                # Verify OperationsLogService also recorded the delegated agent activity
                ops_acts, _ = await app.state.ops_log_service.list_activities(
                    activity_type="agent.command"
                )
                assert len(ops_acts) == 1
                assert ops_acts[0]["actor"] == "urn:sempkm:agent:e2e-agent"
                assert ops_acts[0]["delegator"] == f"urn:sempkm:user:{owner.id}"
                assert ops_acts[0]["plan"] == "urn:sempkm:behavior:auto-triage"

        await engine.dispose()
