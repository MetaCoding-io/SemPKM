"""View router for data browsing views (table, cards, graph).

Provides endpoints for listing available view specs per type, rendering
table views with sortable columns, pagination, and text filtering,
and graph views with Cytoscape.js visualization.
Views render as htmx partials into the #editor-area of the workspace.

Uses ViewSpecService for loading view specs and executing SPARQL queries,
and LabelService for resolving column header and row labels.
"""

import json
import logging
import re
import uuid
from datetime import datetime
from urllib.parse import unquote, quote

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from jinja2.sandbox import SandboxedEnvironment
from pydantic import BaseModel
from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.dependencies import get_label_service, get_query_service, get_shapes_service, get_view_spec_service
from app.dependencies import get_triplestore_client, get_validation_queue, get_webhook_service
from app.services.icons import IconService
from app.services.labels import LabelService
from app.services.shapes import ShapesService
from app.sparql.query_service import QueryService
from app.browser._helpers import get_hidden_types, get_icon_service
from app.sparql.builder import safe_iri
from app.sparql.query_service import substitute_bindings
from app.views.registry import DEFAULT_CUSTOM_ELEMENT_TEMPLATE
from app.views.service import ViewSpec, ViewSpecService, apply_view_bindings, extract_scope_where_body, inject_values_binding
from app.triplestore.client import TriplestoreClient
from app.validation.queue import AsyncValidationQueue
from app.services.webhooks import WebhookService
from app.rdf.namespaces import CURRENT_GRAPH

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/browser/views", tags=["views"])

_RESEARCH_NS = "urn:sempkm:model:research:"
_ARGUMENT_LAYOUT = {"name": "argument", "label": "Claims / Evidence Hierarchy"}

_CAMEL_BOUNDARY_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_UPPER_ACRONYMS = frozenset(
    {"IRI", "URI", "URL", "ID", "UUID", "HTML", "RDF", "SPARQL", "API", "LLM", "PROV", "IR"}
)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?$")


async def _enrich_table_cells(
    request: Request,
    rows: list[dict],
    columns: list[str],
    label_service: LabelService,
    icon_svc: IconService | None = None,
) -> tuple[dict[str, str], dict[str, dict], dict[str, str]]:
    """Batch-resolve labels for all cell IRIs, type icons, and human-readable dates."""
    iris: list[str] = []
    seen_iris: set[str] = set()
    cell_dates: dict[str, str] = {}

    for row in rows:
        s_val = row.get("s")
        if isinstance(s_val, str) and s_val and s_val not in seen_iris:
            seen_iris.add(s_val)
            iris.append(s_val)
        for col in columns:
            val = row.get(col)
            if not isinstance(val, str) or not val:
                continue
            if val.startswith(("http://", "https://", "urn:")):
                if val not in seen_iris:
                    seen_iris.add(val)
                    iris.append(val)
            elif val not in cell_dates and _ISO_DATE_RE.match(val):
                try:
                    dt = datetime.fromisoformat(val)
                    cell_dates[val] = dt.strftime("%b %d, %Y")
                except ValueError:
                    pass

    labels = await label_service.resolve_batch(iris) if iris else {}

    type_icons: dict[str, dict] = {}
    resolved_icon_svc = icon_svc
    if resolved_icon_svc is None:
        try:
            resolved_icon_svc = get_icon_service(request)
        except Exception:
            resolved_icon_svc = None
    if resolved_icon_svc is not None:
        try:
            type_icons = resolved_icon_svc.get_icon_map("tree") or {}
        except Exception:
            type_icons = {}

    return labels, type_icons, cell_dates


def format_column_label(col: str) -> str:
    """Convert a SPARQL variable or camelCase property name into a Title Case header.

    Examples:
        agentStatus -> Agent Status
        autonomyLevel -> Autonomy Level
        shadowVerified -> Shadow Verified
        task_status -> Task Status
        irHash -> IR Hash
    """
    spaced = col.replace("_", " ").replace("-", " ")
    spaced = _CAMEL_BOUNDARY_RE.sub(" ", spaced)
    words = spaced.split()
    formatted: list[str] = []
    for word in words:
        upper = word.upper()
        if upper in _UPPER_ACRONYMS:
            formatted.append(upper)
        elif word.isupper() and len(word) > 1:
            formatted.append(word)
        else:
            formatted.append(word.capitalize())
    return " ".join(formatted)


def _apply_icon_colors(request: Request, result: dict) -> dict:
    """Align graph type_colors and node colors with Explorer icon colors.

    Falls back silently when app.state.icon_service is absent (e.g. unit test stubs).
    """
    app = getattr(request, "app", None)
    state = getattr(app, "state", None)
    icon_service = getattr(state, "icon_service", None)
    if icon_service is None:
        return result

    try:
        graph_map = icon_service.get_icon_map("graph") or {}
        tree_map = icon_service.get_icon_map("tree") or {}
    except Exception:
        return result

    color_lookup: dict[str, str] = {}
    for icon_map in (tree_map, graph_map):
        for type_iri, entry in icon_map.items():
            if not isinstance(entry, dict):
                continue
            color = entry.get("color")
            if isinstance(color, str) and color and not color.startswith("var("):
                color_lookup[type_iri] = color

    if not color_lookup:
        return result

    type_colors = dict(result.get("type_colors") or {})
    nodes = result.get("nodes") or []

    for type_iri in list(type_colors.keys()):
        if type_iri in color_lookup:
            type_colors[type_iri] = color_lookup[type_iri]

    for node in nodes:
        ntype = node.get("type")
        if ntype and ntype in color_lookup:
            color = color_lookup[ntype]
            type_colors[ntype] = color
            node["color"] = color

    result["type_colors"] = type_colors
    return result


def _has_research_context(
    *,
    type_iri: str | None = None,
    spec_iri: str | None = None,
    result: dict | None = None,
) -> bool:
    """Return True when research-model types, specs, nodes, or edges are in view."""
    if spec_iri and (spec_iri.startswith(_RESEARCH_NS) or "EvidenceMap" in spec_iri):
        return True
    if type_iri and type_iri.startswith(_RESEARCH_NS):
        return True
    if result:
        for node in result.get("nodes") or []:
            ntype = node.get("type") or ""
            if isinstance(ntype, str) and ntype.startswith(_RESEARCH_NS):
                return True
        for edge in result.get("edges") or []:
            pred = edge.get("predicate") or ""
            if isinstance(pred, str) and pred.startswith(_RESEARCH_NS):
                return True
    return False


def _embed_response(
    templates,
    request,
    fragment_template: str,
    context: dict,
    *,
    embed_kind: str = "",
    embed_title: str = "",
):
    """Render a fragment template inside embed_wrapper.html for embed mode.

    Renders the fragment to an HTML string, then wraps it in the minimal
    base_embed.html layout via embed_wrapper.html.
    """
    fragment_html = templates.env.get_template(fragment_template).render(context)
    resolved_kind = embed_kind
    if not resolved_kind:
        if "graph_3d_view" in fragment_template:
            resolved_kind = "graph-3d"
        elif "graph_view" in fragment_template:
            resolved_kind = "graph"
        elif "kanban_view" in fragment_template:
            resolved_kind = "kanban"
        elif "calendar_view" in fragment_template:
            resolved_kind = "calendar"
        elif "timeline_view" in fragment_template:
            resolved_kind = "timeline"
        elif "map_view" in fragment_template:
            resolved_kind = "map"
        elif "quadrant_view" in fragment_template:
            resolved_kind = "quadrant"
        elif "bmc_view" in fragment_template:
            resolved_kind = "bmc"
        elif "okr_view" in fragment_template:
            resolved_kind = "okr"
        elif "decision_matrix_view" in fragment_template:
            resolved_kind = "decision-matrix"
        elif "tree_view" in fragment_template:
            resolved_kind = "tree"
        elif "cards_view" in fragment_template:
            resolved_kind = "card"
        elif "table_view" in fragment_template:
            resolved_kind = "table"
        elif "dashboard" in fragment_template:
            resolved_kind = "dashboard"
    spec = context.get("spec")
    resolved_title = embed_title or (getattr(spec, "label", "") if spec else "")
    wrapper_context = {
        "request": request,
        "content": fragment_html,
        "embed_kind": resolved_kind,
        "embed_title": resolved_title,
    }
    response = templates.TemplateResponse(
        request, "browser/embed_wrapper.html", wrapper_context
    )
    response.headers["X-Embed-Mode"] = "1"
    return response


def _view_response(
    templates,
    request,
    fragment_template: str,
    context: dict,
    *,
    embed: int = 0,
    embed_kind: str = "",
    embed_title: str = "",
):
    """Return an embed-wrapped HTML response when embed=1, else the fragment partial."""
    if embed:
        return _embed_response(
            templates,
            request,
            fragment_template,
            context,
            embed_kind=embed_kind,
            embed_title=embed_title,
        )
    return templates.TemplateResponse(request, fragment_template, context)

def _group_specs_by_type(specs: list[ViewSpec], labels: dict[str, str]) -> list[dict]:
    grouped: dict[str, list[ViewSpec]] = {}
    for spec in specs:
        type_iri = spec.target_class or ""
        if type_iri not in grouped:
            grouped[type_iri] = []
        grouped[type_iri].append(spec)

    groups: list[dict] = []
    for type_iri, spec_list in grouped.items():
        label = labels.get(type_iri, type_iri or "Unknown Type")
        spec_list.sort(key=lambda s: s.label)
        groups.append({
            "type_iri": type_iri,
            "type_label": label,
            "specs": spec_list,
        })

    groups.sort(key=lambda g: g["type_label"])
    return groups


def _validate_opt_iri(raw: str) -> str:
    """Validate an optional IRI query parameter via safe_iri(), returning '' if empty."""
    val = raw.strip() if isinstance(raw, str) else ""
    if not val:
        return ""
    safe_iri(val)
    return val


def _combine_scope_with_lens(
    scope_filter_text: str | None,
    lens_iri: str,
    subject_var: str = "?s",
) -> str | None:
    """Combine an optional scope_filter WHERE body with dcterms:isPartOf* lens scoping."""
    if not lens_iri:
        return scope_filter_text
    lens_clause = f"{subject_var} <http://purl.org/dc/terms/isPartOf>* {safe_iri(lens_iri)} ."
    if scope_filter_text:
        return f"{scope_filter_text}\n  {lens_clause}"
    return lens_clause


def _build_pag_extra(
    *,
    type_iri: str = "",
    scope_query: str = "",
    focus: str = "",
    lens: str = "",
    context_iri: str = "",
    context_var: str = "",
) -> str:
    """Build &-prefixed query string fragment for pagination & sort links."""
    parts: list[str] = []
    if type_iri:
        parts.append(f"&type={quote(type_iri, safe='')}")
    if scope_query:
        parts.append(f"&scope_query={quote(scope_query, safe='')}")
    if focus:
        parts.append(f"&focus={quote(focus, safe='')}")
    if lens:
        parts.append(f"&lens={quote(lens, safe='')}")
    if context_iri:
        parts.append(f"&context_iri={quote(context_iri, safe='')}")
    if context_var:
        parts.append(f"&context_var={quote(context_var, safe='')}")
    return "".join(parts)


def _append_url_params(base_url: str, **params: str) -> str:
    """Append non-empty query parameters to a URL."""
    qs = "&".join(f"{k}={quote(v, safe='')}" for k, v in params.items() if v)
    if not qs:
        return base_url
    sep = "&" if "?" in base_url else "?"
    return f"{base_url}{sep}{qs}"


def _humanize_model_id(model_id: str) -> str:
    """Format a model_id slug (e.g. 'basic-pkm', 'crm', 'ppv') for display."""
    if not model_id:
        return "Other"
    special = {
        "basic-pkm": "Basic PKM",
        "crm": "CRM",
        "ppv": "PPV",
        "zettelkasten": "Zettelkasten",
        "research": "Research",
        "business-planning": "Business Planning",
        "agents": "Semantic Agents",
    }
    key = model_id.strip().lower()
    if key in special:
        return special[key]
    return " ".join(part.upper() if len(part) <= 3 else part.capitalize() for part in model_id.replace("_", "-").split("-") if part)


@router.get("/available")
async def available_views(
    include_generic: int = Query(default=0),
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
    query_service: QueryService = Depends(get_query_service),
):
    """Return available view specs as JSON for the command palette and embed pickers.

    When ``include_generic=1`` is passed (used by the Spatial Canvas Embed Picker
    and Dashboard Builder), returns three clean sections without doing slow
    per-type Cartesian SPARQL enumeration:
      1. ``saved`` — user's Custom / Saved views
      2. ``generic`` — the 9 built-in Generic views (Table, Cards, Graph, 3D Graph,
         Map, Calendar, Timeline, Kanban, Tree)
      3. ``model`` — installed Mental Model ViewSpecs (tagged with ``source_model``
         and ``source_model_label`` for grouped collapsible display)
    """
    specs = await view_spec_service.get_all_view_specs()
    model_payload = [
        {
            "spec_iri": spec.spec_iri,
            "label": spec.label,
            "renderer_type": spec.renderer_type,
            "target_class": spec.target_class,
            "source": "model",
            "source_model": spec.source_model or "",
            "source_model_label": _humanize_model_id(spec.source_model or ""),
            "embed_url": (
                f"/browser/views/generic/{quote(spec.renderer_type, safe='')}?embed=1"
                if not spec.target_class
                else f"/browser/views/{quote(spec.renderer_type, safe='')}/{quote(spec.spec_iri, safe='')}?embed=1"
            ),
        }
        for spec in specs
    ]
    if not include_generic:
        return JSONResponse(content=model_payload)

    payload: list[dict] = []

    # 1. User's Custom / Saved Views (e.g. custom filtered Map, Calendar, Table)
    try:
        promoted_views = await query_service.list_promoted_views(user.id)
    except Exception:
        logger.debug("available_views: failed to list promoted views", exc_info=True)
        promoted_views = []

    for pv in promoted_views:
        r_type = pv.renderer_type or "table"
        if pv.query_id and pv.query_text:
            embed_id = f"urn:sempkm:user-view:{pv.id}"
            embed_url = f"/browser/views/{quote(r_type, safe='')}/{quote(embed_id, safe='')}?embed=1"
        else:
            embed_id = str(pv.id)
            embed_url = f"/browser/views/generic/{quote(r_type, safe='')}?embed=1"
            if pv.type_filter:
                embed_url += f"&type={quote(pv.type_filter, safe='')}"
            if pv.scope_query_id:
                embed_url += f"&scope_query={quote(str(pv.scope_query_id), safe='')}"
        payload.append({
            "spec_iri": embed_id,
            "label": pv.display_label,
            "renderer_type": r_type,
            "target_class": pv.type_filter or "",
            "source": "saved",
            "embed_url": embed_url,
        })

    # 2. Generic Views (fast static list; schema-driven renderers auto-select their
    # best compatible type on embed and expose a Type filter dropdown inline).
    generic_entries = [
        ("table", "Table View"),
        ("card", "Cards View"),
        ("graph", "Graph View"),
        ("graph-3d", "3D Graph View"),
        ("map", "Map View"),
        ("calendar", "Calendar View"),
        ("timeline", "Timeline View"),
        ("kanban", "Kanban View"),
        ("tree", "Tree View"),
    ]
    for r_type, r_label in generic_entries:
        payload.append({
            "spec_iri": f"generic:{r_type}",
            "label": r_label,
            "renderer_type": r_type,
            "target_class": "",
            "source": "generic",
            "embed_url": f"/browser/views/generic/{r_type}?embed=1",
        })

    # 3. Installed Mental Model ViewSpecs (grouped by model in the UI)
    payload.extend(model_payload)
    return JSONResponse(content=payload)


@router.get("/compatible-types")
async def compatible_types(
    renderer: str = Query(default="table"),
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
):
    """Return types compatible with a given renderer as JSON.

    For renderers that require specific SHACL constraints (kanban needs
    status field, calendar/timeline need date fields, map needs geo pair),
    only matching types are returned. All other renderers return all types.
    """
    types = await view_spec_service.get_compatible_types(
        renderer=renderer,
        exclude_iris=get_hidden_types(),
    )
    return JSONResponse(content={"types": types})


