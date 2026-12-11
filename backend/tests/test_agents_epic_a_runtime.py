"""Comprehensive tests for SemPKM Wave 16 (GH #145) Semantic Agents Epic A."""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
import rdflib
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from httpx import ASGITransport, AsyncClient
from jinja2_fragments.fastapi import Jinja2Blocks
from rdflib import BNode, Literal, URIRef
from rdflib.namespace import RDF
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.agents.compiler import ProposalCompileError, ProposalToCommandCompiler
from app.agents.epistemic import (
    EpistemicQuarantineError,
    EpistemicQuarantineService,
    hypothesis_graph_iri,
)
from app.agents.ir import (
    BehaviorCompileError,
    BehaviorIRCompiler,
    compile_rdf_behavior_graph,
)
from app.agents.models import (
    AgentBehaviorDeployment,
    AgentBehaviorRun,
    AgentGlobalControl,
    AgentNodeRun,
)
from app.agents.router import agents_api_router, agents_browser_router
from app.agents.runtime import (
    RunRejectedError,
    SequentialBehaviorRuntime,
    ShadowGateError,
    build_task_triage_vertical_slice_tree,
)
from app.ai.activity import LLMActivityService
from app.auth.dependencies import get_current_user, get_current_user_or_api
from app.auth.models import AgentPrincipal, CommandGrant, User
from app.commands.approvals import CommandApproval
from app.commands.grants import GrantDeniedError
from app.db.base import Base
from app.db.session import get_db_session
from app.dependencies import get_label_service, get_shapes_service, get_triplestore_client
from app.events.store import EventStore, reset_sequence_counters
from app.middleware.csp import CSPMiddleware
from app.models.loader import load_archive
from app.models.manifest import parse_manifest
from app.models.validator import validate_archive
from app.rdf.namespaces import CURRENT_GRAPH
from app.sparql.client import scope_to_current_graph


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
    """In-memory rdflib.Dataset triplestore supporting SELECT, ASK, and transactions."""

    def __init__(self) -> None:
        self.dataset = rdflib.Dataset()
        self._txns: dict[str, list[str]] = {}
        self._txn_counter = 0
        self.query_count = 0

    async def query(self, sparql: str) -> dict[str, Any]:
        self.query_count += 1
        from_iris = re.findall(r"FROM\s+<([^>]+)>", sparql, re.IGNORECASE)
        if from_iris:
            cleaned = re.sub(r"FROM\s+<[^>]+>\s*", "", sparql, flags=re.IGNORECASE)
            tmp_ds = rdflib.Dataset()
            for g_iri in from_iris:
                src_g = self.dataset.graph(URIRef(g_iri))
                for triple in src_g:
                    tmp_ds.default_graph.add(triple)
            qres = tmp_ds.query(cleaned)
        else:
            qres = self.dataset.query(sparql)
        if getattr(qres, "type", None) == "ASK":
            return {"boolean": bool(qres.askAnswer)}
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

    def seed_task(
        self,
        task_iri: str,
        *,
        title: str = "Review Q3 security roadmap?",
        priority: str = "low",
        status: str = "todo",
    ) -> None:
        g = self.dataset.graph(URIRef(CURRENT_GRAPH))
        s = URIRef(task_iri)
        g.add((s, RDF.type, URIRef("urn:sempkm:model:basic-pkm:Task")))
        g.add((s, URIRef("http://purl.org/dc/terms/title"), Literal(title)))
        g.add((s, URIRef("urn:sempkm:model:basic-pkm:priority"), Literal(priority)))
        g.add((s, URIRef("urn:sempkm:model:basic-pkm:taskStatus"), Literal(status)))


@pytest.fixture(autouse=True)
def _reset_seq():
    reset_sequence_counters()
    yield
    reset_sequence_counters()


