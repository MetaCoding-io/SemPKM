"""Search sub-router — reference search, tag suggestions, and builder autocomplete."""

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from starlette.responses import JSONResponse

from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.dependencies import get_label_service, get_triplestore_client
from app.services import class_hierarchy
from app.services.icons import IconService
from app.services.labels import LabelService
from app.sparql.builder import sparql_escape_string
from app.triplestore.client import TriplestoreClient
from app.rdf.namespaces import CURRENT_GRAPH

from ._helpers import _validate_iri, get_icon_service

logger = logging.getLogger(__name__)

search_router = APIRouter(tags=["search"])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def build_tag_suggestions_sparql(q: str) -> str:
    """Build a SPARQL query to find tag values matching *q*.

    Queries both ``bpkm:tags`` and ``schema:keywords`` via UNION, groups by
    tag value to get a frequency count, and applies a case-insensitive
    CONTAINS filter when *q* is non-empty.

    Returns at most 30 results ordered by frequency DESC then alphabetically.
    """
    filter_clause = ""
    if q:
        escaped_q = sparql_escape_string(q)
        filter_clause = (
            f'  FILTER(CONTAINS(LCASE(?tagValue), LCASE("{escaped_q}")))\n'
        )

    sparql = f"""SELECT ?tagValue (COUNT(DISTINCT ?s) AS ?count)
FROM <{CURRENT_GRAPH}>
WHERE {{
  {{
    ?s <urn:sempkm:model:basic-pkm:tags> ?tagValue .
  }}
  UNION
  {{
    ?s <https://schema.org/keywords> ?tagValue .
  }}
{filter_clause}}}
GROUP BY ?tagValue
ORDER BY DESC(?count) ?tagValue
LIMIT 30"""
    return sparql


def parse_tag_bindings(bindings: list[dict]) -> list[dict]:
    """Convert SPARQL bindings into ``[{"value": str, "count": int}]``."""
    results = []
    for b in bindings:
        tag_val = b.get("tagValue", {}).get("value", "")
        count = int(b.get("count", {}).get("value", "0"))
        if tag_val:
            results.append({"value": tag_val, "count": count})
    return results


def _trim_text(value: str, max_len: int) -> str:
    """Collapse whitespace and trim text at a word boundary with an ellipsis."""
    collapsed = " ".join(value.split())
    if len(collapsed) <= max_len:
        return collapsed
    clipped = collapsed[:max_len].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return (clipped or collapsed[:max_len]) + "…"


def _format_suggestion_meta(meta_row: dict[str, str]) -> str:
    """Build a concise single-line context subtitle for a reference suggestion."""
    parts: list[str] = []

    authors = meta_row.get("authors", "").strip()
    year = meta_row.get("year", "").strip()
    venue = meta_row.get("venue", "").strip()
    status = meta_row.get("status", "").strip()
    priority = meta_row.get("priority", "").strip()
    role = meta_row.get("role", "").strip()
    email = meta_row.get("email", "").strip()
    if email.startswith("mailto:"):
        email = email[7:]
    desc = meta_row.get("desc", "").strip()

    if authors:
        parts.append(_trim_text(authors, 34))
    if year:
        parts.append(year)
    if venue:
        parts.append(_trim_text(venue, 28))

    if status:
        parts.append(status)
    if priority:
        parts.append(priority)
    if role:
        parts.append(_trim_text(role, 30))
    if email and len(parts) < 2:
        parts.append(email)

    prefix = " · ".join(parts)
    if desc and len(prefix) < 42:
        remaining = max(28, 86 - (len(prefix) + 3 if prefix else 0))
        snippet = _trim_text(desc, remaining)
        if snippet:
            parts.append(snippet)

    return _trim_text(" · ".join(parts), 90) if parts else ""