class SaveViewRequest(BaseModel):
    name: str
    renderer_type: str
    type_filter: str = ""
    scope_query_id: str = ""


@router.post("/save")
async def save_view(
    body: SaveViewRequest,
    user: User = Depends(get_current_user),
    query_service: QueryService = Depends(get_query_service),
):
    """Save the current generic view configuration as a promoted view.

    Creates a PromotedView without requiring an existing saved query.
    """
    try:
        result = await query_service.save_promoted_view(
            user_id=user.id,
            display_label=body.name,
            renderer_type=body.renderer_type,
            type_filter=body.type_filter,
            scope_query_id=body.scope_query_id,
        )
    except ValueError as exc:
        return JSONResponse(content={"error": str(exc)}, status_code=400)

    return JSONResponse(content={
        "id": result.id,
        "label": result.display_label,
        "renderer": result.renderer_type,
    })


@router.delete("/saved/{view_id}")
async def delete_saved_view(
    view_id: str,
    user: User = Depends(get_current_user),
    query_service: QueryService = Depends(get_query_service),
):
    """Delete a saved promoted view by its view ID."""
    try:
        view_uuid = uuid.UUID(view_id)
    except ValueError:
        return JSONResponse(content={"error": "Invalid view ID"}, status_code=400)

    await query_service.delete_promoted_view(view_uuid, user.id)
    return JSONResponse(content={"ok": True})


@router.get("/saved-queries/explorer")
async def saved_queries_explorer(
    request: Request,
    user: User = Depends(get_current_user),
    query_service: QueryService = Depends(get_query_service),
):
    """Render saved queries list for the explorer sidebar.

    Returns an HTML partial with all user and model queries as clickable,
    draggable tree-leaf entries for the QUERIES explorer section.
    """
    templates = request.app.state.templates
    try:
        queries = await query_service.list_all_queries(user.id)
    except Exception:
        logger.exception("saved_queries_explorer: failed to load queries")
        queries = []
    model_queries = [q for q in queries if q.source == "model"]
    user_queries = [q for q in queries if q.source != "model"]
    return templates.TemplateResponse(
        request,
        "browser/saved_queries_explorer.html",
        {
            "request": request,
            "queries": queries,
            "model_queries": model_queries,
            "user_queries": user_queries,
        },
    )


@router.get("/explorer")
async def views_explorer(
    request: Request,
    user: User = Depends(get_current_user),
):
    """Render the views explorer tree with flat generic entries + Saved Views folder.

    The template is static — Spatial Canvas, Ontology Viewer, Table/Cards/Graph
    generic views, and a Saved Views folder that lazy-loads via htmx from
    /browser/my-views.
    """
    templates = request.app.state.templates
    return templates.TemplateResponse(
        request, "browser/views_explorer.html", {"request": request}
    )


@router.get("/menu")
async def views_menu(
    request: Request,
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
    label_service: LabelService = Depends(get_label_service),
):
    """Render a full view menu listing all views across types."""
    templates = request.app.state.templates
    specs = await view_spec_service.get_all_view_specs()

    type_iris = {spec.target_class for spec in specs if spec.target_class}
    labels = await label_service.resolve_batch(list(type_iris)) if type_iris else {}
    groups = _group_specs_by_type(specs, labels) if specs else []

    context = {
        "request": request,
        "groups": groups,
    }
    return templates.TemplateResponse(
        request, "browser/views_menu.html", context
    )


_VALID_RENDERERS = {"table", "card", "graph", "graph-3d", "kanban", "calendar", "map", "timeline", "quadrant", "bmc", "okr", "decision-matrix", "tree"}