@pytest.fixture
async def db_engine():
    engine = create_async_engine("sqlite+aiosqlite://", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def db_session(db_engine):
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        yield session


@pytest.fixture
async def owner_user(db_session: AsyncSession) -> User:
    user = User(
        id=uuid.uuid4(),
        email="owner@example.com",
        role="owner",
        display_name="Owner",
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


# ---------------------------------------------------------------------------
# 1. Mental Model Validation & Epistemic Quarantine
# ---------------------------------------------------------------------------


def test_models_agents_archive_validates_with_zero_warnings():
    model_dir = Path(__file__).resolve().parents[2] / "models" / "agents"
    manifest = parse_manifest(model_dir)
    assert manifest.modelId == "agents"
    assert manifest.entrypoints.docs == "README.md"

    archive = load_archive(model_dir, manifest)
    report = validate_archive(archive)
    assert report.is_valid, f"Validation errors: {report.errors}"
    assert report.warnings == [], f"Unexpected warnings: {report.warnings}"

    # Verify core Epic A classes & PROV-O subclasses
    expected_classes = [
        "Agent",
        "BehaviorSpec",
        "BehaviorRun",
        "NodeRun",
        "Impasse",
        "UncertaintySignal",
        "Approval",
        "Hypothesis",
    ]
    for cls_name in expected_classes:
        cls_uri = URIRef(f"urn:sempkm:model:agents:{cls_name}")
        assert (cls_uri, RDF.type, URIRef("http://www.w3.org/2002/07/owl#Class")) in archive.ontology


async def test_epistemic_quarantine_isolates_hypotheses_until_promoted(
    owner_user: User,
):
    client = InMemoryTriplestoreClient()
    task_iri = "https://example.org/data/Task/t-100"
    client.seed_task(task_iri, title="Unclear task", priority="low")

    svc = EpistemicQuarantineService(client)
    q_graph = hypothesis_graph_iri("triage-bot")
    assert q_graph == "urn:sempkm:agent:triage-bot:hypotheses"

    # Reject writing to urn:sempkm:current
    with pytest.raises(EpistemicQuarantineError):
        await svc.write_hypothesis(
            agent_id="triage-bot",
            title="Illegal write",
            confidence=0.9,
            justification="test",
            generated_by="urn:sempkm:agent-run:1",
            target_graph_override=CURRENT_GRAPH,
        )

    rec = await svc.write_hypothesis(
        agent_id="triage-bot",
        title="Task may be high priority",
        confidence=0.72,
        justification="Contains deadline keyword",
        generated_by="urn:sempkm:agent-run:r1",
        subject_iri=task_iri,
        predicate_iri="urn:sempkm:model:basic-pkm:priority",
        proposed_value="high",
        command_type="object.patch",
    )
    assert rec.quarantine_graph == q_graph
    assert rec.epistemic_status == "hypothesis"

    # scope_to_current_graph() must NEVER leak quarantined hypotheses into user queries
    scoped = scope_to_current_graph(
        "SELECT ?s ?title WHERE { ?s a <urn:sempkm:model:agents:Hypothesis> ; <http://purl.org/dc/terms/title> ?title }"
    )
    user_res = await client.query(scoped)
    assert user_res["results"]["bindings"] == []

    # Task in urn:sempkm:current is still "low"
    cur_g = client.dataset.graph(URIRef(CURRENT_GRAPH))
    priorities = [
        str(o)
        for o in cur_g.objects(
            URIRef(task_iri), URIRef("urn:sempkm:model:basic-pkm:priority")
        )
    ]
    assert priorities == ["low"]

    # Retract hypothesis -> stays out of urn:sempkm:current
    rec2 = await svc.write_hypothesis(
        agent_id="triage-bot",
        title="False alarm",
        confidence=0.3,
        justification="Low signal",
        generated_by="urn:sempkm:agent-run:r1",
        subject_iri=task_iri,
        predicate_iri="urn:sempkm:model:basic-pkm:priority",
        proposed_value="critical",
    )
    ret = await svc.retract_hypothesis(
        hypothesis_iri=rec2.hypothesis_iri,
        agent_id="triage-bot",
        reason="Superseded",
        retracted_by=f"urn:sempkm:user:{owner_user.id}",
    )
    assert ret["epistemic_status"] == "retracted"

    # Promote first hypothesis -> writes authoritatively via EventStore into urn:sempkm:current
    prom = await svc.promote_hypothesis(
        hypothesis_iri=rec.hypothesis_iri,
        agent_id="triage-bot",
        user_iri=f"urn:sempkm:user:{owner_user.id}",
        user_role=owner_user.role,
        event_store=EventStore(client),
    )
    assert prom["epistemic_status"] == "promoted"
    assert prom["event_iri"].startswith("urn:sempkm:event:")

    priorities_after = [
        str(o)
        for o in cur_g.objects(
            URIRef(task_iri), URIRef("urn:sempkm:model:basic-pkm:priority")
        )
    ]
    assert priorities_after == ["high"]


# ---------------------------------------------------------------------------
# 2. BehaviorIRCompiler & ProposalToCommandCompiler
# ---------------------------------------------------------------------------


def test_ir_compiler_rejects_blank_nodes_and_parallel():
    compiler = BehaviorIRCompiler()

    with pytest.raises(BehaviorCompileError, match="(?i)blank node"):
        compiler.compile(
            behavior_iri="urn:sempkm:behavior:test",
            version="1.0.0",
            agent_iri="urn:sempkm:agent:bot",
            name="Blank node test",
            tree={
                "node_iri": "_:b0",
                "node_type": "SparqlSelect",
                "params": {"query": "SELECT ?s WHERE { ?s ?p ?o }"},
            },
        )

    with pytest.raises(BehaviorCompileError, match="Parallel"):
        compiler.compile(
            behavior_iri="urn:sempkm:behavior:test",
            version="1.0.0",
            agent_iri="urn:sempkm:agent:bot",
            name="Parallel test",
            tree={
                "node_iri": "urn:sempkm:behavior:test/node/root",
                "node_type": "Parallel",
                "children": [
                    {
                        "node_iri": "urn:sempkm:behavior:test/node/c1",
                        "node_type": "SparqlSelect",
                        "params": {"query": "SELECT ?s WHERE { ?s ?p ?o }"},
                    }
                ],
            },
        )

    # RDF blank nodes rejected too
    with pytest.raises(BehaviorCompileError, match="Blank nodes"):
        compile_rdf_behavior_graph(
            '@prefix agents: <urn:sempkm:model:agents:> .\n'
            '<urn:sempkm:behavior:b1> agents:rootNode [ agents:nodeType "SparqlSelect" ] .',
            behavior_iri="urn:sempkm:behavior:b1",
            agent_iri="urn:sempkm:agent:bot",
            name="RDF BNode test",
        )

    # Valid sequential tree produces deterministic IR hash
    valid_tree = build_task_triage_vertical_slice_tree(
        task_iri="https://example.org/data/Task/t-1"
    )
    c1 = compiler.compile(
        behavior_iri="urn:sempkm:behavior:task-triage",
        version="1.0.0",
        agent_iri="urn:sempkm:agent:triage",
        name="Task Triage",
        tree=valid_tree,
        autonomy_level="act-reversible",
    )
    c2 = compiler.compile(
        behavior_iri="urn:sempkm:behavior:task-triage",
        version="1.0.0",
        agent_iri="urn:sempkm:agent:triage",
        name="Task Triage",
        tree=valid_tree,
        autonomy_level="act-reversible",
    )
    assert c1.ir_hash == c2.ir_hash
    assert c1.node_count == 8


async def test_proposal_compiler_validates_grants_and_binds_hashes(
    db_session: AsyncSession, owner_user: User
):
    client = InMemoryTriplestoreClient()
    task_iri = "https://example.org/data/Task/t-200"
    client.seed_task(task_iri, title="Fix flaky build", priority="low")

    agent_iri = "urn:sempkm:agent:grant-bot"
    principal = AgentPrincipal(
        id=uuid.uuid4(),
        agent_iri=agent_iri,
        name="Grant Bot",
        principal_type="agent",
        delegator_user_id=owner_user.id,
        delegator_user_iri=f"urn:sempkm:user:{owner_user.id}",
        enabled=True,
    )
    db_session.add(principal)
    await db_session.flush()

    grant = CommandGrant(
        id=uuid.uuid4(),
        grant_iri="urn:sempkm:grant:task-tags-only",
        principal_id=principal.id,
        delegator_user_id=owner_user.id,
        delegator_user_iri=f"urn:sempkm:user:{owner_user.id}",
        name="Patch Task tags",
        allowed_commands_json=json.dumps(["object.patch"]),
        target_graph=CURRENT_GRAPH,
        allowed_target_classes_json=json.dumps(["urn:sempkm:model:basic-pkm:Task"]),
        permitted_predicates_json=json.dumps(["urn:sempkm:model:basic-pkm:tags"]),
        effect_class="reversible",
        max_budget=5,
        remaining_budget=5,
        enabled=True,
    )
    db_session.add(grant)
    await db_session.commit()

    compiler = ProposalToCommandCompiler(client)

    # Disallowed predicate (bpkm:priority) rejected by server-side CommandGrant
    with pytest.raises(GrantDeniedError):
        await compiler.compile_and_bind(
            db_session,
            proposal={
                "rdf_turtle": f'<{task_iri}> <urn:sempkm:model:basic-pkm:priority> "critical" .',
                "mode": "object.patch",
            },
            agent_iri=agent_iri,
            require_grant=True,
        )

    # Permitted predicate (bpkm:tags) compiles cleanly from RDF Turtle and binds hashes
    compiled = await compiler.compile_and_bind(
        db_session,
        proposal={
            "rdf_turtle": f'<{task_iri}> <urn:sempkm:model:basic-pkm:tags> "triaged" .',
            "mode": "object.patch",
        },
        agent_iri=agent_iri,
        require_grant=True,
    )
    assert compiled.commands[0].command == "object.patch"
    assert compiled.grant_iri == "urn:sempkm:grant:task-tags-only"
    assert len(compiled.payload_hash) == 64
    assert len(compiled.precondition_hash) == 64


# ---------------------------------------------------------------------------
# 3. SequentialBehaviorRuntime: Shadow Gate, Resume, Replay, Kill Switch, Vertical Slice
# ---------------------------------------------------------------------------


async def test_shadow_gate_graduated_autonomy_replay_and_undo(
    db_session: AsyncSession, owner_user: User
):
    client = InMemoryTriplestoreClient()
    task_iri = "https://example.org/data/Task/t-slice"
    client.seed_task(task_iri, title="Urgent production database migration review", priority="low")

    llm_calls = {"count": 0}

    async def fake_llm(model: str, messages: list[dict[str, str]], temp: float) -> dict[str, Any]:
        llm_calls["count"] += 1
        return {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "classification": "high-impact",
                                "confidence": 0.65,
                                "recommended_tag": "triaged",
                                "recommended_priority": "high",
                                "justification": "Production migration needs review",
                                "uncertain": True,
                            }
                        )
                    }
                }
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 20},
        }

    llm_svc = LLMActivityService(completion_fn=fake_llm)
    rt = SequentialBehaviorRuntime(client, llm_service=llm_svc)

    tree = build_task_triage_vertical_slice_tree(
        task_iri=task_iri,
        behavior_iri="urn:sempkm:behavior:task-triage",
        agent_id="task-triage-assistant",
        reversible_tag="triaged",
        proposed_priority="high",
    )
    dep = await rt.deploy_behavior(
        db_session,
        behavior_iri="urn:sempkm:behavior:task-triage",
        version="1.0.0",
        agent_iri="urn:sempkm:agent:task-triage-assistant",
        name="Task Triage Vertical Slice",
        tree=tree,
        autonomy_level="act-reversible",
        created_by_user_id=owner_user.id,
        delegator_user_iri=f"urn:sempkm:user:{owner_user.id}",
    )
    assert dep.shadow_verified is False

    # 1. Live run BEFORE shadow verification MUST be rejected
    with pytest.raises(ShadowGateError):
        await rt.start_run(db_session, deployment_id=str(dep.id), shadow=False)

    # 2. Shadow run succeeds, records would_have_executed, and makes ZERO mutations
    shadow_run = await rt.start_run(
        db_session,
        deployment_id=str(dep.id),
        shadow=True,
        initial_memory={"triage_enabled": True, "budget": 5},
    )
    assert shadow_run.state == "completed"
    assert shadow_run.is_shadow is True
    kinds = [x["kind"] for x in shadow_run.would_have_executed]
    assert kinds == ["WriteHypothesis", "SemPKMCommand", "RequestApproval"]
    await db_session.refresh(dep)
    assert dep.shadow_verified is True

    cur_g = client.dataset.graph(URIRef(CURRENT_GRAPH))
    assert list(cur_g.objects(URIRef(task_iri), URIRef("urn:sempkm:model:basic-pkm:tags"))) == []
    assert [
        str(o)
        for o in cur_g.objects(URIRef(task_iri), URIRef("urn:sempkm:model:basic-pkm:priority"))
    ] == ["low"]

    # 3. Live run executes reversible tag + quarantined hypothesis, then SUSPENDS at RequestApproval
    llm_calls["count"] = 0
    live_run = await rt.start_run(
        db_session,
        deployment_id=str(dep.id),
        shadow=False,
        initial_memory={"triage_enabled": True, "budget": 5},
    )
    assert live_run.state == "suspended"
    assert live_run.approval_id is not None
    assert llm_calls["count"] == 1
    assert [
        str(o)
        for o in cur_g.objects(URIRef(task_iri), URIRef("urn:sempkm:model:basic-pkm:tags"))
    ] == ["triaged"]
    assert [
        str(o)
        for o in cur_g.objects(URIRef(task_iri), URIRef("urn:sempkm:model:basic-pkm:priority"))
    ] == ["low"]

    # 4. Approve the durable CommandApproval and resume -> completes + replays LLM without re-calling!
    approval = (
        await db_session.execute(
            select(CommandApproval).where(CommandApproval.id == uuid.UUID(live_run.approval_id))
        )
    ).scalar_one()
    approval.status = "approved"
    approval.approving_user_id = owner_user.id
    approval.approving_user_iri = f"urn:sempkm:user:{owner_user.id}"
    await db_session.commit()

    resumed = await rt.resume_run(
        db_session,
        run_id=str(live_run.id),
        wake_signal={"type": "approval_granted", "decision": "approve"},
    )
    assert resumed.state == "completed"
    assert llm_calls["count"] == 1  # Replayed without re-calling LLM!
    assert len(resumed.wake_signals) == 1
    assert [
        str(o)
        for o in cur_g.objects(URIRef(task_iri), URIRef("urn:sempkm:model:basic-pkm:priority"))
    ] == ["high"]

    # 5. Undo the reversible autonomous tagging effect via EventStore compensation
    effects = resumed.working_memory["executed_effects"]
    tag_effect = effects[0]
    assert tag_effect["reversible"] is True
    undo_res = await rt.undo_run_effect(
        db_session,
        run_id=str(resumed.id),
        event_iri=tag_effect["event_iri"],
        user_iri=f"urn:sempkm:user:{owner_user.id}",
        user_role=owner_user.role,
    )
    assert undo_res["undo_event_iri"].startswith("urn:sempkm:event:")
    assert list(cur_g.objects(URIRef(task_iri), URIRef("urn:sempkm:model:basic-pkm:tags"))) == []


