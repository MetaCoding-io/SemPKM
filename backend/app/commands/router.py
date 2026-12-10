"""POST /api/commands endpoint for SemPKM writes.

Accepts single command or batch (array) payloads. All commands in a
batch are executed atomically via a single EventStore.commit() call
(all-or-nothing transaction semantics per user decision).
"""

import asyncio
import hashlib
import json
import logging
import weakref
from collections import OrderedDict
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, TypeAdapter, field_validator
from rdflib import URIRef
from rdflib.namespace import RDF
from slowapi.util import get_remote_address

from app.auth.dependencies import get_current_user_or_api, require_role_or_api, scope_required
from app.auth.models import User
from app.auth.rate_limit import (
    get_api_rate_limit,
    get_service_rate_limit,
    get_session_rate_limit,
    limiter,
)
from app.commands.approvals import approvals_router
from app.commands.dispatcher import dispatch
from app.commands.exceptions import CommandError
from app.commands.grants import (
    GrantDeniedError,
    _get_session_factory,
    evaluate_and_consume_grant,
    grants_router,
    refund_grant_budget,
)
from app.commands.handlers.body_set import compute_body_hash, query_current_body
from app.commands.schemas import (
    Command,
    CommandResponse,
    CommandResult,
)
from app.config import settings
from app.dependencies import get_triplestore_client, get_validation_queue, get_webhook_service
from app.events.store import EventStore, Operation, get_client_repo_key
from app.rdf.namespaces import SEMPKM
from app.services.webhooks import WebhookService
from app.sparql.builder import safe_iri, safe_literal
from app.triplestore.client import TriplestoreClient
from app.validation.queue import AsyncValidationQueue

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["commands"])


class BulkCommandRequest(BaseModel):
    """Request body for POST /api/commands/bulk."""

    commands: list[dict[str, Any]]
    summary: str = ""
    source: str = ""

    @field_validator("commands")
    @classmethod
    def validate_commands_not_empty(cls, v: list) -> list:
        if not v:
            raise ValueError("commands list must not be empty")
        return v

# Command type to webhook event type mapping
_COMMAND_EVENT_MAP: dict[str, str] = {
    "object.create": "object.changed",
    "object.upsert": "object.changed",
    "object.patch": "object.changed",
    "object.delete": "object.changed",
    "body.set": "object.changed",
    "body.diff": "object.changed",
    "edge.create": "edge.changed",
    "edge.patch": "edge.changed",
}


def _command_to_event_type(command_type: str) -> str | None:
    """Map a command type to a webhook event type.

    Returns the event type string, or None if the command type
    does not have a corresponding webhook event.
    """
    return _COMMAND_EVENT_MAP.get(command_type)

# TypeAdapter for parsing both single and batch command payloads
_command_adapter = TypeAdapter(Command)
_batch_adapter = TypeAdapter(list[Command])


def _parse_commands(body: Any) -> list[Command]:
    """Parse a JSON body into a list of Command objects.

    Accepts either a single command dict or a list of command dicts.
    Normalizes both forms to a list.

    Args:
        body: Parsed JSON body (dict or list).

    Returns:
        List of validated Command objects.

    Raises:
        CommandError: If the body is neither a dict nor a list.
    """
    if isinstance(body, list):
        if not body:
            raise CommandError("Command batch must not be empty")
        return _batch_adapter.validate_python(body)
    elif isinstance(body, dict):
        return [_command_adapter.validate_python(body)]
    else:
        raise CommandError("Request body must be a JSON object or array")


# Param fields eligible for @slot:<name> batch IRI resolution per command type
_SLOT_RESOLVABLE_FIELDS: dict[str, tuple[str, ...]] = {
    "edge.create": ("source", "target"),
    "body.set": ("iri",),
    "body.diff": ("iri",),
    "object.patch": ("iri",),
    "object.upsert": ("iri",),
    "object.delete": ("iri",),
}


