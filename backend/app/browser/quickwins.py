"""PKM Quick Wins sub-router — Object Suggest API, Workspace Home, Quick Capture, Inbox Triage & Slash Helpers.

Provides:
- ``GET /api/objects/suggest?q=<query>&limit=10&type=<type_iri>`` — fast authenticated
  JSON object autocomplete for ``[[wikilink]]`` and ``/type`` suggestions, degrading
  cleanly to recent objects when ``q`` is empty.
- ``GET /api/tags/suggest?q=<query>`` — authenticated JSON tag frequency suggestions
  for CodeMirror ``/tag`` slash command autocomplete.
- ``GET /browser/home`` — authenticated HTML partial for the actionable
  Workspace Home surface (Quick Actions, Capture Inbox count & list, Recent Objects,
  Starred Favorites, Saved Spatial Canvases, and Onboarding card).
- ``GET /browser/inbox`` — authenticated HTML partial for the Explorer INBOX triage section.
- ``POST /browser/inbox/triage`` — removes the ``inbox`` tag from an object via the
  event-sourced ``object.patch`` command pipeline.
- ``POST /browser/slash/add-tag`` — appends a tag to an object's ``bpkm:tags`` via
  ``object.patch`` without overwriting existing tags.
- ``POST /browser/slash/create-stub`` — creates a SHACL-aware typed object stub via
  ``object.create`` for the ``/type`` slash command.
- ``GET /browser/quick-capture`` — authenticated HTML partial rendering the
  native ``<dialog class="sempkm-dialog sempkm-quick-capture">`` modal with
  available Mental Model types from ``ShapesService``.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from rdflib import URIRef
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user, require_role
from app.auth.models import User
from app.canvas.service import CanvasService
from app.commands.dispatcher import dispatch
from app.commands.schemas import (
    ObjectCreateCommand,
    ObjectCreateParams,
    ObjectPatchCommand,
    ObjectPatchParams,
)
from app.config import settings
from app.db.session import get_db_session
from app.dependencies import (
    get_label_service,
    get_shapes_service,
    get_triplestore_client,
    get_validation_queue,
)
from app.events.store import EventStore
from app.favorites.models import UserFavorite
from app.rdf.namespaces import CURRENT_GRAPH
from app.services.icons import FALLBACK_COLOR, FALLBACK_ICON, IconService
from app.services.labels import (
    LabelService,
    humanize_iri,
    strip_shape_suffix,
)
from app.services.shapes import ShapesService
from app.sparql.builder import sparql_escape_string, values_clause as sparql_values_clause
from app.triplestore.client import TriplestoreClient
from app.validation.queue import AsyncValidationQueue

from ._helpers import _format_date, _validate_iri, get_hidden_types, get_icon_service
from .search import build_tag_suggestions_sparql, parse_tag_bindings

logger = logging.getLogger(__name__)

RDFS_RESOURCE = "http://www.w3.org/2000/01/rdf-schema#Resource"
BPKM_TAGS_PRED = "urn:sempkm:model:basic-pkm:tags"
INBOX_TAG_VALUE = "inbox"
_TITLE_CANDIDATE_PREDS = (
    "http://purl.org/dc/terms/title",
    "http://www.w3.org/2000/01/rdf-schema#label",
    "http://www.w3.org/2004/02/skos/core#prefLabel",
    "http://xmlns.com/foaf/0.1/name",
    "https://schema.org/name",
    "http://schema.org/name",
)

quickwins_router = APIRouter(tags=["quickwins"])
quickwins_api_router = APIRouter(prefix="/api", tags=["quickwins"])


# ---------------------------------------------------------------------------
# Pure helpers (unit-testable)
# ---------------------------------------------------------------------------


def _humanize_type_label(type_iri: str, resolved_label: str | None = None) -> str:
    """Return a clean human-readable type label without leaked 'Shape' suffixes."""
    if not type_iri:
        return "Object"
    if resolved_label and resolved_label != type_iri:
        cleaned = strip_shape_suffix(resolved_label)
        if cleaned:
            return cleaned
    humanized = humanize_iri(type_iri)
    return humanized or "Object"


def _pick_default_note_type(types: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Pick the Note type if present, otherwise the first available type."""
    if not types:
        return None
    for t in types:
        label = str(t.get("label", "")).strip().lower()
        iri = str(t.get("iri", ""))
        if label == "note" or iri.endswith((":Note", "/Note", "#Note")):
            return t
    return types[0]


