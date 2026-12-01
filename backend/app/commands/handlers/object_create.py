"""Handler for the object.create command.

Creates a new RDF object with a minted IRI, type triple, and property triples.
Automatically adds dcterms:created and dcterms:modified timestamps (UTC ISO 8601)
unless the user explicitly supplies them.
Returns an Operation for EventStore.commit().
"""

import logging
import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlparse

from rdflib import URIRef, Literal
from rdflib.namespace import RDF, SH, XSD

from app.commands.exceptions import InvalidCommandError
from app.commands.schemas import ObjectCreateParams
from app.events.store import Operation
from app.rdf.iri import mint_object_iri
from app.rdf.namespaces import COMMON_PREFIXES, DATA
from app.sparql.builder import safe_iri

logger = logging.getLogger(__name__)

DCTERMS_CREATED = URIRef("http://purl.org/dc/terms/created")
DCTERMS_MODIFIED = URIRef("http://purl.org/dc/terms/modified")

_FORBIDDEN_IRI_CHARS = re.compile(r'[<>"\\{}\s]')

_INTEGER_DATATYPES = frozenset({
    str(XSD.integer),
    str(XSD.int),
    str(XSD.long),
    str(XSD.short),
    str(XSD.byte),
    str(XSD.nonNegativeInteger),
    str(XSD.positiveInteger),
    str(XSD.negativeInteger),
    str(XSD.nonPositiveInteger),
    str(XSD.unsignedInt),
    str(XSD.unsignedLong),
    str(XSD.unsignedShort),
    str(XSD.unsignedByte),
})

_FLOAT_DATATYPES = frozenset({
    str(XSD.double),
    str(XSD.float),
})

_PLAIN_STRING_DATATYPES = frozenset({
    str(XSD.string),
    "http://www.w3.org/1999/02/22-rdf-syntax-ns#langString",
})

_TYPED_STRING_DATATYPES = frozenset({
    str(XSD.normalizedString),
    str(XSD.token),
})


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