def _resolve_slot_references(cmd: Command, slot_map: dict[str, str]) -> None:
    """Resolve ``@slot:<name>`` references on supported command params in place.

    Supports ``edge.create`` (``source``, ``target``) as well as ``body.set``,
    ``body.diff``, ``object.patch``, ``object.upsert``, and ``object.delete``
    (``iri``). Raises ``CommandError`` if a referenced slot has not been bound
    by a prior ``object.create`` or ``object.upsert`` command.
    """
    fields = _SLOT_RESOLVABLE_FIELDS.get(cmd.command)
    if not fields:
        return
    for field_name in fields:
        value = getattr(cmd.params, field_name)
        if isinstance(value, str) and value.startswith("@slot:"):
            slot_name = value[6:]  # strip "@slot:" prefix
            if slot_name not in slot_map:
                raise CommandError(
                    f"Unresolved slot reference: @slot:{slot_name}"
                )
            resolved_iri = slot_map[slot_name]
            logger.info("Resolved @slot:%s → %s", slot_name, resolved_iri)
            object.__setattr__(cmd.params, field_name, resolved_iri)


def _command_rate_limit_key(request: Request) -> str:
    """Rate-limit bucket key distinguishing browser sessions, service principals, and API callers.

    - Authenticated agent/service/app principals receive ``service:<agent_iri>:<ip>``
      (with optional ``@<custom_limit>`` suffix).
    - Authenticated browser sessions receive ``session:<ip>``.
    - Human personal Bearer API keys and unauthenticated callers receive ``api:<ip>``.
    """
    ip = get_remote_address(request)
    if getattr(request.state, "is_service_principal", False):
        agent_id = (
            getattr(request.state, "agent_iri", None)
            or getattr(request.state, "api_token_id", None)
            or "service"
        )
        custom_limit = getattr(request.state, "agent_rate_limit", None)
        if isinstance(custom_limit, str) and custom_limit.strip():
            return f"service:{agent_id}:{ip}@{custom_limit.strip()}"
        return f"service:{agent_id}:{ip}"
    auth_method = getattr(request.state, "auth_method", None)
    if auth_method == "session":
        return f"session:{ip}"
    if auth_method == "bearer":
        return f"api:{ip}"
    if request.cookies.get("sempkm_session") and not request.headers.get("authorization"):
        return f"session:{ip}"
    return f"api:{ip}"


def _command_rate_limit(key: str) -> str:
    """Dynamic rate limit for POST /api/commands based on caller tier."""
    if key.startswith("service:"):
        if "@" in key:
            _, custom = key.rsplit("@", 1)
            if custom:
                return custom
        return get_service_rate_limit()
    if key.startswith("session:"):
        return get_session_rate_limit()
    return get_api_rate_limit()


def _prune_deleted_pending_inserts(
    prior_ops: list[Operation], delete_op: Operation, deleted_iri: str
) -> None:
    """Prevent EventStore's post-delete insert pass from re-materializing triples
    belonging to an object deleted later in the same atomic batch."""
    if not prior_ops:
        return
    deleted_subj = URIRef(deleted_iri)
    deleted_triples = set(delete_op.data_triples)
    deleted_edges = {
        s
        for s, p, o in delete_op.data_triples
        if isinstance(s, URIRef) and p == RDF.type and o == SEMPKM.Edge
    }
    for op in prior_ops:
        if not op.materialize_inserts:
            continue
        op.materialize_inserts = [
            t
            for t in op.materialize_inserts
            if t not in deleted_triples
            and t[0] != deleted_subj
            and t[2] != deleted_subj
            and t[0] not in deleted_edges
        ]


def _command_error_response(exc: CommandError) -> JSONResponse:
    """Serialize a CommandError (including optional ConflictError details)."""
    content: dict[str, Any] = {"error": exc.message}
    details = getattr(exc, "details", None)
    if isinstance(details, dict) and details:
        content.update(details)
    return JSONResponse(status_code=exc.status_code, content=content)


# ---------------------------------------------------------------------------
# Command idempotency (GH #113): per-principal key + payload hash deduplication
# ---------------------------------------------------------------------------

_IDEMPOTENCY_CACHE_MAX = 4096


@dataclass
class _IdempotencyRecord:
    payload_hash: str
    event_iri: str
    timestamp: str
    results: list[dict[str, str]]


_idempotency_cache: OrderedDict[tuple[Any, str, str], _IdempotencyRecord] = OrderedDict()
_idempotency_loop_locks: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop,
    weakref.WeakValueDictionary[tuple[Any, str, str], asyncio.Lock],
] = weakref.WeakKeyDictionary()