@router.get("/generic/{renderer}")
async def generic_view(
    request: Request,
    renderer: str,
    type: str = Query(default=""),
    scope_query: str = Query(default=""),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    sort: str = Query(default=""),
    dir: str = Query(default="asc"),
    filter: str = Query(default=""),
    group_by: str = Query(default=""),
    section: str = Query(default=""),
    selected: str = Query(default=""),
    density: str = Query(default="title"),
    embed: int = Query(default=0),
    focus: str = Query(default=""),
    lens: str = Query(default=""),
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
    label_service: LabelService = Depends(get_label_service),
    shapes_service: ShapesService = Depends(get_shapes_service),
    query_service: QueryService = Depends(get_query_service),
    icon_svc: IconService = Depends(get_icon_service),
):
    """Render a generic view using SHACL-driven dynamic queries.

    Builds SPARQL dynamically from SHACL metadata (via build_dynamic_query),
    creating a transient ViewSpec for execution. Supports table, card, and
    graph renderers. When ``type`` is specified, columns are derived from
    SHACL properties for that type.

    Args:
        renderer: One of 'table', 'card', 'graph'.
        type: Optional RDF type IRI to filter and derive columns from.
    """
    if renderer not in _VALID_RENDERERS:
        logger.info("generic_view: invalid renderer '%s'", renderer)
        return HTMLResponse(
            content='<div class="editor-empty"><p>Invalid renderer type. Use table, card, or graph.</p></div>',
            status_code=404,
        )

    templates = request.app.state.templates
    type_iri = type if type else None

    # Validate type, focus, and lens IRIs early to reject injection payloads with 400
    if type_iri:
        try:
            safe_iri(type_iri)
        except ValueError:
            logger.warning("generic_view: rejected invalid type IRI: %s", type_iri)
            return HTMLResponse(
                content='<div class="editor-empty"><p>Invalid type IRI</p></div>',
                status_code=400,
            )

    try:
        focus_iri = _validate_opt_iri(focus)
        lens_iri = _validate_opt_iri(lens)
    except ValueError:
        logger.warning("generic_view: rejected invalid focus/lens IRI")
        return HTMLResponse(
            content='<div class="editor-empty"><p>Invalid focus or lens IRI</p></div>',
            status_code=400,
        )

    # Resolve scope_query (user UUID or model query slug) to a WHERE body filter
    scope_filter_text: str | None = None
    if scope_query:
        try:
            saved = await query_service.resolve_query(scope_query, user.id)
            if saved:
                q_text = saved.query_text
                bindings: dict[str, str] = {}
                if focus_iri:
                    bindings["focus"] = focus_iri
                if lens_iri:
                    bindings["lens"] = lens_iri
                if bindings:
                    try:
                        q_text = substitute_bindings(q_text, bindings)
                    except ValueError:
                        pass
                scope_filter_text = extract_scope_where_body(q_text)
                if not scope_filter_text:
                    logger.warning("generic_view: scope_query=%s WHERE body extraction failed", scope_query)
            else:
                logger.warning("generic_view: scope_query=%s not found — rendering unfiltered", scope_query)
        except Exception:
            logger.warning("generic_view: failed resolving scope_query=%s — rendering unfiltered", scope_query, exc_info=True)

    scope_filter_text = _combine_scope_with_lens(scope_filter_text, lens_iri)

    # Fetch saved queries for the scope dropdown
    user_saved_queries = await query_service.list_user_queries(user.id)
    model_saved_queries = await query_service.list_model_queries()

    # Build dynamic query from SHACL metadata
    sparql_query, columns = await view_spec_service.build_dynamic_query(
        type_iri, renderer, scope_filter=scope_filter_text,
    )

    # Create transient ViewSpec
    spec = ViewSpec(
        spec_iri=f"urn:sempkm:view:generic-{renderer}",
        label=f"All Objects" if not type_iri else f"Objects",
        target_class=type_iri or "",
        renderer_type=renderer,
        sparql_query=sparql_query,
        columns=columns if columns else view_spec_service._DEFAULT_COLUMNS.copy(),
        source_model="system",
    )

    # Build pagination base URL for this generic view
    pagination_base_url = f"/browser/views/generic/{renderer}"

    # pag_extra carries type, scope_query, focus, and lens via & separator
    pag_extra = _build_pag_extra(
        type_iri=type_iri or "",
        scope_query=scope_query,
        focus=focus_iri,
        lens=lens_iri,
    )

    # Resolve type label if type is specified
    type_label = "All Objects"
    if type_iri:
        type_labels = await label_service.resolve_batch([type_iri])
        type_label = type_labels.get(type_iri, type_iri)

    encoded_spec_iri = quote(spec.spec_iri, safe="")

    # Fetch types compatible with this renderer (filtered by SHACL constraints)
    types_list = await view_spec_service.get_compatible_types(
        renderer=renderer,
        exclude_iris=get_hidden_types(),
    )

    # In embed mode, if a schema-driven renderer (map, kanban, timeline, etc.) is opened
    # without an explicit ?type= (for example when dragged from the Explorer sidebar),
    # auto-select the best compatible type so the embedded view renders immediately.
    if embed and not type_iri and types_list and renderer in (
        "map", "kanban", "timeline", "quadrant", "bmc", "okr", "decision-matrix"
    ):
        preferred_order = {
            "timeline": ("Event", "Milestone", "Project", "Task"),
            "kanban": ("Task", "Project", "Deal"),
            "map": ("Event",),
        }.get(renderer, ())
        chosen = types_list[0]
        if preferred_order:
            for pref_name in preferred_order:
                match = next(
                    (
                        t for t in types_list
                        if (t.get("label") or "").lower() == pref_name.lower()
                        or (t.get("iri") or "").endswith(f":{pref_name}")
                        or (t.get("iri") or "").endswith(f"/{pref_name}")
                    ),
                    None,
                )
                if match is not None:
                    chosen = match
                    break
        type_iri = chosen.get("iri") or None
        if type_iri:
            spec.target_class = type_iri
            type_label = chosen.get("label") or type_iri
            spec.label = type_label
            pag_extra = _build_pag_extra(
                type_iri=type_iri,
                scope_query=scope_query,
                focus=focus_iri,
                lens=lens_iri,
            )

    # Get model-declared view specs for the active type (for variant dropdown)
    model_view_specs = await view_spec_service.get_view_specs_for_type(type_iri) if type_iri else []

    logger.info("generic_view: renderer=%s type=%s scope_query=%s", renderer, type_iri or "(all)", scope_query or "(none)")

    if renderer == "table":
        effective_sort = sort if sort else ""
        result = await view_spec_service.execute_table_query(
            spec=spec,
            page=page,
            page_size=page_size,
            sort_col=effective_sort,
            sort_dir=dir,
            filter_text=filter,
        )

        # Resolve labels for row IRIs, type IRIs, and format ISO dates
        labels, type_icons, cell_dates = await _enrich_table_cells(
            request, result["rows"], result["columns"], label_service, icon_svc=icon_svc
        )

        # Column headers
        column_labels: dict[str, str] = {}
        for col in result["columns"]:
            column_labels[col] = format_column_label(col)

        context = {
            "request": request,
            "spec": spec,
            "spec_iri_encoded": encoded_spec_iri,
            "rows": result["rows"],
            "columns": result["columns"],
            "column_labels": column_labels,
            "total": result["total"],
            "page": result["page"],
            "page_size": result["page_size"],
            "total_pages": result["total_pages"],
            "sort_col": effective_sort,
            "sort_dir": dir,
            "current_filter": filter,
            "labels": labels,
            "type_icons": type_icons,
            "cell_dates": cell_dates,
            "model_view_specs": model_view_specs,
            "type_label": type_label,
            "type_iri": spec.target_class,
            "view_type": "table",
            "source_model": "system",
            "dashboard_mode": 0,
            "is_generic": True,
            "pagination_base_url": pagination_base_url,
            "pag_extra": pag_extra,
            "selected_type": type_iri or "",
            "types": types_list,
            "renderer": renderer,
            "scope_query": scope_query,
            "user_saved_queries": user_saved_queries,
            "model_saved_queries": model_saved_queries,
        }
        if embed:
            return _embed_response(templates, request, "browser/table_view.html", context)
        return templates.TemplateResponse(request, "browser/table_view.html", context)

    elif renderer == "card":
        effective_group_by = group_by if group_by else None

        result = await view_spec_service.execute_cards_query(
            spec=spec,
            page=page,
            page_size=page_size if page_size != 25 else 12,
            filter_text=filter,
            group_by=effective_group_by,
        )
        for c in result["cards"]:
            t_iri = c.get("type_iri", "")
            c["type_icon"] = icon_svc.get_type_icon(t_iri, context="tab") if t_iri else None

        context = {
            "request": request,
            "spec": spec,
            "spec_iri_encoded": encoded_spec_iri,
            "cards": result["cards"],
            "total": result["total"],
            "page": result["page"],
            "page_size": result["page_size"],
            "total_pages": result["total_pages"],
            "groups": result["groups"],
            "group_by": effective_group_by or "",
            "columns": result["columns"],
            "current_filter": filter,
            "sort_col": "",
            "sort_dir": "asc",
            "model_view_specs": model_view_specs,
            "type_label": type_label,
            "type_iri": spec.target_class,
            "view_type": "card",
            "source_model": "system",
            "dashboard_mode": 0,
            "is_generic": True,
            "pagination_base_url": pagination_base_url,
            "pag_extra": pag_extra,
            "selected_type": type_iri or "",
            "types": types_list,
            "renderer": renderer,
            "scope_query": scope_query,
            "user_saved_queries": user_saved_queries,
            "model_saved_queries": model_saved_queries,
        }
        if embed:
            return _embed_response(templates, request, "browser/cards_view.html", context)
        return templates.TemplateResponse(request, "browser/cards_view.html", context)

    elif renderer == "graph":
        # For graph: execute and render graph container
        result = _apply_icon_colors(
            request, await view_spec_service.execute_graph_query(spec, focus_iri=focus_iri or None),
        )

        # Build the data URL for the generic graph endpoint
        graph_data_url = _append_url_params(
            "/browser/views/generic/graph/data",
            type=type_iri or "",
            scope_query=scope_query,
            focus=focus_iri,
            lens=lens_iri,
        )

        is_research = _has_research_context(
            type_iri=type_iri, spec_iri=spec.spec_iri, result=result,
        )
        available_layouts = [
            {"name": "fcose", "label": "Force-Directed"},
            {"name": "dagre", "label": "Hierarchical"},
            {"name": "concentric", "label": "Radial"},
            {"name": "isometric", "label": "Isometric 2.5D"},
        ]
        if is_research:
            available_layouts.append(dict(_ARGUMENT_LAYOUT))

        context = {
            "request": request,
            "spec": spec,
            "spec_iri": spec.spec_iri,
            "spec_iri_encoded": encoded_spec_iri,
            "model_view_specs": model_view_specs,
            "type_label": type_label,
            "type_iri": spec.target_class,
            "available_layouts": available_layouts,
            "has_model_layouts": False,
            "default_layout": "argument" if is_research else "fcose",
            "type_colors": result.get("type_colors", {}),
            "sort_col": "",
            "sort_dir": "asc",
            "current_filter": filter,
            "is_generic": True,
            "pagination_base_url": pagination_base_url,
            "pag_extra": pag_extra,
            "selected_type": type_iri or "",
            "graph_data_url": graph_data_url,
            "types": types_list,
            "renderer": renderer,
            "scope_query": scope_query,
            "user_saved_queries": user_saved_queries,
            "model_saved_queries": model_saved_queries,
        }
        if embed:
            return _embed_response(templates, request, "browser/graph_view.html", context)
        return templates.TemplateResponse(request, "browser/graph_view.html", context)

    elif renderer == "graph-3d":
        # For 3D graph: execute the same CONSTRUCT query, hand off to WebGL template
        result = await view_spec_service.execute_graph_query(spec, focus_iri=focus_iri or None)

        graph_data_url = _append_url_params(
            "/browser/views/generic/graph-3d/data",
            type=type_iri or "",
            scope_query=scope_query,
            focus=focus_iri,
            lens=lens_iri,
        )

        context = {
            "request": request,
            "spec": spec,
            "spec_iri": spec.spec_iri,
            "spec_iri_encoded": encoded_spec_iri,
            "model_view_specs": model_view_specs,
            "type_label": type_label,
            "type_iri": spec.target_class,
            "available_layouts": [
                {"name": "d3-force-3d", "label": "Force-Directed 3D"},
                {"name": "ngraph", "label": "ngraph 3D"},
            ],
            "type_colors": result.get("type_colors", {}),
            "sort_col": "",
            "sort_dir": "asc",
            "current_filter": filter,
            "is_generic": True,
            "pagination_base_url": pagination_base_url,
            "pag_extra": pag_extra,
            "selected_type": type_iri or "",
            "graph_data_url": graph_data_url,
            "types": types_list,
            "renderer": renderer,
            "scope_query": scope_query,
            "user_saved_queries": user_saved_queries,
            "model_saved_queries": model_saved_queries,
        }
        if embed:
            return _embed_response(templates, request, "browser/graph_3d_view.html", context)
        return templates.TemplateResponse(request, "browser/graph_3d_view.html", context)

    elif renderer == "calendar":
        if not type_iri:
            # No type selected → use merged mode (Events + Tasks combined)
            logger.info("generic_view: renderer=calendar no type → merged mode")

            calendar_data_url = _append_url_params(
                "/browser/views/generic/calendar/data?merged=true",
                scope_query=scope_query,
                focus=focus_iri,
                lens=lens_iri,
            )

            context = {
                "request": request,
                "date_fields": {"merged": True},  # truthy so template renders calendar
                "calendar_data_url": calendar_data_url,
                "type_label": type_label,
                "type_iri": "",
                "selected_type": "",
                "types": types_list,
                "model_view_specs": model_view_specs,
                "scope_query": scope_query,
                "user_saved_queries": user_saved_queries,
                "model_saved_queries": model_saved_queries,
                "is_generic": True,
                "renderer": "calendar",
                "pagination_base_url": pagination_base_url,
                "pag_extra": pag_extra,
                "spec": spec,
            }
            if embed:
                return _embed_response(templates, request, "browser/calendar_view.html", context)
            return templates.TemplateResponse(request, "browser/calendar_view.html", context)

        start_field, end_field = await view_spec_service._detect_date_fields(type_iri)

        if start_field is None:
            logger.warning("generic_view: renderer=calendar type=%s has no date properties", type_iri)
            return _view_response(
                templates,
                request,
                "browser/calendar_view.html",
                {
                    "request": request,
                    "error_message": "This type has no date properties for Calendar display",
                    "events": [],
                    "date_fields": None,
                    "type_label": type_label,
                    "type_iri": spec.target_class,
                    "selected_type": type_iri or "",
                    "types": types_list,
                    "model_view_specs": model_view_specs,
                    "scope_query": scope_query,
                    "user_saved_queries": user_saved_queries,
                    "model_saved_queries": model_saved_queries,
                    "is_generic": True,
                    "renderer": "calendar",
                    "pagination_base_url": pagination_base_url,
                    "pag_extra": pag_extra,
                    "spec": spec,
                },
                embed=embed,
            )

        logger.info(
            "generic_view: renderer=calendar type=%s scope_query=%s start=%s end=%s",
            type_iri, scope_query or "(none)", start_field.path,
            end_field.path if end_field else "(none)",
        )

        # Build the data URL for the calendar JSON endpoint
        calendar_data_url = _append_url_params(
            "/browser/views/generic/calendar/data",
            type=type_iri or "",
            scope_query=scope_query,
            focus=focus_iri,
            lens=lens_iri,
        )

        context = {
            "request": request,
            "date_fields": {
                "start": {"path": start_field.path, "name": start_field.name},
                "end": {"path": end_field.path, "name": end_field.name} if end_field else None,
            },
            "calendar_data_url": calendar_data_url,
            "type_label": type_label,
            "type_iri": spec.target_class,
            "selected_type": type_iri or "",
            "types": types_list,
            "model_view_specs": model_view_specs,
            "scope_query": scope_query,
            "user_saved_queries": user_saved_queries,
            "model_saved_queries": model_saved_queries,
            "is_generic": True,
            "renderer": "calendar",
            "pagination_base_url": pagination_base_url,
            "pag_extra": pag_extra,
            "spec": spec,
        }
        if embed:
            return _embed_response(templates, request, "browser/calendar_view.html", context)
        return templates.TemplateResponse(request, "browser/calendar_view.html", context)

    elif renderer == "map":
        if not type_iri:
            logger.info("generic_view: renderer=map but no type selected")
            return _view_response(
                templates,
                request,
                "browser/map_view.html",
                {
                    "request": request,
                    "error_message": "Select a type to use Map View",
                    "markers": [],
                    "geo_fields": None,
                    "type_label": type_label,
                    "type_iri": "",
                    "selected_type": "",
                    "types": types_list,
                    "model_view_specs": model_view_specs,
                    "scope_query": scope_query,
                    "user_saved_queries": user_saved_queries,
                    "model_saved_queries": model_saved_queries,
                    "is_generic": True,
                    "renderer": "map",
                    "pagination_base_url": pagination_base_url,
                    "pag_extra": pag_extra,
                    "spec": spec,
                },
                embed=embed,
            )

        lat_field, lng_field = await view_spec_service._detect_geo_fields(type_iri)

        if lat_field is None:
            logger.warning("generic_view: renderer=map type=%s has no geo properties", type_iri)
            return _view_response(
                templates,
                request,
                "browser/map_view.html",
                {
                    "request": request,
                    "error_message": "This type has no geographic coordinate properties for Map display",
                    "markers": [],
                    "geo_fields": None,
                    "type_label": type_label,
                    "type_iri": spec.target_class,
                    "selected_type": type_iri or "",
                    "types": types_list,
                    "model_view_specs": model_view_specs,
                    "scope_query": scope_query,
                    "user_saved_queries": user_saved_queries,
                    "model_saved_queries": model_saved_queries,
                    "is_generic": True,
                    "renderer": "map",
                    "pagination_base_url": pagination_base_url,
                    "pag_extra": pag_extra,
                    "spec": spec,
                },
                embed=embed,
            )

        logger.info(
            "generic_view: renderer=map type=%s scope_query=%s lat=%s lng=%s",
            type_iri, scope_query or "(none)", lat_field.path, lng_field.path,
        )

        # Build the data URL for the map JSON endpoint
        map_data_url = _append_url_params(
            "/browser/views/generic/map/data",
            type=type_iri or "",
            scope_query=scope_query,
            focus=focus_iri,
            lens=lens_iri,
        )

        context = {
            "request": request,
            "geo_fields": {
                "lat": {"path": lat_field.path, "name": lat_field.name},
                "lng": {"path": lng_field.path, "name": lng_field.name},
            },
            "map_data_url": map_data_url,
            "type_label": type_label,
            "type_iri": spec.target_class,
            "selected_type": type_iri or "",
            "types": types_list,
            "model_view_specs": model_view_specs,
            "scope_query": scope_query,
            "user_saved_queries": user_saved_queries,
            "model_saved_queries": model_saved_queries,
            "is_generic": True,
            "renderer": "map",
            "pagination_base_url": pagination_base_url,
            "pag_extra": pag_extra,
            "spec": spec,
        }
        if embed:
            return _embed_response(templates, request, "browser/map_view.html", context)
        return templates.TemplateResponse(request, "browser/map_view.html", context)

    elif renderer == "timeline":
        if not type_iri:
            logger.info("generic_view: renderer=timeline but no type selected")
            return _view_response(
                templates,
                request,
                "browser/timeline_view.html",
                {
                    "request": request,
                    "error_message": "Select a type to use Timeline View",
                    "tasks": [],
                    "date_fields": None,
                    "type_label": type_label,
                    "type_iri": "",
                    "selected_type": "",
                    "types": types_list,
                    "model_view_specs": model_view_specs,
                    "scope_query": scope_query,
                    "user_saved_queries": user_saved_queries,
                    "model_saved_queries": model_saved_queries,
                    "is_generic": True,
                    "renderer": "timeline",
                    "pagination_base_url": pagination_base_url,
                    "pag_extra": pag_extra,
                    "spec": spec,
                },
                embed=embed,
            )

        start_field, end_field = await view_spec_service._detect_date_fields(type_iri, due_as_end=True)

        if start_field is None:
            logger.warning("generic_view: renderer=timeline type=%s has no date properties", type_iri)
            return _view_response(
                templates,
                request,
                "browser/timeline_view.html",
                {
                    "request": request,
                    "error_message": "This type has no date properties for Timeline display",
                    "tasks": [],
                    "date_fields": None,
                    "type_label": type_label,
                    "type_iri": spec.target_class,
                    "selected_type": type_iri or "",
                    "types": types_list,
                    "model_view_specs": model_view_specs,
                    "scope_query": scope_query,
                    "user_saved_queries": user_saved_queries,
                    "model_saved_queries": model_saved_queries,
                    "is_generic": True,
                    "renderer": "timeline",
                    "pagination_base_url": pagination_base_url,
                    "pag_extra": pag_extra,
                    "spec": spec,
                },
                embed=embed,
            )

        logger.info(
            "generic_view: renderer=timeline type=%s scope_query=%s start=%s end=%s",
            type_iri, scope_query or "(none)", start_field.path,
            end_field.path if end_field else "(none)",
        )

        # Build the data URL for the timeline JSON endpoint
        timeline_data_url = _append_url_params(
            "/browser/views/generic/timeline/data",
            type=type_iri or "",
            scope_query=scope_query,
            focus=focus_iri,
            lens=lens_iri,
        )

        context = {
            "request": request,
            "date_fields": {
                "start": {"path": start_field.path, "name": start_field.name},
                "end": {"path": end_field.path, "name": end_field.name} if end_field else None,
            },
            "timeline_data_url": timeline_data_url,
            "type_label": type_label,
            "type_iri": spec.target_class,
            "selected_type": type_iri or "",
            "types": types_list,
            "model_view_specs": model_view_specs,
            "scope_query": scope_query,
            "user_saved_queries": user_saved_queries,
            "model_saved_queries": model_saved_queries,
            "is_generic": True,
            "renderer": "timeline",
            "pagination_base_url": pagination_base_url,
            "pag_extra": pag_extra,
            "spec": spec,
        }
        if embed:
            return _embed_response(templates, request, "browser/timeline_view.html", context)
        return templates.TemplateResponse(request, "browser/timeline_view.html", context)

    elif renderer == "quadrant":
        if not type_iri:
            logger.info("generic_view: renderer=quadrant but no type selected")
            return _view_response(
                templates,
                request,
                "browser/quadrant_view.html",
                {
                    "request": request,
                    "error_message": "Select a type to use Quadrant View",
                    "quadrants": [],
                    "axes": None,
                    "type_label": type_label,
                    "type_iri": "",
                    "selected_type": "",
                    "types": types_list,
                    "model_view_specs": model_view_specs,
                    "scope_query": scope_query,
                    "user_saved_queries": user_saved_queries,
                    "model_saved_queries": model_saved_queries,
                    "is_generic": True,
                    "renderer": "quadrant",
                    "pagination_base_url": pagination_base_url,
                    "pag_extra": pag_extra,
                    "spec": spec,
                },
                embed=embed,
            )

        x_axis, y_axis, x_values, y_values = await view_spec_service._detect_quadrant_axes(type_iri)

        if x_axis is None:
            logger.warning("generic_view: renderer=quadrant type=%s has no quadrant-axis properties", type_iri)
            return _view_response(
                templates,
                request,
                "browser/quadrant_view.html",
                {
                    "request": request,
                    "error_message": "This type has no properties with two-value constraints (sh:in) suitable for quadrant axes",
                    "quadrants": [],
                    "axes": None,
                    "type_label": type_label,
                    "type_iri": spec.target_class,
                    "selected_type": type_iri or "",
                    "types": types_list,
                    "model_view_specs": model_view_specs,
                    "scope_query": scope_query,
                    "user_saved_queries": user_saved_queries,
                    "model_saved_queries": model_saved_queries,
                    "is_generic": True,
                    "renderer": "quadrant",
                    "pagination_base_url": pagination_base_url,
                    "pag_extra": pag_extra,
                    "spec": spec,
                },
                embed=embed,
            )

        logger.info(
            "generic_view: renderer=quadrant type=%s scope_query=%s x=%s y=%s",
            type_iri, scope_query or "(none)", x_axis.path, y_axis.path,
        )

        quadrant_result = await view_spec_service.execute_quadrant_query(
            type_iri, x_axis, y_axis, x_values, y_values,
            scope_filter=scope_filter_text,
        )

        # Build the data URL for the quadrant JSON endpoint
        quadrant_data_url = _append_url_params(
            "/browser/views/generic/quadrant/data",
            type=type_iri or "",
            scope_query=scope_query,
            focus=focus_iri,
            lens=lens_iri,
        )

        context = {
            "request": request,
            "quadrants": quadrant_result["quadrants"],
            "axes": quadrant_result["axes"],
            "total": quadrant_result["total"],
            "quadrant_data_url": quadrant_data_url,
            "type_label": type_label,
            "type_iri": spec.target_class,
            "selected_type": type_iri or "",
            "types": types_list,
            "model_view_specs": model_view_specs,
            "scope_query": scope_query,
            "user_saved_queries": user_saved_queries,
            "model_saved_queries": model_saved_queries,
            "is_generic": True,
            "renderer": "quadrant",
            "pagination_base_url": pagination_base_url,
            "pag_extra": pag_extra,
            "spec": spec,
        }
        if embed:
            return _embed_response(templates, request, "browser/quadrant_view.html", context)
        return templates.TemplateResponse(request, "browser/quadrant_view.html", context)

    elif renderer == "bmc":
        if not type_iri:
            logger.info("generic_view: renderer=bmc but no type selected")
            return _view_response(
                templates,
                request,
                "browser/bmc_view.html",
                {
                    "request": request,
                    "error_message": "Select a type to use Canvas View",
                    "sections": [],
                    "section_types": {},
                    "type_label": type_label,
                    "type_iri": "",
                    "selected_type": "",
                    "types": types_list,
                    "model_view_specs": model_view_specs,
                    "scope_query": scope_query,
                    "user_saved_queries": user_saved_queries,
                    "model_saved_queries": model_saved_queries,
                    "is_generic": True,
                    "renderer": "bmc",
                    "pagination_base_url": pagination_base_url,
                    "pag_extra": pag_extra,
                    "spec": spec,
                },
                embed=embed,
            )

        section_prop, canvas_prop = await view_spec_service._detect_bmc_sections(type_iri)

        if section_prop is None:
            logger.warning("generic_view: renderer=bmc type=%s has no BMC section type property", type_iri)
            return _view_response(
                templates,
                request,
                "browser/bmc_view.html",
                {
                    "request": request,
                    "error_message": "This type has no BMC section type property (needs a property with exactly 9 sh:in values)",
                    "sections": [],
                    "section_types": {},
                    "type_label": type_label,
                    "type_iri": spec.target_class,
                    "selected_type": type_iri or "",
                    "types": types_list,
                    "model_view_specs": model_view_specs,
                    "scope_query": scope_query,
                    "user_saved_queries": user_saved_queries,
                    "model_saved_queries": model_saved_queries,
                    "is_generic": True,
                    "renderer": "bmc",
                    "pagination_base_url": pagination_base_url,
                    "pag_extra": pag_extra,
                    "spec": spec,
                },
                embed=embed,
            )

        logger.info(
            "generic_view: renderer=bmc type=%s scope_query=%s section_prop=%s",
            type_iri, scope_query or "(none)", section_prop.path,
        )

        bmc_result = await view_spec_service.execute_bmc_query(
            type_iri, section_prop, canvas_prop,
            scope_filter=scope_filter_text,
        )

        # Build data URL for the BMC JSON endpoint
        bmc_data_url = _append_url_params(
            "/browser/views/generic/bmc/data",
            type=type_iri or "",
            scope_query=scope_query,
            focus=focus_iri,
            lens=lens_iri,
        )

        context = {
            "request": request,
            "sections": bmc_result["sections"],
            "section_types": bmc_result["section_types"],
            "content_predicate": bmc_result.get("content_predicate", "urn:sempkm:model:business-planning:sectionContent"),
            "total": bmc_result["total"],
            "bmc_data_url": bmc_data_url,
            "type_label": type_label,
            "type_iri": spec.target_class,
            "selected_type": type_iri or "",
            "types": types_list,
            "model_view_specs": model_view_specs,
            "scope_query": scope_query,
            "user_saved_queries": user_saved_queries,
            "model_saved_queries": model_saved_queries,
            "is_generic": True,
            "renderer": "bmc",
            "pagination_base_url": pagination_base_url,
            "pag_extra": pag_extra,
            "spec": spec,
        }
        if embed:
            return _embed_response(templates, request, "browser/bmc_view.html", context)
        return templates.TemplateResponse(request, "browser/bmc_view.html", context)

    elif renderer == "okr":
        if not type_iri:
            logger.info("generic_view: renderer=okr but no type selected")
            return _view_response(
                templates,
                request,
                "browser/okr_view.html",
                {
                    "request": request,
                    "error_message": "Select a type to use OKR View",
                    "objectives": [],
                    "ungrouped": [],
                    "type_label": type_label,
                    "type_iri": "",
                    "selected_type": "",
                    "types": types_list,
                    "model_view_specs": model_view_specs,
                    "scope_query": scope_query,
                    "user_saved_queries": user_saved_queries,
                    "model_saved_queries": model_saved_queries,
                    "is_generic": True,
                    "renderer": "okr",
                    "pagination_base_url": pagination_base_url,
                    "pag_extra": pag_extra,
                    "spec": spec,
                },
                embed=embed,
            )

        current_prop, target_prop, unit_prop, objective_prop = await view_spec_service._detect_okr_structure(type_iri)

        if current_prop is None:
            logger.warning("generic_view: renderer=okr type=%s has no OKR progress properties", type_iri)
            return _view_response(
                templates,
                request,
                "browser/okr_view.html",
                {
                    "request": request,
                    "error_message": "This type has no decimal currentValue/targetValue properties suitable for OKR progress tracking",
                    "objectives": [],
                    "ungrouped": [],
                    "type_label": type_label,
                    "type_iri": spec.target_class,
                    "selected_type": type_iri or "",
                    "types": types_list,
                    "model_view_specs": model_view_specs,
                    "scope_query": scope_query,
                    "user_saved_queries": user_saved_queries,
                    "model_saved_queries": model_saved_queries,
                    "is_generic": True,
                    "renderer": "okr",
                    "pagination_base_url": pagination_base_url,
                    "pag_extra": pag_extra,
                    "spec": spec,
                },
                embed=embed,
            )

        logger.info(
            "generic_view: renderer=okr type=%s scope_query=%s current=%s target=%s",
            type_iri, scope_query or "(none)", current_prop.path, target_prop.path,
        )

        okr_result = await view_spec_service.execute_okr_query(
            type_iri, current_prop, target_prop, unit_prop, objective_prop,
            scope_filter=scope_filter_text,
        )

        # Build data URL for the OKR JSON endpoint
        okr_data_url = _append_url_params(
            "/browser/views/generic/okr/data",
            type=type_iri or "",
            scope_query=scope_query,
            focus=focus_iri,
            lens=lens_iri,
        )

        context = {
            "request": request,
            "objectives": okr_result["objectives"],
            "ungrouped": okr_result["ungrouped"],
            "total": okr_result["total"],
            "has_structure": True,
            "okr_data_url": okr_data_url,
            "type_label": type_label,
            "type_iri": spec.target_class,
            "selected_type": type_iri or "",
            "types": types_list,
            "model_view_specs": model_view_specs,
            "scope_query": scope_query,
            "user_saved_queries": user_saved_queries,
            "model_saved_queries": model_saved_queries,
            "is_generic": True,
            "renderer": "okr",
            "pagination_base_url": pagination_base_url,
            "pag_extra": pag_extra,
            "spec": spec,
        }
        if embed:
            return _embed_response(templates, request, "browser/okr_view.html", context)
        return templates.TemplateResponse(request, "browser/okr_view.html", context)

    elif renderer == "decision-matrix":
        if not type_iri:
            logger.info("generic_view: renderer=decision-matrix but no type selected")
            return _view_response(
                templates,
                request,
                "browser/decision_matrix_view.html",
                {
                    "request": request,
                    "error_message": "Select a type to use Decision Matrix View",
                    "alternatives": [],
                    "criteria": [],
                    "type_label": type_label,
                    "type_iri": "",
                    "selected_type": "",
                    "types": types_list,
                    "model_view_specs": model_view_specs,
                    "scope_query": scope_query,
                    "user_saved_queries": user_saved_queries,
                    "model_saved_queries": model_saved_queries,
                    "is_generic": True,
                    "renderer": "decision-matrix",
                    "pagination_base_url": pagination_base_url,
                    "pag_extra": pag_extra,
                    "spec": spec,
                },
                embed=embed,
            )

        value_prop, alt_prop, crit_prop, _ = await view_spec_service._detect_decision_matrix_structure(type_iri)

        if value_prop is None:
            logger.warning("generic_view: renderer=decision-matrix type=%s has no scoring properties", type_iri)
            return _view_response(
                templates,
                request,
                "browser/decision_matrix_view.html",
                {
                    "request": request,
                    "error_message": "This type has no value/alternative/criterion properties suitable for Decision Matrix scoring",
                    "alternatives": [],
                    "criteria": [],
                    "type_label": type_label,
                    "type_iri": spec.target_class,
                    "selected_type": type_iri or "",
                    "types": types_list,
                    "model_view_specs": model_view_specs,
                    "scope_query": scope_query,
                    "user_saved_queries": user_saved_queries,
                    "model_saved_queries": model_saved_queries,
                    "is_generic": True,
                    "renderer": "decision-matrix",
                    "pagination_base_url": pagination_base_url,
                    "pag_extra": pag_extra,
                    "spec": spec,
                },
                embed=embed,
            )

        logger.info(
            "generic_view: renderer=decision-matrix type=%s scope_query=%s value=%s",
            type_iri, scope_query or "(none)", value_prop.path,
        )

        dm_result = await view_spec_service.execute_decision_matrix_query(
            type_iri, value_prop, alt_prop, crit_prop,
            scope_filter=scope_filter_text,
        )

        # Build data URL for the Decision Matrix JSON endpoint
        dm_data_url = _append_url_params(
            "/browser/views/generic/decision-matrix/data",
            type=type_iri or "",
            scope_query=scope_query,
            focus=focus_iri,
            lens=lens_iri,
        )

        context = {
            "request": request,
            "alternatives": dm_result["alternatives"],
            "criteria": dm_result["criteria"],
            "total_scores": dm_result["total_scores"],
            "has_structure": True,
            "dm_data_url": dm_data_url,
            "type_label": type_label,
            "type_iri": spec.target_class,
            "selected_type": type_iri or "",
            "types": types_list,
            "model_view_specs": model_view_specs,
            "scope_query": scope_query,
            "user_saved_queries": user_saved_queries,
            "model_saved_queries": model_saved_queries,
            "is_generic": True,
            "renderer": "decision-matrix",
            "pagination_base_url": pagination_base_url,
            "pag_extra": pag_extra,
            "spec": spec,
        }
        if embed:
            return _embed_response(templates, request, "browser/decision_matrix_view.html", context)
        return templates.TemplateResponse(request, "browser/decision_matrix_view.html", context)

    elif renderer == "tree":
        tree_result = await view_spec_service.execute_tree_query(
            type_iri=type_iri,
            section=section,
            filter_text=filter,
            scope_filter=scope_filter_text,
            icon_service=icon_svc,
        )
        context = {
            "request": request,
            "sections": tree_result["sections"],
            "available_sections": tree_result["available_sections"],
            "available_structures": tree_result["available_structures"],
            "total_notes": tree_result["total_notes"],
            "has_sequence_or_chain": tree_result["has_sequence_or_chain"],
            "current_section": section,
            "selected_uri": selected,
            "density": density if density in ("title", "excerpt") else "title",
            "tree_base_url": pagination_base_url,
            "spec": spec,
            "spec_iri_encoded": encoded_spec_iri,
            "type_label": type_label,
            "type_iri": spec.target_class,
            "view_type": "tree",
            "renderer": "tree",
            "source_model": "system",
            "dashboard_mode": 0,
            "is_generic": True,
            "current_filter": filter,
            "sort_col": "",
            "sort_dir": "asc",
            "page_size": page_size,
            "pagination_base_url": pagination_base_url,
            "pag_extra": pag_extra,
            "selected_type": type_iri or "",
            "types": types_list,
            "model_view_specs": model_view_specs,
            "scope_query": scope_query,
            "user_saved_queries": user_saved_queries,
            "model_saved_queries": model_saved_queries,
        }
        if embed:
            return _embed_response(templates, request, "browser/tree_view.html", context, embed_kind="tree")
        return templates.TemplateResponse(request, "browser/tree_view.html", context)

    else:  # kanban
        if not type_iri:
            logger.info("generic_view: renderer=kanban but no type selected")
            return _view_response(
                templates,
                request,
                "browser/kanban_view.html",
                {
                    "request": request,
                    "error_message": "Select a type to use Kanban View",
                    "columns": [],
                    "status_field": None,
                    "type_label": type_label,
                    "type_iri": "",
                    "selected_type": "",
                    "types": types_list,
                    "model_view_specs": model_view_specs,
                    "scope_query": scope_query,
                    "user_saved_queries": user_saved_queries,
                    "model_saved_queries": model_saved_queries,
                    "is_generic": True,
                    "renderer": "kanban",
                    "pagination_base_url": pagination_base_url,
                    "pag_extra": pag_extra,
                    "spec": spec,
                },
                embed=embed,
            )

        status_field, status_values = await view_spec_service._detect_status_field(type_iri)

        if status_field is None:
            logger.warning("generic_view: renderer=kanban type=%s has no status-like property", type_iri)
            return _view_response(
                templates,
                request,
                "browser/kanban_view.html",
                {
                    "request": request,
                    "error_message": "This type has no status-like properties for Kanban grouping",
                    "columns": [],
                    "status_field": None,
                    "type_label": type_label,
                    "type_iri": spec.target_class,
                    "selected_type": type_iri or "",
                    "types": types_list,
                    "model_view_specs": model_view_specs,
                    "scope_query": scope_query,
                    "user_saved_queries": user_saved_queries,
                    "model_saved_queries": model_saved_queries,
                    "is_generic": True,
                    "renderer": "kanban",
                    "pagination_base_url": pagination_base_url,
                    "pag_extra": pag_extra,
                    "spec": spec,
                },
                embed=embed,
            )

        logger.info(
            "generic_view: renderer=kanban type=%s scope_query=%s",
            type_iri, scope_query or "(none)",
        )

        kanban_result = await view_spec_service.execute_kanban_query(
            type_iri, status_field, status_values, scope_filter=scope_filter_text,
        )

        context = {
            "request": request,
            "columns": kanban_result["columns"],
            "status_field": kanban_result["status_field"],
            "enrichment": kanban_result.get("enrichment"),
            "type_label": type_label,
            "type_iri": spec.target_class,
            "selected_type": type_iri or "",
            "types": types_list,
            "model_view_specs": model_view_specs,
            "scope_query": scope_query,
            "user_saved_queries": user_saved_queries,
            "model_saved_queries": model_saved_queries,
            "is_generic": True,
            "renderer": "kanban",
            "pagination_base_url": pagination_base_url,
            "pag_extra": pag_extra,
            "spec": spec,
        }
        if embed:
            return _embed_response(templates, request, "browser/kanban_view.html", context)
        return templates.TemplateResponse(request, "browser/kanban_view.html", context)