def _to_rdf_value(
    value: Any,
    *,
    expected_datatype: str | None = None,
    is_object_ref: bool = False,
) -> URIRef | Literal:
    """Convert a Python value to an appropriate rdflib term.

    When SHACL property-shape constraints are supplied (``is_object_ref`` or
    ``expected_datatype``), coercion follows the declared SHACL constraint:
    - ``is_object_ref`` (``sh:class`` or ``sh:nodeKind sh:IRI``): ``URIRef``
    - ``xsd:boolean``: typed boolean Literal
    - ``xsd:integer`` and integer subtypes: typed integer Literal
    - ``xsd:decimal``: typed ``xsd:decimal`` Literal (never ``xsd:double``)
    - ``xsd:double`` / ``xsd:float``: typed floating-point Literal
    - ``xsd:dateTime``: typed ``xsd:dateTime`` Literal (normalizing 16-char HTML
      ``datetime-local`` inputs by appending ``:00``)
    - ``xsd:date``: typed ``xsd:date`` Literal
    - ``xsd:anyURI``: typed ``xsd:anyURI`` Literal (not ``URIRef``)
    - ``xsd:string`` / ``rdf:langString``: plain string Literal (preserves URL text)
    - ``xsd:normalizedString`` / ``xsd:token``: typed string Literal (preserves URL text)
    - Any other explicit ``expected_datatype``: typed Literal with that datatype

    When neither ``expected_datatype`` nor ``is_object_ref`` is provided,
    falls back to naive value sniffing for untyped/custom properties:
    - Strings starting with 'http://', 'https://', or 'urn:' become URIRefs
    - Valid ISO 8601 datetime strings (YYYY-MM-DDTHH:MM:SS...) become xsd:dateTime
    - Valid ISO 8601 date strings (YYYY-MM-DD) become xsd:date
    - Other strings become plain Literals
    - datetime/date objects become typed xsd:dateTime / xsd:date Literals
    - Numbers and booleans become typed Literals
    """
    if is_object_ref:
        iri_str = str(value).strip() if value is not None else ""
        if (
            not iri_str
            or _FORBIDDEN_IRI_CHARS.search(iri_str)
            or not urlparse(iri_str).scheme
        ):
            raise InvalidCommandError(f"Invalid IRI value for object reference: {value!r}")
        return URIRef(iri_str)

    if expected_datatype is not None:
        if expected_datatype == str(XSD.boolean):
            if isinstance(value, bool):
                return Literal(value, datatype=XSD.boolean)
            if isinstance(value, int) and value in (0, 1):
                return Literal(bool(value), datatype=XSD.boolean)
            if isinstance(value, str):
                lowered = value.strip().lower()
                if lowered in ("true", "1"):
                    return Literal(True, datatype=XSD.boolean)
                if lowered in ("false", "0"):
                    return Literal(False, datatype=XSD.boolean)
            raise InvalidCommandError(f"Invalid xsd:boolean value: {value!r}")

        if expected_datatype in _INTEGER_DATATYPES:
            if isinstance(value, bool):
                raise InvalidCommandError(
                    f"Invalid {expected_datatype} value: boolean {value!r}"
                )
            if isinstance(value, int):
                int_val = value
            elif isinstance(value, str):
                try:
                    int_val = int(value.strip())
                except ValueError as exc:
                    raise InvalidCommandError(
                        f"Invalid integer value for {expected_datatype}: {value!r}"
                    ) from exc
            else:
                raise InvalidCommandError(
                    f"Invalid integer value for {expected_datatype}: {value!r}"
                )
            return Literal(int_val, datatype=URIRef(expected_datatype))

        if expected_datatype == str(XSD.decimal):
            if isinstance(value, bool) or value is None:
                raise InvalidCommandError(f"Invalid xsd:decimal value: {value!r}")
            try:
                dec = Decimal(str(value).strip())
            except (InvalidOperation, ValueError) as exc:
                raise InvalidCommandError(
                    f"Invalid xsd:decimal value: {value!r}"
                ) from exc
            if not dec.is_finite():
                raise InvalidCommandError(f"Invalid non-finite xsd:decimal value: {value!r}")
            return Literal(format(dec, "f"), datatype=XSD.decimal)

        if expected_datatype in _FLOAT_DATATYPES:
            if isinstance(value, bool) or value is None:
                raise InvalidCommandError(
                    f"Invalid {expected_datatype} value: {value!r}"
                )
            try:
                float_val = (
                    float(value.strip()) if isinstance(value, str) else float(value)
                )
            except (ValueError, TypeError) as exc:
                raise InvalidCommandError(
                    f"Invalid float value for {expected_datatype}: {value!r}"
                ) from exc
            return Literal(float_val, datatype=URIRef(expected_datatype))

        if expected_datatype == str(XSD.dateTime):
            if isinstance(value, datetime):
                return Literal(value.isoformat(), datatype=XSD.dateTime)
            if isinstance(value, date):
                return Literal(f"{value.isoformat()}T00:00:00", datatype=XSD.dateTime)
            if isinstance(value, str):
                s = value.strip()
                try:
                    dt = datetime.fromisoformat(s)
                except ValueError as exc:
                    raise InvalidCommandError(
                        f"Invalid xsd:dateTime value: {value!r}"
                    ) from exc
                if (
                    len(s) >= 19
                    and s[4:5] == "-"
                    and s[7:8] == "-"
                    and s[10:11] == "T"
                    and s[13:14] == ":"
                    and s[16:17] == ":"
                ):
                    return Literal(s, datatype=XSD.dateTime)
                return Literal(dt.isoformat(), datatype=XSD.dateTime)
            raise InvalidCommandError(f"Invalid xsd:dateTime value: {value!r}")

        if expected_datatype == str(XSD.date):
            if isinstance(value, datetime):
                return Literal(value.date().isoformat(), datatype=XSD.date)
            if isinstance(value, date):
                return Literal(value.isoformat(), datatype=XSD.date)
            if isinstance(value, str):
                s = value.strip()
                try:
                    d = date.fromisoformat(s)
                except ValueError as exc:
                    raise InvalidCommandError(
                        f"Invalid xsd:date value: {value!r}"
                    ) from exc
                return Literal(d.isoformat(), datatype=XSD.date)
            raise InvalidCommandError(f"Invalid xsd:date value: {value!r}")

        if expected_datatype == str(XSD.anyURI):
            if value is None:
                raise InvalidCommandError("Invalid xsd:anyURI value: None")
            s = str(value).strip()
            if not s or _FORBIDDEN_IRI_CHARS.search(s):
                raise InvalidCommandError(f"Invalid xsd:anyURI value: {value!r}")
            return Literal(s, datatype=XSD.anyURI)

        if expected_datatype in _PLAIN_STRING_DATATYPES:
            return Literal(str(value))

        if expected_datatype in _TYPED_STRING_DATATYPES:
            return Literal(str(value), datatype=URIRef(expected_datatype))

        return Literal(str(value), datatype=URIRef(expected_datatype))

    # Untyped fallback sniffing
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


