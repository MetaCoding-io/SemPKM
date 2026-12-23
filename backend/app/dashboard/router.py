"""Dashboard router — rendering and API endpoints for DashboardSpec.

Provides:
- GET /browser/dashboard/new — dashboard builder form (create mode)
- GET /browser/dashboard/{id}/edit — dashboard builder form (edit mode)
- GET /browser/dashboard/{id} — render dashboard page (htmx partial)
- GET /browser/dashboard/{id}/block/{index} — render individual block
- GET /browser/dashboard/{id}/block/{index}/checkin — one day of a daily-checkin block
- GET /browser/dashboard/{id}/block/{index}/slot/{slot_name} — render curated SHACL slot form
- GET /browser/dashboard/shapes/fields — list SHACL fields & compatible widgets for a type
- GET /api/dashboard — list user's dashboards (JSON)
- POST /api/dashboard — create dashboard (JSON)
- PATCH /api/dashboard/{id} — update dashboard (JSON)
- DELETE /api/dashboard/{id} — delete dashboard
- GET /api/dashboards/{id}/rdf — export dashboard as Turtle or JSON-LD
- POST /api/dashboards/import-rdf — import dashboard from Turtle or JSON-LD
"""

import html as html_mod
import json
import logging
import re
import uuid
from datetime import date
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.dashboard.service import DashboardService, DashboardData
from app.config import settings
from app.dashboard.checkin import load_checkin, validate_checkin_config
from app.dashboard.periods import load_periods, validate_periods_config
from app.dashboard.quickentry import available_entries, validate_quickentry_config
from app.dashboard.sections import load_tab, validate_sections_config
from app.dashboard.tasklist import load_tasks, validate_tasklist_config
from app.dashboard.models import VALID_LAYOUTS, VALID_BLOCK_TYPES
from app.dashboard.registry import BLOCK_REGISTRY
from app.dashboard.migration import migrate_layout_to_gridstack
from app.dashboard.rdf_codec import (
    normalize_rdf_format,
    parse_dashboard_rdf,
    serialize_dashboard_rdf,
)
from app.dashboard.widgets import (
    get_widget,
    list_compatible_widgets,
    list_widgets,
    resolve_default_widget,
    validate_widget_compatibility,
)

logger = logging.getLogger(__name__)

browser_router = APIRouter(prefix="/browser/dashboard", tags=["dashboard"])
api_router = APIRouter(tags=["dashboard-api"])


# ---------------------------------------------------------------------------
# Layout definitions — CSS Grid template areas for each layout
# ---------------------------------------------------------------------------

LAYOUT_DEFINITIONS = {
    "single": {
        "css_class": "dashboard-layout-single",
        "slots": ["main"],
        "grid_template": '"main"',
        "columns": "1fr",
    },
    "sidebar-main": {
        "css_class": "dashboard-layout-sidebar-main",
        "slots": ["sidebar", "main"],
        "grid_template": '"sidebar main"',
        "columns": "300px 1fr",
    },
    "grid-2x2": {
        "css_class": "dashboard-layout-grid-2x2",
        "slots": ["top-left", "top-right", "bottom-left", "bottom-right"],
        "grid_template": '"top-left top-right" "bottom-left bottom-right"',
        "columns": "1fr 1fr",
    },
    "grid-3": {
        "css_class": "dashboard-layout-grid-3",
        "slots": ["left", "center", "right"],
        "grid_template": '"left center right"',
        "columns": "1fr 1fr 1fr",
    },
    "top-bottom": {
        "css_class": "dashboard-layout-top-bottom",
        "slots": ["top", "bottom"],
        "grid_template": '"top" "bottom"',
        "columns": "1fr",
    },
    "gridstack": {
        "css_class": "dashboard-layout-gridstack",
        "slots": ["canvas"],
        "grid_template": '"canvas"',
        "columns": "1fr",
    },
}


def _get_dashboard_service(request: Request) -> DashboardService:
    """Get dashboard service from app state."""
    return request.app.state.dashboard_service


def _schema_type_name(val) -> str:
    if isinstance(val, tuple):
        return "|".join(v.__name__ for v in val)
    return val.__name__


def _block_types_for_template() -> list[dict]:
    """Serialize BlockRegistry specs into dicts for the builder template."""
    result = []
    for spec in BLOCK_REGISTRY.all_specs():
        result.append({
            "type_name": spec.type_name,
            "label": spec.label,
            "icon": spec.icon,
            "category": spec.category,
            "default_w": spec.default_w,
            "default_h": spec.default_h,
            "config_schema": {k: _schema_type_name(v) for k, v in spec.config_schema.items()},
        })
    return result


def _widget_catalog_for_template() -> list[dict]:
    """Serialize WIDGET_CATALOG specs for the builder template."""
    return [
        {
            "name": w.name,
            "label": w.label,
            "description": w.description,
            "supports_multi": w.supports_multi,
            "default_options": w.default_options,
        }
        for w in list_widgets()
    ]


def _block_types_by_category() -> dict[str, list[dict]]:
    """Group block-type dicts by category for the builder palette."""
    cats: dict[str, list[dict]] = {}
    for bt in _block_types_for_template():
        cats.setdefault(bt["category"], []).append(bt)
    return cats


# ---------------------------------------------------------------------------
# Browser routes (htmx partials)
# ---------------------------------------------------------------------------


