"""Proposal-to-Command Compiler for SemPKM Semantic Agents (GH #145).

Implements ``.gsd/design/SEMANTIC-AGENTS-EPIC-REVIEW.md`` §3.5, §7.6 & §9.3/§9.7:
- Maps candidate RDF / JSON-LD proposals produced by ``ConstructProposal`` into
  closed typed SemPKM command envelopes (``object.create``, ``object.patch``,
  ``edge.create``).
- Validates candidate commands against server-side ``AgentPrincipal`` +
  ``CommandGrant`` SHACL constraints (without manufacturing or widening grants).
- Binds immutable canonical ``payload_hash``, ``precondition_sequence``, and
  target-object ``precondition_hash`` via ``app.commands.approvals``.
- Integrates with ``LLMActivityService`` for schema-constrained, redacted
  interpretation activities.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from rdflib import BNode, Graph, Literal, URIRef
from rdflib.namespace import RDF
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.activity import LLMActivityService
from app.commands.approvals import (
    CommandApproval,
    _query_max_event_sequence,
    compute_canonical_payload_hash,
    compute_target_state_hash,
    extract_target_iris,
    parse_approval_commands,
    serialize_canonical_commands,
)
from app.commands.grants import (
    GrantDeniedError,
    _evaluate_single_grant,
    _format_dt,
    _load_principal_and_grants,
    _normalize_dt,
)
from app.commands.schemas import Command, GrantViolation
from app.config import settings
from app.rdf.namespaces import CURRENT_GRAPH
from app.triplestore.client import TriplestoreClient

logger = logging.getLogger(__name__)


class ProposalCompileError(ValueError):
    """Raised when a candidate RDF proposal cannot be compiled to typed commands."""


@dataclass
class CompiledProposal:
    """Compiled, grant-checked, precondition-bound command batch."""

    commands: list[Command]
    commands_json: list[dict[str, Any]]
    payload_hash: str
    target_graph: str
    target_iris: list[str]
    precondition_sequence: int
    precondition_hash: str
    grant_iri: str | None = None
    grant_snapshot: list[dict[str, Any]] = field(default_factory=list)
    delegator_user_iri: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "commands": self.commands_json,
            "payload_hash": self.payload_hash,
            "target_graph": self.target_graph,
            "target_iris": self.target_iris,
            "precondition_sequence": self.precondition_sequence,
            "precondition_hash": self.precondition_hash,
            "grant_iri": self.grant_iri,
            "delegator_user_iri": self.delegator_user_iri,
        }


def _literal_to_python(term: Literal) -> Any:
    val = term.toPython()
    if isinstance(val, (str, int, float, bool)):
        return val
    return str(term)


class ProposalToCommandCompiler:
    """Compiles candidate RDF / JSON-LD proposals to typed SemPKM command envelopes."""

    def __init__(
        self,
        client: TriplestoreClient,
        *,
        prefix_registry: Any = None,
        base_namespace: str | None = None,
    ) -> None:
        self._client = client
        self._prefix_registry = prefix_registry
        self._base_namespace = base_namespace or settings.base_namespace

    def compile_proposal_to_commands(
        self,
        proposal: dict[str, Any] | list[dict[str, Any]] | str,
    ) -> list[Command]:
        """Map a candidate RDF graph or structured proposal dict(s) into typed ``Command``s.

        Supported input forms:
        1. Explicit typed command dict or list of dicts (``{"command": "object.patch", "params": ...}``)
        2. Structured candidate proposal dict:
           - ``{"operation": "object.create" | "object.patch" | "edge.create", ...}``
        3. Candidate RDF graph (Turtle string or JSON-LD dict/string):
           - ``rdf:type`` triple present on a subject -> ``object.create``
           - ``sempkm:Edge`` or explicit ``edge_predicate`` -> ``edge.create``
           - Existing subject IRI with predicate/object properties -> ``object.patch``
        """
        raw_commands: list[dict[str, Any]] = []

        if isinstance(proposal, list):
            for item in proposal:
                raw_commands.extend(self._single_item_to_raw_commands(item))
        elif isinstance(proposal, dict):
            if "rdf_turtle" in proposal or "rdf_jsonld" in proposal or "@graph" in proposal:
                rdf_src = proposal.get("rdf_turtle") or proposal.get("rdf_jsonld") or proposal
                raw_commands.extend(
                    self._rdf_to_raw_commands(
                        rdf_src,
                        mode_hint=proposal.get("mode"),
                        existing_subjects=set(proposal.get("existing_subjects") or []),
                    )
                )
            else:
                raw_commands.extend(self._single_item_to_raw_commands(proposal))
        elif isinstance(proposal, str):
            raw_commands.extend(self._rdf_to_raw_commands(proposal))
        else:
            raise ProposalCompileError(f"Unsupported proposal type: {type(proposal).__name__}")

        if not raw_commands:
            raise ProposalCompileError("Proposal produced zero SemPKM commands")

        try:
            return parse_approval_commands(raw_commands)
        except Exception as exc:
            raise ProposalCompileError(f"Proposal failed typed Command validation: {exc}") from exc

    def _single_item_to_raw_commands(self, item: dict[str, Any]) -> list[dict[str, Any]]:
        if "command" in item and "params" in item:
            cmd_name = str(item["command"])
            if cmd_name not in ("object.create", "object.patch", "edge.create"):
                raise ProposalCompileError(
                    f"Proposal compiler only permits object.create, object.patch, edge.create; got {cmd_name!r}"
                )
            return [item]

        op = str(item.get("operation") or item.get("command_type") or "").strip()
        if not op:
            if item.get("source") and item.get("target") and item.get("predicate"):
                op = "edge.create"
            elif item.get("type") and item.get("properties") is not None:
                op = "object.create"
            elif item.get("subject_iri") or item.get("iri"):
                op = "object.patch"

        if op == "object.create":
            return [
                {
                    "command": "object.create",
                    "params": {
                        "type": item["type"],
                        "iri": item.get("iri"),
                        "slug": item.get("slug"),
                        "properties": dict(item.get("properties") or {}),
                    },
                }
            ]
        if op == "object.patch":
            subj = item.get("iri") or item.get("subject_iri")
            props = dict(item.get("properties") or {})
            if not props and item.get("predicate") and "value" in item:
                props[str(item["predicate"])] = item["value"]
            if not subj or not props:
                raise ProposalCompileError("object.patch proposal requires iri and non-empty properties")
            return [
                {
                    "command": "object.patch",
                    "params": {
                        "iri": subj,
                        "properties": props,
                    },
                }
            ]
        if op == "edge.create":
            return [
                {
                    "command": "edge.create",
                    "params": {
                        "source": item["source"],
                        "target": item["target"],
                        "predicate": item["predicate"],
                        "properties": dict(item.get("properties") or {}),
                    },
                }
            ]
        raise ProposalCompileError(f"Unsupported proposal operation {op!r}")

    def _rdf_to_raw_commands(
        self,
        rdf_src: Any,
        *,
        mode_hint: str | None = None,
        existing_subjects: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        g = Graph()
        try:
            if isinstance(rdf_src, str):
                fmt = "json-ld" if rdf_src.strip().startswith(("{", "[")) else "turtle"
                g.parse(data=rdf_src, format=fmt)
            else:
                g.parse(data=json.dumps(rdf_src), format="json-ld")
        except Exception as exc:
            raise ProposalCompileError(f"Failed to parse candidate RDF proposal: {exc}") from exc

        existing = existing_subjects or set()
        commands: list[dict[str, Any]] = []

        subjects = sorted({s for s in g.subjects()}, key=str)
        for s in subjects:
            if isinstance(s, BNode):
                raise ProposalCompileError(
                    "Candidate RDF proposal contains a blank node; skolemised IRIs are required"
                )
            subj_str = str(s)
            types = [str(o) for o in g.objects(s, RDF.type)]
            props: dict[str, Any] = {}
            edge_links: list[tuple[str, str]] = []

            for _, p, o in g.triples((s, None, None)):
                if p == RDF.type:
                    continue
                if isinstance(o, BNode):
                    raise ProposalCompileError(
                        f"Candidate RDF proposal on {subj_str!r} contains blank node object"
                    )
                p_str = str(p)
                if isinstance(o, URIRef):
                    if mode_hint == "edge.create":
                        edge_links.append((p_str, str(o)))
                    else:
                        props[p_str] = str(o)
                elif isinstance(o, Literal):
                    val = _literal_to_python(o)
                    if p_str in props:
                        prev = props[p_str]
                        props[p_str] = prev + [val] if isinstance(prev, list) else [prev, val]
                    else:
                        props[p_str] = val

            for pred_iri, target_iri in edge_links:
                commands.append(
                    {
                        "command": "edge.create",
                        "params": {
                            "source": subj_str,
                            "target": target_iri,
                            "predicate": pred_iri,
                            "properties": {},
                        },
                    }
                )

            if types and subj_str not in existing and mode_hint != "object.patch":
                commands.append(
                    {
                        "command": "object.create",
                        "params": {
                            "type": types[0],
                            "iri": subj_str,
                            "properties": props,
                        },
                    }
                )
            elif props:
                commands.append(
                    {
                        "command": "object.patch",
                        "params": {
                            "iri": subj_str,
                            "properties": props,
                        },
                    }
                )

        return commands

    async def validate_against_grants(
        self,
        db: AsyncSession,
        *,
        agent_iri: str,
        commands: list[Command],
        target_graph: str = CURRENT_GRAPH,
        delegator_user_iri: str | None = None,
        require_grant: bool = False,
    ) -> tuple[str | None, list[dict[str, Any]], str | None]:
        """Validate *commands* against server-side ``CommandGrant`` constraints.

        Does NOT decrement budget (that happens atomically at dispatch/commit time).
        Returns ``(matched_grant_iri, grants_snapshot, effective_delegator_iri)``.
        """
        principal, grants = await _load_principal_and_grants(
            db=db, principal_id_raw=None, agent_iri=agent_iri
        )
        now = datetime.now(UTC).replace(tzinfo=None)

        if principal is not None:
            if principal.revoked_at is not None or not principal.enabled:
                raise GrantDeniedError(
                    "Agent principal is disabled or revoked",
                    agent_iri=agent_iri,
                    violations=[
                        GrantViolation(
                            constraint="principal_status",
                            message="Agent principal is disabled or revoked",
                        )
                    ],
                )
            if not delegator_user_iri:
                delegator_user_iri = principal.delegator_user_iri or (
                    f"urn:sempkm:user:{principal.delegator_user_id}"
                    if principal.delegator_user_id
                    else None
                )

        if not grants:
            if require_grant or principal is not None:
                raise GrantDeniedError(
                    "No command grant found for agent principal",
                    agent_iri=agent_iri,
                    violations=[
                        GrantViolation(
                            constraint="no_active_grant",
                            message=f"Agent principal {agent_iri} has no command grants",
                        )
                    ],
                )
            return None, [], delegator_user_iri

        grants_snapshot: list[dict[str, Any]] = []
        for g in grants:
            g_exp = _normalize_dt(g.expires_at)
            if not g.enabled or g.revoked_at is not None or (g_exp is not None and g_exp <= now):
                continue
            grants_snapshot.append(
                {
                    "grant_id": str(g.id),
                    "grant_iri": g.grant_iri,
                    "allowed_commands": g.allowed_commands,
                    "target_graph": g.target_graph,
                    "allowed_target_classes": g.allowed_target_classes,
                    "permitted_predicates": g.permitted_predicates,
                    "effect_class": g.effect_class,
                    "remaining_budget": g.remaining_budget,
                    "expires_at": _format_dt(g.expires_at),
                    "shacl_shape_hash": hashlib.sha256(
                        (g.shacl_shape_turtle or "").encode("utf-8")
                    ).hexdigest(),
                }
            )

        best_violations: list[GrantViolation] = []
        best_grant_iri: str | None = None
        for grant in grants:
            violations = await _evaluate_single_grant(
                grant,
                commands,
                target_graph=target_graph,
                is_bulk=False,
                caller_delegator_iri=delegator_user_iri,
                client=self._client,
                prefix_registry=self._prefix_registry,
                base_namespace=self._base_namespace,
                app_allowed_commands=None,
                now=now,
            )
            if not violations:
                eff_delegator = grant.delegator_user_iri or delegator_user_iri
                return grant.grant_iri, grants_snapshot, eff_delegator
            if not best_violations or len(violations) < len(best_violations):
                best_violations = violations
                best_grant_iri = grant.grant_iri

        summary = "; ".join(v.message for v in best_violations[:3]) or "Denied by grant policy"
        raise GrantDeniedError(
            f"Proposed command rejected by grant policy: {summary}",
            agent_iri=agent_iri,
            grant_iri=best_grant_iri,
            violations=best_violations,
        )

    async def compile_and_bind(
        self,
        db: AsyncSession,
        *,
        proposal: dict[str, Any] | list[dict[str, Any]] | str,
        agent_iri: str,
        target_graph: str = CURRENT_GRAPH,
        read_set_iris: list[str] | None = None,
        delegator_user_iri: str | None = None,
        require_grant: bool = False,
        validate_grants: bool = True,
    ) -> CompiledProposal:
        """Compile candidate proposal to typed commands, validate grants, and bind hashes."""
        commands = self.compile_proposal_to_commands(proposal)
        grant_iri: str | None = None
        grant_snapshot: list[dict[str, Any]] = []
        eff_delegator = delegator_user_iri

        if validate_grants:
            grant_iri, grant_snapshot, eff_delegator = await self.validate_against_grants(
                db,
                agent_iri=agent_iri,
                commands=commands,
                target_graph=target_graph,
                delegator_user_iri=delegator_user_iri,
                require_grant=require_grant,
            )

        payload_hash = compute_canonical_payload_hash(commands, target_graph)
        target_iris = extract_target_iris(commands, read_set_iris)
        precond_seq = await _query_max_event_sequence(self._client)
        precond_hash = await compute_target_state_hash(
            self._client, target_iris, target_graph=target_graph
        )
        commands_json = [cmd.model_dump(mode="json") for cmd in commands]

        return CompiledProposal(
            commands=commands,
            commands_json=commands_json,
            payload_hash=payload_hash,
            target_graph=target_graph,
            target_iris=target_iris,
            precondition_sequence=precond_seq,
            precondition_hash=precond_hash,
            grant_iri=grant_iri,
            grant_snapshot=grant_snapshot,
            delegator_user_iri=eff_delegator,
        )

    async def create_approval(
        self,
        db: AsyncSession,
        *,
        compiled: CompiledProposal,
        agent_iri: str,
        behavior_iri: str,
        run_id: str,
        run_version: str,
        autonomy_level: str = "approval_required",
        expires_in_seconds: int = 86400,
    ) -> CommandApproval:
        """Persist a durable ``CommandApproval`` bound to immutable payload + preconditions."""
        now = datetime.now(UTC).replace(tzinfo=None)
        approval_id = uuid.uuid4()
        approval_iri = f"urn:sempkm:approval:{approval_id}"
        cap_snapshot = {
            "principal": agent_iri,
            "is_service_principal": True,
            "principal_type": "agent",
            "delegator_user_iri": compiled.delegator_user_iri,
            "grants": compiled.grant_snapshot,
        }
        approval = CommandApproval(
            id=approval_id,
            approval_iri=approval_iri,
            payload_json=serialize_canonical_commands(compiled.commands),
            payload_hash=compiled.payload_hash,
            target_graph=compiled.target_graph,
            target_iris_json=json.dumps(compiled.target_iris),
            precondition_sequence=compiled.precondition_sequence,
            precondition_hash=compiled.precondition_hash,
            behavior_iri=behavior_iri,
            run_id=run_id,
            run_version=run_version,
            capability_snapshot_json=json.dumps(
                cap_snapshot, sort_keys=True, separators=(",", ":")
            ),
            requesting_principal=agent_iri,
            delegator_user_iri=compiled.delegator_user_iri,
            autonomy_level=autonomy_level,
            status="pending",
            max_executions=1,
            execution_count=0,
            expires_at=now + timedelta(seconds=max(60, int(expires_in_seconds))),
        )
        db.add(approval)
        await db.commit()
        await db.refresh(approval)
        return approval

    async def run_llm_interpret(
        self,
        db: AsyncSession,
        *,
        run_id: str,
        activity_key: str,
        system_prompt: str,
        messages: list[dict[str, str]],
        response_schema: dict[str, Any],
        agent_iri: str,
        delegator_user_iri: str | None = None,
        behavior_iri: str | None = None,
        llm_service: LLMActivityService | None = None,
        ops_log_service: Any = None,
    ) -> tuple[Any, bool, str]:
        """Execute a recorded, schema-constrained ``LLMActivity`` step."""
        svc = llm_service or LLMActivityService()
        row, replayed = await svc.execute(
            db,
            run_id=run_id,
            activity_key=activity_key,
            system_prompt=system_prompt,
            messages=messages,
            response_schema=response_schema,
            requesting_principal=agent_iri,
            delegator_user_iri=delegator_user_iri,
            behavior_iri=behavior_iri,
            ops_log_service=ops_log_service,
        )
        return row.output, replayed, row.activity_iri
