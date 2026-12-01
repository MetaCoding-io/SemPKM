"""Handler for the object.patch command.

Updates specified properties on an existing object. Generates delete patterns
for old values and insert triples for new values, applied to the current state
graph during materialization.
"""

import logging
from typing import Any

from rdflib import URIRef, Variable

from app.commands.schemas import ObjectPatchParams
from app.commands.handlers.object_create import (
    _coerce_for_property,
    _resolve_predicate,
    _resolve_property_shapes,
)
from app.events.store import Operation
from app.rdf.namespaces import CURRENT_GRAPH
from app.sparql.builder import safe_iri

logger = logging.getLogger(__name__)


def is_tag_property(predicate_iri: str) -> bool:
    """Return True if the predicate IRI identifies a tag/keyword property.

    Matches IRIs whose path component contains 'tags' or 'keywords',
    covering bpkm:tags, schema:keywords, and similar conventions.
    """
    lowered = predicate_iri.lower()
    # Check path segments — look for /tags or :tags or /keywords or :keywords
    return "tags" in lowered or "keywords" in lowered


def split_tag_values(value: str) -> list[str]:
    """Split a comma-separated tag string into individual trimmed tags.

    Handles whitespace trimming, empty segments, and edge cases:
    - "a,b,c" -> ["a", "b", "c"]
    - "a, b , c" -> ["a", "b", "c"]
    - "a,,b" -> ["a", "b"]
    - "" -> []
    - "  " -> []
    """
    parts = value.split(",")
    result = [p.strip() for p in parts if p.strip()]
    if result:
        logger.debug("Tag split: %s -> %s", value, result)
    return result


async def _lookup_object_types(
    client: Any,
    object_iri: str,
    target_graph: str | None = None,
) -> list[str]:
    """Query ``rdf:type`` IRIs for *object_iri* in the target/current graph."""
    if client is None:
        return []
    try:
        graph_ref = safe_iri(target_graph or CURRENT_GRAPH)
        subject_ref = safe_iri(object_iri)
        sparql = (
            f"SELECT ?type WHERE {{ GRAPH {graph_ref} {{ "
            f"{subject_ref} a ?type . }} }}"
        )
        result = await client.query(sparql)
        if not isinstance(result, dict):
            return []
        bindings = result.get("results", {}).get("bindings", [])
        return [
            b["type"]["value"]
            for b in bindings
            if isinstance(b, dict) and isinstance(b.get("type"), dict) and b["type"].get("value")
        ]
    except Exception:
        logger.debug(
            "Failed to look up rdf:type for %s",
            object_iri,
            exc_info=True,
        )
        return []


async def handle_object_patch(
    params: ObjectPatchParams,
    base_namespace: str,
    *,
    property_shapes: dict[str, Any] | None = None,
    shapes_service: Any = None,
    client: Any = None,
    target_graph: str | None = None,
    type_iris: list[str] | None = None,
) -> Operation:
    """Handle object.patch: build delete/insert patterns for property updates.

    For each property, creates:
    - A delete pattern (subject, predicate, Variable("old_N")) to remove old values
    - An insert triple (subject, predicate, new_value) to set the new value

    The event graph records the new values (what was set).

    Args:
        params: Validated ObjectPatchParams with iri and properties dict.
        base_namespace: Configurable base namespace (unused for patches but
            included for handler interface consistency).
        property_shapes: Optional pre-resolved ``{path_iri: PropertyShape}`` map.
        shapes_service: Optional ``ShapesService`` used when *property_shapes* is None.
        client: Optional ``TriplestoreClient`` for ``rdf:type`` lookup when
            *type_iris* is not provided.
        target_graph: Optional target named graph IRI (defaults to ``CURRENT_GRAPH``).
        type_iris: Optional list of RDF type IRIs for the patched object.

    Returns:
        Operation with data_triples (new values), materialize_inserts,
        and materialize_deletes (variable patterns).
    """
    if property_shapes is None and shapes_service is not None:
        resolved_types = list(type_iris) if type_iris else await _lookup_object_types(
            client, params.iri, target_graph=target_graph
        )
        if resolved_types:
            property_shapes = await _resolve_property_shapes(
                shapes_service, resolved_types
            )

    subject = URIRef(params.iri)

    data_triples: list[tuple] = []
    materialize_inserts: list[tuple] = []
    materialize_deletes: list[tuple] = []

    for idx, (predicate_str, value) in enumerate(params.properties.items()):
        predicate = _resolve_predicate(predicate_str)
        prop_shape = property_shapes.get(str(predicate)) if property_shapes else None
        values = value if isinstance(value, list) else [value]

        # Materialization: delete ALL old values for this predicate (one Variable per predicate)
        materialize_deletes.append(
            (subject, predicate, Variable(f"old_{idx}"))
        )

        # Insert all new values; record each in event graph
        for v in values:
            rdf_value = _coerce_for_property(v, prop_shape)
            data_triples.append((subject, predicate, rdf_value))
            materialize_inserts.append((subject, predicate, rdf_value))

    return Operation(
        operation_type="object.patch",
        affected_iris=[params.iri],
        description=f"Patched object: {params.iri}",
        data_triples=data_triples,
        materialize_inserts=materialize_inserts,
        materialize_deletes=materialize_deletes,
    )