@router.get("/generic/{renderer}/data")
async def generic_view_data(
    request: Request,
    renderer: str,
    type: str = Query(default=""),
    scope_query: str = Query(default=""),
    merged: str = Query(default=""),
    focus: str = Query(default=""),
    lens: str = Query(default=""),
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
    query_service: QueryService = Depends(get_query_service),
):
    """Return data as JSON for the generic graph, calendar, or map view.

    For graph: builds a dynamic CONSTRUCT query and executes it.
    For calendar: detects date fields and returns FullCalendar events.
      When ``merged=true``, queries both Event and Task types and merges.
    For map: detects geo fields and returns marker data with coordinates.
    Accepts optional scope_query, focus, and lens to filter results.
    """
    if renderer not in ("graph", "graph-3d", "calendar", "map", "timeline", "quadrant", "bmc", "okr", "decision-matrix"):
        return JSONResponse(content={"error": "Invalid renderer for data endpoint"}, status_code=404)

    type_iri = type if type else None

    # Validate type, focus, and lens IRIs early to reject injection payloads with 400
    if type_iri:
        try:
            safe_iri(type_iri)
        except ValueError:
            logger.warning("generic_view_data: rejected invalid type IRI: %s", type_iri)
            return JSONResponse(content={"error": "Invalid type IRI"}, status_code=400)

    try:
        focus_iri = _validate_opt_iri(focus)
        lens_iri = _validate_opt_iri(lens)
    except ValueError:
        logger.warning("generic_view_data: rejected invalid focus/lens IRI")
        return JSONResponse(content={"error": "Invalid focus or lens IRI"}, status_code=400)

    # Resolve scope filter if scope_query is set (user UUID or model query slug)
    scope_filter_text: str | None = None
    if scope_query:
        try:
            saved = await query_service.resolve_query(scope_query, user.id)
            if saved:
                q_text = saved.query_text
                bindings: dict[str, str] = {}
                if focus_iri:
                    bindings["focus"] = focus_iri
                if lens_iri:
                    bindings["lens"] = lens_iri
                if bindings:
                    try:
                        q_text = substitute_bindings(q_text, bindings)
                    except ValueError:
                        pass
                scope_filter_text = extract_scope_where_body(q_text)
        except Exception:
            logger.warning("generic_view_data: failed resolving scope_query=%s", scope_query, exc_info=True)

    dm_subject_var = "?score" if renderer == "decision-matrix" else "?s"
    scope_filter_text = _combine_scope_with_lens(scope_filter_text, lens_iri, subject_var=dm_subject_var)

    if renderer == "calendar":
        # Merged mode: combine events from all known calendar types
        if merged == "true":
            result = await view_spec_service.execute_merged_calendar_query(
                scope_filter=scope_filter_text,
            )
            return JSONResponse(content=result)

        # Single-type mode
        if not type_iri:
            return JSONResponse(content={"events": [], "date_fields": None})
        start_field, end_field = await view_spec_service._detect_date_fields(type_iri)
        if start_field is None:
            return JSONResponse(content={"events": [], "date_fields": None})
        result = await view_spec_service.execute_calendar_query(
            type_iri, start_field, end_field, scope_filter=scope_filter_text,
        )
        return JSONResponse(content=result)

    if renderer == "map":
        if not type_iri:
            return JSONResponse(content={"markers": [], "geo_fields": None})
        lat_field, lng_field = await view_spec_service._detect_geo_fields(type_iri)
        if lat_field is None:
            return JSONResponse(content={"markers": [], "geo_fields": None})
        result = await view_spec_service.execute_map_query(
            type_iri, lat_field, lng_field, scope_filter=scope_filter_text,
        )
        return JSONResponse(content=result)

    if renderer == "timeline":
        if not type_iri:
            return JSONResponse(content={"tasks": [], "dependency_count": 0})
        start_field, end_field = await view_spec_service._detect_date_fields(type_iri, due_as_end=True)
        if start_field is None:
            return JSONResponse(content={"tasks": [], "dependency_count": 0})
        result = await view_spec_service.execute_timeline_query(
            type_iri, start_field, end_field, scope_filter=scope_filter_text,
        )
        return JSONResponse(content=result)

    if renderer == "quadrant":
        if not type_iri:
            return JSONResponse(content={"quadrants": [], "axes": None, "total": 0})
        x_axis, y_axis, x_values, y_values = await view_spec_service._detect_quadrant_axes(type_iri)
        if x_axis is None:
            return JSONResponse(content={"quadrants": [], "axes": None, "total": 0})
        result = await view_spec_service.execute_quadrant_query(
            type_iri, x_axis, y_axis, x_values, y_values,
            scope_filter=scope_filter_text,
        )
        return JSONResponse(content=result)

    if renderer == "bmc":
        if not type_iri:
            return JSONResponse(content={"sections": [], "section_types": {}, "total": 0})
        section_prop, canvas_prop = await view_spec_service._detect_bmc_sections(type_iri)
        if section_prop is None:
            return JSONResponse(content={"sections": [], "section_types": {}, "total": 0})
        result = await view_spec_service.execute_bmc_query(
            type_iri, section_prop, canvas_prop,
            scope_filter=scope_filter_text,
        )
        return JSONResponse(content=result)

    if renderer == "okr":
        if not type_iri:
            return JSONResponse(content={"objectives": [], "ungrouped": [], "total": 0})
        current_prop, target_prop, unit_prop, objective_prop = await view_spec_service._detect_okr_structure(type_iri)
        if current_prop is None:
            return JSONResponse(content={"objectives": [], "ungrouped": [], "total": 0})
        result = await view_spec_service.execute_okr_query(
            type_iri, current_prop, target_prop, unit_prop, objective_prop,
            scope_filter=scope_filter_text,
        )
        return JSONResponse(content=result)

    if renderer == "decision-matrix":
        if not type_iri:
            return JSONResponse(content={"alternatives": [], "criteria": [], "total_scores": 0})
        value_prop, alt_prop, crit_prop, _ = await view_spec_service._detect_decision_matrix_structure(type_iri)
        if value_prop is None:
            return JSONResponse(content={"alternatives": [], "criteria": [], "total_scores": 0})
        result = await view_spec_service.execute_decision_matrix_query(
            type_iri, value_prop, alt_prop, crit_prop,
            scope_filter=scope_filter_text,
        )
        return JSONResponse(content=result)

    # graph + graph-3d renderers share the same CONSTRUCT query and JSON shape
    effective_renderer = "graph-3d" if renderer == "graph-3d" else "graph"
    sparql_query, _ = await view_spec_service.build_dynamic_query(
        type_iri, effective_renderer, scope_filter=scope_filter_text,
    )

    spec = ViewSpec(
        spec_iri=f"urn:sempkm:view:generic-{effective_renderer}",
        label="3D Graph View" if effective_renderer == "graph-3d" else "Graph View",
        target_class=type_iri or "",
        renderer_type=effective_renderer,
        sparql_query=sparql_query,
        source_model="system",
    )

    result = _apply_icon_colors(
        request,
        await view_spec_service.execute_graph_query(spec, focus_iri=focus_iri or None),
    )
    return JSONResponse(content=result)