async def test_resume_reevaluates_ancestor_guards_and_blocks_missing_handler(
    db_session: AsyncSession, owner_user: User
):
    client = InMemoryTriplestoreClient()
    task_iri = "https://example.org/data/Task/t-guard"
    client.seed_task(task_iri, title="Guard test task", priority="low")

    rt = SequentialBehaviorRuntime(client)
    tree = {
        "node_iri": "urn:sempkm:behavior:guard-test/node/guard",
        "node_type": "Condition",
        "params": {"key": "gate_open", "op": "equals", "value": True},
        "child": {
            "node_iri": "urn:sempkm:behavior:guard-test/node/approve",
            "node_type": "RequestApproval",
            "params": {
                "proposal": {
                    "operation": "object.patch",
                    "iri": task_iri,
                    "properties": {"urn:sempkm:model:basic-pkm:priority": "critical"},
                }
            },
        },
    }
    dep = await rt.deploy_behavior(
        db_session,
        behavior_iri="urn:sempkm:behavior:guard-test",
        version="1.0.0",
        agent_iri="urn:sempkm:agent:guard-bot",
        name="Guard Resume Test",
        tree=tree,
    )
    await rt.start_run(
        db_session,
        deployment_id=str(dep.id),
        shadow=True,
        initial_memory={"gate_open": True},
    )

    # Missing handler version -> run blocks immediately with Impasse
    run_blocked = await rt.start_run(
        db_session,
        deployment_id=str(dep.id),
        shadow=False,
        initial_memory={"gate_open": True},
        handler_available_fn=lambda v: False,
    )
    assert run_blocked.state == "blocked"
    assert run_blocked.impasse["reason"] == "missing_handler_version"

    # Normal start suspends at RequestApproval
    run = await rt.start_run(
        db_session,
        deployment_id=str(dep.id),
        shadow=False,
        initial_memory={"gate_open": True},
    )
    assert run.state == "suspended"

    # Flip working memory so ancestor Condition now fails before resume
    wm = run.working_memory
    wm["gate_open"] = False
    run.working_memory_json = json.dumps(wm)
    await db_session.commit()

    # Even if approval was approved, ancestor Condition MUST fail BEFORE resuming node
    approval = (
        await db_session.execute(
            select(CommandApproval).where(CommandApproval.id == uuid.UUID(run.approval_id))
        )
    ).scalar_one()
    approval.status = "approved"
    await db_session.commit()

    resumed = await rt.resume_run(
        db_session,
        run_id=str(run.id),
        wake_signal={"type": "approval_granted", "decision": "approve"},
    )
    assert resumed.state == "failed"
    assert resumed.impasse["reason"] == "ancestor_guard_failed"
    cur_g = client.dataset.graph(URIRef(CURRENT_GRAPH))
    assert [
        str(o)
        for o in cur_g.objects(URIRef(task_iri), URIRef("urn:sempkm:model:basic-pkm:priority"))
    ] == ["low"]