def _coerce_for_property(value: Any, prop_shape: Any) -> URIRef | Literal:
    """Coerce *value* using an optional PropertyShape's SHACL constraints."""
    if prop_shape is None:
        return _to_rdf_value(value)
    expected_datatype = getattr(prop_shape, "datatype", None)
    target_class = getattr(prop_shape, "target_class", None)
    node_kind = getattr(prop_shape, "node_kind", None)
    is_object_ref = bool(target_class is not None or node_kind == str(SH.IRI))
    return _to_rdf_value(
        value,
        expected_datatype=expected_datatype,
        is_object_ref=is_object_ref,
    )


async def _resolve_property_shapes(
    shapes_service: Any, type_iris: list[str]
) -> dict[str, Any]:
    """Resolve ``{path_iri: PropertyShape}`` from *shapes_service* safely."""
    if shapes_service is None or not type_iris:
        return {}
    try:
        get_multi = getattr(shapes_service, "get_property_shapes_for_types", None)
        if get_multi is not None:
            result = await get_multi(type_iris)
            if isinstance(result, dict):
                return result

        merged: dict[str, Any] = {}
        get_form = getattr(shapes_service, "get_form_for_type", None)
        if get_form is not None:
            for type_iri in type_iris:
                form = await get_form(type_iri)
                props = getattr(form, "properties", None) if form is not None else None
                if isinstance(props, list):
                    for prop in props:
                        if prop.path not in merged:
                            merged[prop.path] = prop
        return merged
    except Exception:
        logger.warning(
            "Failed to resolve SHACL property shapes for types %s; falling back to untyped coercion",
            type_iris,
            exc_info=True,
        )
        return {}


async def handle_object_create(
    params: ObjectCreateParams,
    base_namespace: str,
    *,
    property_shapes: dict[str, Any] | None = None,
    shapes_service: Any = None,
) -> Operation:
    """Handle object.create: mint IRI, build type and property triples.

    Args:
        params: Validated ObjectCreateParams with type, optional slug, and properties.
        base_namespace: Configurable base namespace for IRI minting.
        property_shapes: Optional pre-resolved ``{path_iri: PropertyShape}`` map.
        shapes_service: Optional ``ShapesService`` used when *property_shapes* is None.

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

    if property_shapes is None and shapes_service is not None:
        property_shapes = await _resolve_property_shapes(shapes_service, [str(type_iri)])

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
        prop_shape = property_shapes.get(str(predicate)) if property_shapes else None
        # Support multi-value: if value is a list, create one triple per element
        if isinstance(value, list):
            for item in value:
                rdf_value = _coerce_for_property(item, prop_shape)
                triples.append((subject, predicate, rdf_value))
        else:
            rdf_value = _coerce_for_property(value, prop_shape)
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
