"""POST /api/commands endpoint for SemPKM writes.

Accepts single command or batch (array) payloads. All commands in a
batch are executed atomically via a single EventStore.commit() call
(all-or-nothing transaction semantics per user decision).
"""

import logging
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, TypeAdapter, field_validator
from rdflib import URIRef
from rdflib.namespace import RDF
from slowapi.util import get_remote_address

from app.auth.dependencies import get_current_user_or_api, require_role_or_api, scope_required
from app.auth.models import User
from app.auth.rate_limit import limiter
from app.commands.dispatcher import dispatch
from app.commands.exceptions import CommandError
from app.commands.handlers.body_set import compute_body_hash, query_current_body
from app.commands.schemas import (
    Command,
    CommandResponse,
    CommandResult,
)
from app.config import settings
from app.dependencies import get_triplestore_client, get_validation_queue, get_webhook_service
from app.events.store import EventStore, Operation
from app.rdf.namespaces import SEMPKM
from app.services.webhooks import WebhookService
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
    """Rate-limit bucket key distinguishing browser sessions from API callers.

    Authenticated browser sessions (``request.state.auth_method == "session"``
    or a ``sempkm_session`` cookie without an ``Authorization`` header) receive
    a ``session:<ip>`` key; Bearer API keys and unauthenticated callers receive
    an ``api:<ip>`` key. Keeping separate prefixes gives each tier its own
    bucket and lets ``_command_rate_limit`` select the matching quota.
    """
    ip = get_remote_address(request)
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
    if key.startswith("session:"):
        return "120/minute"
    return "20/minute"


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
    in a batch share a single event graph and transaction.

    Returns:
        CommandResponse with results for each command and the shared event IRI.
    """
    try:
        body = await request.json()
        commands = _parse_commands(body)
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

    try:
        # Dispatch all commands to get Operations
        operations: list[Operation] = []
        command_iris: list[tuple[str, str]] = []  # (iri, command_type)
        slot_map: dict[str, str] = {}  # slot_name -> minted IRI
        seen_created_iris: set[str] = set()
        batch_types: dict[str, list[str] | str] = {}
        shapes_service = getattr(request.app.state, "shapes_service", None)

        # Extract optional target_graph from the request body
        # Supports creating objects directly in a shared graph
        target_graph: str | None = None
        if isinstance(body, dict):
            target_graph = body.get("target_graph")
        elif isinstance(body, list) and body:
            # For batch commands, target_graph on the first item applies to all
            target_graph = body[0].get("target_graph") if isinstance(body[0], dict) else None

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

        # Commit all operations atomically with user provenance
        event_store = EventStore(client)
        user_iri = URIRef(f"urn:sempkm:user:{user.id}")
        event_result = await event_store.commit(
            operations,
            performed_by=user_iri,
            performed_by_role=user.role,
            target_graph=target_graph,
        )

        # Trigger async validation (non-blocking)
        await validation_queue.enqueue(
            event_iri=str(event_result.event_iri),
            timestamp=event_result.timestamp,
        )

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

        # Build response
        results = [
            CommandResult(
                iri=iri,
                event_iri=str(event_result.event_iri),
                command=cmd_type,
            )
            for iri, cmd_type in command_iris
        ]

        if body_hashes:
            response.headers["X-SemPKM-Body-Hash"] = body_hashes[-1]
            if len(commands) == 1:
                response.headers["ETag"] = f'"{body_hashes[-1]}"'

        return CommandResponse(
            results=results,
            event_iri=str(event_result.event_iri),
            timestamp=event_result.timestamp,
        )

    except CommandError as e:
        return _command_error_response(e)
    except Exception as e:
        logger.exception("Command execution failed")
        return JSONResponse(
            status_code=500,
            content={"error": f"Internal error: {str(e)}"},
        )


@router.post("/commands/bulk", dependencies=[Depends(scope_required("commands:execute"))])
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
        user_iri = URIRef(f"urn:sempkm:user:{user.id}")
        event_result = await event_store.commit_bulk(
            operations,
            performed_by=user_iri,
            summary=request_body.summary,
            source=request_body.source,
        )

        # Trigger async validation (non-blocking)
        await validation_queue.enqueue(
            event_iri=str(event_result.event_iri),
            timestamp=event_result.timestamp,
        )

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

        bulk_headers = (
            {"X-SemPKM-Body-Hash": body_hashes[-1]} if body_hashes else {}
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

    except ValueError as e:
        # Batch size exceeded
        return JSONResponse(
            status_code=400,
            content={"error": str(e)},
        )
    except CommandError as e:
        return _command_error_response(e)
    except Exception as e:
        logger.exception("Bulk command execution failed")
        return JSONResponse(
            status_code=500,
            content={"error": f"Internal error: {str(e)}"},
        )