def _rank_suggestion(title: str, query_lower: str) -> tuple[int, int, str]:
    """Sort key prioritizing exact > prefix > word-boundary > substring matches."""
    t_lower = title.lower()
    if not query_lower:
        return (0, len(t_lower), t_lower)
    if t_lower == query_lower:
        tier = 0
    elif t_lower.startswith(query_lower):
        tier = 1
    elif f" {query_lower}" in t_lower or f"-{query_lower}" in t_lower or f"_{query_lower}" in t_lower:
        tier = 2
    elif query_lower in t_lower:
        tier = 3
    else:
        tier = 4
    return (tier, len(t_lower), t_lower)


def _format_short_timestamp(value: str | None) -> str:
    """Format an ISO timestamp into a concise display date (e.g. 'Nov 28, 2026')."""
    if not value:
        return ""
    try:
        normalized = str(value).replace("Z", "+00:00")
        dt = datetime.fromisoformat(normalized)
        return dt.strftime("%b %d, %Y")
    except (ValueError, TypeError):
        return _format_date(str(value))


def _build_recent_objects_sparql(
    limit: int,
    hidden_types: set[str],
    type_filter: str = "",
) -> str:
    """Build SPARQL query returning recent objects ordered by modified/created DESC."""
    fetch_limit = max(limit * 3, 24)
    hidden_filters = _hidden_type_filter_clause("?typeIri", hidden_types)
    type_clause = f"FILTER(?typeIri = <{type_filter}>)" if type_filter else ""
    return f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX dcterms: <http://purl.org/dc/terms/>

SELECT ?iri ?typeIri ?sortDate WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    ?iri rdf:type ?typeIri .
    FILTER(?typeIri != <{RDFS_RESOURCE}>)
    {hidden_filters}
    {type_clause}
    OPTIONAL {{ ?iri dcterms:modified ?modified . }}
    OPTIONAL {{ ?iri dcterms:created ?created . }}
    BIND(COALESCE(STR(?modified), STR(?created), "") AS ?sortDate)
  }}
}}
ORDER BY DESC(?sortDate) ?iri
LIMIT {fetch_limit}"""


def _build_suggest_sparql(
    query: str,
    limit: int,
    hidden_types: set[str],
    type_filter: str = "",
) -> str:
    """Build SPARQL query matching object labels case-insensitively by prefix/contains."""
    escaped = sparql_escape_string(query)
    fetch_limit = max(limit * 4, 32)
    hidden_filters = _hidden_type_filter_clause("?typeIri", hidden_types)
    type_clause = f"FILTER(?typeIri = <{type_filter}>)" if type_filter else ""
    return f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX dcterms: <http://purl.org/dc/terms/>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
PREFIX schema: <https://schema.org/>
PREFIX foaf: <http://xmlns.com/foaf/0.1/>

SELECT DISTINCT ?iri ?typeIri ?matchedLabel WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    ?iri rdf:type ?typeIri .
    FILTER(?typeIri != <{RDFS_RESOURCE}>)
    {hidden_filters}
    {type_clause}
    ?iri ?labelProp ?matchedLabel .
    VALUES ?labelProp {{
      dcterms:title
      rdfs:label
      skos:prefLabel
      schema:name
      foaf:name
    }}
    FILTER(CONTAINS(LCASE(STR(?matchedLabel)), LCASE("{escaped}")))
  }}
}}
LIMIT {fetch_limit}"""


def _hidden_type_filter_clause(var_name: str, hidden_types: set[str]) -> str:
    """Generate a SPARQL FILTER excluding hidden types (safe against empty set)."""
    if not hidden_types:
        return ""
    valid = sorted(t for t in hidden_types if t and "<" not in t and ">" not in t)
    if not valid:
        return ""
    iris_list = ", ".join(f"<{iri}>" for iri in valid)
    return f"FILTER({var_name} NOT IN ({iris_list}))"


def _build_count_objects_sparql(hidden_types: set[str]) -> str:
    """Count distinct non-hidden objects in the current graph."""
    hidden_filters = _hidden_type_filter_clause("?typeIri", hidden_types)
    return f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>

SELECT (COUNT(DISTINCT ?iri) AS ?count) WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    ?iri rdf:type ?typeIri .
    FILTER(?typeIri != <{RDFS_RESOURCE}>)
    {hidden_filters}
  }}
}}"""


def _build_inbox_objects_sparql(limit: int, hidden_types: set[str]) -> str:
    """Build SPARQL query returning untriaged inbox captures ordered newest first."""
    fetch_limit = max(limit * 3, 24)
    hidden_filters = _hidden_type_filter_clause("?typeIri", hidden_types)
    escaped_tag = sparql_escape_string(INBOX_TAG_VALUE)
    return f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX dcterms: <http://purl.org/dc/terms/>

SELECT ?iri ?typeIri ?sortDate WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    ?iri rdf:type ?typeIri .
    FILTER(?typeIri != <{RDFS_RESOURCE}>)
    {hidden_filters}
    ?iri <{BPKM_TAGS_PRED}> ?inboxTag .
    FILTER(LCASE(STR(?inboxTag)) = "{escaped_tag}")
    OPTIONAL {{ ?iri dcterms:modified ?modified . }}
    OPTIONAL {{ ?iri dcterms:created ?created . }}
    BIND(COALESCE(STR(?modified), STR(?created), "") AS ?sortDate)
  }}
}}
ORDER BY DESC(?sortDate) ?iri
LIMIT {fetch_limit}"""