async def test_global_kill_switch_cancels_suspended_and_blocked_runs(
    db_session: AsyncSession, owner_user: User
):
    client = InMemoryTriplestoreClient()
    task_iri = "https://example.org/data/Task/t-kill"
    client.seed_task(task_iri, title="Kill switch task", priority="low")

    rt = SequentialBehaviorRuntime(client)
    tree = {
        "node_iri": "urn:sempkm:behavior:ks/node/approve",
        "node_type": "RequestApproval",
        "params": {
            "proposal": {
                "operation": "object.patch",
                "iri": task_iri,
                "properties": {"urn:sempkm:model:basic-pkm:priority": "high"},
            }
        },
    }
    dep = await rt.deploy_behavior(
        db_session,
        behavior_iri="urn:sempkm:behavior:ks",
        version="1.0.0",
        agent_iri="urn:sempkm:agent:ks-bot",
        name="Kill Switch Test",
        tree=tree,
    )
    await rt.start_run(db_session, deployment_id=str(dep.id), shadow=True)
    r_susp = await rt.start_run(db_session, deployment_id=str(dep.id), shadow=False)
    r_blk = await rt.start_run(
        db_session,
        deployment_id=str(dep.id),
        shadow=False,
        handler_available_fn=lambda v: False,
    )
    assert r_susp.state == "suspended"
    assert r_blk.state == "blocked"

    ks_res = await rt.set_global_control(
        db_session,
        kill_switch_active=True,
        pause_all=True,
        reason="Emergency stop",
        updated_by_user_iri=f"urn:sempkm:user:{owner_user.id}",
    )
    assert ks_res["kill_switch_active"] is True
    assert ks_res["cancelled_runs_count"] == 2

    await db_session.refresh(r_susp)
    await db_session.refresh(r_blk)
    assert r_susp.state == "cancelled"
    assert r_susp.kill_switch_triggered is True
    assert r_blk.state == "cancelled"

    with pytest.raises(RunRejectedError):
        await rt.start_run(db_session, deployment_id=str(dep.id), shadow=True)


