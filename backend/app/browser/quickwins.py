"""PKM Quick Wins sub-router — Object Suggest API, Workspace Home, Quick Capture.

Provides:
- ``GET /api/objects/suggest?q=<query>&limit=10`` — fast authenticated JSON
  object autocomplete for ``[[wikilink]]`` suggestions, degrading cleanly to
  recent objects when ``q`` is empty.
- ``GET /browser/home`` — authenticated HTML partial for the actionable
  Workspace Home surface (Quick Actions, Recent Objects, Starred Favorites,
  Saved Spatial Canvases, and Onboarding card when the graph is small).
- ``GET /browser/quick-capture`` — authenticated HTML partial rendering the
  native ``<dialog class="sempkm-dialog sempkm-quick-capture">`` modal with
  available Mental Model types from ``ShapesService``.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.canvas.service import CanvasService
from app.db.session import get_db_session
from app.dependencies import (
    get_label_service,
    get_shapes_service,
    get_triplestore_client,
)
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

from ._helpers import _format_date, get_hidden_types, get_icon_service

logger = logging.getLogger(__name__)

RDFS_RESOURCE = "http://www.w3.org/2000/01/rdf-schema#Resource"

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


def _build_recent_objects_sparql(limit: int, hidden_types: set[str]) -> str:
    """Build SPARQL query returning recent objects ordered by modified/created DESC."""
    fetch_limit = max(limit * 3, 24)
    hidden_filters = _hidden_type_filter_clause("?typeIri", hidden_types)
    return f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX dcterms: <http://purl.org/dc/terms/>

SELECT ?iri ?typeIri ?sortDate WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    ?iri rdf:type ?typeIri .
    FILTER(?typeIri != <{RDFS_RESOURCE}>)
    {hidden_filters}
    OPTIONAL {{ ?iri dcterms:modified ?modified . }}
    OPTIONAL {{ ?iri dcterms:created ?created . }}
    BIND(COALESCE(STR(?modified), STR(?created), "") AS ?sortDate)
  }}
}}
ORDER BY DESC(?sortDate) ?iri
LIMIT {fetch_limit}"""


def _build_suggest_sparql(query: str, limit: int, hidden_types: set[str]) -> str:
    """Build SPARQL query matching object labels case-insensitively by prefix/contains."""
    escaped = sparql_escape_string(query)
    fetch_limit = max(limit * 4, 32)
    hidden_filters = _hidden_type_filter_clause("?typeIri", hidden_types)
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


async def _fetch_recent_entries(
    client: TriplestoreClient,
    label_service: LabelService,
    icon_svc: IconService,
    limit: int,
    hidden_types: set[str],
) -> list[dict[str, Any]]:
    """Fetch recent objects enriched with resolved title, type label, icon, and color."""
    sparql = _build_recent_objects_sparql(limit, hidden_types)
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
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    icon_svc: IconService = Depends(get_icon_service),
) -> JSONResponse:
    """Return fast object suggestions for ``[[wikilink]]`` autocomplete.

    When ``q`` is empty, degrades cleanly by returning recent objects.
    When ``q`` is non-empty, performs a case-insensitive SPARQL label match
    (plus optional LuceneSail full-text fallback if fewer than ``limit`` items
    match), ranked exact > prefix > word-boundary > contains.

    Returns JSON array of:
    ``[{ iri, title, typeIri, typeLabel, typeIcon, typeColor }]``.
    """
    hidden_types = get_hidden_types()
    query_text = q.strip()

    if not query_text:
        recent = await _fetch_recent_entries(
            client=client,
            label_service=label_service,
            icon_svc=icon_svc,
            limit=limit,
            hidden_types=hidden_types,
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

    sparql = _build_suggest_sparql(query_text, limit, hidden_types)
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
    }
    return templates.TemplateResponse(request, "browser/workspace_home.html", context)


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