def _build_count_inbox_sparql(hidden_types: set[str]) -> str:
    """Count distinct non-hidden objects currently tagged ``inbox``."""
    hidden_filters = _hidden_type_filter_clause("?typeIri", hidden_types)
    escaped_tag = sparql_escape_string(INBOX_TAG_VALUE)
    return f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>

SELECT (COUNT(DISTINCT ?iri) AS ?inboxCount) WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    ?iri rdf:type ?typeIri .
    FILTER(?typeIri != <{RDFS_RESOURCE}>)
    {hidden_filters}
    ?iri <{BPKM_TAGS_PRED}> ?inboxTag .
    FILTER(LCASE(STR(?inboxTag)) = "{escaped_tag}")
  }}
}}"""


def _build_object_tags_sparql(object_iri: str) -> str:
    """Query all current ``bpkm:tags`` literal values for ``object_iri``."""
    return f"""SELECT ?tag WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    <{object_iri}> <{BPKM_TAGS_PRED}> ?tag .
  }}
}}"""


async def _fetch_inbox_entries(
    client: TriplestoreClient,
    label_service: LabelService,
    icon_svc: IconService,
    limit: int,
    hidden_types: set[str],
) -> tuple[int, list[dict[str, Any]]]:
    """Fetch total count and enriched entries for objects tagged ``inbox``."""
    count_sparql = _build_count_inbox_sparql(hidden_types)
    list_sparql = _build_inbox_objects_sparql(limit, hidden_types)

    async def _run_count() -> int:
        try:
            res = await client.query(count_sparql)
            bindings = res.get("results", {}).get("bindings", [])
            if bindings:
                raw_val = bindings[0].get("inboxCount", {}).get("value")
                if raw_val is not None:
                    return int(raw_val)
        except Exception:
            logger.warning("Inbox count SPARQL query failed", exc_info=True)
        return 0

    async def _run_list() -> list[dict[str, Any]]:
        try:
            res = await client.query(list_sparql)
            return res.get("results", {}).get("bindings", [])
        except Exception:
            logger.warning("Inbox list SPARQL query failed", exc_info=True)
            return []

    inbox_count, bindings = await asyncio.gather(_run_count(), _run_list())

    ordered_iris: list[str] = []
    iri_type: dict[str, str] = {}
    iri_date: dict[str, str] = {}
    for b in bindings:
        iri = b.get("iri", {}).get("value", "")
        type_iri = b.get("typeIri", {}).get("value", "")
        sort_date = b.get("sortDate", {}).get("value", "")
        if not iri or iri in iri_type:
            continue
        ordered_iris.append(iri)
        iri_type[iri] = type_iri
        iri_date[iri] = sort_date
        if len(ordered_iris) >= limit:
            break

    if not ordered_iris:
        return inbox_count, []

    unique_types = sorted({t for t in iri_type.values() if t})
    labels_to_resolve = list(dict.fromkeys(ordered_iris + unique_types))
    resolved = await label_service.resolve_batch(labels_to_resolve)

    entries: list[dict[str, Any]] = []
    for iri in ordered_iris:
        type_iri = iri_type.get(iri, "")
        title = resolved.get(iri) or humanize_iri(iri)
        type_label = _humanize_type_label(type_iri, resolved.get(type_iri))
        icon_meta = (
            icon_svc.get_type_icon(type_iri, context="tree")
            if type_iri
            else {"icon": FALLBACK_ICON, "color": FALLBACK_COLOR, "size": 14}
        )
        entries.append(
            {
                "iri": iri,
                "title": title,
                "typeIri": type_iri,
                "typeLabel": type_label,
                "typeIcon": icon_meta.get("icon", FALLBACK_ICON),
                "typeColor": icon_meta.get("color", FALLBACK_COLOR),
                "updatedAt": iri_date.get(iri, ""),
                "updatedDisplay": _format_short_timestamp(iri_date.get(iri, "")),
            }
        )

    if inbox_count < len(entries):
        inbox_count = len(entries)
    return inbox_count, entries


async def _fetch_recent_entries(
    client: TriplestoreClient,
    label_service: LabelService,
    icon_svc: IconService,
    limit: int,
    hidden_types: set[str],
    type_filter: str = "",
) -> list[dict[str, Any]]:
    """Fetch recent objects enriched with resolved title, type label, icon, and color."""
    sparql = _build_recent_objects_sparql(limit, hidden_types, type_filter=type_filter)
    try:
        result = await client.query(sparql)
        bindings = result.get("results", {}).get("bindings", [])
    except Exception:
        logger.warning("Recent objects SPARQL query failed", exc_info=True)
        return []

    ordered_iris: list[str] = []
    iri_type: dict[str, str] = {}
    iri_date: dict[str, str] = {}
    for b in bindings:
        iri = b.get("iri", {}).get("value", "")
        type_iri = b.get("typeIri", {}).get("value", "")
        sort_date = b.get("sortDate", {}).get("value", "")
        if not iri or iri in iri_type:
            continue
        ordered_iris.append(iri)
        iri_type[iri] = type_iri
        iri_date[iri] = sort_date
        if len(ordered_iris) >= limit:
            break

    if not ordered_iris:
        return []

    unique_types = sorted({t for t in iri_type.values() if t})
    labels_to_resolve = list(dict.fromkeys(ordered_iris + unique_types))
    resolved = await label_service.resolve_batch(labels_to_resolve)

    entries: list[dict[str, Any]] = []
    for iri in ordered_iris:
        type_iri = iri_type.get(iri, "")
        title = resolved.get(iri) or humanize_iri(iri)
        type_label = _humanize_type_label(type_iri, resolved.get(type_iri))
        icon_meta = (
            icon_svc.get_type_icon(type_iri, context="tree")
            if type_iri
            else {"icon": FALLBACK_ICON, "color": FALLBACK_COLOR, "size": 14}
        )
        entries.append(
            {
                "iri": iri,
                "title": title,
                "typeIri": type_iri,
                "typeLabel": type_label,
                "typeIcon": icon_meta.get("icon", FALLBACK_ICON),
                "typeColor": icon_meta.get("color", FALLBACK_COLOR),
                "updatedAt": iri_date.get(iri, ""),
                "updatedDisplay": _format_short_timestamp(iri_date.get(iri, "")),
            }
        )
    return entries


# ---------------------------------------------------------------------------
# 1. GET /api/objects/suggest — Fast wikilink autocomplete endpoint
# ---------------------------------------------------------------------------


@quickwins_api_router.get("/objects/suggest")
async def suggest_objects(
    request: Request,
    q: str = Query(default="", max_length=200),
    limit: int = Query(default=10, ge=1, le=50),
    type: str = Query(default="", max_length=512),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    icon_svc: IconService = Depends(get_icon_service),
) -> JSONResponse:
    """Return fast object suggestions for ``[[wikilink]]`` and ``/type`` autocomplete.

    When ``q`` is empty, degrades cleanly by returning recent objects.
    When ``q`` is non-empty, performs a case-insensitive SPARQL label match
    (plus optional LuceneSail full-text fallback if fewer than ``limit`` items
    match), ranked exact > prefix > word-boundary > contains.
    Optional ``type`` filters results to instances of a specific RDF class IRI.

    Returns JSON array of:
    ``[{ iri, title, typeIri, typeLabel, typeIcon, typeColor }]``.
    """
    hidden_types = get_hidden_types()
    query_text = q.strip()
    type_filter = unquote(type.strip()) if type else ""
    if type_filter and not _validate_iri(type_filter):
        raise HTTPException(status_code=400, detail="Invalid type IRI")

    if not query_text:
        recent = await _fetch_recent_entries(
            client=client,
            label_service=label_service,
            icon_svc=icon_svc,
            limit=limit,
            hidden_types=hidden_types,
            type_filter=type_filter,
        )
        payload = [
            {
                "iri": item["iri"],
                "title": item["title"],
                "typeIri": item["typeIri"],
                "typeLabel": item["typeLabel"],
                "typeIcon": item["typeIcon"],
                "typeColor": item["typeColor"],
            }
            for item in recent
        ]
        return JSONResponse(content=payload, status_code=200)

    # 1. Fast SPARQL prefix/contains match on canonical label predicates
    iri_type: dict[str, str] = {}
    ordered_iris: list[str] = []

    sparql = _build_suggest_sparql(
        query_text, limit, hidden_types, type_filter=type_filter
    )
    try:
        result = await client.query(sparql)
        bindings = result.get("results", {}).get("bindings", [])
        for b in bindings:
            iri = b.get("iri", {}).get("value", "")
            type_iri = b.get("typeIri", {}).get("value", "")
            if not iri or iri in iri_type:
                continue
            iri_type[iri] = type_iri
            ordered_iris.append(iri)
    except Exception:
        logger.warning("Object suggest SPARQL query failed for q=%r", query_text, exc_info=True)

    # 2. Optional LuceneSail fallback when SPARQL finds fewer than `limit` hits
    search_service = getattr(request.app.state, "search_service", None)
    if search_service is not None and len(ordered_iris) < limit and len(query_text) >= 2:
        try:
            lucene_query = query_text if any(ch in query_text for ch in ("*", "~", "?")) else f"{query_text}*"
            fts_hits = await search_service.search(lucene_query, limit=limit, fuzzy=False)
            for hit in fts_hits:
                if not hit.iri or hit.iri in iri_type:
                    continue
                if hit.type and hit.type in hidden_types:
                    continue
                if type_filter and hit.type != type_filter:
                    continue
                iri_type[hit.iri] = hit.type or ""
                ordered_iris.append(hit.iri)
        except Exception:
            logger.debug("LuceneSail suggest fallback skipped for q=%r", query_text, exc_info=True)

    if not ordered_iris:
        return JSONResponse(content=[], status_code=200)

    unique_types = sorted({t for t in iri_type.values() if t})
    labels_to_resolve = list(dict.fromkeys(ordered_iris + unique_types))
    resolved = await label_service.resolve_batch(labels_to_resolve)

    query_lower = query_text.lower()
    suggestions: list[dict[str, str]] = []
    for iri in ordered_iris:
        type_iri = iri_type.get(iri, "")
        title = resolved.get(iri) or humanize_iri(iri)
        type_label = _humanize_type_label(type_iri, resolved.get(type_iri))
        icon_meta = (
            icon_svc.get_type_icon(type_iri, context="tree")
            if type_iri
            else {"icon": FALLBACK_ICON, "color": FALLBACK_COLOR, "size": 14}
        )
        suggestions.append(
            {
                "iri": iri,
                "title": title,
                "typeIri": type_iri,
                "typeLabel": type_label,
                "typeIcon": icon_meta.get("icon", FALLBACK_ICON),
                "typeColor": icon_meta.get("color", FALLBACK_COLOR),
            }
        )

    suggestions.sort(key=lambda item: _rank_suggestion(item["title"], query_lower))
    return JSONResponse(content=suggestions[:limit], status_code=200)


@quickwins_api_router.get("/tags/suggest")
async def suggest_tags_json(
    q: str = Query(default="", max_length=200),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> JSONResponse:
    """Return JSON tag frequency suggestions for ``/tag`` slash command autocomplete."""
    sparql = build_tag_suggestions_sparql(q.strip())
    try:
        result = await client.query(sparql)
        bindings = result.get("results", {}).get("bindings", [])
    except Exception:
        logger.warning("JSON tag suggestions query failed for q=%r", q, exc_info=True)
        bindings = []
    return JSONResponse(content=parse_tag_bindings(bindings), status_code=200)


# ---------------------------------------------------------------------------
# 2. GET /browser/home — Actionable Workspace Home partial
# ---------------------------------------------------------------------------


@quickwins_router.get("/home", response_class=HTMLResponse)
async def workspace_home(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    shapes_service: ShapesService = Depends(get_shapes_service),
    icon_svc: IconService = Depends(get_icon_service),
) -> HTMLResponse:
    """Render the actionable Workspace Home surface when no tabs are open."""
    templates = request.app.state.templates
    hidden_types = get_hidden_types()

    # 1. Total object count (for empty/small onboarding card detection)
    total_objects = 0
    try:
        count_res = await client.query(_build_count_objects_sparql(hidden_types))
        count_bindings = count_res.get("results", {}).get("bindings", [])
        if count_bindings:
            total_objects = int(count_bindings[0].get("count", {}).get("value", "0"))
    except Exception:
        logger.warning("Failed to count objects for Workspace Home", exc_info=True)

    # 2. Recent objects (up to 8)
    recent_objects = await _fetch_recent_entries(
        client=client,
        label_service=label_service,
        icon_svc=icon_svc,
        limit=8,
        hidden_types=hidden_types,
    )

    # Ensure total_objects is at least the number of recent objects found
    if total_objects < len(recent_objects):
        total_objects = len(recent_objects)

    # 3. Starred Favorites (up to 6, filtering dangling favorites)
    favorites: list[dict[str, Any]] = []
    try:
        fav_result = await db.execute(
            select(UserFavorite)
            .where(UserFavorite.user_id == user.id)
            .order_by(UserFavorite.created_at.desc())
            .limit(12)
        )
        fav_rows = fav_result.scalars().all()
        if fav_rows:
            fav_iris = [f.object_iri for f in fav_rows]
            fav_labels = await label_service.resolve_batch(fav_iris)

            iri_values = sparql_values_clause("iri", fav_iris)
            fav_types_sparql = f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
SELECT ?iri ?typeIri
FROM <{CURRENT_GRAPH}>
WHERE {{
  {iri_values}
  ?iri rdf:type ?typeIri .
  FILTER(?typeIri != <{RDFS_RESOURCE}>)
}}"""
            fav_type_map: dict[str, str] = {}
            try:
                ft_res = await client.query(fav_types_sparql)
                for b in ft_res.get("results", {}).get("bindings", []):
                    f_iri = b["iri"]["value"]
                    if f_iri not in fav_type_map:
                        fav_type_map[f_iri] = b["typeIri"]["value"]
            except Exception:
                logger.warning("Failed to resolve favorite types for Workspace Home", exc_info=True)

            unique_fav_types = sorted({t for t in fav_type_map.values() if t})
            fav_type_labels = (
                await label_service.resolve_batch(unique_fav_types)
                if unique_fav_types
                else {}
            )

            for f_iri in fav_iris:
                label = fav_labels.get(f_iri)
                if label is None or (label == f_iri and f_iri not in fav_type_map):
                    continue
                t_iri = fav_type_map.get(f_iri, "")
                icon_meta = (
                    icon_svc.get_type_icon(t_iri, context="tree")
                    if t_iri
                    else {"icon": FALLBACK_ICON, "color": FALLBACK_COLOR, "size": 14}
                )
                favorites.append(
                    {
                        "iri": f_iri,
                        "title": label,
                        "typeIri": t_iri,
                        "typeLabel": _humanize_type_label(t_iri, fav_type_labels.get(t_iri)),
                        "typeIcon": icon_meta.get("icon", FALLBACK_ICON),
                        "typeColor": icon_meta.get("color", FALLBACK_COLOR),
                    }
                )
                if len(favorites) >= 6:
                    break
    except Exception:
        logger.warning("Failed to load favorites for Workspace Home", exc_info=True)

    # 4. Saved Spatial Canvases (up to 4, newest updated_at first)
    canvases: list[dict[str, Any]] = []
    try:
        canvas_svc = CanvasService()
        sessions = await canvas_svc.list_sessions(user.id, db)
        sorted_sessions = sorted(
            sessions,
            key=lambda s: str(s.get("updated_at") or ""),
            reverse=True,
        )
        for sess in sorted_sessions[:4]:
            sess_id = str(sess.get("id") or "")
            if not sess_id:
                continue
            canvases.append(
                {
                    "id": sess_id,
                    "name": str(sess.get("name") or "Untitled Canvas"),
                    "updatedAt": str(sess.get("updated_at") or ""),
                    "updatedDisplay": _format_short_timestamp(sess.get("updated_at")),
                }
            )
    except Exception:
        logger.warning("Failed to load saved canvases for Workspace Home", exc_info=True)

    # 5. Available types (for "New Note" quick action)
    available_types: list[dict[str, Any]] = []
    try:
        raw_types = await shapes_service.get_types(exclude_iris=hidden_types)
        for t in raw_types:
            t_iri = t.get("iri", "")
            t_label = _humanize_type_label(t_iri, t.get("label"))
            available_types.append({"iri": t_iri, "label": t_label})
    except Exception:
        logger.warning("Failed to load types for Workspace Home", exc_info=True)

    default_note_type = _pick_default_note_type(available_types)

    # 6. Capture Inbox (objects tagged `inbox`)
    inbox_count, inbox_items = await _fetch_inbox_entries(
        client=client,
        label_service=label_service,
        icon_svc=icon_svc,
        limit=12,
        hidden_types=hidden_types,
    )

    context = {
        "request": request,
        "user": user,
        "total_objects": total_objects,
        "is_onboarding": total_objects < 3,
        "recent_objects": recent_objects,
        "favorites": favorites,
        "canvases": canvases,
        "default_note_type": default_note_type,
        "types_count": len(available_types),
        "inbox_count": inbox_count,
        "inbox_items": inbox_items,
    }
    return templates.TemplateResponse(request, "browser/workspace_home.html", context)


