"""Handler for the edge.create command.

Creates a first-class edge resource with its own IRI (per user decision).
Edges have source, target, predicate, and optional annotation properties.
"""

from typing import Any

from rdflib import URIRef
from rdflib.namespace import RDF

from app.commands.schemas import EdgeCreateParams
from app.commands.handlers.object_create import (
    _coerce_for_property,
    _resolve_predicate,
    _resolve_property_shapes,
)
from app.events.store import Operation
from app.rdf.iri import mint_edge_iri
from app.rdf.namespaces import SEMPKM


async def handle_edge_create(
    params: EdgeCreateParams,
    base_namespace: str,
    *,
    property_shapes: dict[str, Any] | None = None,
    shapes_service: Any = None,
) -> Operation:
    """Handle edge.create: mint edge IRI and build relationship triples.

    Creates triples for:
    - rdf:type sempkm:Edge
    - sempkm:source -> source IRI
    - sempkm:target -> target IRI
    - sempkm:predicate -> predicate IRI
    - Any annotation properties on the edge resource

    Args:
        params: Validated EdgeCreateParams with source, target, predicate,
            and optional properties.
        base_namespace: Configurable base namespace for edge IRI minting.
        property_shapes: Optional pre-resolved ``{path_iri: PropertyShape}`` map.
        shapes_service: Optional ``ShapesService`` used when *property_shapes* is None.

    Returns:
        Operation with data_triples and materialize_inserts for the edge resource.
    """
    if property_shapes is None and shapes_service is not None:
        property_shapes = await _resolve_property_shapes(
            shapes_service, [str(SEMPKM.Edge)]
        )

    edge_iri = mint_edge_iri(base_namespace)
    edge = URIRef(edge_iri)
    source = URIRef(params.source)
    target = URIRef(params.target)
    predicate_iri = _resolve_predicate(params.predicate)

    triples: list[tuple] = []

    # Edge type
    triples.append((edge, RDF.type, SEMPKM.Edge))

    # Structural properties (immutable after creation)
    triples.append((edge, SEMPKM.source, source))
    triples.append((edge, SEMPKM.target, target))
    triples.append((edge, SEMPKM.predicate, predicate_iri))

    # Optional annotation properties
    for predicate_str, value in params.properties.items():
        prop_predicate = _resolve_predicate(predicate_str)
        prop_shape = property_shapes.get(str(prop_predicate)) if property_shapes else None
        values = value if isinstance(value, list) else [value]
        for v in values:
            rdf_value = _coerce_for_property(v, prop_shape)
            triples.append((edge, prop_predicate, rdf_value))

    return Operation(
        operation_type="edge.create",
        affected_iris=[edge_iri, params.source, params.target],
        description=f"Created edge: {params.source} -> {params.target}",
        data_triples=triples,
        materialize_inserts=triples,
        materialize_deletes=[],
    )
