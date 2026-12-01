"""Handler for the object.upsert command.

Idempotently creates or updates an RDF object at a client-supplied
deterministic IRI. Replaces ``rdf:type`` and each specified predicate in
``params.properties``, sets ``dcterms:modified`` unless explicitly supplied,
and preserves any existing ``dcterms:created`` triple in the target graph
(never duplicating it).
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from rdflib import Literal, URIRef, Variable
from rdflib.namespace import RDF, XSD

from app.commands.exceptions import InvalidCommandError
from app.commands.handlers.object_create import (
    DCTERMS_CREATED,
    DCTERMS_MODIFIED,
    _coerce_for_property,
    _resolve_predicate,
    _resolve_property_shapes,
)
from app.commands.schemas import ObjectUpsertParams
from app.events.store import Operation
from app.rdf.namespaces import CURRENT_GRAPH
from app.sparql.builder import safe_iri

logger = logging.getLogger(__name__)


async def _has_existing_created(
    client: Any,
    object_iri: str,
    target_graph: str | None = None,
) -> bool:
    """Return True if *object_iri* already has a ``dcterms:created`` triple."""
    if client is None:
        return False

    try:
        graph_ref = safe_iri(target_graph or CURRENT_GRAPH)
        subject_ref = safe_iri(object_iri)
        ask_sparql = (
            f"ASK {{ GRAPH {graph_ref} {{ "
            f"{subject_ref} <{DCTERMS_CREATED}> ?created . }} }}"
        )
        result = await client.query(ask_sparql)
        if isinstance(result, dict):
            if "boolean" in result:
                return bool(result["boolean"])
            bindings = result.get("results", {}).get("bindings", [])
            return bool(bindings)
    except Exception:
        logger.debug(
            "Failed to check existing dcterms:created for %s",
            object_iri,
            exc_info=True,
        )
    return False


async def handle_object_upsert(
    params: ObjectUpsertParams,
    base_namespace: str,
    client: Any = None,
    target_graph: str | None = None,
    has_created_override: bool = False,
    *,
    property_shapes: dict[str, Any] | None = None,
    shapes_service: Any = None,
) -> Operation:
    """Handle ``object.upsert``: idempotently create or update an object.

    Args:
        params: Validated ``ObjectUpsertParams`` with ``iri``, ``type``, and ``properties``.
        base_namespace: Configurable base namespace for local type name resolution.
        client: Optional ``TriplestoreClient`` used to check whether ``dcterms:created``
            already exists on *params.iri* so existing creation timestamps are preserved.
        target_graph: Optional target named graph IRI (defaults to ``CURRENT_GRAPH``).
        has_created_override: When ``True``, treat ``dcterms:created`` as already
            established (e.g. by an earlier command in the same uncommitted batch)
            so a duplicate ``dcterms:created`` triple is not emitted.

    Returns:
        Operation with ``data_triples``, ``materialize_inserts``, and ``materialize_deletes``.
    """
    try:
        safe_iri(params.iri)
    except ValueError as exc:
        raise InvalidCommandError(f"Invalid IRI for object.upsert: {exc}") from exc

    if params.type.startswith(("http://", "https://", "urn:")):
        type_iri = URIRef(params.type)
    else:
        type_iri = URIRef(f"{base_namespace.rstrip('/')}/{params.type}")

    if property_shapes is None and shapes_service is not None:
        property_shapes = await _resolve_property_shapes(shapes_service, [str(type_iri)])

    subject = URIRef(params.iri)

    data_triples: list[tuple] = []
    materialize_inserts: list[tuple] = []
    materialize_deletes: list[tuple] = []

    # Replace rdf:type cleanly so repeated upserts never accumulate duplicate types
    materialize_deletes.append((subject, RDF.type, Variable("old_type")))
    data_triples.append((subject, RDF.type, type_iri))
    materialize_inserts.append((subject, RDF.type, type_iri))

    # Replace specified properties cleanly
    user_predicates: set[URIRef] = set()
    for idx, (predicate_str, value) in enumerate(params.properties.items()):
        predicate = _resolve_predicate(predicate_str)
        user_predicates.add(predicate)
        materialize_deletes.append((subject, predicate, Variable(f"old_{idx}")))
        prop_shape = property_shapes.get(str(predicate)) if property_shapes else None

        values = value if isinstance(value, list) else [value]
        for v in values:
            rdf_value = _coerce_for_property(v, prop_shape)
            data_triples.append((subject, predicate, rdf_value))
            materialize_inserts.append((subject, predicate, rdf_value))

    now = datetime.now(timezone.utc).isoformat()

    # Preserve existing dcterms:created if present (and not explicitly supplied);
    # otherwise set it cleanly without duplicating.
    if DCTERMS_CREATED not in user_predicates:
        has_created = has_created_override or await _has_existing_created(
            client, params.iri, target_graph=target_graph
        )
        if not has_created:
            created_lit = Literal(now, datatype=XSD.dateTime)
            materialize_deletes.append(
                (subject, DCTERMS_CREATED, Variable("old_created"))
            )
            data_triples.append((subject, DCTERMS_CREATED, created_lit))
            materialize_inserts.append((subject, DCTERMS_CREATED, created_lit))

    # Update dcterms:modified unless explicitly supplied by caller
    if DCTERMS_MODIFIED not in user_predicates:
        modified_lit = Literal(now, datatype=XSD.dateTime)
        materialize_deletes.append(
            (subject, DCTERMS_MODIFIED, Variable("old_modified"))
        )
        data_triples.append((subject, DCTERMS_MODIFIED, modified_lit))
        materialize_inserts.append((subject, DCTERMS_MODIFIED, modified_lit))

    return Operation(
        operation_type="object.upsert",
        affected_iris=[params.iri],
        description=f"Upserted {params.type}: {params.iri}",
        data_triples=data_triples,
        materialize_inserts=materialize_inserts,
        materialize_deletes=materialize_deletes,
    )