# ---------------------------------------------------------------------------
# 2b. Capture Inbox Triage & Slash Command Helpers
# ---------------------------------------------------------------------------


async def _extract_payload(request: Request) -> dict[str, Any]:
    """Read JSON or form payload from request safely."""
    content_type = (request.headers.get("content-type") or "").lower()
    if "application/json" in content_type:
        try:
            data = await request.json()
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}
    try:
        form = await request.form()
        return dict(form)
    except Exception:
        try:
            data = await request.json()
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}


async def _query_object_tags(client: TriplestoreClient, object_iri: str) -> list[str]:
    """Return all current ``bpkm:tags`` values for ``object_iri`` preserving order."""
    sparql = _build_object_tags_sparql(object_iri)
    result = await client.query(sparql)
    bindings = result.get("results", {}).get("bindings", [])
    tags: list[str] = []
    seen: set[str] = set()
    for b in bindings:
        val = b.get("tag", {}).get("value", "")
        if val and val not in seen:
            seen.add(val)
            tags.append(val)
    return tags


async def _pick_label_predicate_for_type(
    shapes_service: ShapesService | None,
    type_iri: str,
) -> str:
    """Pick the primary label/title predicate for ``type_iri`` from its SHACL shape."""
    if shapes_service is not None:
        try:
            form = await shapes_service.get_form_for_type(type_iri)
            if form and getattr(form, "properties", None):
                for prop in form.properties:
                    if prop.path in _TITLE_CANDIDATE_PREDS:
                        return prop.path
                for prop in form.properties:
                    if prop.min_count and prop.min_count > 0:
                        return prop.path
        except Exception:
            logger.debug("Falling back to dcterms:title for %s", type_iri, exc_info=True)
    return "http://purl.org/dc/terms/title"


