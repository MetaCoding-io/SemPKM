"""Handler for the object.create command.

Creates a new RDF object with a minted IRI, type triple, and property triples.
Automatically adds dcterms:created and dcterms:modified timestamps (UTC ISO 8601)
unless the user explicitly supplies them.
Returns an Operation for EventStore.commit().
"""

from datetime import date, datetime, timezone
from typing import Any

from rdflib import URIRef, Literal
from rdflib.namespace import RDF, XSD

from app.commands.exceptions import InvalidCommandError
from app.commands.schemas import ObjectCreateParams
from app.events.store import Operation
from app.rdf.iri import mint_object_iri
from app.rdf.namespaces import COMMON_PREFIXES, DATA
from app.sparql.builder import safe_iri

DCTERMS_CREATED = URIRef("http://purl.org/dc/terms/created")
DCTERMS_MODIFIED = URIRef("http://purl.org/dc/terms/modified")


def _resolve_predicate(predicate: str) -> URIRef:
    """Resolve a compact IRI (e.g., 'rdfs:label') or full IRI to a URIRef.

    Checks COMMON_PREFIXES for known prefix mappings. If the predicate
    contains '://' it is treated as a full IRI. Otherwise, if it contains
    a ':', it is split on the first ':' and expanded using known prefixes.
    Falls back to using the predicate as a local name under the data namespace.
    """
    # Already a full IRI
    if "://" in predicate or predicate.startswith("urn:"):
        return URIRef(predicate)

    # Compact IRI with known prefix
    if ":" in predicate:
        prefix, local = predicate.split(":", 1)
        namespace = COMMON_PREFIXES.get(prefix)
        if namespace:
            return URIRef(f"{namespace}{local}")
        # Unknown prefix: treat as full IRI attempt
        return URIRef(predicate)

    # Bare local name: use data namespace
    return URIRef(f"{DATA}{predicate}")


def _to_rdf_value(value: Any) -> URIRef | Literal:
    """Convert a Python value to an appropriate rdflib term.

    - Strings starting with 'http://', 'https://', or 'urn:' become URIRefs
    - Valid ISO 8601 datetime strings (YYYY-MM-DDTHH:MM:SS...) become xsd:dateTime
    - Valid ISO 8601 date strings (YYYY-MM-DD) become xsd:date
    - Other strings become plain Literals
    - datetime/date objects become typed xsd:dateTime / xsd:date Literals
    - Numbers and booleans become typed Literals
    """
    if isinstance(value, str):
        if value.startswith(("http://", "https://", "urn:")):
            return URIRef(value)
        # Detect ISO 8601 datetime strings → typed xsd:dateTime literal
        # Require YYYY-MM-DDTHH:MM:SS... shape AND valid datetime.fromisoformat()
        # so strings like '2020-04-17 Event on Dataview w Tres Brenan' remain
        # plain string literals instead of malformed xsd:dateTime literals.
        if (
            len(value) >= 19
            and value[4:5] == "-"
            and value[7:8] == "-"
            and value[10:11] == "T"
        ):
            try:
                datetime.fromisoformat(value)
                return Literal(value, datatype=XSD.dateTime)
            except ValueError:
                pass
        # Detect ISO 8601 date-only strings (YYYY-MM-DD) → typed xsd:date literal
        if len(value) == 10 and value[4:5] == "-" and value[7:8] == "-":
            try:
                date.fromisoformat(value)
                return Literal(value, datatype=XSD.date)
            except ValueError:
                pass
        return Literal(value)
    elif isinstance(value, datetime):
        return Literal(value.isoformat(), datatype=XSD.dateTime)
    elif isinstance(value, date):
        return Literal(value.isoformat(), datatype=XSD.date)
    elif isinstance(value, bool):
        return Literal(value)
    elif isinstance(value, int):
        return Literal(value)
    elif isinstance(value, float):
        return Literal(value)
    else:
        return Literal(str(value))


async def handle_object_create(
    params: ObjectCreateParams, base_namespace: str
) -> Operation:
    """Handle object.create: mint IRI, build type and property triples.

    Args:
        params: Validated ObjectCreateParams with type, optional slug, and properties.
        base_namespace: Configurable base namespace for IRI minting.

    Returns:
        Operation with data_triples and materialize_inserts for the new object.
    """
    # Resolve type IRI: accept full IRIs directly, or build from base_namespace + local name
    if params.type.startswith(("http://", "https://", "urn:")):
        type_iri = URIRef(params.type)
        # Extract local name for the object IRI path segment (after last / or :)
        local_name = params.type.rsplit("/", 1)[-1].rsplit(":", 1)[-1]
    else:
        local_name = params.type
        type_iri = URIRef(f"{base_namespace.rstrip('/')}/{local_name}")

    if params.iri is not None:
        try:
            safe_iri(params.iri)
        except ValueError as exc:
            raise InvalidCommandError(f"Invalid IRI for object.create: {exc}") from exc
        object_iri = params.iri
    else:
        object_iri = mint_object_iri(base_namespace, local_name, params.slug)
    subject = URIRef(object_iri)

    triples: list[tuple] = []

    # rdf:type triple
    triples.append((subject, RDF.type, type_iri))

    # Property triples
    user_predicates: set[URIRef] = set()
    for predicate_str, value in params.properties.items():
        predicate = _resolve_predicate(predicate_str)
        user_predicates.add(predicate)
        # Support multi-value: if value is a list, create one triple per element
        if isinstance(value, list):
            for item in value:
                rdf_value = _to_rdf_value(item)
                triples.append((subject, predicate, rdf_value))
        else:
            rdf_value = _to_rdf_value(value)
            triples.append((subject, predicate, rdf_value))

    # Auto-inject dcterms:created and dcterms:modified timestamps (UTC ISO 8601)
    # unless the user explicitly supplied them in properties.
    now = datetime.now(timezone.utc).isoformat()
    if DCTERMS_CREATED not in user_predicates:
        triples.append((subject, DCTERMS_CREATED, Literal(now, datatype=XSD.dateTime)))
    if DCTERMS_MODIFIED not in user_predicates:
        triples.append((subject, DCTERMS_MODIFIED, Literal(now, datatype=XSD.dateTime)))

    return Operation(
        operation_type="object.create",
        affected_iris=[object_iri],
        description=f"Created {params.type}: {params.slug or 'new'}",
        data_triples=triples,
        materialize_inserts=triples,
        materialize_deletes=[],
    )
