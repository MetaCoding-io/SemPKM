"""Command dispatcher: maps command type strings to handler functions.

The dispatcher is the routing layer between the API endpoint and the
per-command handlers. It looks up the handler by the command's discriminator
value and calls it with the command params and base namespace.
"""

from collections.abc import Callable
from typing import Any

from app.commands.exceptions import InvalidCommandError
from app.commands.handlers.object_create import _resolve_property_shapes
from app.commands.handlers.object_patch import _lookup_object_types
from app.commands.schemas import Command
from app.events.store import Operation
from app.rdf.namespaces import SEMPKM


# Handler type: async function taking (params, base_namespace) -> Operation
HandlerFunc = Callable[..., Operation]

# Registry populated at module load time (after handler imports)
HANDLER_REGISTRY: dict[str, HandlerFunc] = {}


def _register_handlers() -> None:
    """Import and register all command handlers.

    Called once at module load time. Deferred import avoids circular
    dependencies between dispatcher and handler modules.
    """
    from app.commands.handlers.object_create import handle_object_create
    from app.commands.handlers.object_upsert import handle_object_upsert
    from app.commands.handlers.object_patch import handle_object_patch
    from app.commands.handlers.object_delete import handle_object_delete
    from app.commands.handlers.body_set import handle_body_set
    from app.commands.handlers.body_diff import handle_body_diff
    from app.commands.handlers.edge_create import handle_edge_create
    from app.commands.handlers.edge_patch import handle_edge_patch

    HANDLER_REGISTRY["object.create"] = handle_object_create
    HANDLER_REGISTRY["object.upsert"] = handle_object_upsert
    HANDLER_REGISTRY["object.patch"] = handle_object_patch
    HANDLER_REGISTRY["object.delete"] = handle_object_delete
    HANDLER_REGISTRY["body.set"] = handle_body_set
    HANDLER_REGISTRY["body.diff"] = handle_body_diff
    HANDLER_REGISTRY["edge.create"] = handle_edge_create
    HANDLER_REGISTRY["edge.patch"] = handle_edge_patch


def _resolve_type_iri(type_str: str, base_namespace: str) -> str:
    """Resolve a command's ``type`` field to a full type IRI string."""
    if type_str.startswith(("http://", "https://", "urn:")):
        return type_str
    return f"{base_namespace.rstrip('/')}/{type_str}"


async def dispatch(
    command: Command,
    base_namespace: str,
    client: Any = None,
    target_graph: str | None = None,
    has_created_override: bool = False,
    shapes_service: Any = None,
    batch_types: dict[str, list[str] | str] | None = None,
    pending_operations: list[Operation] | None = None,
) -> Operation:
    """Dispatch a command to its handler and return the resulting Operation.

    Args:
        command: A validated Command model (discriminated union member).
        base_namespace: The configurable base namespace for IRI minting.
        client: Optional TriplestoreClient passed to handlers that inspect
            existing state (e.g. ``object.upsert``, ``object.patch``).
        target_graph: Optional target named graph IRI for state checks.
        has_created_override: Passed to ``object.upsert`` when an earlier
            command in the same batch already established ``dcterms:created``.
        shapes_service: Optional ``ShapesService`` used to look up SHACL
            property shapes for datatype/IRI coercion.
        batch_types: Optional ``{object_iri: type_iris}`` map shared across
            commands in the same batch so ``object.patch`` on a newly created
            ``@slot:`` object resolves its SHACL type without querying the
            triplestore.

    Returns:
        An Operation dataclass ready for EventStore.commit().

    Raises:
        InvalidCommandError: If the command type is not registered.
    """
    if not HANDLER_REGISTRY:
        _register_handlers()

    handler = HANDLER_REGISTRY.get(command.command)
    if handler is None:
        raise InvalidCommandError(f"Unknown command type: {command.command}")

    if command.command == "object.create":
        type_iri = _resolve_type_iri(command.params.type, base_namespace)
        property_shapes = (
            await _resolve_property_shapes(shapes_service, [type_iri])
            if shapes_service is not None
            else None
        )
        operation = await handler(
            command.params,
            base_namespace,
            property_shapes=property_shapes,
        )
        if batch_types is not None and operation.affected_iris:
            batch_types[operation.affected_iris[0]] = [type_iri]
        return operation

    if command.command == "object.upsert":
        type_iri = _resolve_type_iri(command.params.type, base_namespace)
        property_shapes = (
            await _resolve_property_shapes(shapes_service, [type_iri])
            if shapes_service is not None
            else None
        )
        operation = await handler(
            command.params,
            base_namespace,
            client=client,
            target_graph=target_graph,
            has_created_override=has_created_override,
            property_shapes=property_shapes,
        )
        if batch_types is not None and operation.affected_iris:
            batch_types[operation.affected_iris[0]] = [type_iri]
        return operation

    if command.command == "object.patch":
        type_iris: list[str] = []
        if batch_types is not None and command.params.iri in batch_types:
            entry = batch_types[command.params.iri]
            type_iris = [entry] if isinstance(entry, str) else list(entry)
        elif shapes_service is not None and client is not None:
            type_iris = await _lookup_object_types(
                client, command.params.iri, target_graph=target_graph
            )

        property_shapes = (
            await _resolve_property_shapes(shapes_service, type_iris)
            if (shapes_service is not None and type_iris)
            else None
        )
        return await handler(
            command.params,
            base_namespace,
            property_shapes=property_shapes,
        )

    if command.command == "object.delete":
        return await handler(
            command.params,
            base_namespace,
            client=client,
            target_graph=target_graph,
            pending_operations=pending_operations,
        )

    if command.command in ("body.set", "body.diff"):
        return await handler(
            command.params,
            base_namespace,
            client=client,
            target_graph=target_graph,
            pending_operations=pending_operations,
        )

    if command.command in ("edge.create", "edge.patch"):
        property_shapes = (
            await _resolve_property_shapes(shapes_service, [str(SEMPKM.Edge)])
            if shapes_service is not None
            else None
        )
        return await handler(
            command.params,
            base_namespace,
            property_shapes=property_shapes,
        )

    return await handler(command.params, base_namespace)