@quickwins_router.get("/inbox", response_class=HTMLResponse)
async def explorer_inbox_partial(
    request: Request,
    limit: int = Query(default=20, ge=1, le=50),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    icon_svc: IconService = Depends(get_icon_service),
) -> HTMLResponse:
    """Render the Explorer INBOX triage list partial (via ``nav_tree.html``)."""
    templates = request.app.state.templates
    hidden_types = get_hidden_types()
    inbox_count, inbox_items = await _fetch_inbox_entries(
        client=client,
        label_service=label_service,
        icon_svc=icon_svc,
        limit=limit,
        hidden_types=hidden_types,
    )
    return templates.TemplateResponse(
        request,
        "browser/nav_tree.html",
        {
            "request": request,
            "inbox_only": True,
            "inbox_count": inbox_count,
            "inbox_items": inbox_items,
        },
    )


@quickwins_router.post("/inbox/triage")
async def mark_inbox_triaged(
    request: Request,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    shapes_service: ShapesService = Depends(get_shapes_service),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
) -> JSONResponse:
    """Remove the ``inbox`` tag from an object via the event-sourced ``object.patch`` pipeline."""
    payload = await _extract_payload(request)
    object_iri = unquote(str(payload.get("iri") or "").strip())
    if not object_iri or not _validate_iri(object_iri):
        raise HTTPException(status_code=400, detail="Invalid or missing object IRI")

    existing_tags = await _query_object_tags(client, object_iri)
    remaining_tags = [
        t for t in existing_tags if t.strip().lower() != INBOX_TAG_VALUE
    ]
    had_inbox = len(remaining_tags) != len(existing_tags)

    cmd = ObjectPatchCommand(
        command="object.patch",
        params=ObjectPatchParams(
            iri=object_iri,
            properties={BPKM_TAGS_PRED: remaining_tags},
        ),
    )
    ns = settings.base_namespace
    operation = await dispatch(
        cmd,
        ns,
        client=client,
        shapes_service=shapes_service,
    )
    event_store = EventStore(client)
    user_iri = URIRef(f"urn:sempkm:user:{user.id}")
    event_result = await event_store.commit(
        [operation],
        performed_by=user_iri,
        performed_by_role=user.role,
    )
    label_service.invalidate(event_result.affected_iris)
    await validation_queue.enqueue(
        event_iri=str(event_result.event_iri),
        timestamp=event_result.timestamp,
    )

    return JSONResponse(
        content={
            "status": "ok",
            "iri": object_iri,
            "event_iri": str(event_result.event_iri),
            "removed_inbox": had_inbox,
            "remaining_tags": remaining_tags,
        },
        status_code=200,
    )