# ---------------------------------------------------------------------------
# 4. Agent Studio Home UI & API Router Integration Tests
# ---------------------------------------------------------------------------


async def test_agent_studio_and_api_routes_csp_clean(
    db_engine, db_session: AsyncSession, owner_user: User
):
    client = InMemoryTriplestoreClient()
    task_iri = "https://example.org/data/Task/t-ui"
    client.seed_task(task_iri, title="UI triage task", priority="low")

    templates_dir = Path(__file__).resolve().parents[1] / "app" / "templates"
    templates = Jinja2Blocks(directory=str(templates_dir))
    templates.env.filters["asset_url"] = lambda name: f"/static/{name}"

    app = FastAPI()
    app.add_middleware(CSPMiddleware)
    app.state.templates = templates
    app.state.prefix_registry = None

    factory = async_sessionmaker(db_engine, expire_on_commit=False)

    async def _override_db():
        async with factory() as s:
            yield s

    app.include_router(agents_api_router)
    app.include_router(agents_browser_router)
    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_triplestore_client] = lambda: client
    app.dependency_overrides[get_current_user] = lambda: owner_user
    app.dependency_overrides[get_current_user_or_api] = lambda: owner_user
    app.dependency_overrides[get_shapes_service] = lambda: None
    app.dependency_overrides[get_label_service] = lambda: None

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # Deploy via API using task_triage preset
        dep_resp = await ac.post(
            "/api/agents/behaviors",
            json={
                "behavior_iri": "urn:sempkm:behavior:studio-demo",
                "version": "1.0.0",
                "agent_iri": "urn:sempkm:agent:studio-bot",
                "name": "Studio Demo Behavior",
                "preset": "task_triage",
                "task_iri": task_iri,
                "autonomy_level": "act-reversible",
            },
        )
        assert dep_resp.status_code == 201
        dep_id = dep_resp.json()["id"]

        # Live run blocked before shadow
        bad_live = await ac.post(f"/api/agents/behaviors/{dep_id}/run", json={"shadow": False})
        assert bad_live.status_code == 409

        # Shadow run succeeds
        sh_resp = await ac.post(f"/api/agents/behaviors/{dep_id}/run", json={"shadow": True})
        assert sh_resp.status_code == 200
        assert sh_resp.json()["state"] == "completed"

        # Live run suspends for approval
        live_resp = await ac.post(f"/api/agents/behaviors/{dep_id}/run", json={"shadow": False})
        assert live_resp.status_code == 200
        assert live_resp.json()["state"] == "suspended"

        # Render Agent Studio Home (/browser/agents)
        studio_resp = await ac.get("/browser/agents")
        assert studio_resp.status_code == 200
        csp = studio_resp.headers["content-security-policy"]
        assert "'unsafe-inline'" not in csp.split("style-src")[0]
        body = studio_resp.text
        assert "What is it waiting on?" in body
        assert "What did it do recently?" in body
        assert "What does it want to do next?" in body
        assert "What does it need from me?" in body
        assert "Pause All / Kill Switch" in body
        assert "Approve &amp; Resume" in body
        assert "Promote to Current" in body
        assert "Undo Effect" in body
        # Zero inline event handlers
        assert "onclick=" not in body.lower()
        assert "hx-on:" not in body.lower()