def reset_idempotency_cache() -> None:
    """Clear in-process idempotency cache (intended for unit tests)."""
    _idempotency_cache.clear()


def _get_idempotency_lock(cache_key: tuple[Any, str, str]) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    loop_map = _idempotency_loop_locks.get(loop)
    if loop_map is None:
        loop_map = weakref.WeakValueDictionary()
        _idempotency_loop_locks[loop] = loop_map
    lock = loop_map.get(cache_key)
    if lock is None:
        lock = asyncio.Lock()
        loop_map[cache_key] = lock
    return lock


@asynccontextmanager
async def _maybe_idempotency_lock(cache_key: tuple[Any, str, str] | None):
    if cache_key is None:
        yield
        return
    lock = _get_idempotency_lock(cache_key)
    async with lock:
        yield


def _extract_idempotency_key(request: Request, body: Any) -> str | None:
    """Extract and validate optional Idempotency-Key header and/or body field."""
    header_raw = request.headers.get("Idempotency-Key")
    header_key: str | None = None
    if header_raw is not None:
        if not header_raw.strip():
            raise CommandError("Idempotency-Key header must not be empty", status_code=400)
        header_key = header_raw.strip()

    body_key: str | None = None
    if isinstance(body, dict) and "idempotency_key" in body and body["idempotency_key"] is not None:
        raw_val = body["idempotency_key"]
        if not isinstance(raw_val, str) or not raw_val.strip():
            raise CommandError("idempotency_key must be a non-empty string", status_code=400)
        body_key = raw_val.strip()
    elif isinstance(body, list):
        found_keys: set[str] = set()
        for item in body:
            if isinstance(item, dict) and "idempotency_key" in item and item["idempotency_key"] is not None:
                raw_val = item["idempotency_key"]
                if not isinstance(raw_val, str) or not raw_val.strip():
                    raise CommandError("idempotency_key must be a non-empty string", status_code=400)
                found_keys.add(raw_val.strip())
        if len(found_keys) > 1:
            raise CommandError(
                "Conflicting idempotency_key values within command batch", status_code=400
            )
        if len(found_keys) == 1:
            body_key = next(iter(found_keys))

    if header_key is not None and body_key is not None and header_key != body_key:
        raise CommandError(
            "Conflicting Idempotency-Key header and body idempotency_key",
            status_code=400,
        )

    key = header_key if header_key is not None else body_key
    if key is not None and len(key) > 512:
        raise CommandError("idempotency_key exceeds maximum length of 512", status_code=400)
    return key