async def _fetch_suggestion_metadata(
    client: TriplestoreClient, iris: list[str]
) -> dict[str, str]:
    """Batch-fetch concise secondary metadata for reference suggestion IRIs."""
    if not iris:
        return {}

    values_clause = " ".join(f"(<{iri}>)" for iri in iris)
    sparql = f"""
    PREFIX dcterms: <http://purl.org/dc/terms/>
    PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
    PREFIX schema: <https://schema.org/>
    PREFIX foaf: <http://xmlns.com/foaf/0.1/>
    PREFIX bpkm: <urn:sempkm:model:basic-pkm:>
    PREFIX res: <urn:sempkm:model:research:>
    PREFIX crm: <urn:sempkm:model:crm:>

    SELECT ?obj ?authors ?year ?venue ?status ?priority ?role ?email ?desc
    FROM <{CURRENT_GRAPH}>
    WHERE {{
      VALUES (?obj) {{ {values_clause} }}
      OPTIONAL {{ ?obj res:authors ?authors }}
      OPTIONAL {{ ?obj res:year ?year }}
      OPTIONAL {{ ?obj res:venue ?venue }}
      OPTIONAL {{ ?obj bpkm:status|bpkm:taskStatus|res:confidence|crm:dealStage ?status }}
      OPTIONAL {{ ?obj bpkm:priority ?priority }}
      OPTIONAL {{ ?obj schema:jobTitle|crm:industry ?role }}
      OPTIONAL {{ ?obj foaf:mbox ?email }}
      OPTIONAL {{ ?obj dcterms:description|skos:definition|res:abstract|res:rationale ?desc }}
    }}
    """
    try:
        result = await client.query(sparql)
        bindings = result.get("results", {}).get("bindings", [])
    except Exception:
        logger.debug("Suggestion metadata enrichment failed", exc_info=True)
        return {}

    raw_by_iri: dict[str, dict[str, str]] = {}
    for b in bindings:
        obj_iri = b.get("obj", {}).get("value", "")
        if not obj_iri:
            continue
        row = raw_by_iri.setdefault(obj_iri, {})
        for key in ("authors", "year", "venue", "status", "priority", "role", "email", "desc"):
            if key not in row and key in b and b[key].get("value"):
                row[key] = b[key]["value"]

    return {iri: _format_suggestion_meta(row) for iri, row in raw_by_iri.items()}


async def _creatable_types(request: Request, type_iri: str, classes: list[str]) -> list[str]:
    """The requested type if it has a form, otherwise its subclasses that do.

    Upper-ontology classes such as a generic Person have no form of their own.
    """
    shapes = getattr(request.app.state, "shapes_service", None)
    if shapes is None or len(classes) == 1:
        return [type_iri]
    if await shapes.get_form_for_type(type_iri):
        return [type_iri]
    return [c for c in classes[1:] if await shapes.get_form_for_type(c)] or [type_iri]