async def test_guest_forbidden_on_mutating_browser_routes_and_reject_requires_owner_or_delegator(
    db_engine, db_session: AsyncSession, owner_user: User
):
    client = InMemoryTriplestoreClient()
    guest_user = User(
        id=uuid.uuid4(),
        email="guest@example.com",
        role="guest",
        display_name="Guest",
    )
    other_member = User(
        id=uuid.uuid4(),
        email="member@example.com",
        role="member",
        display_name="Other Member",
    )
    db_session.add_all([guest_user, other_member])

    approval_id = uuid.uuid4()
    approval = CommandApproval(
        id=approval_id,
        approval_iri=f"urn:sempkm:approval:{approval_id}",
        requesting_principal="urn:sempkm:agent:studio-bot",
        delegator_user_iri=f"urn:sempkm:user:{owner_user.id}",
        behavior_iri="urn:sempkm:behavior:studio-demo",
        autonomy_level="propose",
        payload_json="[]",
        payload_hash="0" * 64,
        precondition_hash="0" * 64,
        status="pending",
    )
    db_session.add(approval)
    await db_session.commit()

    templates_dir = Path(__file__).resolve().parents[1] / "app" / "templates"
    templates = Jinja2Blocks(directory=str(templates_dir))
    templates.env.filters["asset_url"] = lambda name: f"/static/{name}"

    active_user = {"user": guest_user}

    app = FastAPI()
    app.state.templates = templates
    app.state.prefix_registry = None
    app.include_router(agents_api_router)
    app.include_router(agents_browser_router)

    factory = async_sessionmaker(db_engine, expire_on_commit=False)

    async def _override_db():
        async with factory() as s:
            yield s

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_triplestore_client] = lambda: client
    app.dependency_overrides[get_current_user] = lambda: active_user["user"]
    app.dependency_overrides[get_current_user_or_api] = lambda: active_user["user"]
    app.dependency_overrides[get_shapes_service] = lambda: None
    app.dependency_overrides[get_label_service] = lambda: None

    dep_id = str(uuid.uuid4())
    run_id = str(uuid.uuid4())

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # Guest can view GET /browser/agents
        get_resp = await ac.get("/browser/agents")
        assert get_resp.status_code == 200

        # Guest MUST get 403 on all 9 mutating /browser/agents/* POST endpoints
        mutating_posts = [
            ("/browser/agents/control", {"action": "activate_kill_switch"}),
            (f"/browser/agents/behaviors/{dep_id}/run", {"shadow": "true"}),
            (f"/browser/agents/runs/{run_id}/resume", {}),
            (f"/browser/agents/runs/{run_id}/cancel", {}),
            (f"/browser/agents/runs/{run_id}/undo", {"event_iri": ""}),
            (f"/browser/agents/approvals/{approval_id}/approve", {}),
            (f"/browser/agents/approvals/{approval_id}/reject", {}),
            (
                "/browser/agents/hypotheses/promote",
                {"hypothesis_iri": "urn:sempkm:agent:bot:hypothesis:1", "agent_id": "bot"},
            ),
            (
                "/browser/agents/hypotheses/retract",
                {"hypothesis_iri": "urn:sempkm:agent:bot:hypothesis:1", "agent_id": "bot"},
            ),
        ]
        for url, form_data in mutating_posts:
            resp = await ac.post(url, data=form_data)
            assert resp.status_code == 403, f"Expected 403 for guest POST {url}, got {resp.status_code}"

        # Non-delegator member cannot reject an approval owned by owner_user
        active_user["user"] = other_member
        reject_resp = await ac.post(f"/browser/agents/approvals/{approval_id}/reject", data={})
        assert reject_resp.status_code == 200
        assert "Only owner or delegator can reject" in reject_resp.text

    # Confirm approval remained pending in DB
    await db_session.refresh(approval)
    assert approval.status == "pending"