@browser_router.get("/explorer")
async def dashboard_explorer(
    request: Request,
    user: User = Depends(get_current_user),
):
    """Render DASHBOARDS section content for the explorer sidebar."""
    templates = request.app.state.templates
    service = _get_dashboard_service(request)
    dashboards = await service.list_for_user(user.id)
    context = {
        "request": request,
        "dashboards": dashboards,
    }
    return templates.TemplateResponse(
        request, "browser/dashboard_explorer.html", context
    )


@browser_router.get("/new")
async def dashboard_builder_new(
    request: Request,
    user: User = Depends(get_current_user),
):
    """Render dashboard builder form in create mode (empty fields)."""
    templates = request.app.state.templates
    context = {
        "request": request,
        "dashboard": None,
        "layout_definitions": LAYOUT_DEFINITIONS,
        "valid_block_types": sorted(VALID_BLOCK_TYPES),
        "block_types": _block_types_for_template(),
        "block_categories": _block_types_by_category(),
        "widget_catalog": _widget_catalog_for_template(),
    }
    return templates.TemplateResponse(
        request, "browser/dashboard_builder.html", context
    )


@browser_router.get("/shapes/fields")
async def get_shape_fields_for_slot(
    request: Request,
    type: str = Query(..., min_length=1, description="Target RDF class IRI"),
    user: User = Depends(get_current_user),
):
    """Return SHACL properties and compatible widget choices for a target class."""
    shapes_service = getattr(request.app.state, "shapes_service", None)
    if shapes_service is None:
        return JSONResponse(content={
            "target_class": type,
            "label": "",
            "fields": [],
            "widgets": _widget_catalog_for_template(),
        })

    form = await shapes_service.get_form_for_type(type)
    if not form:
        return JSONResponse(content={
            "target_class": type,
            "label": "",
            "fields": [],
            "widgets": _widget_catalog_for_template(),
        })

    fields_out = []
    for prop in form.properties:
        compatible = list_compatible_widgets(prop)
        fields_out.append({
            "path": prop.path,
            "name": prop.name,
            "datatype": prop.datatype,
            "target_class": prop.target_class,
            "in_values": prop.in_values,
            "required": bool(prop.min_count and prop.min_count > 0),
            "default_value": prop.default_value,
            "default_widget": resolve_default_widget(prop),
            "compatible_widgets": [w.name for w in compatible],
        })

    return JSONResponse(content={
        "target_class": form.target_class,
        "label": form.label,
        "fields": fields_out,
        "widgets": _widget_catalog_for_template(),
    })


