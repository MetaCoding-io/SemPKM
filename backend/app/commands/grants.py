"""Server-side SHACL-constrained command grants, agent principals, and atomic budgets.

Implements GH #114 (``.gsd/design/SEMANTIC-AGENTS-EPIC-REVIEW.md`` §2.3 & §9.3):

- Persistent SQLite ``agent_principals`` and ``command_grants`` (with atomic
  ``remaining_budget`` decrement surviving restarts).
- SHACL ``sh:NodeShape`` / ``sh:PropertyShape`` parsing and synthesis using ``rdflib``
  so grants constrain command type, target graph, RDF ``sh:targetClass`` (with
  SPARQL current-state lookup for existing subjects), permitted predicates,
  SHACL ``sh:in`` / ``sh:datatype`` rules, reversible-only effect class,
  delegator user IRI, expiry, and execution budget.
- Structured ``403 Forbidden`` responses detailing every violated constraint.
- Owner-only management endpoints mounted under ``/api/commands/grants``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
import threading
import uuid
import weakref
import asyncio
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from rdflib import Graph, Literal, URIRef
from rdflib.collection import Collection
from rdflib.namespace import RDF, SH, XSD
from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.dependencies import require_role_or_api
from app.auth.models import AgentPrincipal, CommandGrant, User
from app.commands.handlers.object_create import _resolve_predicate
from app.commands.schemas import (
    AgentPrincipalCreate,
    AgentPrincipalCreateResponse,
    AgentPrincipalResponse,
    Command,
    CommandGrantCreate,
    CommandGrantResponse,
    CommandGrantUpdate,
    GrantViolation,
)
from app.config import settings
from app.db.session import get_db_session
from app.dependencies import get_triplestore_client
from app.events.query import EventQueryService
from app.rdf.namespaces import CURRENT_GRAPH, SEMPKM
from app.sparql.builder import safe_iri
from app.triplestore.client import TriplestoreClient

logger = logging.getLogger(__name__)

# Commands whose effects can be undone by EventQueryService.build_compensation()
REVERSIBLE_COMMANDS = frozenset({
    "object.create",
    "object.patch",
    "object.delete",
    "body.set",
    "edge.create",
    "edge.patch",
})

# Non-destructive reversible commands (excludes object.delete)
NON_DESTRUCTIVE_COMMANDS = frozenset({
    "object.create",
    "object.patch",
    "body.set",
    "edge.create",
    "edge.patch",
})

_EFFECT_REVERSIBLE_VALUES = frozenset({"reversible", "reversible-only", "act-reversible"})
_EFFECT_READONLY_VALUES = frozenset({"observe", "propose"})

_SESSION_LOCKS_GUARD = threading.Lock()
_SESSION_FACTORY_LOCKS: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, weakref.WeakKeyDictionary[Any, asyncio.Lock]
] = weakref.WeakKeyDictionary()


def _get_session_lock(session_factory: Any) -> asyncio.Lock:
    """Serialize in-process SQLite sessions per event loop (StaticPool safety)."""
    loop = asyncio.get_running_loop()
    with _SESSION_LOCKS_GUARD:
        per_loop = _SESSION_FACTORY_LOCKS.get(loop)
        if per_loop is None:
            per_loop = weakref.WeakKeyDictionary()
            _SESSION_FACTORY_LOCKS[loop] = per_loop
        lock = per_loop.get(session_factory)
        if lock is None:
            lock = asyncio.Lock()
            per_loop[session_factory] = lock
        return lock


def _utcnow() -> datetime:
    """Return naive UTC datetime matching SQLite storage conventions."""
    return datetime.now(UTC).replace(tzinfo=None)


def _normalize_dt(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(UTC).replace(tzinfo=None)
    return dt


def _parse_iso_datetime(raw: str | None) -> datetime | None:
    if not raw or not raw.strip():
        return None
    s = raw.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid ISO datetime for expires_at: {raw!r}",
        ) from exc
    return _normalize_dt(dt)


def _format_dt(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    norm = _normalize_dt(dt)
    return norm.replace(tzinfo=UTC).isoformat() if norm is not None else None


def _get_session_factory(request: Request) -> async_sessionmaker[AsyncSession] | None:
    factory = getattr(request.app.state, "async_session_factory", None)
    if factory is not None:
        return factory
    auth_service = getattr(request.app.state, "auth_service", None)
    return getattr(auth_service, "_session_factory", None)


def _expand_iri(
    raw: str,
    *,
    prefix_registry: Any = None,
    base_namespace: str | None = None,
    is_type: bool = False,
) -> str:
    """Normalize a compact or full IRI to its canonical full IRI string."""
    s = raw.strip()
    if not s:
        return s
    if s.startswith(("http://", "https://", "urn:")):
        return s
    if ":" in s and prefix_registry is not None:
        expanded = prefix_registry.expand(s)
        if expanded:
            return expanded
    if is_type:
        ns = (base_namespace or settings.base_namespace).rstrip("/")
        return f"{ns}/{s}"
    return str(_resolve_predicate(s))


# ---------------------------------------------------------------------------
# SHACL Grant Shape Parsing & Synthesis
# ---------------------------------------------------------------------------


@dataclass
class ParsedPropertyConstraint:
    path: str
    in_values: list[str] = field(default_factory=list)
    datatype: str | None = None
    node_kind: str | None = None
    target_class: str | None = None


@dataclass
class ParsedGrantShape:
    target_classes: list[str] = field(default_factory=list)
    permitted_predicates: list[str] = field(default_factory=list)
    property_constraints: dict[str, ParsedPropertyConstraint] = field(default_factory=dict)
    allowed_commands: list[str] = field(default_factory=list)
    target_graph: str | None = None
    effect_class: str | None = None
    delegator_user_iri: str | None = None


def parse_grant_shacl_shape(turtle_data: str) -> ParsedGrantShape:
    """Parse a SHACL Turtle grant shape into structured constraint lists."""
    g = Graph()
    try:
        g.parse(data=turtle_data, format="turtle")
    except Exception as exc:
        raise ValueError(f"Invalid SHACL Turtle syntax: {exc}") from exc

    shape_nodes: list[Any] = list(g.subjects(RDF.type, SH.NodeShape))
    if not shape_nodes:
        for pred in (SH.targetClass, SH.property, SEMPKM.allowedCommand):
            for subj in g.subjects(pred, None):
                if subj not in shape_nodes:
                    shape_nodes.append(subj)

    parsed = ParsedGrantShape()
    seen_classes: set[str] = set()
    seen_preds: set[str] = set()
    seen_cmds: set[str] = set()

    for shape in shape_nodes:
        for tc in g.objects(shape, SH.targetClass):
            tc_str = str(tc)
            if tc_str not in seen_classes:
                seen_classes.add(tc_str)
                parsed.target_classes.append(tc_str)

        for cmd_lit in g.objects(shape, SEMPKM.allowedCommand):
            cmd_str = str(cmd_lit).strip()
            if cmd_str and cmd_str not in seen_cmds:
                seen_cmds.add(cmd_str)
                parsed.allowed_commands.append(cmd_str)

        if parsed.target_graph is None:
            for tg in g.objects(shape, SEMPKM.targetGraph):
                parsed.target_graph = str(tg)
                break

        if parsed.effect_class is None:
            for ec in g.objects(shape, SEMPKM.effectClass):
                parsed.effect_class = str(ec).strip()
                break

        if parsed.delegator_user_iri is None:
            for dl in g.objects(shape, SEMPKM.delegator):
                parsed.delegator_user_iri = str(dl).strip()
                break

        for prop_node in g.objects(shape, SH.property):
            paths = list(g.objects(prop_node, SH.path))
            if not paths:
                continue
            path_iri = str(paths[0])
            if path_iri not in seen_preds:
                seen_preds.add(path_iri)
                parsed.permitted_predicates.append(path_iri)

            in_values: list[str] = []
            in_heads = list(g.objects(prop_node, SH["in"]))
            if in_heads:
                try:
                    in_values = [str(item) for item in Collection(g, in_heads[0])]
                except Exception:
                    in_values = []

            datatypes = list(g.objects(prop_node, SH.datatype))
            node_kinds = list(g.objects(prop_node, SH.nodeKind))
            classes = list(g.objects(prop_node, SH["class"]))

            parsed.property_constraints[path_iri] = ParsedPropertyConstraint(
                path=path_iri,
                in_values=in_values,
                datatype=str(datatypes[0]) if datatypes else None,
                node_kind=str(node_kinds[0]) if node_kinds else None,
                target_class=str(classes[0]) if classes else None,
            )

    return parsed


def build_grant_shacl_shape(
    *,
    grant_iri: str,
    allowed_commands: list[str],
    target_graph: str | None,
    allowed_target_classes: list[str],
    permitted_predicates: list[str],
    effect_class: str,
    delegator_user_iri: str,
) -> str:
    """Synthesize a canonical SHACL ``sh:NodeShape`` Turtle representation for a grant."""
    lines = [
        "@prefix sh: <http://www.w3.org/ns/shacl#> .",
        "@prefix sempkm: <urn:sempkm:> .",
        "",
        f"<{grant_iri}> a sh:NodeShape ;",
        f'    sempkm:effectClass "{effect_class}" ;',
        f"    sempkm:delegator <{delegator_user_iri}> ;",
    ]
    if target_graph:
        if target_graph == "*":
            lines.append('    sempkm:targetGraph "*" ;')
        else:
            lines.append(f"    sempkm:targetGraph <{target_graph}> ;")
    for cmd in allowed_commands:
        escaped = cmd.replace('"', '\\"')
        lines.append(f'    sempkm:allowedCommand "{escaped}" ;')
    for cls_iri in allowed_target_classes:
        lines.append(f"    sh:targetClass <{cls_iri}> ;")
    for pred_iri in permitted_predicates:
        lines.append(f"    sh:property [ sh:path <{pred_iri}> ] ;")

    # Replace trailing semicolon with period
    if lines[-1].endswith(" ;"):
        lines[-1] = lines[-1][:-2] + " ."
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Grant Evaluation Result & Errors
# ---------------------------------------------------------------------------


class GrantDeniedError(Exception):
    """Raised when a command violates one or more server-side grant constraints."""

    def __init__(
        self,
        message: str,
        *,
        agent_iri: str,
        grant_iri: str | None = None,
        violations: list[GrantViolation] | None = None,
    ) -> None:
        self.message = message
        self.agent_iri = agent_iri
        self.grant_iri = grant_iri
        self.violations = violations or []
        super().__init__(message)

    def to_payload(self) -> dict[str, Any]:
        return {
            "error": self.message,
            "detail": self.message,
            "agent_iri": self.agent_iri,
            "grant_iri": self.grant_iri,
            "violations": [v.model_dump() for v in self.violations],
        }


@dataclass
class GrantDecision:
    """Authorized execution context produced by server-side grant evaluation."""

    is_service_principal: bool = False
    has_registered_grant: bool = False
    agent_iri: str | None = None
    delegator_user_iri: str | None = None
    plan_iri: str | None = None
    grant_id: uuid.UUID | None = None
    grant_iri: str | None = None
    budget_cost: int = 0
    remaining_budget: int | None = None


async def _lookup_subject_types(
    client: Any,
    subject_iri: str,
    effective_graph: str,
) -> list[str]:
    """Query ``rdf:type`` IRIs for *subject_iri* in *effective_graph*."""
    if client is None:
        return []
    try:
        graph_ref = safe_iri(effective_graph)
        subject_ref = safe_iri(subject_iri)
    except ValueError:
        return []

    sparql = (
        f"SELECT DISTINCT ?type WHERE {{ GRAPH {graph_ref} {{ "
        f"{subject_ref} a ?type . }} }}"
    )
    try:
        result = await client.query(sparql)
    except Exception:
        logger.warning(
            "Grant evaluation SPARQL rdf:type lookup failed for %s",
            subject_iri,
            exc_info=True,
        )
        return []

    if not isinstance(result, dict):
        return []
    bindings = result.get("results", {}).get("bindings", [])
    return [
        b["type"]["value"]
        for b in bindings
        if isinstance(b, dict)
        and isinstance(b.get("type"), dict)
        and b["type"].get("value")
    ]


def _check_shacl_property_value(
    constraint: ParsedPropertyConstraint,
    pred_iri: str,
    raw_value: Any,
    cmd_index: int,
    cmd_name: str,
) -> list[GrantViolation]:
    """Validate a single property value against optional SHACL sh:in / sh:datatype."""
    violations: list[GrantViolation] = []
    values = raw_value if isinstance(raw_value, list) else [raw_value]

    if constraint.in_values:
        allowed_set = set(constraint.in_values)
        for v in values:
            if str(v) not in allowed_set:
                violations.append(
                    GrantViolation(
                        constraint="shacl_in",
                        command_index=cmd_index,
                        command=cmd_name,
                        message=(
                            f"Value {v!r} for predicate {pred_iri} is not in "
                            f"grant sh:in allowlist"
                        ),
                        actual=v,
                        allowed=list(constraint.in_values),
                    )
                )

    if constraint.datatype:
        dt = constraint.datatype
        for v in values:
            valid = True
            if dt == str(XSD.integer) or dt == str(XSD.int):
                if isinstance(v, bool):
                    valid = False
                elif isinstance(v, int):
                    valid = True
                elif isinstance(v, str):
                    try:
                        int(v.strip())
                    except ValueError:
                        valid = False
                else:
                    valid = False
            elif dt == str(XSD.boolean):
                valid = isinstance(v, bool) or (
                    isinstance(v, str) and v.strip().lower() in ("true", "false", "0", "1")
                )
            elif dt == str(XSD.date):
                if isinstance(v, (date, datetime)):
                    valid = True
                elif isinstance(v, str):
                    try:
                        date.fromisoformat(v.strip())
                    except ValueError:
                        valid = False
                else:
                    valid = False
            elif dt == str(XSD.dateTime):
                if isinstance(v, datetime):
                    valid = True
                elif isinstance(v, str):
                    try:
                        datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
                    except ValueError:
                        valid = False
                else:
                    valid = False

            if not valid:
                violations.append(
                    GrantViolation(
                        constraint="shacl_datatype",
                        command_index=cmd_index,
                        command=cmd_name,
                        message=(
                            f"Value {v!r} for predicate {pred_iri} does not satisfy "
                            f"grant sh:datatype {dt}"
                        ),
                        actual=v,
                        allowed=dt,
                    )
                )

    return violations


async def _evaluate_single_grant(
    grant: CommandGrant,
    commands: list[Command],
    *,
    target_graph: str | None,
    is_bulk: bool,
    caller_delegator_iri: str | None,
    client: Any,
    prefix_registry: Any,
    base_namespace: str,
    app_allowed_commands: set[str] | None,
    now: datetime,
) -> list[GrantViolation]:
    """Evaluate all non-atomic-update constraints for one CommandGrant."""
    violations: list[GrantViolation] = []

    # 1. Enabled / revoked / expiry
    if grant.revoked_at is not None:
        violations.append(
            GrantViolation(
                constraint="revoked",
                message="Grant has been revoked",
            )
        )
    if not grant.enabled:
        violations.append(
            GrantViolation(
                constraint="disabled",
                message="Grant is disabled",
            )
        )
    exp = _normalize_dt(grant.expires_at)
    if exp is not None and exp <= now:
        violations.append(
            GrantViolation(
                constraint="expiry",
                message=f"Grant expired at {exp.isoformat()}Z",
                actual=now.isoformat() + "Z",
                allowed=exp.isoformat() + "Z",
            )
        )

    # 2. Delegator user IRI
    if not grant.delegator_user_iri or not grant.delegator_user_iri.strip():
        violations.append(
            GrantViolation(
                constraint="delegator",
                message="Grant has no delegator_user_iri",
            )
        )
    elif caller_delegator_iri and caller_delegator_iri != grant.delegator_user_iri:
        violations.append(
            GrantViolation(
                constraint="delegator",
                message=(
                    f"Caller delegator {caller_delegator_iri} does not match "
                    f"grant delegator {grant.delegator_user_iri}"
                ),
                actual=caller_delegator_iri,
                allowed=grant.delegator_user_iri,
            )
        )

    # Parse optional SHACL Turtle constraints
    parsed_shape: ParsedGrantShape | None = None
    if grant.shacl_shape_turtle and grant.shacl_shape_turtle.strip():
        try:
            parsed_shape = parse_grant_shacl_shape(grant.shacl_shape_turtle)
        except ValueError as exc:
            violations.append(
                GrantViolation(
                    constraint="shacl_shape",
                    message=str(exc),
                )
            )

    # Merge structured columns + SHACL shape constraints
    raw_allowed_cmds = grant.allowed_commands
    if not raw_allowed_cmds and parsed_shape and parsed_shape.allowed_commands:
        raw_allowed_cmds = parsed_shape.allowed_commands
    allowed_cmds = set(raw_allowed_cmds)

    effective_graph = target_graph or CURRENT_GRAPH
    grant_graph = grant.target_graph
    if not grant_graph and parsed_shape and parsed_shape.target_graph:
        grant_graph = parsed_shape.target_graph
    allowed_graph = grant_graph or CURRENT_GRAPH

    # 3. Target graph
    if allowed_graph != "*" and effective_graph != allowed_graph:
        violations.append(
            GrantViolation(
                constraint="target_graph",
                message=(
                    f"Target graph {effective_graph!r} is not permitted by grant "
                    f"(allowed: {allowed_graph!r})"
                ),
                actual=effective_graph,
                allowed=allowed_graph,
            )
        )

    # 4. Target classes
    raw_target_classes = grant.allowed_target_classes
    if not raw_target_classes and parsed_shape and parsed_shape.target_classes:
        raw_target_classes = parsed_shape.target_classes
    allowed_target_classes = {
        _expand_iri(c, prefix_registry=prefix_registry, base_namespace=base_namespace, is_type=True)
        for c in raw_target_classes
    }

    # 5. Permitted predicates
    raw_predicates = grant.permitted_predicates
    if not raw_predicates and parsed_shape and parsed_shape.permitted_predicates:
        raw_predicates = parsed_shape.permitted_predicates
    permitted_predicates = {
        _expand_iri(p, prefix_registry=prefix_registry, base_namespace=base_namespace, is_type=False)
        for p in raw_predicates
    }
    prop_constraints: dict[str, ParsedPropertyConstraint] = {}
    if parsed_shape is not None:
        for path_raw, pc in parsed_shape.property_constraints.items():
            norm_path = _expand_iri(
                path_raw, prefix_registry=prefix_registry, base_namespace=base_namespace, is_type=False
            )
            prop_constraints[norm_path] = pc

    eff_class = (grant.effect_class or (parsed_shape.effect_class if parsed_shape else None) or "reversible").lower()

    # 6. Per-command checks (command type, effect class, target class, permitted predicates, SHACL props)
    slot_types: dict[str, list[str]] = {}
    subject_type_cache: dict[str, list[str]] = {}

    if is_bulk and eff_class in (_EFFECT_REVERSIBLE_VALUES | {"non-destructive"} | _EFFECT_READONLY_VALUES):
        violations.append(
            GrantViolation(
                constraint="effect_class",
                message=(
                    f"Bulk commands are not permitted under effect_class={eff_class!r} "
                    "(bulk commits lack per-operation undo triples)"
                ),
                actual="bulk",
                allowed=eff_class,
            )
        )

    for idx, cmd in enumerate(commands):
        cmd_name = cmd.command

        # Command type allowlist
        if allowed_cmds and "*" not in allowed_cmds and cmd_name not in allowed_cmds:
            violations.append(
                GrantViolation(
                    constraint="command_type",
                    command_index=idx,
                    command=cmd_name,
                    message=f"Command {cmd_name!r} is not in grant allowed_commands",
                    actual=cmd_name,
                    allowed=sorted(allowed_cmds),
                )
            )
        elif not allowed_cmds:
            violations.append(
                GrantViolation(
                    constraint="command_type",
                    command_index=idx,
                    command=cmd_name,
                    message="Grant allowed_commands is empty",
                    actual=cmd_name,
                    allowed=[],
                )
            )

        if app_allowed_commands is not None and cmd_name not in app_allowed_commands:
            violations.append(
                GrantViolation(
                    constraint="command_type",
                    command_index=idx,
                    command=cmd_name,
                    message=f"Command {cmd_name!r} is not permitted by app manifest permissions",
                    actual=cmd_name,
                    allowed=sorted(app_allowed_commands),
                )
            )

        # Effect class check
        if eff_class in _EFFECT_READONLY_VALUES:
            violations.append(
                GrantViolation(
                    constraint="effect_class",
                    command_index=idx,
                    command=cmd_name,
                    message=f"Grant effect_class={eff_class!r} forbids write commands",
                    actual=cmd_name,
                    allowed=[],
                )
            )
        elif eff_class in _EFFECT_REVERSIBLE_VALUES and cmd_name not in REVERSIBLE_COMMANDS:
            violations.append(
                GrantViolation(
                    constraint="effect_class",
                    command_index=idx,
                    command=cmd_name,
                    message=f"Command {cmd_name!r} is not reversible under effect_class={eff_class!r}",
                    actual=cmd_name,
                    allowed=sorted(REVERSIBLE_COMMANDS),
                )
            )
        elif eff_class == "non-destructive" and cmd_name not in NON_DESTRUCTIVE_COMMANDS:
            violations.append(
                GrantViolation(
                    constraint="effect_class",
                    command_index=idx,
                    command=cmd_name,
                    message=f"Command {cmd_name!r} is not permitted under effect_class='non-destructive'",
                    actual=cmd_name,
                    allowed=sorted(NON_DESTRUCTIVE_COMMANDS),
                )
            )

        # RDF target class check
        subject_iri: str | None = None
        actual_types: list[str] = []
        if cmd_name in ("object.create", "object.upsert"):
            resolved_type = _expand_iri(
                cmd.params.type,
                prefix_registry=prefix_registry,
                base_namespace=base_namespace,
                is_type=True,
            )
            actual_types = [resolved_type]
            slot_name = getattr(cmd, "slot", None)
            if slot_name:
                slot_types[slot_name] = [resolved_type]
            subject_iri = getattr(cmd.params, "iri", None)
        elif cmd_name in ("object.patch", "object.delete", "body.set", "body.diff"):
            subject_iri = cmd.params.iri
            if subject_iri.startswith("@slot:"):
                actual_types = list(slot_types.get(subject_iri[6:], []))
            elif allowed_target_classes:
                if subject_iri not in subject_type_cache:
                    subject_type_cache[subject_iri] = await _lookup_subject_types(
                        client, subject_iri, effective_graph
                    )
                actual_types = subject_type_cache[subject_iri]
        elif cmd_name in ("edge.create", "edge.patch"):
            actual_types = [str(SEMPKM.Edge)]
            subject_iri = getattr(cmd.params, "iri", None)

        if allowed_target_classes:
            if not any(t in allowed_target_classes for t in actual_types):
                violations.append(
                    GrantViolation(
                        constraint="target_class",
                        command_index=idx,
                        command=cmd_name,
                        subject_iri=subject_iri,
                        message=(
                            f"Subject RDF type(s) {actual_types} do not match grant "
                            f"sh:targetClass {sorted(allowed_target_classes)}"
                        ),
                        actual=actual_types,
                        allowed=sorted(allowed_target_classes),
                    )
                )

        # Permitted predicates + SHACL property constraints
        props_dict: dict[str, Any] = {}
        if cmd_name in ("object.create", "object.upsert", "object.patch", "edge.create", "edge.patch"):
            props_dict = dict(cmd.params.properties or {})

        if cmd_name == "edge.create":
            edge_pred_iri = _expand_iri(
                cmd.params.predicate,
                prefix_registry=prefix_registry,
                base_namespace=base_namespace,
                is_type=False,
            )
            if permitted_predicates and "*" not in permitted_predicates and edge_pred_iri not in permitted_predicates:
                violations.append(
                    GrantViolation(
                        constraint="permitted_predicates",
                        command_index=idx,
                        command=cmd_name,
                        message=(
                            f"Edge predicate {edge_pred_iri!r} is not in grant permitted_predicates"
                        ),
                        actual=edge_pred_iri,
                        allowed=sorted(permitted_predicates),
                    )
                )

        if cmd_name in ("body.set", "body.diff"):
            body_pred_iri = _expand_iri(
                cmd.params.predicate or str(SEMPKM.body),
                prefix_registry=prefix_registry,
                base_namespace=base_namespace,
                is_type=False,
            )
            if permitted_predicates and "*" not in permitted_predicates and body_pred_iri not in permitted_predicates:
                violations.append(
                    GrantViolation(
                        constraint="permitted_predicates",
                        command_index=idx,
                        command=cmd_name,
                        subject_iri=subject_iri,
                        message=(
                            f"Body predicate {body_pred_iri!r} is not in grant permitted_predicates"
                        ),
                        actual=body_pred_iri,
                        allowed=sorted(permitted_predicates),
                    )
                )

        for raw_pred, raw_val in props_dict.items():
            pred_iri = _expand_iri(
                raw_pred,
                prefix_registry=prefix_registry,
                base_namespace=base_namespace,
                is_type=False,
            )
            if permitted_predicates and "*" not in permitted_predicates and pred_iri not in permitted_predicates:
                violations.append(
                    GrantViolation(
                        constraint="permitted_predicates",
                        command_index=idx,
                        command=cmd_name,
                        subject_iri=subject_iri,
                        message=(
                            f"Predicate {pred_iri!r} is not in grant permitted_predicates"
                        ),
                        actual=pred_iri,
                        allowed=sorted(permitted_predicates),
                    )
                )
            pc = prop_constraints.get(pred_iri)
            if pc is not None:
                violations.extend(
                    _check_shacl_property_value(pc, pred_iri, raw_val, idx, cmd_name)
                )

    # 7. Budget pre-check (actual decrement is atomic SQL UPDATE)
    cost = max(1, len(commands))
    if grant.max_budget is not None or grant.remaining_budget is not None:
        rem = grant.remaining_budget if grant.remaining_budget is not None else 0
        if rem < cost:
            violations.append(
                GrantViolation(
                    constraint="budget",
                    message=(
                        f"Grant budget exhausted (remaining={rem}, required={cost})"
                    ),
                    actual=rem,
                    allowed=cost,
                )
            )

    return violations


async def _atomic_consume_budget(
    grant: CommandGrant,
    cost: int,
    now: datetime,
    *,
    db: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession] | None,
) -> tuple[bool, int | None]:
    """Atomically decrement ``remaining_budget`` in SQLite if budget-limited.

    Returns ``(ok, remaining_budget_after)``.
    """
    is_budgeted = grant.max_budget is not None or grant.remaining_budget is not None
    if not is_budgeted:
        return True, None

    async def _run(session: AsyncSession) -> tuple[bool, int | None]:
        stmt = (
            update(CommandGrant)
            .where(
                CommandGrant.id == grant.id,
                CommandGrant.enabled.is_(True),
                CommandGrant.revoked_at.is_(None),
                or_(CommandGrant.expires_at.is_(None), CommandGrant.expires_at > now),
                CommandGrant.remaining_budget.is_not(None),
                CommandGrant.remaining_budget >= cost,
            )
            .values(
                remaining_budget=CommandGrant.remaining_budget - cost,
                updated_at=now,
            )
        )
        res = await session.execute(stmt)
        if res.rowcount != 1:
            return False, None
        rem_res = await session.execute(
            select(CommandGrant.remaining_budget).where(CommandGrant.id == grant.id)
        )
        rem_after = rem_res.scalar_one_or_none()
        return True, rem_after

    if session_factory is not None:
        async with _get_session_lock(session_factory):
            async with session_factory() as s:
                ok, rem_after = await _run(s)
                if ok:
                    await s.commit()
                else:
                    await s.rollback()
                return ok, rem_after
    else:
        ok, rem_after = await _run(db)
        if ok:
            await db.flush()
        return ok, rem_after


async def refund_grant_budget(
    grant_id: uuid.UUID | None,
    cost: int,
    *,
    db: AsyncSession | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> None:
    """Restore budget if command dispatch/commit fails after pre-commit decrement."""
    if grant_id is None or cost <= 0:
        return
    now = _utcnow()

    async def _run(session: AsyncSession) -> None:
        await session.execute(
            update(CommandGrant)
            .where(
                CommandGrant.id == grant_id,
                CommandGrant.remaining_budget.is_not(None),
            )
            .values(
                remaining_budget=CommandGrant.remaining_budget + cost,
                updated_at=now,
            )
        )

    if session_factory is not None:
        async with _get_session_lock(session_factory):
            async with session_factory() as s:
                await _run(s)
                await s.commit()
    elif db is not None:
        await _run(db)
        await db.flush()


async def _load_principal_and_grants(
    *,
    db: AsyncSession,
    principal_id_raw: Any,
    agent_iri: str,
) -> tuple[AgentPrincipal | None, list[CommandGrant]]:
    principal: AgentPrincipal | None = None
    if principal_id_raw:
        try:
            pid = uuid.UUID(str(principal_id_raw))
            res = await db.execute(select(AgentPrincipal).where(AgentPrincipal.id == pid))
            cand = res.scalar_one_or_none()
            if isinstance(cand, AgentPrincipal):
                principal = cand
        except ValueError:
            principal = None
    if principal is None and agent_iri:
        res = await db.execute(
            select(AgentPrincipal).where(AgentPrincipal.agent_iri == agent_iri)
        )
        cand = res.scalar_one_or_none()
        if isinstance(cand, AgentPrincipal):
            principal = cand

    grants: list[CommandGrant] = []
    if principal is not None:
        g_stmt = (
            select(CommandGrant)
            .where(CommandGrant.principal_id == principal.id)
            .order_by(CommandGrant.created_at.asc())
        )
        g_res = await db.execute(g_stmt)
        grants = [g for g in g_res.scalars().all() if isinstance(g, CommandGrant)]
        for g in grants:
            db.expunge(g)
        db.expunge(principal)
    return principal, grants


async def evaluate_and_consume_grant(
    request: Request,
    commands: list[Command],
    *,
    client: Any,
    db: AsyncSession | None = None,
    target_graph: str | None = None,
    is_bulk: bool = False,
) -> GrantDecision:
    """Evaluate server-side constrained grants when a service/agent principal writes.

    Normal human sessions and personal human ``ApiToken`` callers bypass grant
    evaluation cleanly (``GrantDecision(is_service_principal=False)``).

    For authenticated agent principals (``AgentPrincipal`` token, ``agent:`` JWT,
    or ``app:`` JWT), enforces server-side constraints and atomically decrements
    the matching grant's SQLite budget before command dispatch.
    """
    is_service = bool(getattr(request.state, "is_service_principal", False))
    if not is_service:
        return GrantDecision(is_service_principal=False)

    agent_iri: str = getattr(request.state, "agent_iri", None) or ""
    principal_id_raw = getattr(request.state, "agent_principal_id", None)
    session_factory = _get_session_factory(request)

    if db is not None:
        principal, grants = await _load_principal_and_grants(
            db=db, principal_id_raw=principal_id_raw, agent_iri=agent_iri
        )
    elif session_factory is not None:
        async with _get_session_lock(session_factory):
            async with session_factory() as s:
                principal, grants = await _load_principal_and_grants(
                    db=s, principal_id_raw=principal_id_raw, agent_iri=agent_iri
                )
    else:
        from app.db.session import async_session_factory

        session_factory = async_session_factory
        async with _get_session_lock(session_factory):
            async with session_factory() as s:
                principal, grants = await _load_principal_and_grants(
                    db=s, principal_id_raw=principal_id_raw, agent_iri=agent_iri
                )

    app_allowed_commands: set[str] | None = getattr(
        request.state, "app_allowed_commands", None
    )
    caller_delegator_iri: str | None = getattr(
        request.state, "delegator_user_iri", None
    )
    caller_plan_iri: str | None = getattr(request.state, "plan_iri", None)
    requested_grant_id = request.headers.get("X-SemPKM-Grant-Id")
    prefix_registry = getattr(request.app.state, "prefix_registry", None)
    now = _utcnow()

    # Check principal state if registered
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
        if not caller_delegator_iri:
            caller_delegator_iri = principal.delegator_user_iri or (
                f"urn:sempkm:user:{principal.delegator_user_id}"
                if principal.delegator_user_id
                else None
            )

    # Backward-compatible path for un-granted app JWTs (GH #102 / test_app_jwt_auth.py):
    # Still enforces manifest.permissions.commands server-side when present!
    principal_type = getattr(request.state, "principal_type", "agent")
    if principal is None and principal_type == "app":
        if app_allowed_commands is not None:
            for idx, cmd in enumerate(commands):
                if cmd.command not in app_allowed_commands:
                    raise GrantDeniedError(
                        f"Command {cmd.command!r} denied by app manifest permissions",
                        agent_iri=agent_iri,
                        violations=[
                            GrantViolation(
                                constraint="command_type",
                                command_index=idx,
                                command=cmd.command,
                                message=(
                                    f"Command {cmd.command!r} is not in app manifest "
                                    "permissions.commands"
                                ),
                                actual=cmd.command,
                                allowed=sorted(app_allowed_commands),
                            )
                        ],
                    )
        return GrantDecision(
            is_service_principal=True,
            has_registered_grant=False,
            agent_iri=agent_iri,
            delegator_user_iri=caller_delegator_iri,
            plan_iri=caller_plan_iri,
        )

    # For registered agent/service principals or agent JWTs: at least one grant is required
    if not grants:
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

    # Filter to requested grant if X-SemPKM-Grant-Id header supplied
    candidate_grants = grants
    if requested_grant_id:
        candidate_grants = [
            g
            for g in grants
            if str(g.id) == requested_grant_id.strip()
            or g.grant_iri == requested_grant_id.strip()
        ]
        if not candidate_grants:
            raise GrantDeniedError(
                "Requested grant not found for agent principal",
                agent_iri=agent_iri,
                grant_iri=requested_grant_id.strip(),
                violations=[
                    GrantViolation(
                        constraint="grant_not_found",
                        message=f"Grant {requested_grant_id.strip()} does not belong to {agent_iri}",
                    )
                ],
            )

    # Evaluate candidate grants; pick the first that satisfies all constraints + atomic budget
    cost = max(1, len(commands))
    best_grant_iri: str | None = None
    best_violations: list[GrantViolation] = []

    for grant in candidate_grants:
        violations = await _evaluate_single_grant(
            grant,
            commands,
            target_graph=target_graph,
            is_bulk=is_bulk,
            caller_delegator_iri=caller_delegator_iri,
            client=client,
            prefix_registry=prefix_registry,
            base_namespace=settings.base_namespace,
            app_allowed_commands=app_allowed_commands,
            now=now,
        )
        if not violations:
            ok, rem_after = await _atomic_consume_budget(
                grant,
                cost,
                now,
                db=db,
                session_factory=session_factory,
            )
            if ok:
                eff_delegator = grant.delegator_user_iri or caller_delegator_iri
                eff_plan = caller_plan_iri or grant.plan_iri or grant.grant_iri
                return GrantDecision(
                    is_service_principal=True,
                    has_registered_grant=True,
                    agent_iri=agent_iri,
                    delegator_user_iri=eff_delegator,
                    plan_iri=eff_plan,
                    grant_id=grant.id,
                    grant_iri=grant.grant_iri,
                    budget_cost=cost if (grant.max_budget is not None or grant.remaining_budget is not None) else 0,
                    remaining_budget=rem_after,
                )
            violations = [
                GrantViolation(
                    constraint="budget",
                    message="Grant budget exhausted (concurrently consumed)",
                    actual=0,
                    allowed=cost,
                )
            ]

        if not best_violations or len(violations) < len(best_violations):
            best_violations = violations
            best_grant_iri = grant.grant_iri

    summary_msg = "; ".join(v.message for v in best_violations[:3]) or "Command denied by grant policy"
    raise GrantDeniedError(
        f"Command rejected by grant policy: {summary_msg}",
        agent_iri=agent_iri,
        grant_iri=best_grant_iri,
        violations=best_violations,
    )


# ---------------------------------------------------------------------------
# Owner-only management router (/api/commands/grants/*)
# ---------------------------------------------------------------------------

grants_router = APIRouter(prefix="/commands/grants", tags=["command-grants"])


async def _require_human_owner(
    request: Request,
    user: User = Depends(require_role_or_api("owner")),
) -> User:
    if getattr(request.state, "is_service_principal", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Agent principals cannot manage grants or principals",
        )
    return user


def _serialize_principal(p: AgentPrincipal) -> AgentPrincipalResponse:
    return AgentPrincipalResponse(
        id=str(p.id),
        agent_iri=p.agent_iri,
        name=p.name,
        principal_type=p.principal_type,
        delegator_user_id=str(p.delegator_user_id) if p.delegator_user_id else None,
        delegator_user_iri=p.delegator_user_iri,
        rate_limit=p.rate_limit,
        enabled=p.enabled,
        revoked_at=_format_dt(p.revoked_at),
        created_at=_format_dt(p.created_at),
    )


def _serialize_grant(g: CommandGrant, agent_iri: str) -> CommandGrantResponse:
    return CommandGrantResponse(
        id=str(g.id),
        grant_iri=g.grant_iri,
        principal_id=str(g.principal_id),
        agent_iri=agent_iri,
        delegator_user_id=str(g.delegator_user_id) if g.delegator_user_id else None,
        delegator_user_iri=g.delegator_user_iri,
        name=g.name,
        description=g.description,
        plan_iri=g.plan_iri,
        allowed_commands=g.allowed_commands,
        target_graph=g.target_graph,
        allowed_target_classes=g.allowed_target_classes,
        permitted_predicates=g.permitted_predicates,
        effect_class=g.effect_class,
        max_budget=g.max_budget,
        remaining_budget=g.remaining_budget,
        expires_at=_format_dt(g.expires_at),
        shacl_shape_turtle=g.shacl_shape_turtle,
        enabled=g.enabled,
        revoked_at=_format_dt(g.revoked_at),
        created_at=_format_dt(g.created_at),
    )


@grants_router.post(
    "/principals",
    response_model=AgentPrincipalCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_agent_principal(
    body: AgentPrincipalCreate,
    owner: User = Depends(_require_human_owner),
    db: AsyncSession = Depends(get_db_session),
) -> AgentPrincipalCreateResponse:
    """Register a new agent/service/app principal and optionally mint its Bearer token."""
    try:
        safe_iri(body.agent_iri)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid agent_iri: {exc}") from exc

    existing = (
        await db.execute(
            select(AgentPrincipal).where(AgentPrincipal.agent_iri == body.agent_iri)
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=409,
            detail=f"Agent principal already exists: {body.agent_iri}",
        )

    delegator_uid: uuid.UUID | None = owner.id
    if body.delegator_user_id:
        try:
            delegator_uid = uuid.UUID(body.delegator_user_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid delegator_user_id UUID") from exc
        target_user = (
            await db.execute(select(User).where(User.id == delegator_uid))
        ).scalar_one_or_none()
        if target_user is None:
            raise HTTPException(status_code=404, detail="Delegator user not found")

    delegator_iri = body.delegator_user_iri or f"urn:sempkm:user:{delegator_uid}"
    plaintext_token: str | None = None
    token_hash: str | None = None
    if body.issue_token:
        plaintext_token = f"spkm_agent_{secrets.token_hex(24)}"
        token_hash = hashlib.sha256(plaintext_token.encode()).hexdigest()

    principal = AgentPrincipal(
        id=uuid.uuid4(),
        agent_iri=body.agent_iri,
        name=body.name,
        principal_type=body.principal_type,
        delegator_user_id=delegator_uid,
        delegator_user_iri=delegator_iri,
        token_hash=token_hash,
        rate_limit=body.rate_limit,
        enabled=True,
    )
    db.add(principal)
    await db.commit()
    await db.refresh(principal)

    resp = _serialize_principal(principal)
    return AgentPrincipalCreateResponse(**resp.model_dump(), token=plaintext_token)


@grants_router.get("/principals", response_model=list[AgentPrincipalResponse])
async def list_agent_principals(
    owner: User = Depends(_require_human_owner),
    db: AsyncSession = Depends(get_db_session),
) -> list[AgentPrincipalResponse]:
    """List all registered agent/service/app principals."""
    res = await db.execute(
        select(AgentPrincipal).order_by(AgentPrincipal.created_at.asc())
    )
    return [_serialize_principal(p) for p in res.scalars().all()]


@grants_router.get("/principals/{principal_id}", response_model=AgentPrincipalResponse)
async def get_agent_principal(
    principal_id: str,
    owner: User = Depends(_require_human_owner),
    db: AsyncSession = Depends(get_db_session),
) -> AgentPrincipalResponse:
    try:
        pid = uuid.UUID(principal_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid principal_id UUID") from exc
    principal = (
        await db.execute(select(AgentPrincipal).where(AgentPrincipal.id == pid))
    ).scalar_one_or_none()
    if principal is None:
        raise HTTPException(status_code=404, detail="Agent principal not found")
    return _serialize_principal(principal)


@grants_router.post(
    "/principals/{principal_id}/rotate-token",
    response_model=AgentPrincipalCreateResponse,
)
async def rotate_agent_principal_token(
    principal_id: str,
    owner: User = Depends(_require_human_owner),
    db: AsyncSession = Depends(get_db_session),
) -> AgentPrincipalCreateResponse:
    try:
        pid = uuid.UUID(principal_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid principal_id UUID") from exc
    principal = (
        await db.execute(select(AgentPrincipal).where(AgentPrincipal.id == pid))
    ).scalar_one_or_none()
    if principal is None:
        raise HTTPException(status_code=404, detail="Agent principal not found")

    plaintext = f"spkm_agent_{secrets.token_hex(24)}"
    principal.token_hash = hashlib.sha256(plaintext.encode()).hexdigest()
    principal.updated_at = _utcnow()
    await db.commit()
    await db.refresh(principal)
    resp = _serialize_principal(principal)
    return AgentPrincipalCreateResponse(**resp.model_dump(), token=plaintext)


@grants_router.delete("/principals/{principal_id}")
async def revoke_agent_principal(
    principal_id: str,
    owner: User = Depends(_require_human_owner),
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    try:
        pid = uuid.UUID(principal_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid principal_id UUID") from exc
    principal = (
        await db.execute(select(AgentPrincipal).where(AgentPrincipal.id == pid))
    ).scalar_one_or_none()
    if principal is None:
        raise HTTPException(status_code=404, detail="Agent principal not found")

    now = _utcnow()
    principal.enabled = False
    principal.revoked_at = now
    principal.updated_at = now
    await db.commit()
    return {"revoked": True, "principal_id": str(principal.id), "agent_iri": principal.agent_iri}


@grants_router.post(
    "",
    response_model=CommandGrantResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_command_grant(
    body: CommandGrantCreate,
    request: Request,
    owner: User = Depends(_require_human_owner),
    db: AsyncSession = Depends(get_db_session),
) -> CommandGrantResponse:
    """Create a server-side SHACL-constrained command grant for an agent principal."""
    principal: AgentPrincipal | None = None
    if body.principal_id:
        try:
            pid = uuid.UUID(body.principal_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid principal_id UUID") from exc
        principal = (
            await db.execute(select(AgentPrincipal).where(AgentPrincipal.id == pid))
        ).scalar_one_or_none()
    elif body.agent_iri:
        principal = (
            await db.execute(
                select(AgentPrincipal).where(AgentPrincipal.agent_iri == body.agent_iri)
            )
        ).scalar_one_or_none()
    else:
        raise HTTPException(
            status_code=400,
            detail="Either principal_id or agent_iri must be provided",
        )

    if principal is None:
        raise HTTPException(status_code=404, detail="Agent principal not found")

    parsed_shape: ParsedGrantShape | None = None
    if body.shacl_shape_turtle and body.shacl_shape_turtle.strip():
        try:
            parsed_shape = parse_grant_shacl_shape(body.shacl_shape_turtle)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    prefix_registry = getattr(request.app.state, "prefix_registry", None)

    allowed_commands = list(body.allowed_commands)
    if not allowed_commands and parsed_shape and parsed_shape.allowed_commands:
        allowed_commands = list(parsed_shape.allowed_commands)

    target_graph = body.target_graph
    if target_graph is None and parsed_shape and parsed_shape.target_graph:
        target_graph = parsed_shape.target_graph

    allowed_target_classes = list(body.allowed_target_classes)
    if not allowed_target_classes and parsed_shape and parsed_shape.target_classes:
        allowed_target_classes = list(parsed_shape.target_classes)
    allowed_target_classes = [
        _expand_iri(c, prefix_registry=prefix_registry, base_namespace=settings.base_namespace, is_type=True)
        for c in allowed_target_classes
    ]

    permitted_predicates = list(body.permitted_predicates)
    if not permitted_predicates and parsed_shape and parsed_shape.permitted_predicates:
        permitted_predicates = list(parsed_shape.permitted_predicates)
    permitted_predicates = [
        _expand_iri(p, prefix_registry=prefix_registry, base_namespace=settings.base_namespace, is_type=False)
        for p in permitted_predicates
    ]

    delegator_uid: uuid.UUID | None = principal.delegator_user_id or owner.id
    if body.delegator_user_id:
        try:
            delegator_uid = uuid.UUID(body.delegator_user_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid delegator_user_id UUID") from exc
    delegator_iri = (
        body.delegator_user_iri
        or (parsed_shape.delegator_user_iri if parsed_shape else None)
        or principal.delegator_user_iri
        or f"urn:sempkm:user:{delegator_uid}"
    )

    effect_class = body.effect_class
    if parsed_shape and parsed_shape.effect_class:
        effect_class = parsed_shape.effect_class  # type: ignore[assignment]

    expires_at = _parse_iso_datetime(body.expires_at)

    grant_id = uuid.uuid4()
    grant_iri = f"urn:sempkm:grant:{grant_id}"
    shacl_turtle = body.shacl_shape_turtle
    if not shacl_turtle or not shacl_turtle.strip():
        shacl_turtle = build_grant_shacl_shape(
            grant_iri=grant_iri,
            allowed_commands=allowed_commands,
            target_graph=target_graph,
            allowed_target_classes=allowed_target_classes,
            permitted_predicates=permitted_predicates,
            effect_class=effect_class,
            delegator_user_iri=delegator_iri,
        )

    grant = CommandGrant(
        id=grant_id,
        grant_iri=grant_iri,
        principal_id=principal.id,
        delegator_user_id=delegator_uid,
        delegator_user_iri=delegator_iri,
        name=body.name or f"Grant for {principal.name}",
        description=body.description,
        plan_iri=body.plan_iri or grant_iri,
        shacl_shape_turtle=shacl_turtle,
        allowed_commands_json=json.dumps(allowed_commands),
        target_graph=target_graph,
        allowed_target_classes_json=json.dumps(allowed_target_classes),
        permitted_predicates_json=json.dumps(permitted_predicates),
        effect_class=effect_class,
        max_budget=body.max_budget,
        remaining_budget=body.max_budget,
        expires_at=expires_at,
        enabled=body.enabled,
    )
    db.add(grant)
    await db.commit()
    await db.refresh(grant)
    return _serialize_grant(grant, principal.agent_iri)


@grants_router.get("", response_model=list[CommandGrantResponse])
async def list_command_grants(
    principal_id: str | None = Query(default=None),
    agent_iri: str | None = Query(default=None),
    active_only: bool = Query(default=False),
    owner: User = Depends(_require_human_owner),
    db: AsyncSession = Depends(get_db_session),
) -> list[CommandGrantResponse]:
    """List server-side command grants."""
    stmt = (
        select(CommandGrant, AgentPrincipal.agent_iri)
        .join(AgentPrincipal, CommandGrant.principal_id == AgentPrincipal.id)
        .order_by(CommandGrant.created_at.asc())
    )
    if principal_id:
        try:
            pid = uuid.UUID(principal_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid principal_id UUID") from exc
        stmt = stmt.where(CommandGrant.principal_id == pid)
    if agent_iri:
        stmt = stmt.where(AgentPrincipal.agent_iri == agent_iri)
    if active_only:
        now = _utcnow()
        stmt = stmt.where(
            CommandGrant.enabled.is_(True),
            CommandGrant.revoked_at.is_(None),
            or_(CommandGrant.expires_at.is_(None), CommandGrant.expires_at > now),
        )

    rows = (await db.execute(stmt)).all()
    return [_serialize_grant(g, a_iri) for g, a_iri in rows]


@grants_router.get("/provenance")
async def list_delegated_provenance(
    actor: str | None = Query(default=None),
    delegator: str | None = Query(default=None),
    plan: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(require_role_or_api("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> dict[str, Any]:
    """Inspect PROV-O delegated-actor provenance metadata from EventQueryService."""
    query_svc = EventQueryService(client)
    events, next_cursor = await query_svc.list_events(
        user_iri=actor,
        delegator_iri=delegator,
        plan_iri=plan,
        limit=limit,
    )
    return {
        "events": [
            {
                "event_iri": e.event_iri,
                "timestamp": e.timestamp,
                "operation_type": e.operation_type,
                "affected_iris": e.affected_iris,
                "performed_by": e.performed_by,
                "acted_on_behalf_of": e.acted_on_behalf_of,
                "had_plan": e.had_plan,
                "description": e.description,
                "sequence": e.sequence,
            }
            for e in events
        ],
        "next_cursor": next_cursor,
    }


@grants_router.get("/{grant_id}", response_model=CommandGrantResponse)
async def get_command_grant(
    grant_id: str,
    owner: User = Depends(_require_human_owner),
    db: AsyncSession = Depends(get_db_session),
) -> CommandGrantResponse:
    try:
        gid = uuid.UUID(grant_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid grant_id UUID") from exc
    row = (
        await db.execute(
            select(CommandGrant, AgentPrincipal.agent_iri)
            .join(AgentPrincipal, CommandGrant.principal_id == AgentPrincipal.id)
            .where(CommandGrant.id == gid)
        )
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Command grant not found")
    grant, a_iri = row
    return _serialize_grant(grant, a_iri)


@grants_router.patch("/{grant_id}", response_model=CommandGrantResponse)
async def update_command_grant(
    grant_id: str,
    body: CommandGrantUpdate,
    request: Request,
    owner: User = Depends(_require_human_owner),
    db: AsyncSession = Depends(get_db_session),
) -> CommandGrantResponse:
    try:
        gid = uuid.UUID(grant_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid grant_id UUID") from exc
    row = (
        await db.execute(
            select(CommandGrant, AgentPrincipal.agent_iri)
            .join(AgentPrincipal, CommandGrant.principal_id == AgentPrincipal.id)
            .where(CommandGrant.id == gid)
        )
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Command grant not found")
    grant, a_iri = row
    prefix_registry = getattr(request.app.state, "prefix_registry", None)

    if body.shacl_shape_turtle is not None:
        if body.shacl_shape_turtle.strip():
            try:
                parse_grant_shacl_shape(body.shacl_shape_turtle)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        grant.shacl_shape_turtle = body.shacl_shape_turtle

    if body.name is not None:
        grant.name = body.name
    if body.description is not None:
        grant.description = body.description
    if body.plan_iri is not None:
        grant.plan_iri = body.plan_iri
    if body.allowed_commands is not None:
        grant.allowed_commands_json = json.dumps(body.allowed_commands)
    if body.target_graph is not None:
        grant.target_graph = body.target_graph
    if body.allowed_target_classes is not None:
        normalized_classes = [
            _expand_iri(c, prefix_registry=prefix_registry, base_namespace=settings.base_namespace, is_type=True)
            for c in body.allowed_target_classes
        ]
        grant.allowed_target_classes_json = json.dumps(normalized_classes)
    if body.permitted_predicates is not None:
        normalized_preds = [
            _expand_iri(p, prefix_registry=prefix_registry, base_namespace=settings.base_namespace, is_type=False)
            for p in body.permitted_predicates
        ]
        grant.permitted_predicates_json = json.dumps(normalized_preds)
    if body.effect_class is not None:
        grant.effect_class = body.effect_class
    if body.max_budget is not None:
        grant.max_budget = body.max_budget
        if body.remaining_budget is None:
            grant.remaining_budget = body.max_budget
    if body.remaining_budget is not None:
        grant.remaining_budget = body.remaining_budget
    if body.expires_at is not None:
        grant.expires_at = _parse_iso_datetime(body.expires_at)
    if body.enabled is not None:
        grant.enabled = body.enabled

    grant.updated_at = _utcnow()
    await db.commit()
    await db.refresh(grant)
    return _serialize_grant(grant, a_iri)


@grants_router.delete("/{grant_id}")
async def revoke_command_grant(
    grant_id: str,
    owner: User = Depends(_require_human_owner),
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    try:
        gid = uuid.UUID(grant_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid grant_id UUID") from exc
    grant = (
        await db.execute(select(CommandGrant).where(CommandGrant.id == gid))
    ).scalar_one_or_none()
    if grant is None:
        raise HTTPException(status_code=404, detail="Command grant not found")

    now = _utcnow()
    grant.enabled = False
    grant.revoked_at = now
    grant.updated_at = now
    await db.commit()
    return {"revoked": True, "grant_id": str(grant.id), "grant_iri": grant.grant_iri}