async def test_sparql_injection_rejected_by_safe_iri_across_agents(
    db_engine, db_session: AsyncSession, owner_user: User
):
    crafted_iris = [
        "urn:x> } FROM <urn:other> WHERE { ?s ?p ?o",
        "not-a-valid-iri",
        "javascript:alert(1)",
        "https://example.org/Task/1> . <urn:evil:1",
    ]
    for bad_iri in crafted_iris:
        with pytest.raises(ValueError):
            build_task_triage_vertical_slice_tree(task_iri=bad_iri)
        with pytest.raises(ValueError):
            build_task_triage_vertical_slice_tree(
                task_iri="https://example.org/data/Task/t-1",
                behavior_iri=bad_iri,
            )

    client = InMemoryTriplestoreClient()
    svc = EpistemicQuarantineService(client)
    for bad_iri in crafted_iris:
        with pytest.raises(ValueError):
            await svc.write_hypothesis(
                agent_id="triage-bot",
                title="Injected hypothesis",
                confidence=0.5,
                justification="test",
                generated_by="urn:sempkm:agent-run:1",
                hypothesis_iri=bad_iri,
            )

    app = FastAPI()
    app.include_router(agents_api_router)
    factory = async_sessionmaker(db_engine, expire_on_commit=False)

    async def _override_db():
        async with factory() as s:
            yield s

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_triplestore_client] = lambda: client
    app.dependency_overrides[get_current_user_or_api] = lambda: owner_user

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        for bad_iri in crafted_iris:
            resp = await ac.post(
                "/api/agents/behaviors",
                json={
                    "behavior_iri": "urn:sempkm:behavior:inj-test",
                    "version": "1.0.0",
                    "agent_iri": "urn:sempkm:agent:inj-bot",
                    "name": "Injection Test",
                    "preset": "task_triage",
                    "task_iri": bad_iri,
                },
            )
            assert resp.status_code == 400, f"Expected 400 for task_iri={bad_iri!r}, got {resp.status_code}"

            resp2 = await ac.post(
                "/api/agents/behaviors",
                json={
                    "behavior_iri": bad_iri,
                    "version": "1.0.0",
                    "agent_iri": "urn:sempkm:agent:inj-bot",
                    "name": "Injection Test",
                    "preset": "task_triage",
                    "task_iri": "https://example.org/data/Task/t-1",
                },
            )
            assert resp2.status_code == 400, f"Expected 400 for behavior_iri={bad_iri!r}, got {resp2.status_code}"