@quickwins_router.post("/slash/add-tag")
async def slash_add_tag(
    request: Request,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    shapes_service: ShapesService = Depends(get_shapes_service),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
) -> JSONResponse:
    """Append a tag to an object's ``bpkm:tags`` via ``object.patch`` (preserving existing tags)."""
    payload = await _extract_payload(request)
    object_iri = unquote(str(payload.get("iri") or "").strip())
    raw_tag = str(payload.get("tag") or "").strip().lstrip("#").strip()
    if not object_iri or not _validate_iri(object_iri):
        raise HTTPException(status_code=400, detail="Invalid or missing object IRI")
    if not raw_tag:
        raise HTTPException(status_code=400, detail="Tag value is required")
    if len(raw_tag) > 120:
        raise HTTPException(status_code=400, detail="Tag exceeds maximum length")

    existing_tags = await _query_object_tags(client, object_iri)
    already_present = any(t == raw_tag for t in existing_tags)
    updated_tags = existing_tags if already_present else [*existing_tags, raw_tag]

    event_iri_str = ""
    if not already_present:
        cmd = ObjectPatchCommand(
            command="object.patch",
            params=ObjectPatchParams(
                iri=object_iri,
                properties={BPKM_TAGS_PRED: updated_tags},
            ),
        )
        operation = await dispatch(
            cmd,
            settings.base_namespace,
            client=client,
            shapes_service=shapes_service,
        )
        event_store = EventStore(client)
        user_iri = URIRef(f"urn:sempkm:user:{user.id}")
        event_result = await event_store.commit(
            [operation],
            performed_by=user_iri,
            performed_by_role=user.role,
        )
        event_iri_str = str(event_result.event_iri)
        label_service.invalidate(event_result.affected_iris)
        await validation_queue.enqueue(
            event_iri=event_iri_str,
            timestamp=event_result.timestamp,
        )

    return JSONResponse(
        content={
            "status": "ok",
            "iri": object_iri,
            "tag": raw_tag,
            "tags": updated_tags,
            "added": not already_present,
            "event_iri": event_iri_str,
        },
        status_code=200,
    )