# ── Calendar PATCH endpoint ────────────────────────────────────

# Predicate mapping by type: which predicates hold start/end dates
_CALENDAR_DATE_PREDICATES: dict[str, dict[str, str]] = {
    "urn:sempkm:model:basic-pkm:Event": {
        "start": "https://schema.org/startDate",
        "end": "https://schema.org/endDate",
    },
    "urn:sempkm:model:basic-pkm:Task": {
        "start": "urn:sempkm:model:basic-pkm:scheduledStart",
        "end": "urn:sempkm:model:basic-pkm:scheduledEnd",
    },
}


class CalendarPatchRequest(BaseModel):
    """Request body for calendar drag/resize persistence."""
    iri: str
    start: str | None = None
    end: str | None = None


@router.post("/calendar/patch")
async def calendar_patch(
    body: CalendarPatchRequest,
    request: Request,
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
    webhook_service: WebhookService = Depends(get_webhook_service),
):
    """Persist calendar drag/resize results via object.patch command.

    Accepts ``{iri, start?, end?}`` and determines the correct predicates
    based on the object's RDF type (Event → schema:startDate/endDate,
    Task → bpkm:scheduledStart/scheduledEnd).
    """
    try:
        safe_body_iri = safe_iri(body.iri)
    except ValueError:
        return JSONResponse(
            content={"error": "Invalid IRI"},
            status_code=400,
        )

    if body.start is None and body.end is None:
        return JSONResponse(
            content={"error": "At least one of start or end must be provided"},
            status_code=400,
        )

    # Detect the object's type to determine the right predicates
    type_query = f"""SELECT ?type WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    {safe_body_iri} a ?type .
  }}
}}"""
    try:
        type_result = await client.query(type_query)
        type_bindings = type_result.get("results", {}).get("bindings", [])
    except Exception:
        logger.warning("calendar_patch: type query failed for %s", body.iri, exc_info=True)
        return JSONResponse(
            content={"error": "Failed to determine object type"},
            status_code=500,
        )

    # Find the first matching type in our predicate map
    predicates: dict[str, str] | None = None
    for tb in type_bindings:
        t = tb.get("type", {}).get("value", "")
        if t in _CALENDAR_DATE_PREDICATES:
            predicates = _CALENDAR_DATE_PREDICATES[t]
            break

    if predicates is None:
        return JSONResponse(
            content={"error": "Object type not supported for calendar updates"},
            status_code=400,
        )

    # Build properties dict for object.patch
    properties: dict[str, str] = {}
    if body.start is not None:
        properties[predicates["start"]] = body.start
    if body.end is not None:
        properties[predicates["end"]] = body.end

    # Dispatch object.patch via the command system
    from app.commands.dispatcher import dispatch
    from app.commands.schemas import ObjectPatchCommand, ObjectPatchParams
    from app.config import settings
    from app.events.store import EventStore
    from rdflib import URIRef

    cmd = ObjectPatchCommand(
        command="object.patch",
        params=ObjectPatchParams(iri=body.iri, properties=properties),
    )

    try:
        operation = await dispatch(cmd, settings.base_namespace)
        event_store = EventStore(client)
        user_iri = URIRef(f"urn:sempkm:user:{user.id}")
        event_result = await event_store.commit(
            [operation],
            performed_by=user_iri,
            performed_by_role=user.role,
        )

        # Trigger async validation
        await validation_queue.enqueue(
            event_iri=str(event_result.event_iri),
            timestamp=event_result.timestamp,
        )

        # Dispatch webhooks
        try:
            await webhook_service.dispatch("object.changed", {
                "event_iri": str(event_result.event_iri),
                "command": "object.patch",
                "timestamp": event_result.timestamp,
            })
        except Exception:
            logger.warning("calendar_patch: webhook dispatch failed", exc_info=True)

        logger.info(
            "calendar_patch: patched %s start=%s end=%s event=%s",
            body.iri, body.start, body.end, event_result.event_iri,
        )

        return JSONResponse(content={"ok": True, "event_iri": str(event_result.event_iri)})

    except Exception as e:
        logger.exception("calendar_patch: command dispatch failed for %s", body.iri)
        return JSONResponse(
            content={"error": f"Patch failed: {str(e)}"},
            status_code=500,
        )


@router.get("/type-pills")
async def type_pills(
    request: Request,
    renderer: str = Query(default="table"),
    selected_type: str = Query(default=""),
    user: User = Depends(get_current_user),
    shapes_service: ShapesService = Depends(get_shapes_service),
):
    """Return available types as a list for type filter pills.

    Returns JSON list of types with their IRIs and labels, plus active
    state and href for each pill.
    """
    types = await shapes_service.get_types(exclude_iris=get_hidden_types())

    pills = []
    for t in types:
        iri = t["iri"]
        pills.append({
            "iri": iri,
            "label": t["label"],
            "active": iri == selected_type,
            "href": f"/browser/views/generic/{renderer}?type={quote(iri, safe='')}",
        })

    return JSONResponse(content={"types": pills, "renderer": renderer, "selected_type": selected_type})


@router.get("/list/{type_iri:path}")
async def view_list(
    request: Request,
    type_iri: str,
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
    label_service: LabelService = Depends(get_label_service),
):
    """List available view specs for a given type.

    Returns an HTML partial listing all view specs from ViewSpecService
    grouped by renderer type. Each entry links to its view endpoint
    via htmx for rendering into the editor area.
    """
    templates = request.app.state.templates
    decoded_iri = unquote(type_iri)

    specs = await view_spec_service.get_view_specs_for_type(decoded_iri)

    # Resolve type label
    type_labels = await label_service.resolve_batch([decoded_iri])
    type_label = type_labels.get(decoded_iri, decoded_iri)

    # Group specs by renderer type
    grouped: dict[str, list] = {}
    for spec in specs:
        rtype = spec.renderer_type
        if rtype not in grouped:
            grouped[rtype] = []
        grouped[rtype].append(spec)

    context = {
        "request": request,
        "type_iri": decoded_iri,
        "type_label": type_label,
        "grouped_specs": grouped,
        "specs": specs,
    }

    return templates.TemplateResponse(
        request, "browser/view_menu.html", context
    )


@router.get("/table/{spec_iri:path}")
async def table_view(
    request: Request,
    spec_iri: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    sort: str = Query(default=""),
    dir: str = Query(default="asc"),
    filter: str = Query(default=""),
    context_iri: str = Query(default=""),
    context_var: str = Query(default=""),
    focus: str = Query(default=""),
    lens: str = Query(default=""),
    dashboard_mode: int = Query(default=0),
    embed: int = Query(default=0),
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
    label_service: LabelService = Depends(get_label_service),
):
    """Render a table view for a given view spec IRI.

    Calls ViewSpecService.execute_table_query() with pagination, sorting,
    and filtering parameters, then renders table_view.html as an htmx
    partial for the editor area.

    Column header labels are resolved via LabelService from the spec's
    column variable names mapped to property IRIs. Each row's ?s value
    links to open the object in a tab via openTab().
    """
    templates = request.app.state.templates
    decoded_iri = unquote(spec_iri)

    try:
        focus_iri = _validate_opt_iri(focus)
        lens_iri = _validate_opt_iri(lens)
    except ValueError:
        return HTMLResponse(
            content='<div class="editor-empty"><p>Invalid focus or lens IRI.</p></div>',
            status_code=400,
        )

    spec = await view_spec_service.get_view_spec_by_iri(
        decoded_iri, user_id=user.id,
    )
    if not spec:
        return HTMLResponse(
            content='<div class="editor-empty"><p>View spec not found.</p></div>',
            status_code=404,
        )

    # Use spec's sort default if no sort specified
    effective_sort = sort if sort else spec.sort_default

    # Inject VALUES binding for dashboard cross-view context and ?focus/?lens
    effective_query_spec = spec
    if context_iri and context_var:
        modified_query = inject_values_binding(spec.sparql_query, context_var, context_iri)
        if modified_query != spec.sparql_query:
            effective_query_spec = ViewSpec(
                spec_iri=spec.spec_iri,
                label=spec.label,
                target_class=spec.target_class,
                renderer_type=spec.renderer_type,
                sparql_query=modified_query,
                columns=spec.columns,
                sort_default=spec.sort_default,
                card_title=spec.card_title,
                card_subtitle=spec.card_subtitle,
                source_model=spec.source_model,
                parameters=list(spec.parameters),
            )
    if focus_iri or lens_iri:
        effective_query_spec = apply_view_bindings(
            effective_query_spec,
            focus_iri=focus_iri or None,
            lens_iri=lens_iri or None,
        )

    result = await view_spec_service.execute_table_query(
        spec=effective_query_spec,
        page=page,
        page_size=page_size,
        sort_col=effective_sort,
        sort_dir=dir,
        filter_text=filter,
    )

    # Resolve column header labels from property IRIs in the view spec
    # Column names from spec are SPARQL variable names (title, status, etc.)
    # We need human-readable column headers
    column_labels: dict[str, str] = {}
    for col in result["columns"]:
        # Capitalize and clean up camelCase / snake_case variable names as headers
        column_labels[col] = format_column_label(col)

    # For user views: skip type switcher and use "Custom View" label
    if spec.source_model == "user":
        type_label = "Custom View"
        labels: dict[str, str] = {}
        type_icons: dict[str, dict] = {}
        cell_dates: dict[str, str] = {}
    else:
        # Resolve labels for all object & cell IRIs in rows, type icons, and human dates
        labels, type_icons, cell_dates = await _enrich_table_cells(
            request, result["rows"], result["columns"], label_service
        )

        # Resolve type label
        type_labels = await label_service.resolve_batch([spec.target_class])
        type_label = type_labels.get(spec.target_class, spec.target_class)

    # Build encoded spec IRI for URLs
    encoded_spec_iri = quote(decoded_iri, safe="")
    pag_extra = _build_pag_extra(
        focus=focus_iri,
        lens=lens_iri,
        context_iri=context_iri,
        context_var=context_var,
    )

    context = {
        "request": request,
        "spec": spec,
        "spec_iri_encoded": encoded_spec_iri,
        "rows": result["rows"],
        "columns": result["columns"],
        "column_labels": column_labels,
        "total": result["total"],
        "page": result["page"],
        "page_size": result["page_size"],
        "total_pages": result["total_pages"],
        "sort_col": effective_sort,
        "sort_dir": dir,
        "current_filter": filter,
        "labels": labels,
        "type_icons": type_icons,
        "cell_dates": cell_dates,
        "model_view_specs": [],
        "type_label": type_label,
        "type_iri": spec.target_class,
        "view_type": "table",
        "source_model": spec.source_model,
        "dashboard_mode": dashboard_mode,
        "pagination_base_url": f"/browser/views/table/{encoded_spec_iri}",
        "pag_extra": pag_extra,
    }

    if embed:
        return _embed_response(templates, request, "browser/table_view.html", context)

    return templates.TemplateResponse(
        request, "browser/table_view.html", context
    )


@router.get("/card/{spec_iri:path}")
async def cards_view(
    request: Request,
    spec_iri: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=12, ge=1, le=100),
    filter: str = Query(default=""),
    group_by: str = Query(default=""),
    context_iri: str = Query(default=""),
    context_var: str = Query(default=""),
    focus: str = Query(default=""),
    lens: str = Query(default=""),
    dashboard_mode: int = Query(default=0),
    embed: int = Query(default=0),
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
    label_service: LabelService = Depends(get_label_service),
    icon_svc: IconService = Depends(get_icon_service),
):
    """Render a cards view for a given view spec IRI.

    Calls ViewSpecService.execute_cards_query() with pagination, filtering,
    and optional grouping parameters, then renders cards_view.html as an
    htmx partial for the editor area.

    Cards show title and body snippet on the front, with all properties
    and relationships on the back via CSS 3D flip animation.
    """
    templates = request.app.state.templates
    decoded_iri = unquote(spec_iri)

    try:
        focus_iri = _validate_opt_iri(focus)
        lens_iri = _validate_opt_iri(lens)
    except ValueError:
        return HTMLResponse(
            content='<div class="editor-empty"><p>Invalid focus or lens IRI.</p></div>',
            status_code=400,
        )

    spec = await view_spec_service.get_view_spec_by_iri(
        decoded_iri, user_id=user.id,
    )
    if not spec:
        return HTMLResponse(
            content='<div class="editor-empty"><p>View spec not found.</p></div>',
            status_code=404,
        )

    # Normalize empty group_by to None
    effective_group_by = group_by if group_by else None

    # Inject VALUES binding for dashboard cross-view context and ?focus/?lens
    effective_query_spec = spec
    if context_iri and context_var:
        modified_query = inject_values_binding(spec.sparql_query, context_var, context_iri)
        if modified_query != spec.sparql_query:
            effective_query_spec = ViewSpec(
                spec_iri=spec.spec_iri,
                label=spec.label,
                target_class=spec.target_class,
                renderer_type=spec.renderer_type,
                sparql_query=modified_query,
                columns=spec.columns,
                sort_default=spec.sort_default,
                card_title=spec.card_title,
                card_subtitle=spec.card_subtitle,
                source_model=spec.source_model,
                parameters=list(spec.parameters),
            )
    if focus_iri or lens_iri:
        effective_query_spec = apply_view_bindings(
            effective_query_spec,
            focus_iri=focus_iri or None,
            lens_iri=lens_iri or None,
        )

    result = await view_spec_service.execute_cards_query(
        spec=effective_query_spec,
        page=page,
        page_size=page_size,
        filter_text=filter,
        group_by=effective_group_by,
    )
    for c in result["cards"]:
        t_iri = c.get("type_iri", "")
        c["type_icon"] = icon_svc.get_type_icon(t_iri, context="tab") if t_iri else None

    # For user views: skip type switcher and use "Custom View" label
    if spec.source_model == "user":
        type_label = "Custom View"
    else:
        # Resolve type label
        type_labels = await label_service.resolve_batch([spec.target_class])
        type_label = type_labels.get(spec.target_class, spec.target_class)

    # Build encoded spec IRI for URLs
    encoded_spec_iri = quote(decoded_iri, safe="")
    pag_extra = _build_pag_extra(
        focus=focus_iri,
        lens=lens_iri,
        context_iri=context_iri,
        context_var=context_var,
    )

    context = {
        "request": request,
        "spec": spec,
        "spec_iri_encoded": encoded_spec_iri,
        "cards": result["cards"],
        "total": result["total"],
        "page": result["page"],
        "page_size": result["page_size"],
        "total_pages": result["total_pages"],
        "groups": result["groups"],
        "group_by": effective_group_by or "",
        "columns": result["columns"],
        "current_filter": filter,
        "sort_col": "",
        "sort_dir": "asc",
        "model_view_specs": [],
        "type_label": type_label,
        "type_iri": spec.target_class,
        "view_type": "card",
        "source_model": spec.source_model,
        "dashboard_mode": dashboard_mode,
        "pagination_base_url": f"/browser/views/card/{encoded_spec_iri}",
        "pag_extra": pag_extra,
    }

    if embed:
        return _embed_response(templates, request, "browser/cards_view.html", context)

    return templates.TemplateResponse(
        request, "browser/cards_view.html", context
    )