@search_router.get("/search")
async def search_references(
    request: Request,
    type: str = "",
    q: str = "",
    field_id: str = "",
    index: str | None = None,
    lens: str | None = None,
    user: User = Depends(get_current_user),
    label_service: LabelService = Depends(get_label_service),
    icon_svc: IconService = Depends(get_icon_service),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    """Search for instances of a type for sh:class reference fields.

    Queries the current state graph for objects of the given rdf:type or any of
    its subclasses, and filters by resolved label. Returns rich HTML suggestion items with
    type icon, label, type badge, and concise secondary context.
    """
    templates = request.app.state.templates

    if not type:
        return HTMLResponse(content="", status_code=200)

    if not _validate_iri(type):
        raise HTTPException(status_code=400, detail="Invalid IRI")

    lens_val = lens.strip() if isinstance(lens, str) else ""
    if lens_val and not _validate_iri(lens_val):
        raise HTTPException(status_code=400, detail="Invalid lens IRI")

    lens_clause = (
        f"\n        ?obj <http://purl.org/dc/terms/isPartOf>* <{lens_val}> ."
        if lens_val
        else ""
    )

    # Build SPARQL query to find instances of the type
    classes = await class_hierarchy.subclasses(type)
    sparql = f"""
    PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
    PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
    SELECT DISTINCT ?obj ?kind WHERE {{
      VALUES ?kind {{ {" ".join(f"<{c}>" for c in classes)} }}
      GRAPH <{CURRENT_GRAPH}> {{
        ?obj rdf:type ?kind .{lens_clause}
      }}
    }}
    LIMIT 100
    """

    try:
        result = await client.query(sparql)
        bindings = result.get("results", {}).get("bindings", [])
    except Exception:
        logger.warning("Reference search failed for type %s", type, exc_info=True)
        bindings = []

    # An object may have both a class and its subclass; keep the first.
    kinds: dict[str, str] = {}
    for b in bindings:
        kinds.setdefault(b["obj"]["value"], b.get("kind", {}).get("value", type))
    obj_iris = list(kinds)
    labels = await label_service.resolve_batch(obj_iris) if obj_iris else {}

    # Filter and rank by query string (prefix matches first, then substring, then alphabetical)
    query_lower = q.strip().lower() if q else ""
    matched: list[tuple[int, str, str, str]] = []
    for iri in obj_iris:
        label = labels.get(iri, iri)
        label_lower = label.lower()
        if not query_lower:
            matched.append((0, label_lower, iri, label))
        elif label_lower.startswith(query_lower):
            matched.append((0, label_lower, iri, label))
        elif query_lower in label_lower:
            matched.append((1, label_lower, iri, label))
        elif query_lower in iri.lower():
            matched.append((2, label_lower, iri, label))

    matched.sort(key=lambda item: (item[0], item[1]))
    top_matches = matched[:20]

    meta_map = await _fetch_suggestion_metadata(
        client, [iri for _, _, iri, _ in top_matches]
    )
    # Resolve type label and icon for suggestions and the "Create new..." option
    creatable = await _creatable_types(request, type, classes)
    shown = list(dict.fromkeys([type, *creatable, *(kinds[m[2]] for m in top_matches)]))
    type_labels = await label_service.resolve_batch(shown)

    def label_of(iri: str) -> str:
        return type_labels.get(iri, iri.rsplit("/", 1)[-1])

    type_label = label_of(type)
    type_icon = icon_svc.get_type_icon(type, context="tree")
    results = [
        {"iri": iri, "label": label, "meta": meta_map.get(iri, ""),
         "type_label": label_of(kinds[iri]),
         "type_icon": icon_svc.get_type_icon(kinds[iri], context="tree")}
        for _, _, iri, label in top_matches
    ]

    context = {
        "request": request,
        "results": results,
        "type_iri": type,
        "type_label": type_label,
        "type_icon": type_icon,
        "creatable": [{"iri": c, "label": label_of(c)} for c in creatable],
        "query": q.strip(),
        "field_id": field_id,
        "index": int(index) if index is not None and index.isdigit() else None,
    }

    return templates.TemplateResponse(
        request, "browser/search_suggestions.html", context
    )


# ---------------------------------------------------------------------------
# Tag suggestions endpoint
# ---------------------------------------------------------------------------


@search_router.get("/tag-suggestions")
async def tag_suggestions(
    request: Request,
    q: str = "",
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    """Return HTML partial with matching tag values for autocomplete.

    Queries both ``bpkm:tags`` and ``schema:keywords`` via UNION.
    When *q* is non-empty, applies case-insensitive CONTAINS filtering.
    Results are ordered by frequency DESC then alphabetically, capped at 30.
    """
    templates = request.app.state.templates

    sparql = build_tag_suggestions_sparql(q)

    try:
        result = await client.query(sparql)
        bindings = result.get("results", {}).get("bindings", [])
    except Exception:
        logger.warning("Tag suggestions query failed for q='%s'", q, exc_info=True)
        bindings = []

    results = parse_tag_bindings(bindings)

    logger.debug("Tag suggestions for q='%s': %d results", q, len(results))

    return templates.TemplateResponse(
        request,
        "browser/tag_suggestions.html",
        {"request": request, "results": results},
    )


# ---------------------------------------------------------------------------
# Builder autocomplete endpoints (JSON)
# ---------------------------------------------------------------------------


@search_router.get("/class-search")
async def class_search(
    request: Request,
    q: str = "",
    user: User = Depends(get_current_user),
):
    """JSON search for RDF classes by label. Used by builder autocomplete.

    Wraps ``OntologyService.search_classes()`` and returns
    ``[{"iri": str, "label": str}]``.
    """
    if not q.strip():
        return JSONResponse(content=[], status_code=200)

    ontology_service = request.app.state.ontology_service
    try:
        classes = await ontology_service.search_classes(q.strip())
    except Exception:
        logger.warning("class-search failed for q='%s'", q, exc_info=True)
        return JSONResponse(content=[], status_code=200)

    return JSONResponse(
        content=[{"iri": c["iri"], "label": c["label"]} for c in classes],
        status_code=200,
    )


@search_router.get("/object-search")
async def object_search(
    request: Request,
    q: str = "",
    lens: str | None = None,
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    """JSON search for objects by label. Used by builder autocomplete.

    Queries the current state graph for instances matching a
    case-insensitive label filter across standard label predicates.
    Returns ``[{"iri": str, "label": str}]``.
    """
    lens_val = lens.strip() if isinstance(lens, str) else ""
    if lens_val and not _validate_iri(lens_val):
        raise HTTPException(status_code=400, detail="Invalid lens IRI")

    if not q.strip():
        return JSONResponse(content=[], status_code=200)

    lens_clause = (
        f"\n    ?s dcterms:isPartOf* <{lens_val}> ."
        if lens_val
        else ""
    )

    escaped = sparql_escape_string(q.strip())
    sparql = f"""PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX dcterms: <http://purl.org/dc/terms/>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
PREFIX schema: <https://schema.org/>
PREFIX foaf: <http://xmlns.com/foaf/0.1/>
PREFIX res: <urn:sempkm:model:research:>
PREFIX crm: <urn:sempkm:model:crm:>

SELECT DISTINCT ?s ?label WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    ?s a ?type .
    ?s rdfs:label|dcterms:title|skos:prefLabel|schema:name|foaf:name|res:title|res:statement|res:question|res:thesis|crm:dealName ?label .{lens_clause}
  }}
  FILTER(REGEX(STR(?label), "{escaped}", "i"))
}} LIMIT 15"""

    try:
        result = await client.query(sparql)
        bindings = result.get("results", {}).get("bindings", [])
        items = [
            {"iri": b["s"]["value"], "label": b["label"]["value"]}
            for b in bindings
        ]
    except Exception:
        logger.warning("object-search failed for q='%s'", q, exc_info=True)
        items = []

    return JSONResponse(content=items, status_code=200)
