"""Handler for the edge.patch command.

Updates annotation properties on an existing edge resource. Does NOT allow
modifying source, target, or predicate (those are immutable per design).
"""

from typing import Any

from rdflib import URIRef, Variable

from app.commands.schemas import EdgePatchParams
from app.commands.handlers.object_create import (
    _coerce_for_property,
    _resolve_predicate,
    _resolve_property_shapes,
)
from app.events.store import Operation
from app.rdf.namespaces import SEMPKM


async def handle_edge_patch(
    params: EdgePatchParams,
    base_namespace: str,
    *,
    property_shapes: dict[str, Any] | None = None,
    shapes_service: Any = None,
) -> Operation:
    """Handle edge.patch: update annotation properties on an edge resource.

    Only updates annotation properties; source/target/predicate are immutable.
    Same pattern as object.patch: delete old values, insert new values.

    Args:
        params: Validated EdgePatchParams with edge IRI and properties dict.
        base_namespace: Configurable base namespace (unused for patches
            but included for handler interface consistency).
        property_shapes: Optional pre-resolved ``{path_iri: PropertyShape}`` map.
        shapes_service: Optional ``ShapesService`` used when *property_shapes* is None.

    Returns:
        Operation with data_triples, materialize_inserts, and materialize_deletes.
    """
    if property_shapes is None and shapes_service is not None:
        property_shapes = await _resolve_property_shapes(
            shapes_service, [str(SEMPKM.Edge)]
        )

    subject = URIRef(params.iri)

    data_triples: list[tuple] = []
    materialize_inserts: list[tuple] = []
    materialize_deletes: list[tuple] = []

    for idx, (predicate_str, value) in enumerate(params.properties.items()):
        predicate = _resolve_predicate(predicate_str)
        prop_shape = property_shapes.get(str(predicate)) if property_shapes else None

        # Materialization: delete old values for this predicate
        materialize_deletes.append(
            (subject, predicate, Variable(f"old_{idx}"))
        )

        values = value if isinstance(value, list) else [value]
        for v in values:
            rdf_value = _coerce_for_property(v, prop_shape)
            # Event graph records what was set
            data_triples.append((subject, predicate, rdf_value))
            materialize_inserts.append((subject, predicate, rdf_value))

    return Operation(
        operation_type="edge.patch",
        affected_iris=[params.iri],
        description=f"Patched edge: {params.iri}",
        data_triples=data_triples,
        materialize_inserts=materialize_inserts,
        materialize_deletes=materialize_deletes,
    )