@router.get("/graph/{spec_iri:path}/data")
async def graph_data(
    request: Request,
    spec_iri: str,
    focus: str = Query(default=""),
    lens: str = Query(default=""),
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
):
    """Return graph data as JSON for Cytoscape.js visualization.

    Returns {nodes, edges, type_colors} as application/json.
    This endpoint is fetched by graph.js after the container is rendered
    (per Research Pitfall 2: container must be visible before Cytoscape init).
    """
    decoded_iri = unquote(spec_iri)

    try:
        focus_iri = _validate_opt_iri(focus)
        lens_iri = _validate_opt_iri(lens)
    except ValueError:
        return JSONResponse(content={"error": "Invalid focus or lens IRI"}, status_code=400)

    spec = await view_spec_service.get_view_spec_by_iri(
        decoded_iri, user_id=user.id,
    )
    if not spec:
        return JSONResponse(
            content={"nodes": [], "edges": [], "type_colors": {}},
            status_code=404,
        )

    result = _apply_icon_colors(
        request,
        await view_spec_service.execute_graph_query(
            spec,
            focus_iri=focus_iri or None,
            lens_iri=lens_iri or None,
        ),
    )
    return JSONResponse(content=result)


@router.get("/graph/expand/{node_iri:path}")
async def graph_expand(
    request: Request,
    node_iri: str,
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
):
    """Return neighbor nodes and edges for expansion in the graph.

    Called by Cytoscape double-click handler to expand a node's neighbors.
    Returns {nodes, edges, type_colors} as application/json.
    """
    decoded_iri = unquote(node_iri)
    result = _apply_icon_colors(
        request, await view_spec_service.expand_neighbors(decoded_iri),
    )
    return JSONResponse(content=result)


@router.get("/graph/{spec_iri:path}")
async def graph_view(
    request: Request,
    spec_iri: str,
    filter: str = Query(default=""),
    embed: int = Query(default=0),
    focus: str = Query(default=""),
    lens: str = Query(default=""),
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
    label_service: LabelService = Depends(get_label_service),
):
    """Render the graph view container with Cytoscape.js initialization.

    The graph data is NOT included in the HTML -- it is loaded via a
    separate JSON endpoint (/data) after the DOM is ready, per Research
    Pitfall 2 (container must be visible before Cytoscape init).
    """
    templates = request.app.state.templates
    decoded_iri = unquote(spec_iri)

    try:
        focus_iri = _validate_opt_iri(focus)
        lens_iri = _validate_opt_iri(lens)
    except ValueError:
        return HTMLResponse(
            content='<div class="editor-empty"><p>Invalid focus or lens IRI.</p></div>',
            status_code=400,
        )

    spec = await view_spec_service.get_view_spec_by_iri(
        decoded_iri, user_id=user.id,
    )
    if not spec:
        return HTMLResponse(
            content='<div class="editor-empty"><p>View spec not found.</p></div>',
            status_code=404,
        )

    # For user views: skip type switcher and use "Custom View" label
    if spec.source_model == "user":
        type_label = "Custom View"
    else:
        # Resolve type label
        type_labels = await label_service.resolve_batch([spec.target_class])
        type_label = type_labels.get(spec.target_class, spec.target_class)

    # Build available layouts: built-in + optional research argument layout + model-contributed
    built_in_layouts = [
        {"name": "fcose", "label": "Force-Directed"},
        {"name": "dagre", "label": "Hierarchical"},
        {"name": "concentric", "label": "Radial"},
        {"name": "isometric", "label": "Isometric 2.5D"},
    ]
    is_research = _has_research_context(
        type_iri=spec.target_class, spec_iri=decoded_iri,
    )
    if is_research:
        built_in_layouts.append(dict(_ARGUMENT_LAYOUT))
    model_layouts = await view_spec_service.get_model_layouts()

    available_layouts = built_in_layouts + model_layouts

    # Build encoded spec IRI for data endpoint URL
    encoded_spec_iri = quote(decoded_iri, safe="")
    graph_data_url = _append_url_params(
        f"/browser/views/graph/{encoded_spec_iri}/data",
        focus=focus_iri,
        lens=lens_iri,
    )
    pag_extra = _build_pag_extra(focus=focus_iri, lens=lens_iri)

    # Pre-fetch type colors for initial styling (will be updated when data loads)
    type_colors = {}

    context = {
        "request": request,
        "spec": spec,
        "spec_iri": decoded_iri,
        "spec_iri_encoded": encoded_spec_iri,
        "model_view_specs": [],
        "type_label": type_label,
        "type_iri": spec.target_class,
        "available_layouts": available_layouts,
        "has_model_layouts": bool(model_layouts),
        "default_layout": "argument" if is_research else "fcose",
        "type_colors": type_colors,
        "sort_col": "",
        "sort_dir": "asc",
        "current_filter": filter,
        "pagination_base_url": f"/browser/views/graph/{encoded_spec_iri}",
        "pag_extra": pag_extra,
        "graph_data_url": graph_data_url,
    }

    if embed:
        return _embed_response(templates, request, "browser/graph_view.html", context, embed_kind="graph")

    return templates.TemplateResponse(
        request, "browser/graph_view.html", context
    )


@router.get("/graph-3d/{spec_iri:path}/data")
async def graph_3d_data(
    request: Request,
    spec_iri: str,
    focus: str = Query(default=""),
    lens: str = Query(default=""),
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
):
    """Return graph data as JSON for the 3D (WebGL) graph renderer.

    Shares the exact JSON shape ({nodes, edges, type_colors}) with the
    2D /graph/{spec_iri}/data endpoint. The client renames edges → links
    before handing off to 3d-force-graph.
    """
    decoded_iri = unquote(spec_iri)

    try:
        focus_iri = _validate_opt_iri(focus)
        lens_iri = _validate_opt_iri(lens)
    except ValueError:
        return JSONResponse(content={"error": "Invalid focus or lens IRI"}, status_code=400)

    spec = await view_spec_service.get_view_spec_by_iri(
        decoded_iri, user_id=user.id,
    )
    if not spec:
        return JSONResponse(
            content={"nodes": [], "edges": [], "type_colors": {}},
            status_code=404,
        )

    result = _apply_icon_colors(
        request,
        await view_spec_service.execute_graph_query(
            spec,
            focus_iri=focus_iri or None,
            lens_iri=lens_iri or None,
        ),
    )
    return JSONResponse(content=result)


@router.get("/graph-3d/{spec_iri:path}")
async def graph_3d_view(
    request: Request,
    spec_iri: str,
    filter: str = Query(default=""),
    embed: int = Query(default=0),
    focus: str = Query(default=""),
    lens: str = Query(default=""),
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
    label_service: LabelService = Depends(get_label_service),
):
    """Render the 3D graph view container with 3d-force-graph initialization.

    Mirrors graph_view(): fetches the ViewSpec, resolves type labels, but
    points to a Three.js/WebGL template. Graph data is loaded async via
    /graph-3d/{spec_iri}/data after the DOM is ready.
    """
    templates = request.app.state.templates
    decoded_iri = unquote(spec_iri)

    try:
        focus_iri = _validate_opt_iri(focus)
        lens_iri = _validate_opt_iri(lens)
    except ValueError:
        return HTMLResponse(
            content='<div class="editor-empty"><p>Invalid focus or lens IRI.</p></div>',
            status_code=400,
        )

    spec = await view_spec_service.get_view_spec_by_iri(
        decoded_iri, user_id=user.id,
    )
    if not spec:
        return HTMLResponse(
            content='<div class="editor-empty"><p>View spec not found.</p></div>',
            status_code=404,
        )

    if spec.source_model == "user":
        type_label = "Custom View"
    else:
        type_labels = await label_service.resolve_batch([spec.target_class])
        type_label = type_labels.get(spec.target_class, spec.target_class)

    built_in_layouts = [
        {"name": "d3-force-3d", "label": "Force-Directed 3D"},
        {"name": "ngraph", "label": "ngraph 3D"},
    ]
    model_layouts = await view_spec_service.get_model_layouts()
    available_layouts = built_in_layouts + model_layouts

    encoded_spec_iri = quote(decoded_iri, safe="")
    graph_data_url = _append_url_params(
        f"/browser/views/graph-3d/{encoded_spec_iri}/data",
        focus=focus_iri,
        lens=lens_iri,
    )
    pag_extra = _build_pag_extra(focus=focus_iri, lens=lens_iri)

    context = {
        "request": request,
        "spec": spec,
        "spec_iri": decoded_iri,
        "spec_iri_encoded": encoded_spec_iri,
        "model_view_specs": [],
        "type_label": type_label,
        "type_iri": spec.target_class,
        "available_layouts": available_layouts,
        "type_colors": {},
        "sort_col": "",
        "sort_dir": "asc",
        "current_filter": filter,
        "pagination_base_url": f"/browser/views/graph-3d/{encoded_spec_iri}",
        "pag_extra": pag_extra,
        "graph_data_url": graph_data_url,
    }

    if embed:
        return _embed_response(templates, request, "browser/graph_3d_view.html", context, embed_kind="graph-3d")

    return templates.TemplateResponse(
        request, "browser/graph_3d_view.html", context
    )


def _spec_context_scope_filter(
    spec: ViewSpec,
    context_iri: str,
    context_var: str,
    *,
    focus_iri: str = "",
    lens_iri: str = "",
    subject_var: str = "?s",
) -> str | None:
    """Build a scope_filter WHERE body from dashboard context, ?focus, and ?lens."""
    scope_parts: list[str] = []
    if spec.sparql_query:
        modified = spec.sparql_query
        changed = False
        if context_iri and context_var:
            next_q = inject_values_binding(modified, context_var, context_iri)
            if next_q != modified:
                modified = next_q
                changed = True
        if focus_iri:
            bound_spec = apply_view_bindings(
                ViewSpec(
                    spec_iri=spec.spec_iri,
                    label=spec.label,
                    target_class=spec.target_class,
                    renderer_type=spec.renderer_type,
                    sparql_query=modified,
                    columns=spec.columns,
                    sort_default=spec.sort_default,
                    card_title=spec.card_title,
                    card_subtitle=spec.card_subtitle,
                    source_model=spec.source_model,
                    parameters=list(spec.parameters),
                ),
                focus_iri=focus_iri,
            )
            if bound_spec.sparql_query != modified:
                modified = bound_spec.sparql_query
                changed = True
        if changed:
            body = extract_scope_where_body(modified)
            if body:
                if subject_var != "?s":
                    body = body.replace("?s ", f"{subject_var} ").replace("?s.", f"{subject_var}.")
                scope_parts.append(body)

    combined = "\n  ".join(scope_parts) if scope_parts else None
    return _combine_scope_with_lens(combined, lens_iri, subject_var=subject_var)


@router.get("/quadrant/{spec_iri:path}/data")
async def quadrant_spec_data(
    request: Request,
    spec_iri: str,
    context_iri: str = Query(default=""),
    context_var: str = Query(default=""),
    focus: str = Query(default=""),
    lens: str = Query(default=""),
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
):
    """Return JSON quadrant data for a model-declared Quadrant ViewSpec."""
    decoded_iri = unquote(spec_iri)
    try:
        focus_iri = _validate_opt_iri(focus)
        lens_iri = _validate_opt_iri(lens)
    except ValueError:
        return JSONResponse(content={"error": "Invalid focus or lens IRI"}, status_code=400)

    spec = await view_spec_service.get_view_spec_by_iri(decoded_iri, user_id=user.id)
    if not spec or not spec.target_class:
        return JSONResponse(content={"quadrants": [], "axes": None, "total": 0}, status_code=404 if not spec else 200)

    x_axis, y_axis, x_values, y_values = await view_spec_service._detect_quadrant_axes(spec.target_class)
    if x_axis is None:
        return JSONResponse(content={"quadrants": [], "axes": None, "total": 0})

    scope_filter = _spec_context_scope_filter(
        spec, context_iri, context_var, focus_iri=focus_iri, lens_iri=lens_iri,
    )
    result = await view_spec_service.execute_quadrant_query(
        spec.target_class, x_axis, y_axis, x_values, y_values, scope_filter=scope_filter,
    )
    return JSONResponse(content=result)


@router.get("/quadrant/{spec_iri:path}")
async def quadrant_spec_view(
    request: Request,
    spec_iri: str,
    filter: str = Query(default=""),
    context_iri: str = Query(default=""),
    context_var: str = Query(default=""),
    focus: str = Query(default=""),
    lens: str = Query(default=""),
    dashboard_mode: int = Query(default=0),
    embed: int = Query(default=0),
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
    label_service: LabelService = Depends(get_label_service),
):
    """Render a Quadrant ViewSpec (e.g. Eisenhower Quadrant, SWOT Quadrant)."""
    templates = request.app.state.templates
    decoded_iri = unquote(spec_iri)
    try:
        focus_iri = _validate_opt_iri(focus)
        lens_iri = _validate_opt_iri(lens)
    except ValueError:
        return HTMLResponse(content='<div class="editor-empty"><p>Invalid focus or lens IRI.</p></div>', status_code=400)

    spec = await view_spec_service.get_view_spec_by_iri(decoded_iri, user_id=user.id)
    if not spec:
        return HTMLResponse(content='<div class="editor-empty"><p>View spec not found.</p></div>', status_code=404)

    type_iri = spec.target_class
    type_labels = await label_service.resolve_batch([type_iri]) if type_iri else {}
    type_label = type_labels.get(type_iri, type_iri or "Objects")
    encoded_spec_iri = quote(decoded_iri, safe="")
    pag_extra = _build_pag_extra(
        focus=focus_iri, lens=lens_iri, context_iri=context_iri, context_var=context_var,
    )
    quadrant_data_url = _append_url_params(
        f"/browser/views/quadrant/{encoded_spec_iri}/data",
        focus=focus_iri, lens=lens_iri, context_iri=context_iri, context_var=context_var,
    )

    x_axis, y_axis, x_values, y_values = (
        await view_spec_service._detect_quadrant_axes(type_iri)
        if type_iri else (None, None, [], [])
    )

    if x_axis is None:
        context = {
            "request": request,
            "error_message": "This view's target type has no two-value axis properties for Quadrant display.",
            "quadrants": [],
            "axes": None,
            "total": 0,
            "spec": spec,
            "spec_iri_encoded": encoded_spec_iri,
            "type_label": type_label,
            "type_iri": type_iri,
            "view_type": "quadrant",
            "renderer": "quadrant",
            "source_model": spec.source_model,
            "dashboard_mode": dashboard_mode,
            "is_generic": False,
            "current_filter": filter,
            "sort_col": "",
            "sort_dir": "asc",
            "pagination_base_url": f"/browser/views/quadrant/{encoded_spec_iri}",
            "pag_extra": pag_extra,
        }
        return _view_response(templates, request, "browser/quadrant_view.html", context, embed=embed, embed_kind="quadrant")

    scope_filter = _spec_context_scope_filter(
        spec, context_iri, context_var, focus_iri=focus_iri, lens_iri=lens_iri,
    )
    quadrant_result = await view_spec_service.execute_quadrant_query(
        type_iri, x_axis, y_axis, x_values, y_values, scope_filter=scope_filter,
    )
    context = {
        "request": request,
        "quadrants": quadrant_result["quadrants"],
        "axes": quadrant_result["axes"],
        "total": quadrant_result["total"],
        "quadrant_data_url": quadrant_data_url,
        "spec": spec,
        "spec_iri_encoded": encoded_spec_iri,
        "type_label": type_label,
        "type_iri": type_iri,
        "view_type": "quadrant",
        "renderer": "quadrant",
        "source_model": spec.source_model,
        "dashboard_mode": dashboard_mode,
        "is_generic": False,
        "current_filter": filter,
        "sort_col": "",
        "sort_dir": "asc",
        "pagination_base_url": f"/browser/views/quadrant/{encoded_spec_iri}",
        "pag_extra": pag_extra,
    }
    if embed:
        return _embed_response(templates, request, "browser/quadrant_view.html", context, embed_kind="quadrant")
    return templates.TemplateResponse(request, "browser/quadrant_view.html", context)