def _compute_command_payload_hash(
    commands: list[Command], target_graph: str | None
) -> str:
    """Compute canonical SHA-256 hex digest of normalized commands and target_graph."""
    canonical_obj = {
        "target_graph": target_graph,
        "commands": [cmd.model_dump(mode="json") for cmd in commands],
    }
    canonical_json = json.dumps(
        canonical_obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()


def _cache_put_idempotency(
    cache_key: tuple[Any, str, str], record: _IdempotencyRecord
) -> None:
    if cache_key in _idempotency_cache:
        _idempotency_cache.move_to_end(cache_key)
    _idempotency_cache[cache_key] = record
    while len(_idempotency_cache) > _IDEMPOTENCY_CACHE_MAX:
        _idempotency_cache.popitem(last=False)


async def _lookup_idempotency_record(
    client: TriplestoreClient,
    cache_key: tuple[Any, str, str],
    principal: str,
    idempotency_key: str,
) -> _IdempotencyRecord | None:
    """Check fast in-process cache first, then fall back to RDF4J event metadata."""
    cached = _idempotency_cache.get(cache_key)
    if cached is not None:
        _idempotency_cache.move_to_end(cache_key)
        return cached

    key_literal = safe_literal(idempotency_key)
    principal_term = (
        safe_iri(principal)
        if principal.startswith(("urn:", "http://", "https://"))
        else safe_literal(principal)
    )
    sparql = f"""PREFIX sempkm: <urn:sempkm:>
PREFIX prov: <http://www.w3.org/ns/prov#>
SELECT ?event ?timestamp ?payloadHash ?resultsJson ?opType (GROUP_CONCAT(STR(?affectedIRI); separator=",") AS ?affected)
WHERE {{
  GRAPH ?event {{
    ?event a sempkm:Event ;
           sempkm:idempotencyKey {key_literal} ;
           sempkm:idempotencyPrincipal {principal_term} ;
           sempkm:payloadHash ?payloadHash ;
           prov:startedAtTime ?timestamp ;
           sempkm:operationType ?opType .
    OPTIONAL {{ ?event sempkm:commandResultsJson ?resultsJson }}
    OPTIONAL {{ ?event sempkm:affectedIRI ?affectedIRI }}
  }}
  FILTER(STRSTARTS(STR(?event), "urn:sempkm:event:"))
}}
GROUP BY ?event ?timestamp ?payloadHash ?resultsJson ?opType
LIMIT 1"""
    try:
        res = await client.query(sparql)
    except Exception:
        logger.warning("Idempotency RDF4J lookup failed", exc_info=True)
        raise

    if not isinstance(res, dict):
        return None
    bindings = res.get("results", {}).get("bindings", [])
    if not bindings:
        return None

    row = bindings[0]
    event_iri = row.get("event", {}).get("value")
    timestamp = row.get("timestamp", {}).get("value", "")
    stored_hash = row.get("payloadHash", {}).get("value")
    if not event_iri or not stored_hash:
        return None

    results_list: list[dict[str, str]] = []
    results_json = row.get("resultsJson", {}).get("value")
    if results_json:
        try:
            parsed = json.loads(results_json)
            if isinstance(parsed, list):
                for item in parsed:
                    if isinstance(item, dict):
                        results_list.append({
                            "iri": str(item.get("iri", "")),
                            "event_iri": str(item.get("event_iri") or event_iri),
                            "command": str(item.get("command", "")),
                        })
        except Exception:
            results_list = []

    if not results_list:
        affected_raw = row.get("affected", {}).get("value", "")
        affected_iris = [iri for iri in affected_raw.split(",") if iri.strip()]
        op_type = row.get("opType", {}).get("value", "")
        if affected_iris:
            results_list = [
                {"iri": iri, "event_iri": event_iri, "command": op_type}
                for iri in affected_iris
            ]

    record = _IdempotencyRecord(
        payload_hash=stored_hash,
        event_iri=event_iri,
        timestamp=timestamp,
        results=results_list,
    )
    _cache_put_idempotency(cache_key, record)
    return record


@router.get("/commands/body-hash")
async def get_body_hash(
    iri: str = Query(..., min_length=1, description="Object IRI to compute body hash for"),
    predicate: str | None = Query(default=None, description="Optional body predicate IRI"),
    target_graph: str | None = Query(default=None, description="Optional named graph IRI"),
    user: User = Depends(get_current_user_or_api),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> JSONResponse:
    """Return the SHA-256 hex digest of an object's currently stored Markdown body."""
    try:
        current_body = await query_current_body(
            client, iri, predicate, target_graph=target_graph
        )
    except CommandError as exc:
        return _command_error_response(exc)

    body_hash = compute_body_hash(current_body) if current_body is not None else None
    headers = {"X-SemPKM-Body-Hash": body_hash} if body_hash is not None else {}
    return JSONResponse(
        status_code=200,
        content={
            "iri": iri,
            "predicate": predicate or str(SEMPKM.body),
            "body_hash": body_hash,
            "exists": current_body is not None,
        },
        headers=headers,
    )


async def execute_parsed_commands(
    *,
    request: Request,
    response: Response,
    user: User,
    client: TriplestoreClient,
    validation_queue: AsyncValidationQueue,
    webhook_service: WebhookService,
    commands: list[Command],
    target_graph: str | None = None,
    idempotency_key: str | None = None,
    plan_iri_override: str | None = None,
) -> CommandResponse | JSONResponse:
    """Execute a pre-validated command batch atomically with idempotency, grants, and EventStore."""
    is_service = bool(getattr(request.state, "is_service_principal", False))
    principal = (
        getattr(request.state, "agent_iri", None)
        if is_service and getattr(request.state, "principal_type", None) != "app"
        else f"urn:sempkm:user:{user.id}"
    )
    if is_service and getattr(request.state, "has_registered_agent_principal", False):
        principal = getattr(request.state, "agent_iri", None) or principal

    payload_hash: str | None = None
    cache_key: tuple[Any, str, str] | None = None
    if idempotency_key is not None:
        payload_hash = _compute_command_payload_hash(commands, target_graph)
        cache_key = (get_client_repo_key(client), principal, idempotency_key)

    grant_decision = None
    try:
        async with _maybe_idempotency_lock(cache_key):
            if idempotency_key is not None and cache_key is not None:
                existing = await _lookup_idempotency_record(
                    client, cache_key, principal, idempotency_key
                )
                if existing is not None:
                    if existing.payload_hash != payload_hash:
                        return JSONResponse(
                            status_code=409,
                            content={
                                "error": "Idempotency key already used with a different command payload",
                                "idempotency_key": idempotency_key,
                                "event_iri": existing.event_iri,
                            },
                        )
                    replay_body_hashes = [
                        compute_body_hash(cmd.params.body)
                        for cmd in commands
                        if cmd.command in ("body.set", "body.diff")
                    ]
                    if replay_body_hashes:
                        response.headers["X-SemPKM-Body-Hash"] = replay_body_hashes[-1]
                        if len(commands) == 1:
                            response.headers["ETag"] = f'"{replay_body_hashes[-1]}"'
                    return CommandResponse(
                        results=[CommandResult(**r) for r in existing.results],
                        event_iri=existing.event_iri,
                        timestamp=existing.timestamp,
                        idempotent_replay=True,
                    )

            # Evaluate server-side SHACL-constrained grants for agent/app principals
            grant_decision = await evaluate_and_consume_grant(
                request,
                commands,
                client=client,
                target_graph=target_graph,
                is_bulk=False,
            )

            # Dispatch all commands to get Operations
            operations: list[Operation] = []
            command_iris: list[tuple[str, str]] = []  # (iri, command_type)
            slot_map: dict[str, str] = {}  # slot_name -> minted IRI
            seen_created_iris: set[str] = set()
            batch_types: dict[str, list[str] | str] = {}
            shapes_service = getattr(request.app.state, "shapes_service", None)

            body_hashes: list[str] = []
            for cmd in commands:
                # Resolve @slot:name references before dispatching
                _resolve_slot_references(cmd, slot_map)

                has_created_override = (
                    cmd.command == "object.upsert"
                    and cmd.params.iri in seen_created_iris
                )
                operation = await dispatch(
                    cmd,
                    settings.base_namespace,
                    client=client,
                    target_graph=target_graph,
                    has_created_override=has_created_override,
                    shapes_service=shapes_service,
                    batch_types=batch_types,
                    pending_operations=operations,
                )
                primary_iri = operation.affected_iris[0] if operation.affected_iris else ""
                if cmd.command == "object.delete" and primary_iri:
                    _prune_deleted_pending_inserts(operations, operation, primary_iri)
                operations.append(operation)
                # Track the primary IRI for each command's result
                command_iris.append((primary_iri, cmd.command))

                if cmd.command in ("body.set", "body.diff"):
                    body_hashes.append(compute_body_hash(cmd.params.body))

                # Record slot mapping after successful dispatch
                if cmd.command in ("object.create", "object.upsert") and getattr(cmd, "slot", None):
                    slot_map[cmd.slot] = primary_iri
                if cmd.command in ("object.create", "object.upsert") and primary_iri:
                    seen_created_iris.add(primary_iri)

            # Commit all operations atomically with user / delegated-agent provenance
            event_store = EventStore(client)
            user_iri = URIRef(principal)
            commit_kwargs: dict[str, Any] = {
                "performed_by": user_iri,
                "performed_by_role": user.role,
                "target_graph": target_graph,
            }
            if grant_decision.delegator_user_iri:
                commit_kwargs["acted_on_behalf_of"] = URIRef(
                    grant_decision.delegator_user_iri
                )
            eff_plan_iri = plan_iri_override or grant_decision.plan_iri
            if eff_plan_iri:
                commit_kwargs["had_plan"] = URIRef(eff_plan_iri)
            if idempotency_key is not None:
                commit_kwargs["idempotency_key"] = idempotency_key
                commit_kwargs["payload_hash"] = payload_hash
                commit_kwargs["idempotency_principal"] = principal
                commit_kwargs["command_results_json"] = json.dumps(
                    [{"iri": iri, "command": cmd_type} for iri, cmd_type in command_iris],
                    separators=(",", ":"),
                )

            event_result = await event_store.commit(operations, **commit_kwargs)

            results = [
                CommandResult(
                    iri=iri,
                    event_iri=str(event_result.event_iri),
                    command=cmd_type,
                )
                for iri, cmd_type in command_iris
            ]

            if idempotency_key is not None and cache_key is not None and payload_hash is not None:
                _cache_put_idempotency(
                    cache_key,
                    _IdempotencyRecord(
                        payload_hash=payload_hash,
                        event_iri=str(event_result.event_iri),
                        timestamp=event_result.timestamp,
                        results=[r.model_dump() for r in results],
                    ),
                )

            # Trigger async validation (non-blocking)
            await validation_queue.enqueue(
                event_iri=str(event_result.event_iri),
                timestamp=event_result.timestamp,
            )

            # Log delegated agent command execution to PROV-O ops log (fire-and-forget)
            if grant_decision.is_service_principal:
                ops_log = getattr(request.app.state, "ops_log_service", None)
                if ops_log is not None:
                    try:
                        cmd_summary = ",".join(sorted({cmd.command for cmd in commands}))
                        await ops_log.log_activity(
                            activity_type="agent.command",
                            label=f"Agent {principal} executed {cmd_summary}",
                            actor=str(user_iri),
                            acted_on_behalf_of=grant_decision.delegator_user_iri,
                            had_plan=eff_plan_iri,
                            used_iris=[
                                str(event_result.event_iri),
                                *[iri for iri, _ in command_iris[:10] if iri],
                            ],
                            status="success",
                        )
                    except Exception:
                        logger.warning("Failed to log agent command to ops log", exc_info=True)

            # Dispatch webhooks (fire-and-forget, after commit)
            # Webhook failures never break command processing
            try:
                for cmd in commands:
                    event_type = _command_to_event_type(cmd.command)
                    if event_type:
                        await webhook_service.dispatch(event_type, {
                            "event_iri": str(event_result.event_iri),
                            "command": cmd.command,
                            "timestamp": event_result.timestamp,
                        })
            except Exception:
                logger.warning("Webhook dispatch failed", exc_info=True)

            # Federation: send sync-alert to remote members if targeting a shared graph
            if target_graph and target_graph.startswith("urn:sempkm:shared:"):
                try:
                    from app.federation.service import FederationService

                    fed_service = FederationService(client, event_store)
                    await fed_service.notify_remote_members_of_change(
                        shared_graph_iri=target_graph,
                        local_webid=str(user_iri),
                        event_count=len(operations),
                    )
                except Exception:
                    logger.warning(
                        "Federation sync alert failed for %s", target_graph,
                        exc_info=True,
                    )

            if body_hashes:
                response.headers["X-SemPKM-Body-Hash"] = body_hashes[-1]
                if len(commands) == 1:
                    response.headers["ETag"] = f'"{body_hashes[-1]}"'
            if grant_decision.grant_iri:
                response.headers["X-SemPKM-Grant-IRI"] = grant_decision.grant_iri
            if grant_decision.remaining_budget is not None:
                response.headers["X-SemPKM-Remaining-Budget"] = str(
                    grant_decision.remaining_budget
                )

            return CommandResponse(
                results=results,
                event_iri=str(event_result.event_iri),
                timestamp=event_result.timestamp,
                idempotent_replay=False,
            )
    except GrantDeniedError:
        raise
    except Exception:
        if grant_decision is not None and grant_decision.budget_cost > 0:
            await refund_grant_budget(
                grant_decision.grant_id,
                grant_decision.budget_cost,
                session_factory=_get_session_factory(request),
            )
        raise


@router.post("/commands", dependencies=[Depends(scope_required("commands:execute"))])
@limiter.limit(_command_rate_limit, key_func=_command_rate_limit_key)
async def execute_commands(
    request: Request,
    response: Response,
    user: User = Depends(require_role_or_api("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
    webhook_service: WebhookService = Depends(get_webhook_service),
) -> CommandResponse:
    """Execute one or more commands atomically.

    Accepts a single command object or an array of commands. All commands
    in a batch share a single event graph and transaction. Supports optional
    ``idempotency_key`` via ``Idempotency-Key`` header or JSON body field.

    Returns:
        CommandResponse with results for each command and the shared event IRI.
    """
    try:
        body = await request.json()
        commands = _parse_commands(body)
        idempotency_key = _extract_idempotency_key(request, body)
    except CommandError as e:
        return JSONResponse(
            status_code=e.status_code,
            content={"error": e.message},
        )
    except Exception as e:
        return JSONResponse(
            status_code=400,
            content={"error": f"Invalid request body: {str(e)}"},
        )

    # Extract optional target_graph from the request body
    # Supports creating objects directly in a shared graph
    target_graph: str | None = None
    if isinstance(body, dict):
        target_graph = body.get("target_graph")
    elif isinstance(body, list) and body:
        # For batch commands, target_graph on the first item applies to all
        target_graph = body[0].get("target_graph") if isinstance(body[0], dict) else None

    try:
        return await execute_parsed_commands(
            request=request,
            response=response,
            user=user,
            client=client,
            validation_queue=validation_queue,
            webhook_service=webhook_service,
            commands=commands,
            target_graph=target_graph,
            idempotency_key=idempotency_key,
        )
    except GrantDeniedError as e:
        return JSONResponse(status_code=403, content=e.to_payload())
    except CommandError as e:
        return _command_error_response(e)
    except Exception as e:
        logger.exception("Command execution failed")
        return JSONResponse(
            status_code=500,
            content={"error": f"Internal error: {str(e)}"},
        )


@router.post("/commands/bulk", dependencies=[Depends(scope_required("commands:execute"))])
@limiter.limit(_command_rate_limit, key_func=_command_rate_limit_key)
async def execute_bulk_commands(
    request: Request,
    request_body: BulkCommandRequest,
    user: User = Depends(require_role_or_api("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
    webhook_service: WebhookService = Depends(get_webhook_service),
) -> JSONResponse:
    """Execute a batch of commands with compact bulk event metadata.

    Unlike the standard /api/commands endpoint which records per-operation
    metadata, this endpoint uses EventStore.commit_bulk() to record only
    summary-level metadata (~10 triples per batch regardless of batch size).

    Returns:
        JSON with event_iri and timestamp on success.
    """
    grant_decision = None
    try:
        # Parse each command dict through the existing Command schema
        commands: list[Command] = []
        for cmd_dict in request_body.commands:
            try:
                commands.append(_command_adapter.validate_python(cmd_dict))
            except Exception as e:
                return JSONResponse(
                    status_code=400,
                    content={"error": f"Invalid command in batch: {e}"},
                )

        # Evaluate server-side SHACL-constrained grants for agent/app principals
        grant_decision = await evaluate_and_consume_grant(
            request,
            commands,
            client=client,
            is_bulk=True,
        )

        # Dispatch all commands to get Operations
        operations: list[Operation] = []
        slot_map: dict[str, str] = {}
        seen_created_iris: set[str] = set()
        batch_types: dict[str, list[str] | str] = {}
        shapes_service = getattr(request.app.state, "shapes_service", None)
        body_hashes: list[str] = []
        for cmd in commands:
            _resolve_slot_references(cmd, slot_map)
            has_created_override = (
                cmd.command == "object.upsert"
                and cmd.params.iri in seen_created_iris
            )
            operation = await dispatch(
                cmd,
                settings.base_namespace,
                client=client,
                has_created_override=has_created_override,
                shapes_service=shapes_service,
                batch_types=batch_types,
                pending_operations=operations,
            )
            primary_iri = operation.affected_iris[0] if operation.affected_iris else ""
            if cmd.command == "object.delete" and primary_iri:
                _prune_deleted_pending_inserts(operations, operation, primary_iri)
            operations.append(operation)
            if cmd.command in ("body.set", "body.diff"):
                body_hashes.append(compute_body_hash(cmd.params.body))
            if cmd.command in ("object.create", "object.upsert") and getattr(cmd, "slot", None):
                slot_map[cmd.slot] = primary_iri
            if cmd.command in ("object.create", "object.upsert") and primary_iri:
                seen_created_iris.add(primary_iri)

        # Commit with bulk metadata
        event_store = EventStore(client)
        is_service = bool(getattr(request.state, "is_service_principal", False))
        actor_iri_str = f"urn:sempkm:user:{user.id}"
        if is_service and (
            getattr(request.state, "principal_type", None) != "app"
            or getattr(request.state, "has_registered_agent_principal", False)
        ):
            actor_iri_str = getattr(request.state, "agent_iri", None) or actor_iri_str
        user_iri = URIRef(actor_iri_str)

        bulk_kwargs: dict[str, Any] = {
            "performed_by": user_iri,
            "summary": request_body.summary,
            "source": request_body.source,
        }
        if grant_decision.delegator_user_iri:
            bulk_kwargs["acted_on_behalf_of"] = URIRef(grant_decision.delegator_user_iri)
        if grant_decision.plan_iri:
            bulk_kwargs["had_plan"] = URIRef(grant_decision.plan_iri)

        event_result = await event_store.commit_bulk(operations, **bulk_kwargs)

        # Trigger async validation (non-blocking)
        await validation_queue.enqueue(
            event_iri=str(event_result.event_iri),
            timestamp=event_result.timestamp,
        )

        if grant_decision.is_service_principal:
            ops_log = getattr(request.app.state, "ops_log_service", None)
            if ops_log is not None:
                try:
                    await ops_log.log_activity(
                        activity_type="agent.command.bulk",
                        label=f"Agent {actor_iri_str} executed bulk ({len(commands)} commands)",
                        actor=str(user_iri),
                        acted_on_behalf_of=grant_decision.delegator_user_iri,
                        had_plan=grant_decision.plan_iri,
                        used_iris=[str(event_result.event_iri)],
                        status="success",
                    )
                except Exception:
                    logger.warning("Failed to log bulk agent command to ops log", exc_info=True)

        # Dispatch webhooks (fire-and-forget)
        try:
            for cmd in commands:
                event_type = _command_to_event_type(cmd.command)
                if event_type:
                    await webhook_service.dispatch(event_type, {
                        "event_iri": str(event_result.event_iri),
                        "command": cmd.command,
                        "timestamp": event_result.timestamp,
                    })
        except Exception:
            logger.warning("Webhook dispatch failed for bulk command", exc_info=True)

        bulk_headers: dict[str, str] = {}
        if body_hashes:
            bulk_headers["X-SemPKM-Body-Hash"] = body_hashes[-1]
        if grant_decision.grant_iri:
            bulk_headers["X-SemPKM-Grant-IRI"] = grant_decision.grant_iri
        if grant_decision.remaining_budget is not None:
            bulk_headers["X-SemPKM-Remaining-Budget"] = str(
                grant_decision.remaining_budget
            )
        return JSONResponse(
            status_code=200,
            content={
                "event_iri": str(event_result.event_iri),
                "timestamp": event_result.timestamp,
                "operation_count": len(operations),
                "affected_count": len(set(
                    iri for op in operations for iri in op.affected_iris
                )),
            },
            headers=bulk_headers,
        )

    except GrantDeniedError as e:
        return JSONResponse(status_code=403, content=e.to_payload())
    except ValueError as e:
        if grant_decision is not None and grant_decision.budget_cost > 0:
            await refund_grant_budget(
                grant_decision.grant_id,
                grant_decision.budget_cost,
                session_factory=_get_session_factory(request),
            )
        # Batch size exceeded
        return JSONResponse(
            status_code=400,
            content={"error": str(e)},
        )
    except CommandError as e:
        if grant_decision is not None and grant_decision.budget_cost > 0:
            await refund_grant_budget(
                grant_decision.grant_id,
                grant_decision.budget_cost,
                session_factory=_get_session_factory(request),
            )
        return _command_error_response(e)
    except Exception as e:
        if grant_decision is not None and grant_decision.budget_cost > 0:
            await refund_grant_budget(
                grant_decision.grant_id,
                grant_decision.budget_cost,
                session_factory=_get_session_factory(request),
            )
        logger.exception("Bulk command execution failed")
        return JSONResponse(
            status_code=500,
            content={"error": f"Internal error: {str(e)}"},
        )


router.include_router(grants_router)
router.include_router(approvals_router)