@browser_router.get("/{dashboard_id}/edit")
async def dashboard_builder_edit(
    request: Request,
    dashboard_id: str,
    user: User = Depends(get_current_user),
):
    """Render dashboard builder form in edit mode (pre-populated fields)."""
    templates = request.app.state.templates
    service = _get_dashboard_service(request)

    try:
        did = uuid.UUID(dashboard_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid dashboard ID")

    dashboard = await service.get(did)
    if not dashboard:
        raise HTTPException(status_code=404, detail="Dashboard not found")

    context = {
        "request": request,
        "dashboard": dashboard,
        "layout_definitions": LAYOUT_DEFINITIONS,
        "valid_block_types": sorted(VALID_BLOCK_TYPES),
        "block_types": _block_types_for_template(),
        "block_categories": _block_types_by_category(),
        "widget_catalog": _widget_catalog_for_template(),
    }
    return templates.TemplateResponse(
        request, "browser/dashboard_builder.html", context
    )


@browser_router.get("/{dashboard_id}")
async def render_dashboard(
    request: Request,
    dashboard_id: str,
    embed: int = Query(default=0),
    user: User = Depends(get_current_user),
):
    """Render a dashboard page with GridStack layout and lazy-loaded blocks.

    If the dashboard uses a legacy CSS Grid layout, it is auto-migrated to
    GridStack positions on first access and the result is persisted.
    """
    templates = request.app.state.templates
    service = _get_dashboard_service(request)

    try:
        did = uuid.UUID(dashboard_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid dashboard ID")

    dashboard = await service.get(did)
    if not dashboard:
        raise HTTPException(status_code=404, detail="Dashboard not found")

    # --- Auto-migrate legacy layouts to GridStack on first access ----------
    blocks = dashboard.blocks
    if dashboard.layout != "gridstack":
        old_layout = dashboard.layout
        blocks = migrate_layout_to_gridstack(old_layout, blocks)
        logger.info(
            "Auto-migrated dashboard %s from layout '%s' to gridstack",
            dashboard.id, old_layout,
        )
        # Persist the migrated layout so future loads skip migration
        await service.update(
            did, user.id,
            layout="gridstack",
            blocks=blocks,
        )

    # Build flat block list with index + position for the template
    template_blocks = []
    for i, block in enumerate(blocks):
        template_blocks.append({
            "index": i,
            "type": block.get("type", "divider"),
            "config": block.get("config", {}),
            "x": block.get("x", 0),
            "y": block.get("y", 0),
            "w": block.get("w", 6),
            "h": block.get("h", 4),
        })

    context = {
        "request": request,
        "dashboard": dashboard,
        "blocks": template_blocks,
        "dashboard_id": dashboard_id,
    }

    if embed:
        fragment_html = templates.env.get_template(
            "browser/dashboard_page.html"
        ).render(context)
        wrapper_context = {
            "request": request,
            "content": fragment_html,
            "embed_kind": "dashboard",
            "embed_title": dashboard.name,
        }
        response = templates.TemplateResponse(
            request, "browser/embed_wrapper.html", wrapper_context
        )
        response.headers["X-Embed-Mode"] = "1"
        return response

    return templates.TemplateResponse(
        request, "browser/dashboard_page.html", context
    )


@browser_router.get("/{dashboard_id}/block/{block_index}/tasks")
async def render_task_list(
    request: Request,
    dashboard_id: uuid.UUID,
    block_index: int,
    day: date = Query(alias="date"),
    user: User = Depends(get_current_user),
):
    """Render a task-list block for the viewer's local date."""
    dashboard = await _get_dashboard_service(request).get(dashboard_id)
    if not dashboard or not 0 <= block_index < len(dashboard.blocks):
        raise HTTPException(status_code=404, detail="Block not found")
    block = dashboard.blocks[block_index]
    if block.get("type") != "task-list":
        raise HTTPException(status_code=400, detail="Not a task-list block")
    config = block.get("config", {})
    try:
        tabs = await load_tasks(request.app.state.triplestore_client, config, day)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return request.app.state.templates.TemplateResponse(
        request,
        "browser/partials/task_list.html",
        {
            "tabs": tabs,
            "config": config,
            "block_id": f"tasks-{dashboard_id}-{block_index}",
            "can_edit": user.role in ("owner", "member"),
        },
    )


@browser_router.get("/{dashboard_id}/block/{block_index}/section/{section_index}/{tab_index}")
async def render_section_tab(
    request: Request,
    dashboard_id: uuid.UUID,
    block_index: int,
    section_index: int,
    tab_index: int,
    user: User = Depends(get_current_user),
):
    """Render one tab of a sections block."""
    dashboard = await _get_dashboard_service(request).get(dashboard_id)
    if not dashboard or not 0 <= block_index < len(dashboard.blocks):
        raise HTTPException(status_code=404, detail="Block not found")
    block = dashboard.blocks[block_index]
    if block.get("type") != "sections":
        raise HTTPException(status_code=400, detail="Not a sections block")
    config = block.get("config", {})
    try:
        validate_sections_config(config)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    sections = config["sections"]
    if not 0 <= section_index < len(sections) or not 0 <= tab_index < len(
        sections[section_index]["tabs"]
    ):
        raise HTTPException(status_code=404, detail="Section not found")
    tab = sections[section_index]["tabs"][tab_index]
    context: dict = {"tab": tab, "tones": config.get("tones", {}), "labels": config.get("labels", {})}
    if tab.get("embed"):
        context["embed_url"] = _view_embed_url(tab["embed"], tab.get("renderer_type", "table"))
    else:
        try:
            context.update(await load_tab(
                request.app.state.view_spec_service, config, tab, user_id=user.id
            ))
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
    return request.app.state.templates.TemplateResponse(
        request, "browser/partials/sections_tab.html", context
    )


@browser_router.get("/{dashboard_id}/block/{block_index}/periods")
async def render_periods(
    request: Request,
    dashboard_id: uuid.UUID,
    block_index: int,
    day: date = Query(alias="date"),
    user: User = Depends(get_current_user),
):
    """Render a periods block for the viewer's local date."""
    dashboard = await _get_dashboard_service(request).get(dashboard_id)
    if not dashboard or not 0 <= block_index < len(dashboard.blocks):
        raise HTTPException(status_code=404, detail="Block not found")
    block = dashboard.blocks[block_index]
    if block.get("type") != "periods":
        raise HTTPException(status_code=400, detail="Not a periods block")
    try:
        periods = await load_periods(
            request.app.state.triplestore_client, block.get("config", {}), day
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return request.app.state.templates.TemplateResponse(
        request, "browser/partials/periods.html",
        {"periods": periods, "can_edit": user.role in ("owner", "member")},
    )


@browser_router.get("/{dashboard_id}/block/{block_index}/checkin")
async def render_checkin_day(
    request: Request,
    dashboard_id: uuid.UUID,
    block_index: int,
    day: date = Query(alias="date"),
    user: User = Depends(get_current_user),
):
    """Render one day of a daily-checkin block (the browser sends its local date)."""
    dashboard = await _get_dashboard_service(request).get(dashboard_id)
    if not dashboard or not 0 <= block_index < len(dashboard.blocks):
        raise HTTPException(status_code=404, detail="Block not found")
    block = dashboard.blocks[block_index]
    if block.get("type") != "daily-checkin":
        raise HTTPException(status_code=400, detail="Not a daily-checkin block")
    config = block.get("config", {})
    try:
        state = await load_checkin(
            request.app.state.triplestore_client, config, day, settings.base_namespace
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return request.app.state.templates.TemplateResponse(
        request,
        "browser/partials/daily_checkin.html",
        {
            "state": state,
            "config": config,
            "block_id": f"{dashboard_id}-{block_index}",
            "can_edit": user.role in ("owner", "member"),
        },
    )


@browser_router.get("/{dashboard_id}/block/{block_index}")
async def render_block(
    request: Request,
    dashboard_id: str,
    block_index: int,
    context_iri: str = Query(default=""),
    context_var: str = Query(default=""),
    user: User = Depends(get_current_user),
):
    """Render a single dashboard block by index.

    Block types:
    - view-embed: loads an existing view via htmx include
    - markdown: renders markdown to HTML
    - create-form: renders SHACL form for target class
    - object-embed: renders object detail
    - divider: renders <hr>
    """
    templates = request.app.state.templates
    service = _get_dashboard_service(request)

    try:
        did = uuid.UUID(dashboard_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid dashboard ID")

    dashboard = await service.get(did)
    if not dashboard:
        raise HTTPException(status_code=404, detail="Dashboard not found")

    if block_index < 0 or block_index >= len(dashboard.blocks):
        raise HTTPException(status_code=404, detail="Block not found")

    block = dashboard.blocks[block_index]
    block_type = block.get("type", "divider")
    config = block.get("config", {})

    if block_type == "markdown":
        content = config.get("content", "")
        return HTMLResponse(
            f'<div class="dashboard-block dashboard-block-markdown" data-md-block>'
            f'<script type="text/plain" class="md-source">{content}</script>'
            f'<div class="md-rendered">Loading\u2026</div></div>'
        )

    elif block_type == "view-embed":
        spec_iri = (config.get("spec_iri") or "").strip()
        renderer = (config.get("renderer_type") or "table").strip() or "table"
        height = config.get("height", "400px")
        emits_context = config.get("emits_context", False)
        listens_to_context = config.get("listens_to_context", "")
        view_url = _view_embed_url(spec_iri, renderer)
        # Forward context params from the slot re-fetch into the view URL
        if context_iri and listens_to_context:
            view_url += f"&context_iri={quote(context_iri, safe='')}&context_var={quote(listens_to_context, safe='')}"
        # Build data attributes for cross-view context
        data_attrs = ""
        if emits_context:
            data_attrs += ' data-emits-context="1"'
        if listens_to_context:
            data_attrs += f' data-listens-to-context="{listens_to_context}"'
            data_attrs += f' data-dashboard-id="{dashboard_id}"'
        return HTMLResponse(
            f'<div class="dashboard-block dashboard-block-view" style="height:{height};overflow:auto"'
            f'{data_attrs}'
            f' hx-get="{view_url}" hx-trigger="load" hx-swap="innerHTML">'
            f'<div class="dashboard-block-loading">Loading view...</div></div>'
        )

    elif block_type == "create-form":
        target_class = config.get("target_class", "")
        if not target_class:
            return HTMLResponse('<div class="dashboard-block dashboard-block-error">No target class configured</div>')
        form_url = f"/browser/objects/new?type={quote(target_class, safe='')}"
        return HTMLResponse(
            f'<div class="dashboard-block dashboard-block-form"'
            f' hx-get="{form_url}" hx-trigger="load" hx-swap="innerHTML">'
            f'<div class="dashboard-block-loading">Loading form...</div></div>'
        )

    elif block_type == "object-embed":
        object_iri = config.get("object_iri", "")
        mode = config.get("mode", "read")
        if not object_iri:
            return HTMLResponse('<div class="dashboard-block dashboard-block-error">No object configured</div>')
        obj_url = f"/browser/object/{quote(object_iri, safe='')}"
        return HTMLResponse(
            f'<div class="dashboard-block dashboard-block-object"'
            f' hx-get="{obj_url}" hx-trigger="load" hx-swap="innerHTML">'
            f'<div class="dashboard-block-loading">Loading object...</div></div>'
        )

    elif block_type == "divider":
        return HTMLResponse('<hr class="dashboard-block dashboard-block-divider">')

    elif block_type == "sparql-result":
        query = config.get("query", "")
        label = config.get("label", "Result")
        if not query:
            return HTMLResponse('<div class="dashboard-block dashboard-block-error">No query configured</div>')
        escaped_query = html_mod.escape(query, quote=True)
        escaped_label = html_mod.escape(label)
        return HTMLResponse(
            f'<div class="dashboard-block dashboard-block-sparql"'
            f' data-sparql-query="{escaped_query}" data-sparql-table>'
            f'<span class="dashboard-sparql-label">{escaped_label}</span>'
            f'<div class="sparql-table-container"></div></div>'
        )

    elif block_type == "stat-card":
        query = config.get("query", "")
        label = config.get("label", "")
        icon = config.get("icon", "hash")
        color = config.get("color", "")
        if not query:
            return HTMLResponse('<div class="dashboard-block dashboard-block-error">No query configured</div>')
        escaped_query = html_mod.escape(query, quote=True)
        escaped_label = html_mod.escape(label)
        escaped_icon = html_mod.escape(icon)
        color_style = f' style="color:{html_mod.escape(color)}"' if color else ""
        return HTMLResponse(
            f'<div class="dashboard-block dashboard-block-stat-card"'
            f' data-sparql-query="{escaped_query}">'
            f'<span class="stat-card-icon"><i data-lucide="{escaped_icon}"></i></span>'
            f'<span class="stat-card-label">{escaped_label}</span>'
            f'<span class="stat-card-value" data-stat-target{color_style}>\u2026</span>'
            f'</div>'
        )

    elif block_type == "chart":
        query = config.get("query", "")
        chart_type = config.get("chart_type", "bar")
        label = config.get("label", "")
        if not query:
            return HTMLResponse('<div class="dashboard-block dashboard-block-error">No query configured</div>')
        escaped_query = html_mod.escape(query, quote=True)
        escaped_type = html_mod.escape(chart_type)
        label_html = ""
        if label:
            label_html = f'<span class="chart-label">{html_mod.escape(label)}</span>'
        return HTMLResponse(
            f'<div class="dashboard-block dashboard-block-chart"'
            f' data-chart-query="{escaped_query}"'
            f' data-chart-type="{escaped_type}">'
            f'<canvas class="chart-canvas"></canvas>'
            f'{label_html}</div>'
        )

    elif block_type == "heading":
        text = config.get("text", "")
        level_str = config.get("level", "2")
        subtitle = config.get("subtitle", "")
        align = config.get("align", "left")
        # Clamp heading level to 1-4
        try:
            level = int(level_str)
        except (ValueError, TypeError):
            level = 2
        level = max(1, min(4, level))
        escaped_text = html_mod.escape(text)
        escaped_align = html_mod.escape(align)
        subtitle_html = ""
        if subtitle:
            subtitle_html = f'<p class="heading-subtitle">{html_mod.escape(subtitle)}</p>'
        return HTMLResponse(
            f'<div class="dashboard-block dashboard-block-heading"'
            f' style="text-align:{escaped_align}">'
            f'<h{level}>{escaped_text}</h{level}>'
            f'{subtitle_html}</div>'
        )

    elif block_type == "kpi-progress":
        query = config.get("query", "")
        label = config.get("label", "KPI Progress")
        target = config.get("target", 100)
        unit = config.get("unit", "")
        icon = config.get("icon", "gauge")
        color = config.get("color", "")
        thresholds = config.get("thresholds") or {}
        if not query:
            return HTMLResponse(
                '<div class="dashboard-block dashboard-block-error">'
                'No query configured</div>'
            )
        escaped_query = html_mod.escape(query, quote=True)
        escaped_label = html_mod.escape(str(label))
        escaped_unit = html_mod.escape(str(unit), quote=True)
        escaped_icon = html_mod.escape(str(icon), quote=True)
        escaped_thresholds = html_mod.escape(json.dumps(thresholds), quote=True)
        target_str = html_mod.escape(str(target), quote=True)
        color_attr = f' data-kpi-color="{html_mod.escape(str(color), quote=True)}"' if color else ""
        unit_suffix = f" {html_mod.escape(str(unit))}" if unit else ""
        return HTMLResponse(
            f'<div class="dashboard-block dashboard-block-kpi-progress"'
            f' data-sparql-query="{escaped_query}"'
            f' data-kpi-progress'
            f' data-kpi-target="{target_str}"'
            f' data-kpi-unit="{escaped_unit}"'
            f' data-kpi-thresholds="{escaped_thresholds}"{color_attr}>'
            f'<div class="kpi-progress-header">'
            f'<span class="kpi-progress-icon"><i data-lucide="{escaped_icon}" aria-hidden="true"></i></span>'
            f'<span class="kpi-progress-label">{escaped_label}</span>'
            f'<span class="kpi-progress-value" data-kpi-value>\u2026</span>'
            f'</div>'
            f'<div class="kpi-progress-track" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0">'
            f'<div class="kpi-progress-fill" data-kpi-fill></div>'
            f'</div>'
            f'<div class="kpi-progress-meta">'
            f'<span class="kpi-progress-pct" data-kpi-pct>0%</span>'
            f'<span class="kpi-progress-target">Target: {target_str}{unit_suffix}</span>'
            f'</div>'
            f'</div>'
        )

    elif block_type == "sections":
        try:
            validate_sections_config(config)
        except ValueError as exc:
            return HTMLResponse(
                '<div class="dashboard-block dashboard-block-error">'
                f'{html_mod.escape(str(exc))}</div>'
            )
        return templates.TemplateResponse(
            request,
            "browser/partials/sections_block.html",
            {
                "config": config,
                "url": f"/browser/dashboard/{did}/block/{block_index}/section",
                "can_edit": user.role in ("owner", "member"),
            },
        )

    elif block_type == "periods":
        try:
            validate_periods_config(config)
        except ValueError as exc:
            return HTMLResponse(
                '<div class="dashboard-block dashboard-block-error">'
                f'{html_mod.escape(str(exc))}</div>'
            )
        return templates.TemplateResponse(
            request,
            "browser/partials/review_block_shell.html",
            {"kind": "periods", "config": config,
             "url": f"/browser/dashboard/{did}/block/{block_index}/periods"},
        )

    elif block_type == "quick-entry":
        try:
            validate_quickentry_config(config)
        except ValueError as exc:
            return HTMLResponse(
                '<div class="dashboard-block dashboard-block-error">'
                f'{html_mod.escape(str(exc))}</div>'
            )
        shapes = getattr(request.app.state, "shapes_service", None)
        return templates.TemplateResponse(
            request,
            "browser/partials/quick_entry.html",
            {
                "entries": await available_entries(shapes, config),
                "block_id": f"quick-{did}-{block_index}",
                "can_edit": user.role in ("owner", "member"),
            },
        )

    elif block_type == "task-list":
        try:
            validate_tasklist_config(config)
        except ValueError as exc:
            return HTMLResponse(
                '<div class="dashboard-block dashboard-block-error">'
                f'{html_mod.escape(str(exc))}</div>'
            )
        return templates.TemplateResponse(
            request,
            "browser/partials/task_list_shell.html",
            {"config": config, "url": f"/browser/dashboard/{did}/block/{block_index}/tasks"},
        )

    elif block_type == "daily-checkin":
        try:
            validate_checkin_config(config)
        except ValueError as exc:
            return HTMLResponse(
                '<div class="dashboard-block dashboard-block-error">'
                f'{html_mod.escape(str(exc))}</div>'
            )
        return templates.TemplateResponse(
            request,
            "browser/partials/daily_checkin_shell.html",
            {"config": config, "url": f"/browser/dashboard/{did}/block/{block_index}/checkin"},
        )

    elif block_type == "action-bar":
        buttons = config.get("buttons", [])
        title = config.get("title", "")
        align = config.get("align", "left")
        if align not in ("left", "center", "right"):
            align = "left"
        title_html = (
            f'<span class="action-bar-title">{html_mod.escape(str(title))}</span>'
            if title else ""
        )
        btns_html_parts = []
        dashboard_ids = await _dashboard_ids_by_name(service, dashboard, buttons)
        for btn in buttons:
            if not isinstance(btn, dict):
                continue
            b_label = html_mod.escape(str(btn.get("label", "Action")))
            b_action = html_mod.escape(str(btn.get("action", "")), quote=True)
            raw_target = str(btn.get("target", ""))
            b_disabled = ""
            if btn.get("action") == "open-dashboard" and not _is_uuid(raw_target):
                raw_target = dashboard_ids.get(raw_target, "")
                if not raw_target:
                    b_disabled = ' disabled title="Dashboard not found"'
            b_target = html_mod.escape(raw_target, quote=True)
            b_icon = str(btn.get("icon", "")).strip()
            b_variant = str(btn.get("variant", "secondary")).strip()
            if b_variant not in ("primary", "secondary", "ghost"):
                b_variant = "secondary"
            icon_html = (
                f'<i data-lucide="{html_mod.escape(b_icon, quote=True)}" aria-hidden="true"></i>'
                if b_icon else ""
            )
            btns_html_parts.append(
                f'<button type="button" class="btn btn-sm action-bar-btn action-bar-btn--{b_variant}"'
                f' data-action="action-bar-trigger"'
                f' data-bar-action="{b_action}"'
                f' data-bar-target="{b_target}"'
                f' data-bar-label="{html_mod.escape(str(btn.get("label", "")), quote=True)}"{b_disabled}>'
                f'{icon_html}<span>{b_label}</span></button>'
            )
        if not btns_html_parts:
            btns_html_parts.append(
                '<span class="action-bar-empty">No actions configured</span>'
            )
        return HTMLResponse(
            f'<div class="dashboard-block dashboard-block-action-bar action-bar-align-{align}" data-fit-cell="grow">'
            f'{title_html}'
            f'<div class="action-bar-buttons">{"".join(btns_html_parts)}</div>'
            f'</div>'
        )

    elif block_type == "form-group":
        slots = config.get("slots", [])
        edges = config.get("edges", [])
        if not slots:
            return HTMLResponse(
                '<div class="dashboard-block dashboard-block-error">'
                'No slots configured for form-group</div>'
            )
        context = {
            "request": request,
            "dashboard_id": dashboard_id,
            "block_index": block_index,
            "slots": slots,
            "edges": edges,
            "submit_label": config.get("submit_label", "Create All"),
            "columns": config.get("columns", 2),
        }
        return templates.TemplateResponse(
            request, "browser/dashboard_form_group.html", context
        )

    return HTMLResponse('<div class="dashboard-block dashboard-block-error">Unknown block type</div>')


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


async def _dashboard_ids_by_name(
    service: DashboardService, dashboard: DashboardData, buttons: list
) -> dict[str, str]:
    """Dashboard IDs by name, for buttons that name their target.

    A model cannot know the IDs its dashboards get on install, so its buttons use
    names. When names clash, a dashboard from the same model wins.
    """
    if not any(isinstance(b, dict) and b.get("action") == "open-dashboard" for b in buttons):
        return {}
    found = await service.list_for_user(uuid.UUID(dashboard.user_id))
    found.sort(key=lambda d: d.source_model == dashboard.source_model)
    return {d.name: d.id for d in found}


def _view_embed_url(spec_iri: str, renderer: str) -> str:
    """Return the URL that renders a view inside a dashboard."""
    # Render the view inline via htmx, with dashboard_mode=1.
    # Support generic views (empty spec_iri, generic:<renderer>[:<type_iri>],
    # and legacy urn:sempkm:view:generic-<renderer>) as well as model ViewSpecs.
    _GENERIC_VIEW_PREFIX = "urn:sempkm:view:generic-"
    if not spec_iri:
        gen_renderer = "card" if renderer == "cards" else renderer
        view_url = f"/browser/views/generic/{quote(gen_renderer, safe='')}?dashboard_mode=1"
    elif spec_iri.startswith("generic:"):
        parts = spec_iri.split(":", 2)
        gen_renderer = parts[1] if len(parts) > 1 and parts[1] else renderer
        if gen_renderer == "cards":
            gen_renderer = "card"
        gen_type = parts[2] if len(parts) > 2 else ""
        view_url = f"/browser/views/generic/{quote(gen_renderer, safe='')}?dashboard_mode=1"
        if gen_type:
            view_url += f"&type={quote(gen_type, safe='')}"
    elif spec_iri.startswith(_GENERIC_VIEW_PREFIX):
        gen_renderer = spec_iri[len(_GENERIC_VIEW_PREFIX):].strip() or renderer
        if gen_renderer == "cards":
            gen_renderer = "card"
        view_url = f"/browser/views/generic/{quote(gen_renderer, safe='')}?dashboard_mode=1"
    else:
        view_url = f"/browser/views/{quote(renderer, safe='')}/{quote(spec_iri, safe='')}?dashboard_mode=1"
    return view_url


def _safe_field_id(raw: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", raw)


@browser_router.get("/{dashboard_id}/block/{block_index}/slot/{slot_name}")
async def render_form_group_slot(
    request: Request,
    dashboard_id: str,
    block_index: int,
    slot_name: str,
    row_index: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
):
    """Render a curated SHACL slot sub-form with widget overrides and defaults."""
    templates = request.app.state.templates
    service = _get_dashboard_service(request)

    try:
        did = uuid.UUID(dashboard_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid dashboard ID")

    dashboard = await service.get(did)
    if not dashboard:
        raise HTTPException(status_code=404, detail="Dashboard not found")

    if block_index < 0 or block_index >= len(dashboard.blocks):
        raise HTTPException(status_code=404, detail="Block not found")

    block = dashboard.blocks[block_index]
    if block.get("type") != "form-group":
        raise HTTPException(status_code=400, detail="Block is not a form-group")

    slots = (block.get("config") or {}).get("slots", [])
    slot = next((s for s in slots if s.get("name") == slot_name), None)
    if slot is None:
        raise HTTPException(status_code=404, detail="Slot not found")

    target_class = slot.get("target_class", "")
    if not target_class:
        return HTMLResponse('<div class="form-empty"><p>No target class configured for this slot.</p></div>')

    shapes_service = getattr(request.app.state, "shapes_service", None)
    if shapes_service is None:
        return HTMLResponse('<div class="form-empty"><p>Shapes service unavailable.</p></div>')

    form = await shapes_service.get_form_for_type(target_class)
    if not form:
        return HTMLResponse('<div class="form-empty"><p>No form schema available for this type.</p></div>')

    # Map properties by full path (and compact prefix if PrefixRegistry exists)
    prop_by_path = {p.path: p for p in form.properties}
    prefix_registry = getattr(request.app.state, "prefix_registry", None)
    if prefix_registry is not None:
        for p in form.properties:
            try:
                compact = prefix_registry.compact(p.path)
                if compact and compact not in prop_by_path:
                    prop_by_path[compact] = p
            except Exception:
                pass

    curated_paths = slot.get("fields")
    if curated_paths is not None:
        selected_props = []
        seen_paths: set[str] = set()
        for raw_path in curated_paths:
            prop = prop_by_path.get(raw_path)
            if prop and prop.path not in seen_paths:
                selected_props.append(prop)
                seen_paths.add(prop.path)
    else:
        skip_auto = {
            "http://purl.org/dc/terms/created",
            "http://purl.org/dc/terms/modified",
        }
        selected_props = [p for p in form.properties if p.path not in skip_auto]

    widgets_cfg = slot.get("widgets") or {}
    widget_options_cfg = slot.get("widget_options") or {}
    defaults_cfg = slot.get("defaults") or {}
    form_uid = f"{uuid.uuid4().hex[:8]}_r{row_index}"

    ref_iris: list[str] = []
    field_items: list[dict] = []
    for prop in selected_props:
        opts = {}
        raw_opts = widget_options_cfg.get(prop.path)
        if isinstance(raw_opts, dict):
            opts = raw_opts

        requested_widget = widgets_cfg.get(prop.path)
        if requested_widget:
            ok, _ = validate_widget_compatibility(requested_widget, prop, opts)
            widget_name = requested_widget if ok else resolve_default_widget(prop)
        else:
            widget_name = resolve_default_widget(prop)

        widget_spec = get_widget(widget_name)
        merged_options = {**widget_spec.default_options, **opts}

        raw_default = defaults_cfg.get(prop.path)
        if raw_default is None:
            raw_default = prop.default_value

        if isinstance(raw_default, list):
            values = [str(v) for v in raw_default if v is not None and str(v) != ""]
            value = values[0] if values else ""
        elif raw_default is not None:
            value = str(raw_default)
            values = [value] if value != "" else []
        else:
            value = ""
            values = []

        if prop.target_class and value.startswith(("http://", "https://", "urn:")):
            ref_iris.append(value)

        field_items.append({
            "prop": prop,
            "widget": widget_spec,
            "widget_options": merged_options,
            "field_id": f"bw_{form_uid}_{_safe_field_id(prop.path)}",
            "input_name": prop.path,
            "value": value,
            "values": values,
            "is_required": bool(prop.min_count and prop.min_count > 0),
        })

    ref_labels: dict[str, str] = {}
    label_service = getattr(request.app.state, "label_service", None)
    if ref_iris and label_service is not None:
        try:
            ref_labels = await label_service.resolve_batch(ref_iris)
        except Exception:
            ref_labels = {}

    context = {
        "request": request,
        "slot_name": slot_name,
        "target_class": target_class,
        "form_label": slot.get("label") or form.label,
        "form_uid": form_uid,
        "fields": field_items,
        "ref_labels": ref_labels,
    }
    return templates.TemplateResponse(
        request, "browser/partials/block_widget_slot_form.html", context
    )


# ---------------------------------------------------------------------------
# API routes (JSON + RDF)
# ---------------------------------------------------------------------------


@api_router.get("/api/dashboard")
async def list_dashboards(
    user: User = Depends(get_current_user),
    service: DashboardService = Depends(_get_dashboard_service),
):
    """List all dashboards for the current user."""
    dashboards = await service.list_for_user(user.id)
    return JSONResponse(content=[
        {"id": d.id, "name": d.name, "description": d.description, "layout": d.layout}
        for d in dashboards
    ])


@api_router.post("/api/dashboard")
async def create_dashboard(
    request: Request,
    user: User = Depends(get_current_user),
    service: DashboardService = Depends(_get_dashboard_service),
):
    """Create a new dashboard."""
    body = await request.json()
    name = body.get("name", "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Name is required")

    blocks = body.get("blocks", [])
    shapes_service = getattr(request.app.state, "shapes_service", None)

    try:
        await DashboardService.validate_blocks_with_shapes(blocks, shapes_service)
        dashboard = await service.create(
            user_id=user.id,
            name=name,
            layout=body.get("layout", "single"),
            blocks=blocks,
            description=body.get("description", ""),
        )
    except ValueError as e:
        logger.warning("Dashboard create failed: %s", e)
        raise HTTPException(status_code=400, detail=str(e))

    return JSONResponse(
        content={"id": dashboard.id, "name": dashboard.name},
        status_code=201,
    )


@api_router.patch("/api/dashboard/{dashboard_id}")
async def update_dashboard(
    request: Request,
    dashboard_id: str,
    user: User = Depends(get_current_user),
    service: DashboardService = Depends(_get_dashboard_service),
):
    """Update a dashboard."""
    try:
        did = uuid.UUID(dashboard_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid dashboard ID")

    body = await request.json()
    updates = {}
    if "name" in body:
        updates["name"] = body["name"]
    if "description" in body:
        updates["description"] = body["description"]
    if "layout" in body:
        updates["layout"] = body["layout"]
    if "blocks" in body:
        updates["blocks"] = body["blocks"]

    if not updates:
        raise HTTPException(status_code=400, detail="No updates provided")

    shapes_service = getattr(request.app.state, "shapes_service", None)

    try:
        if "blocks" in updates:
            await DashboardService.validate_blocks_with_shapes(
                updates["blocks"], shapes_service
            )
        result = await service.update(did, user.id, **updates)
    except ValueError as e:
        logger.warning("Dashboard update failed: %s", e)
        raise HTTPException(status_code=400, detail=str(e))

    if not result:
        raise HTTPException(status_code=404, detail="Dashboard not found")

    return JSONResponse(content={"id": result.id, "name": result.name})


@api_router.delete("/api/dashboard/{dashboard_id}")
async def delete_dashboard(
    dashboard_id: str,
    user: User = Depends(get_current_user),
    service: DashboardService = Depends(_get_dashboard_service),
):
    """Delete a dashboard."""
    try:
        did = uuid.UUID(dashboard_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid dashboard ID")

    deleted = await service.delete(did, user.id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Dashboard not found")

    return JSONResponse(content={"deleted": True})


@api_router.get("/api/dashboards/{dashboard_id}/rdf")
async def export_dashboard_rdf(
    request: Request,
    dashboard_id: str,
    format: str | None = Query(default=None, description="turtle or json-ld"),
    user: User = Depends(get_current_user),
    service: DashboardService = Depends(_get_dashboard_service),
):
    """Export a dashboard and its blocks/form-slots as Turtle or JSON-LD."""
    try:
        did = uuid.UUID(dashboard_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid dashboard ID")

    dashboard = await service.get(did)
    if not dashboard or dashboard.user_id != str(user.id):
        raise HTTPException(status_code=404, detail="Dashboard not found")

    chosen_format = format
    if not chosen_format:
        accept = request.headers.get("accept", "")
        if "application/ld+json" in accept or "application/json" in accept:
            chosen_format = "json-ld"
        else:
            chosen_format = "turtle"

    try:
        norm = normalize_rdf_format(chosen_format)
        serialized, media_type = serialize_dashboard_rdf(dashboard, norm)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    ext = "jsonld" if norm == "json-ld" else "ttl"
    return Response(
        content=serialized,
        media_type=media_type,
        headers={
            "Content-Disposition": f'inline; filename="dashboard-{dashboard.id}.{ext}"'
        },
    )


@api_router.post("/api/dashboards/import-rdf")
async def import_dashboard_rdf(
    request: Request,
    user: User = Depends(get_current_user),
    service: DashboardService = Depends(_get_dashboard_service),
):
    """Import a block-based dashboard or form screen from Turtle or JSON-LD RDF."""
    content_type = (request.headers.get("content-type") or "").lower()
    raw_bytes = await request.body()
    raw_text = raw_bytes.decode("utf-8", errors="replace").strip()
    if not raw_text:
        raise HTTPException(status_code=400, detail="Empty RDF import payload")

    rdf_data = raw_text
    rdf_format = "auto"
    override_name: str | None = None

    if "application/json" in content_type and not "application/ld+json" in content_type:
        try:
            body_json = json.loads(raw_text)
        except json.JSONDecodeError as e:
            raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {e}")

        if isinstance(body_json, dict) and "data" in body_json:
            rdf_data = body_json.get("data", "")
            rdf_format = body_json.get("format", "auto")
            override_name = body_json.get("name")
        elif isinstance(body_json, dict) and ("@graph" in body_json or "@context" in body_json or "@type" in body_json):
            rdf_data = raw_text
            rdf_format = "json-ld"
        else:
            raise HTTPException(
                status_code=400,
                detail="JSON payload must contain 'data' (RDF text) or a JSON-LD graph",
            )
    elif "application/ld+json" in content_type:
        rdf_format = "json-ld"
    elif "text/turtle" in content_type:
        rdf_format = "turtle"

    try:
        parsed = parse_dashboard_rdf(rdf_data, rdf_format=rdf_format)
        if override_name and isinstance(override_name, str) and override_name.strip():
            parsed["name"] = override_name.strip()
        shapes_service = getattr(request.app.state, "shapes_service", None)
        await DashboardService.validate_blocks_with_shapes(
            parsed["blocks"], shapes_service
        )
        dashboard = await service.create(
            user_id=user.id,
            name=parsed["name"],
            layout=parsed["layout"],
            blocks=parsed["blocks"],
            description=parsed["description"],
            source_model=parsed.get("source_model"),
        )
    except ValueError as e:
        logger.warning("Dashboard RDF import failed: %s", e)
        raise HTTPException(status_code=400, detail=str(e))

    return JSONResponse(
        content={
            "id": dashboard.id,
            "name": dashboard.name,
            "description": dashboard.description,
            "layout": dashboard.layout,
            "blocks": dashboard.blocks,
        },
        status_code=201,
    )