@router.get("/bmc/{spec_iri:path}/data")
async def bmc_spec_data(
    request: Request,
    spec_iri: str,
    context_iri: str = Query(default=""),
    context_var: str = Query(default=""),
    focus: str = Query(default=""),
    lens: str = Query(default=""),
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
):
    """Return JSON canvas data for a model-declared BMC / Lean Canvas ViewSpec."""
    decoded_iri = unquote(spec_iri)
    try:
        focus_iri = _validate_opt_iri(focus)
        lens_iri = _validate_opt_iri(lens)
    except ValueError:
        return JSONResponse(content={"error": "Invalid focus or lens IRI"}, status_code=400)

    spec = await view_spec_service.get_view_spec_by_iri(decoded_iri, user_id=user.id)
    if not spec or not spec.target_class:
        return JSONResponse(content={"sections": [], "section_types": {}, "total": 0}, status_code=404 if not spec else 200)

    section_prop, canvas_prop = await view_spec_service._detect_bmc_sections(spec.target_class)
    if section_prop is None:
        return JSONResponse(content={"sections": [], "section_types": {}, "total": 0})

    scope_filter = _spec_context_scope_filter(
        spec, context_iri, context_var, focus_iri=focus_iri, lens_iri=lens_iri,
    )
    result = await view_spec_service.execute_bmc_query(
        spec.target_class, section_prop, canvas_prop, scope_filter=scope_filter,
    )
    return JSONResponse(content=result)


@router.get("/bmc/{spec_iri:path}")
async def bmc_spec_view(
    request: Request,
    spec_iri: str,
    filter: str = Query(default=""),
    context_iri: str = Query(default=""),
    context_var: str = Query(default=""),
    focus: str = Query(default=""),
    lens: str = Query(default=""),
    dashboard_mode: int = Query(default=0),
    embed: int = Query(default=0),
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
    label_service: LabelService = Depends(get_label_service),
):
    """Render a BMC or Lean Canvas ViewSpec."""
    templates = request.app.state.templates
    decoded_iri = unquote(spec_iri)
    try:
        focus_iri = _validate_opt_iri(focus)
        lens_iri = _validate_opt_iri(lens)
    except ValueError:
        return HTMLResponse(content='<div class="editor-empty"><p>Invalid focus or lens IRI.</p></div>', status_code=400)

    spec = await view_spec_service.get_view_spec_by_iri(decoded_iri, user_id=user.id)
    if not spec:
        return HTMLResponse(content='<div class="editor-empty"><p>View spec not found.</p></div>', status_code=404)

    type_iri = spec.target_class
    type_labels = await label_service.resolve_batch([type_iri]) if type_iri else {}
    type_label = type_labels.get(type_iri, type_iri or "Objects")
    encoded_spec_iri = quote(decoded_iri, safe="")
    pag_extra = _build_pag_extra(
        focus=focus_iri, lens=lens_iri, context_iri=context_iri, context_var=context_var,
    )
    bmc_data_url = _append_url_params(
        f"/browser/views/bmc/{encoded_spec_iri}/data",
        focus=focus_iri, lens=lens_iri, context_iri=context_iri, context_var=context_var,
    )

    section_prop, canvas_prop = (
        await view_spec_service._detect_bmc_sections(type_iri)
        if type_iri else (None, None)
    )
    if section_prop is None:
        context = {
            "request": request,
            "error_message": "This view's target type has no 9-section canvas property.",
            "sections": [],
            "section_types": {},
            "total": 0,
            "spec": spec,
            "spec_iri_encoded": encoded_spec_iri,
            "type_label": type_label,
            "type_iri": type_iri,
            "view_type": "bmc",
            "renderer": "bmc",
            "source_model": spec.source_model,
            "dashboard_mode": dashboard_mode,
            "is_generic": False,
            "current_filter": filter,
            "sort_col": "",
            "sort_dir": "asc",
            "pagination_base_url": f"/browser/views/bmc/{encoded_spec_iri}",
            "pag_extra": pag_extra,
        }
        return _view_response(templates, request, "browser/bmc_view.html", context, embed=embed, embed_kind="bmc")

    scope_filter = _spec_context_scope_filter(
        spec, context_iri, context_var, focus_iri=focus_iri, lens_iri=lens_iri,
    )
    bmc_result = await view_spec_service.execute_bmc_query(
        type_iri, section_prop, canvas_prop, scope_filter=scope_filter,
    )
    context = {
        "request": request,
        "sections": bmc_result["sections"],
        "section_types": bmc_result["section_types"],
        "content_predicate": bmc_result.get("content_predicate", "urn:sempkm:model:business-planning:sectionContent"),
        "total": bmc_result["total"],
        "bmc_data_url": bmc_data_url,
        "spec": spec,
        "spec_iri_encoded": encoded_spec_iri,
        "type_label": type_label,
        "type_iri": type_iri,
        "view_type": "bmc",
        "renderer": "bmc",
        "source_model": spec.source_model,
        "dashboard_mode": dashboard_mode,
        "is_generic": False,
        "current_filter": filter,
        "sort_col": "",
        "sort_dir": "asc",
        "pagination_base_url": f"/browser/views/bmc/{encoded_spec_iri}",
        "pag_extra": pag_extra,
    }
    if embed:
        return _embed_response(templates, request, "browser/bmc_view.html", context, embed_kind="bmc")
    return templates.TemplateResponse(request, "browser/bmc_view.html", context)


@router.get("/okr/{spec_iri:path}/data")
async def okr_spec_data(
    request: Request,
    spec_iri: str,
    context_iri: str = Query(default=""),
    context_var: str = Query(default=""),
    focus: str = Query(default=""),
    lens: str = Query(default=""),
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
):
    """Return JSON OKR progress data for a model-declared OKR ViewSpec."""
    decoded_iri = unquote(spec_iri)
    try:
        focus_iri = _validate_opt_iri(focus)
        lens_iri = _validate_opt_iri(lens)
    except ValueError:
        return JSONResponse(content={"error": "Invalid focus or lens IRI"}, status_code=400)

    spec = await view_spec_service.get_view_spec_by_iri(decoded_iri, user_id=user.id)
    if not spec or not spec.target_class:
        return JSONResponse(content={"objectives": [], "ungrouped": [], "total": 0}, status_code=404 if not spec else 200)

    current_prop, target_prop, unit_prop, objective_prop = await view_spec_service._detect_okr_structure(spec.target_class)
    if current_prop is None or target_prop is None:
        return JSONResponse(content={"objectives": [], "ungrouped": [], "total": 0})

    scope_filter = _spec_context_scope_filter(
        spec, context_iri, context_var, focus_iri=focus_iri, lens_iri=lens_iri,
    )
    result = await view_spec_service.execute_okr_query(
        spec.target_class, current_prop, target_prop, unit_prop, objective_prop, scope_filter=scope_filter,
    )
    return JSONResponse(content=result)


@router.get("/okr/{spec_iri:path}")
async def okr_spec_view(
    request: Request,
    spec_iri: str,
    filter: str = Query(default=""),
    context_iri: str = Query(default=""),
    context_var: str = Query(default=""),
    focus: str = Query(default=""),
    lens: str = Query(default=""),
    dashboard_mode: int = Query(default=0),
    embed: int = Query(default=0),
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
    label_service: LabelService = Depends(get_label_service),
):
    """Render an OKR Progress ViewSpec."""
    templates = request.app.state.templates
    decoded_iri = unquote(spec_iri)
    try:
        focus_iri = _validate_opt_iri(focus)
        lens_iri = _validate_opt_iri(lens)
    except ValueError:
        return HTMLResponse(content='<div class="editor-empty"><p>Invalid focus or lens IRI.</p></div>', status_code=400)

    spec = await view_spec_service.get_view_spec_by_iri(decoded_iri, user_id=user.id)
    if not spec:
        return HTMLResponse(content='<div class="editor-empty"><p>View spec not found.</p></div>', status_code=404)

    type_iri = spec.target_class
    type_labels = await label_service.resolve_batch([type_iri]) if type_iri else {}
    type_label = type_labels.get(type_iri, type_iri or "Objects")
    encoded_spec_iri = quote(decoded_iri, safe="")
    pag_extra = _build_pag_extra(
        focus=focus_iri, lens=lens_iri, context_iri=context_iri, context_var=context_var,
    )
    okr_data_url = _append_url_params(
        f"/browser/views/okr/{encoded_spec_iri}/data",
        focus=focus_iri, lens=lens_iri, context_iri=context_iri, context_var=context_var,
    )

    current_prop, target_prop, unit_prop, objective_prop = (
        await view_spec_service._detect_okr_structure(type_iri)
        if type_iri else (None, None, None, None)
    )
    if current_prop is None or target_prop is None:
        context = {
            "request": request,
            "error_message": "This view's target type has no OKR progress properties.",
            "objectives": [],
            "ungrouped": [],
            "total": 0,
            "has_structure": False,
            "spec": spec,
            "spec_iri_encoded": encoded_spec_iri,
            "type_label": type_label,
            "type_iri": type_iri,
            "view_type": "okr",
            "renderer": "okr",
            "source_model": spec.source_model,
            "dashboard_mode": dashboard_mode,
            "is_generic": False,
            "current_filter": filter,
            "sort_col": "",
            "sort_dir": "asc",
            "pagination_base_url": f"/browser/views/okr/{encoded_spec_iri}",
            "pag_extra": pag_extra,
        }
        return _view_response(templates, request, "browser/okr_view.html", context, embed=embed, embed_kind="okr")

    scope_filter = _spec_context_scope_filter(
        spec, context_iri, context_var, focus_iri=focus_iri, lens_iri=lens_iri,
    )
    okr_result = await view_spec_service.execute_okr_query(
        type_iri, current_prop, target_prop, unit_prop, objective_prop, scope_filter=scope_filter,
    )
    context = {
        "request": request,
        "objectives": okr_result["objectives"],
        "ungrouped": okr_result["ungrouped"],
        "total": okr_result["total"],
        "has_structure": True,
        "okr_data_url": okr_data_url,
        "spec": spec,
        "spec_iri_encoded": encoded_spec_iri,
        "type_label": type_label,
        "type_iri": type_iri,
        "view_type": "okr",
        "renderer": "okr",
        "source_model": spec.source_model,
        "dashboard_mode": dashboard_mode,
        "is_generic": False,
        "current_filter": filter,
        "sort_col": "",
        "sort_dir": "asc",
        "pagination_base_url": f"/browser/views/okr/{encoded_spec_iri}",
        "pag_extra": pag_extra,
    }
    if embed:
        return _embed_response(templates, request, "browser/okr_view.html", context, embed_kind="okr")
    return templates.TemplateResponse(request, "browser/okr_view.html", context)


@router.get("/decision-matrix/{spec_iri:path}/data")
async def decision_matrix_spec_data(
    request: Request,
    spec_iri: str,
    context_iri: str = Query(default=""),
    context_var: str = Query(default=""),
    focus: str = Query(default=""),
    lens: str = Query(default=""),
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
):
    """Return JSON Decision Matrix data for a model-declared Decision Matrix ViewSpec."""
    decoded_iri = unquote(spec_iri)
    try:
        focus_iri = _validate_opt_iri(focus)
        lens_iri = _validate_opt_iri(lens)
    except ValueError:
        return JSONResponse(content={"error": "Invalid focus or lens IRI"}, status_code=400)

    spec = await view_spec_service.get_view_spec_by_iri(decoded_iri, user_id=user.id)
    if not spec or not spec.target_class:
        return JSONResponse(content={"alternatives": [], "criteria": [], "total_scores": 0}, status_code=404 if not spec else 200)

    value_prop, alt_prop, crit_prop, _ = await view_spec_service._detect_decision_matrix_structure(spec.target_class)
    if value_prop is None:
        return JSONResponse(content={"alternatives": [], "criteria": [], "total_scores": 0})

    scope_filter = _spec_context_scope_filter(
        spec, context_iri, context_var, focus_iri=focus_iri, lens_iri=lens_iri, subject_var="?score",
    )
    result = await view_spec_service.execute_decision_matrix_query(
        spec.target_class, value_prop, alt_prop, crit_prop, scope_filter=scope_filter,
    )
    return JSONResponse(content=result)


@router.get("/decision-matrix/{spec_iri:path}")
async def decision_matrix_spec_view(
    request: Request,
    spec_iri: str,
    filter: str = Query(default=""),
    context_iri: str = Query(default=""),
    context_var: str = Query(default=""),
    focus: str = Query(default=""),
    lens: str = Query(default=""),
    dashboard_mode: int = Query(default=0),
    embed: int = Query(default=0),
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
    label_service: LabelService = Depends(get_label_service),
):
    """Render a Decision Matrix Scoring ViewSpec."""
    templates = request.app.state.templates
    decoded_iri = unquote(spec_iri)
    try:
        focus_iri = _validate_opt_iri(focus)
        lens_iri = _validate_opt_iri(lens)
    except ValueError:
        return HTMLResponse(content='<div class="editor-empty"><p>Invalid focus or lens IRI.</p></div>', status_code=400)

    spec = await view_spec_service.get_view_spec_by_iri(decoded_iri, user_id=user.id)
    if not spec:
        return HTMLResponse(content='<div class="editor-empty"><p>View spec not found.</p></div>', status_code=404)

    type_iri = spec.target_class
    type_labels = await label_service.resolve_batch([type_iri]) if type_iri else {}
    type_label = type_labels.get(type_iri, type_iri or "Objects")
    encoded_spec_iri = quote(decoded_iri, safe="")
    pag_extra = _build_pag_extra(
        focus=focus_iri, lens=lens_iri, context_iri=context_iri, context_var=context_var,
    )
    dm_data_url = _append_url_params(
        f"/browser/views/decision-matrix/{encoded_spec_iri}/data",
        focus=focus_iri, lens=lens_iri, context_iri=context_iri, context_var=context_var,
    )

    value_prop, alt_prop, crit_prop, _ = (
        await view_spec_service._detect_decision_matrix_structure(type_iri)
        if type_iri else (None, None, None, None)
    )
    if value_prop is None:
        context = {
            "request": request,
            "error_message": "This view's target type has no Decision Matrix scoring properties.",
            "alternatives": [],
            "criteria": [],
            "total_scores": 0,
            "has_structure": False,
            "spec": spec,
            "spec_iri_encoded": encoded_spec_iri,
            "type_label": type_label,
            "type_iri": type_iri,
            "view_type": "decision-matrix",
            "renderer": "decision-matrix",
            "source_model": spec.source_model,
            "dashboard_mode": dashboard_mode,
            "is_generic": False,
            "current_filter": filter,
            "sort_col": "",
            "sort_dir": "asc",
            "pagination_base_url": f"/browser/views/decision-matrix/{encoded_spec_iri}",
            "pag_extra": pag_extra,
        }
        return _view_response(templates, request, "browser/decision_matrix_view.html", context, embed=embed, embed_kind="decision-matrix")

    scope_filter = _spec_context_scope_filter(
        spec, context_iri, context_var, focus_iri=focus_iri, lens_iri=lens_iri, subject_var="?score",
    )
    dm_result = await view_spec_service.execute_decision_matrix_query(
        type_iri, value_prop, alt_prop, crit_prop, scope_filter=scope_filter,
    )
    context = {
        "request": request,
        "alternatives": dm_result["alternatives"],
        "criteria": dm_result["criteria"],
        "total_scores": dm_result["total_scores"],
        "has_structure": True,
        "dm_data_url": dm_data_url,
        "spec": spec,
        "spec_iri_encoded": encoded_spec_iri,
        "type_label": type_label,
        "type_iri": type_iri,
        "view_type": "decision-matrix",
        "renderer": "decision-matrix",
        "source_model": spec.source_model,
        "dashboard_mode": dashboard_mode,
        "is_generic": False,
        "current_filter": filter,
        "sort_col": "",
        "sort_dir": "asc",
        "pagination_base_url": f"/browser/views/decision-matrix/{encoded_spec_iri}",
        "pag_extra": pag_extra,
    }
    if embed:
        return _embed_response(templates, request, "browser/decision_matrix_view.html", context, embed_kind="decision-matrix")
    return templates.TemplateResponse(request, "browser/decision_matrix_view.html", context)