@quickwins_router.post("/slash/create-stub")
async def slash_create_typed_stub(
    request: Request,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    shapes_service: ShapesService = Depends(get_shapes_service),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
) -> JSONResponse:
    """Create a typed object stub for the CM6 ``/type`` slash command."""
    payload = await _extract_payload(request)
    type_iri = unquote(str(payload.get("type_iri") or "").strip())
    title = str(payload.get("title") or "").strip()
    if not type_iri or not _validate_iri(type_iri):
        raise HTTPException(status_code=400, detail="Invalid or missing type_iri")
    if not title:
        raise HTTPException(status_code=400, detail="Title is required")

    label_pred = await _pick_label_predicate_for_type(shapes_service, type_iri)
    ns = settings.base_namespace
    cmd = ObjectCreateCommand(
        command="object.create",
        params=ObjectCreateParams(
            type=type_iri,
            properties={label_pred: title},
        ),
    )
    operation = await dispatch(
        cmd,
        ns,
        client=client,
        shapes_service=shapes_service,
    )
    minted_iri = operation.affected_iris[0] if operation.affected_iris else ""
    event_store = EventStore(client)
    user_iri = URIRef(f"urn:sempkm:user:{user.id}")
    event_result = await event_store.commit(
        [operation],
        performed_by=user_iri,
        performed_by_role=user.role,
    )
    label_service.invalidate(event_result.affected_iris)
    await validation_queue.enqueue(
        event_iri=str(event_result.event_iri),
        timestamp=event_result.timestamp,
    )

    resolved = await label_service.resolve_batch([type_iri])
    type_label = _humanize_type_label(type_iri, resolved.get(type_iri))

    return JSONResponse(
        content={
            "status": "ok",
            "iri": minted_iri,
            "title": title,
            "typeIri": type_iri,
            "typeLabel": type_label,
            "event_iri": str(event_result.event_iri),
        },
        status_code=200,
    )