async def _render_tree_detail(
    request: Request,
    node_uri: str,
    type_iri: str,
    section: str,
    view_spec_service: ViewSpecService,
):
    templates = request.app.state.templates
    decoded_uri = unquote(node_uri).strip()
    try:
        safe_iri(decoded_uri)
    except ValueError:
        return HTMLResponse(
            content='<div class="zt-detail-error">Invalid note URI</div>',
            status_code=400,
        )

    detail = await view_spec_service.get_tree_node_detail(
        decoded_uri,
        type_iri=type_iri or None,
        section=section,
    )
    context = {
        "request": request,
        "detail": detail,
        "node_uri": decoded_uri,
        "node_uri_encoded": quote(decoded_uri, safe=""),
    }
    return templates.TemplateResponse(request, "browser/partials/tree_detail.html", context)


@router.get("/tree/detail")
async def tree_detail_query(
    request: Request,
    uri: str = Query(...),
    type: str = Query(default=""),
    section: str = Query(default=""),
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
):
    """Render the Zettel Tree Viewer right-hand detail pane via ``?uri=...``."""
    return await _render_tree_detail(request, uri, type, section, view_spec_service)


@router.get("/tree/detail/{node_uri:path}")
async def tree_detail_path(
    request: Request,
    node_uri: str,
    type: str = Query(default=""),
    section: str = Query(default=""),
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
):
    """Render the Zettel Tree Viewer right-hand detail pane via path parameter."""
    return await _render_tree_detail(request, node_uri, type, section, view_spec_service)


@router.get("/tree/{spec_iri:path}")
async def tree_spec_view(
    request: Request,
    spec_iri: str,
    filter: str = Query(default=""),
    section: str = Query(default=""),
    selected: str = Query(default=""),
    density: str = Query(default="title"),
    context_iri: str = Query(default=""),
    context_var: str = Query(default=""),
    focus: str = Query(default=""),
    lens: str = Query(default=""),
    dashboard_mode: int = Query(default=0),
    embed: int = Query(default=0),
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
    label_service: LabelService = Depends(get_label_service),
    icon_svc: IconService = Depends(get_icon_service),
):
    """Render a model-declared Zettel Tree ViewSpec (e.g. Trains of Thought)."""
    templates = request.app.state.templates
    decoded_iri = unquote(spec_iri)
    try:
        focus_iri = _validate_opt_iri(focus)
        lens_iri = _validate_opt_iri(lens)
    except ValueError:
        return HTMLResponse(
            content='<div class="editor-empty"><p>Invalid focus or lens IRI.</p></div>',
            status_code=400,
        )

    spec = await view_spec_service.get_view_spec_by_iri(decoded_iri, user_id=user.id)
    if not spec:
        return HTMLResponse(
            content='<div class="editor-empty"><p>View spec not found.</p></div>',
            status_code=404,
        )

    type_iri = spec.target_class
    type_labels = await label_service.resolve_batch([type_iri]) if type_iri else {}
    type_label = type_labels.get(type_iri, type_iri or "Permanent Notes")
    encoded_spec_iri = quote(decoded_iri, safe="")

    scope_filter = _spec_context_scope_filter(
        spec, context_iri, context_var, focus_iri=focus_iri, lens_iri=lens_iri,
    )
    tree_result = await view_spec_service.execute_tree_query(
        type_iri=type_iri or None,
        section=section,
        filter_text=filter,
        scope_filter=scope_filter,
        icon_service=icon_svc,
    )

    pag_extra = _build_pag_extra(
        focus=focus_iri, lens=lens_iri, context_iri=context_iri, context_var=context_var,
    )

    context = {
        "request": request,
        "sections": tree_result["sections"],
        "available_sections": tree_result["available_sections"],
        "available_structures": tree_result["available_structures"],
        "total_notes": tree_result["total_notes"],
        "has_sequence_or_chain": tree_result["has_sequence_or_chain"],
        "current_section": section,
        "selected_uri": selected,
        "density": density if density in ("title", "excerpt") else "title",
        "tree_base_url": f"/browser/views/tree/{encoded_spec_iri}",
        "spec": spec,
        "spec_iri_encoded": encoded_spec_iri,
        "type_label": type_label,
        "type_iri": type_iri,
        "view_type": "tree",
        "renderer": "tree",
        "source_model": spec.source_model,
        "dashboard_mode": dashboard_mode,
        "is_generic": False,
        "current_filter": filter,
        "sort_col": "",
        "sort_dir": "asc",
        "page_size": 25,
        "pagination_base_url": f"/browser/views/tree/{encoded_spec_iri}",
        "pag_extra": pag_extra,
    }
    if embed:
        return _embed_response(templates, request, "browser/tree_view.html", context, embed_kind="tree")
    return templates.TemplateResponse(request, "browser/tree_view.html", context)


def _build_custom_effective_spec(
    spec: ViewSpec,
    context_iri: str,
    context_var: str,
    focus_iri: str,
    lens_iri: str,
) -> ViewSpec:
    effective = spec
    if context_iri and context_var and spec.sparql_query:
        modified = inject_values_binding(spec.sparql_query, context_var, context_iri)
        if modified != spec.sparql_query:
            effective = ViewSpec(
                spec_iri=spec.spec_iri,
                label=spec.label,
                target_class=spec.target_class,
                renderer_type=spec.renderer_type,
                sparql_query=modified,
                columns=spec.columns,
                sort_default=spec.sort_default,
                card_title=spec.card_title,
                card_subtitle=spec.card_subtitle,
                source_model=spec.source_model,
                parameters=list(spec.parameters),
            )
    if focus_iri or lens_iri:
        effective = apply_view_bindings(
            effective,
            focus_iri=focus_iri or None,
            lens_iri=lens_iri or None,
        )
    return effective


@router.get("/{renderer_type}/{spec_iri:path}/data")
async def custom_renderer_data(
    request: Request,
    renderer_type: str,
    spec_iri: str,
    filter: str = Query(default=""),
    context_iri: str = Query(default=""),
    context_var: str = Query(default=""),
    focus: str = Query(default=""),
    lens: str = Query(default=""),
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
):
    """Return JSON query bindings for a model-contributed custom renderer ViewSpec."""
    handler = await view_spec_service.ensure_renderer_registered(renderer_type)
    if not handler or not handler.get("custom"):
        return JSONResponse(content={"error": "Custom renderer not found"}, status_code=404)

    decoded_iri = unquote(spec_iri)
    try:
        focus_iri = _validate_opt_iri(focus)
        lens_iri = _validate_opt_iri(lens)
    except ValueError:
        return JSONResponse(content={"error": "Invalid focus or lens IRI"}, status_code=400)

    spec = await view_spec_service.get_view_spec_by_iri(decoded_iri, user_id=user.id)
    if not spec:
        return JSONResponse(content={"error": "View spec not found"}, status_code=404)

    effective = _build_custom_effective_spec(
        spec, context_iri, context_var, focus_iri, lens_iri
    )
    result = await view_spec_service.execute_custom_query(
        effective, filter_text=filter
    )
    return JSONResponse(content={
        "spec_iri": spec.spec_iri,
        "type_iri": spec.target_class,
        "model_id": handler.get("model_id") or spec.source_model,
        "renderer": renderer_type,
        "element": handler.get("element") or "",
        **result,
    })


@router.get("/kanban/{spec_iri:path}")
@router.get("/calendar/{spec_iri:path}")
@router.get("/timeline/{spec_iri:path}")
@router.get("/map/{spec_iri:path}")
async def schema_driven_spec_view(
    request: Request,
    spec_iri: str,
    filter: str = Query(default=""),
    focus: str = Query(default=""),
    lens: str = Query(default=""),
    dashboard_mode: int = Query(default=0),
    embed: int = Query(default=0),
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
    label_service: LabelService = Depends(get_label_service),
    shapes_service: ShapesService = Depends(get_shapes_service),
    query_service: QueryService = Depends(get_query_service),
    icon_svc: IconService = Depends(get_icon_service),
):
    """Render a model-declared kanban, calendar, timeline, or map ViewSpec.

    Delegates to generic_view using the ViewSpec's target_class so model specs
    (such as PPV Kanban boards) work seamlessly both in tabs, dashboards, and embeds.
    """
    decoded_iri = unquote(spec_iri)
    path_parts = request.url.path.strip("/").split("/")
    renderer = path_parts[2] if len(path_parts) >= 3 else "kanban"
    spec = await view_spec_service.get_view_spec_by_iri(decoded_iri, user_id=user.id)
    if not spec:
        return HTMLResponse(
            content='<div class="editor-empty"><p>View spec not found.</p></div>',
            status_code=404,
        )
    return await generic_view(
        request=request,
        renderer=renderer,
        type=spec.target_class or "",
        scope_query="",
        page=1,
        page_size=25,
        sort="",
        dir="asc",
        filter=filter,
        group_by="",
        section="",
        selected="",
        density="title",
        embed=embed,
        focus=focus,
        lens=lens,
        user=user,
        view_spec_service=view_spec_service,
        label_service=label_service,
        shapes_service=shapes_service,
        query_service=query_service,
        icon_svc=icon_svc,
    )


@router.get("/{renderer_type}/{spec_iri:path}")
async def custom_renderer_view(
    request: Request,
    renderer_type: str,
    spec_iri: str,
    filter: str = Query(default=""),
    context_iri: str = Query(default=""),
    context_var: str = Query(default=""),
    focus: str = Query(default=""),
    lens: str = Query(default=""),
    dashboard_mode: int = Query(default=0),
    embed: int = Query(default=0),
    user: User = Depends(get_current_user),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
    label_service: LabelService = Depends(get_label_service),
):
    """Render a model-declared custom renderer ViewSpec (Web Component or Jinja template)."""
    from app.config import settings
    from app.models.loader import resolve_component_asset_path
    from app.models.manifest import CUSTOM_ELEMENT_TAG_RE
    from app.models.paths import resolve_model_dir

    handler = await view_spec_service.ensure_renderer_registered(renderer_type)
    if not handler or not handler.get("custom"):
        return HTMLResponse(
            content='<div class="editor-empty"><p>View renderer not found.</p></div>',
            status_code=404,
        )

    templates = request.app.state.templates
    decoded_iri = unquote(spec_iri)
    try:
        focus_iri = _validate_opt_iri(focus)
        lens_iri = _validate_opt_iri(lens)
    except ValueError:
        return HTMLResponse(
            content='<div class="editor-empty"><p>Invalid focus or lens IRI.</p></div>',
            status_code=400,
        )

    spec = await view_spec_service.get_view_spec_by_iri(decoded_iri, user_id=user.id)
    if not spec:
        return HTMLResponse(
            content='<div class="editor-empty"><p>View spec not found.</p></div>',
            status_code=404,
        )

    effective = _build_custom_effective_spec(
        spec, context_iri, context_var, focus_iri, lens_iri
    )
    query_result = await view_spec_service.execute_custom_query(
        effective, filter_text=filter
    )

    type_iri = spec.target_class
    type_labels = await label_service.resolve_batch([type_iri]) if type_iri else {}
    type_label = type_labels.get(type_iri, type_iri or "Objects")
    encoded_spec_iri = quote(decoded_iri, safe="")
    model_id = handler.get("model_id") or spec.source_model or ""
    raw_element = handler.get("element") or ""
    element_tag = raw_element if (raw_element and CUSTOM_ELEMENT_TAG_RE.match(raw_element)) else ""

    pag_extra = _build_pag_extra(
        focus=focus_iri, lens=lens_iri, context_iri=context_iri, context_var=context_var
    )
    custom_data_url = _append_url_params(
        f"/browser/views/{quote(renderer_type, safe='')}/{encoded_spec_iri}/data",
        focus=focus_iri, lens=lens_iri, context_iri=context_iri, context_var=context_var,
    )

    template_path = handler.get("template") or DEFAULT_CUSTOM_ELEMENT_TEMPLATE
    context = {
        "request": request,
        "spec": spec,
        "spec_iri": decoded_iri,
        "spec_iri_encoded": encoded_spec_iri,
        "type_label": type_label,
        "type_iri": type_iri,
        "model_id": model_id,
        "element_tag": element_tag,
        "view_type": renderer_type,
        "renderer": renderer_type,
        "source_model": spec.source_model,
        "dashboard_mode": dashboard_mode,
        "is_generic": False,
        "bindings": query_result["bindings"],
        "bindings_json": json.dumps(query_result["bindings"]),
        "columns": query_result["columns"],
        "columns_json": json.dumps(query_result["columns"]),
        "total": query_result["total"],
        "current_filter": filter,
        "sort_col": "",
        "sort_dir": "asc",
        "page_size": 25,
        "pagination_base_url": f"/browser/views/{quote(renderer_type, safe='')}/{encoded_spec_iri}",
        "pag_extra": pag_extra,
        "custom_data_url": custom_data_url,
    }

    if template_path != DEFAULT_CUSTOM_ELEMENT_TEMPLATE:
        model_dir = resolve_model_dir(
            model_id, extra_dirs=[settings.marketplace_models_dir]
        )
        if model_dir is None:
            return HTMLResponse(
                content='<div class="editor-empty"><p>Model directory not found for custom renderer.</p></div>',
                status_code=404,
            )
        try:
            resolved_tpl = resolve_component_asset_path(
                model_dir,
                template_path,
                expected_exts=(".html",),
                require_components_dir=False,
            )
            tpl_source = resolved_tpl.read_text(encoding="utf-8")
            sandbox_env = SandboxedEnvironment(autoescape=True)
            rendered = sandbox_env.from_string(tpl_source).render({
                "spec": spec,
                "spec_iri": decoded_iri,
                "spec_iri_encoded": encoded_spec_iri,
                "type_label": type_label,
                "type_iri": type_iri,
                "model_id": model_id,
                "element_tag": element_tag,
                "renderer": renderer_type,
                "bindings": query_result["bindings"],
                "columns": query_result["columns"],
                "total": query_result["total"],
                "current_filter": filter,
            })
            if embed:
                wrapper_context = {
                    "request": request,
                    "content": rendered,
                    "embed_kind": renderer_type,
                    "embed_title": getattr(spec, "label", "") if spec else "",
                }
                response = templates.TemplateResponse(
                    request, "browser/embed_wrapper.html", wrapper_context
                )
                response.headers["X-Embed-Mode"] = "1"
                return response
            return HTMLResponse(content=rendered)
        except (ValueError, FileNotFoundError) as exc:
            logger.warning("Custom renderer template error for '%s': %s", renderer_type, exc)
            return HTMLResponse(
                content='<div class="editor-empty"><p>Custom renderer template unavailable.</p></div>',
                status_code=404,
            )

    if embed:
        return _embed_response(
            templates,
            request,
            DEFAULT_CUSTOM_ELEMENT_TEMPLATE,
            context,
            embed_kind=renderer_type,
        )
    return templates.TemplateResponse(request, DEFAULT_CUSTOM_ELEMENT_TEMPLATE, context)