# ---------------------------------------------------------------------------
# 3. GET /browser/quick-capture — Quick Capture modal partial
# ---------------------------------------------------------------------------


@quickwins_router.get("/quick-capture", response_class=HTMLResponse)
async def quick_capture_modal(
    request: Request,
    user: User = Depends(get_current_user),
    shapes_service: ShapesService = Depends(get_shapes_service),
    icon_svc: IconService = Depends(get_icon_service),
) -> HTMLResponse:
    """Return the Quick Capture dialog partial with available Mental Model types."""
    templates = request.app.state.templates
    hidden_types = get_hidden_types()

    types: list[dict[str, Any]] = []
    try:
        raw_types = await shapes_service.get_types(exclude_iris=hidden_types)
        for t in raw_types:
            t_iri = t.get("iri", "")
            if not t_iri:
                continue
            icon_meta = icon_svc.get_type_icon(t_iri, context="tree")
            types.append(
                {
                    "iri": t_iri,
                    "label": _humanize_type_label(t_iri, t.get("label")),
                    "icon": icon_meta.get("icon", FALLBACK_ICON),
                    "color": icon_meta.get("color", FALLBACK_COLOR),
                }
            )
    except Exception:
        logger.warning("Failed to load types for Quick Capture modal", exc_info=True)

    default_type = _pick_default_note_type(types)
    default_type_iri = default_type["iri"] if default_type else ""

    context = {
        "request": request,
        "user": user,
        "types": types,
        "default_type_iri": default_type_iri,
    }
    return templates.TemplateResponse(
        request,
        "browser/partials/quick_capture_modal.html",
        context,
    )
