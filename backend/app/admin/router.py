"""Admin portal routes for model management, webhook configuration, and API key management.

Serves Jinja2 templates with htmx partial rendering for in-place updates.
Uses ModelService, WebhookService, and AuthService via FastAPI dependency injection.
"""

import asyncio
import html
import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from unittest.mock import MagicMock

import httpx
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.audit import log_security_event
from app.auth.dependencies import get_current_user, require_role
from app.auth.models import User
from app.auth.service import AuthService
from app.db.session import get_db_session
from app.dependencies import (
    get_label_service,
    get_model_service,
    get_ontology_service,
    get_ops_log_service,
    get_triplestore_client,
    get_webhook_service,
)
from app.ontology.service import OntologyService
from app.inference.entailments import ENTAILMENT_TYPES, MANIFEST_KEY_TO_TYPE, TYPE_TO_MANIFEST_KEY
from app.models.manifest import parse_manifest
from app.models.registry import ModelGraphs
from app.rdf.namespaces import CURRENT_GRAPH
from app.services.labels import LabelService, humanize_local_name, strip_shape_suffix
from app.services.models import (
    ModelService,
    _bucket_link_counts,
    _iso_week_key,
    _pad_weekly_trend,
)
from app.services.ops_log import OperationsLogService
from app.config import settings
from app.services.settings import SettingsService
from app.services.webhooks import WebhookService
from app.triplestore.client import TriplestoreClient

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin", tags=["admin"])

# Available webhook event types
WEBHOOK_EVENT_TYPES = ["object.changed", "edge.changed", "validation.completed"]


def _is_htmx_request(request: Request) -> bool:
    """Check if the request is an htmx partial request."""
    return request.headers.get("HX-Request") == "true"


def _client_ip(request: Request) -> str:
    """Extract client IP from request for audit logging."""
    return request.client.host if request.client else "unknown"


def scan_disk_upgrades(models: list) -> dict[str, str]:
    """Find installed models whose on-disk archive is newer than the install.

    The marketplace has its own update check. This covers the other source of
    a version bump: a bundled or already-downloaded archive that moved ahead
    of the installed version, which until now only the starter model noticed,
    and only at boot.

    Args:
        models: Installed models, as returned by ``ModelService.list_models``.

    Returns:
        Mapping of model_id to the newer on-disk version.
    """
    from packaging.version import InvalidVersion, Version

    from app.models.manifest import parse_manifest
    from app.models.paths import resolve_model_dir

    upgrades: dict[str, str] = {}
    for model in models:
        try:
            model_dir = resolve_model_dir(model.model_id)
            if model_dir is None:
                continue
            disk_version = parse_manifest(model_dir).version
            if Version(disk_version) > Version(model.version):
                upgrades[model.model_id] = disk_version
        except (InvalidVersion, ValueError, OSError):
            logger.debug(
                "Could not compare on-disk version for '%s'",
                model.model_id,
                exc_info=True,
            )
        except Exception:
            logger.warning(
                "Unexpected error scanning on-disk version for '%s'",
                model.model_id,
                exc_info=True,
            )
    return upgrades


def scan_available_models(models_dir: str, installed_ids: set[str]) -> list[dict]:
    """Scan a directory for bundled Mental Model archives not yet installed.

    Iterates subdirectories of models_dir, parses each manifest.yaml,
    and returns metadata for models whose modelId is not in installed_ids.

    Args:
        models_dir: Filesystem path to the models directory (e.g. '/app/models').
        installed_ids: Set of model IDs already installed.

    Returns:
        List of dicts with keys: model_id, name, description, version, path,
        type_count (number of icon entries with distinct types), icon_count.
    """
    available: list[dict] = []
    models_path = Path(models_dir)
    if not models_path.is_dir():
        logger.warning("Models directory does not exist: %s", models_dir)
        return available

    for child in sorted(models_path.iterdir()):
        if not child.is_dir():
            continue
        try:
            manifest = parse_manifest(child)
        except Exception:
            logger.warning("Skipping %s: invalid or missing manifest", child.name)
            continue

        if manifest.modelId in installed_ids:
            continue

        icons = manifest.icons or []
        distinct_types = {icon.type for icon in icons}

        available.append({
            "model_id": manifest.modelId,
            "name": manifest.name,
            "description": manifest.description,
            "version": manifest.version,
            "path": str(child),
            "type_count": len(distinct_types),
            "icon_count": len(icons),
        })

    logger.info("Scanned %s: found %d available models", models_dir, len(available))
    return available


async def _security_audit(request: Request, event_type: str, **kwargs) -> None:
    """Fire-and-forget security audit log entry. Silent no-op if session factory unavailable."""
    factory = getattr(request.app.state, "async_session_factory", None)
    if factory is None:
        return
    await log_security_event(factory, event_type, _client_ip(request), **kwargs)


@router.get("/performance")
async def admin_performance(request: Request, user: User = Depends(require_role("owner"))):
    """Render the performance dashboard with Chart.js percentile charts.

    Shows top-10 slowest endpoints with p50/p95/p99 bar chart and detail table.
    """
    from app.middleware.timing import get_timing_report, _timing_stats, _collection_start
    from app.monitoring.resources import collect_resource_snapshot

    report = get_timing_report(top_n=10)
    total_requests = sum(len(v) for v in _timing_stats.values())
    collection_seconds = time.monotonic() - _collection_start
    unique_endpoints = len(_timing_stats)
    triplestore_client = getattr(request.app.state, "triplestore_client", None)
    resources = await collect_resource_snapshot(triplestore_client=triplestore_client)

    context = {
        "request": request,
        "report": report,
        "total_requests": total_requests,
        "collection_period_seconds": round(collection_seconds, 2),
        "unique_endpoints": unique_endpoints,
        "resources": resources,
        "user": user,
    }
    if _is_htmx_request(request):
        return templates_response(
            request, "admin/performance.html", context, block_name="content"
        )
    return templates_response(request, "admin/performance.html", context)


@router.get("/")
async def admin_index(request: Request, user: User = Depends(require_role("owner"))):
    """Render the admin portal landing page with links to Models and Webhooks."""
    templates = request.app.state.templates
    context = {"active_page": "admin", "user": user}
    if _is_htmx_request(request):
        return templates.TemplateResponse(
            request, "admin/index.html", context, block_name="content"
        )
    return templates.TemplateResponse(request, "admin/index.html", context)


# ---- Known activity types for filter dropdown ----
OPS_LOG_ACTIVITY_TYPES = [
    ("model.install", "Model Install"),
    ("model.remove", "Model Remove"),
    ("model.refresh", "Model Refresh"),
    ("inference.run", "Inference Run"),
    ("validation.run", "Validation Run"),
]


@router.get("/ops-log")
async def admin_ops_log(
    request: Request,
    user: User = Depends(require_role("owner")),
    ops_log: OperationsLogService = Depends(get_ops_log_service),
    activity_type: str | None = None,
    cursor: str | None = None,
):
    """Render the operations log page with filterable, paginated activity table.

    Supports htmx partial rendering: when HX-Request is present with a cursor,
    returns only the table rows block for append-based "Load more" pagination.
    When HX-Request is present without a cursor (filter change), returns the
    full table block for replacement.
    """
    page_size = 50
    activities, next_cursor = await ops_log.list_activities(
        activity_type=activity_type or None,
        cursor=cursor,
        limit=page_size,
    )

    # Compute duration for each activity
    for a in activities:
        a["duration"] = _compute_duration(a.get("started_at"), a.get("ended_at"))
        a["relative_time"] = _relative_time(a.get("started_at"))
        # Extract short actor name from IRI
        actor_iri = a.get("actor", "")
        if actor_iri.startswith("urn:sempkm:user:"):
            a["actor_short"] = "user:" + actor_iri.split(":")[-1]
        elif actor_iri == "urn:sempkm:system":
            a["actor_short"] = "system"
        else:
            a["actor_short"] = actor_iri.split("/")[-1] if "/" in actor_iri else actor_iri

    context = {
        "request": request,
        "activities": activities,
        "next_cursor": next_cursor,
        "activity_type": activity_type or "",
        "activity_types": OPS_LOG_ACTIVITY_TYPES,
        "user": user,
    }

    is_htmx = _is_htmx_request(request)

    if is_htmx:
        hx_target = request.headers.get("HX-Target", "")
        if hx_target == "app-content":
            # Sidebar navigation — return full content block
            return templates_response(
                request, "admin/ops_log.html", context, block_name="content"
            )
        else:
            # Filter change or pagination — return just the table block
            return templates_response(
                request, "admin/ops_log.html", context, block_name="table_rows"
            )
    return templates_response(request, "admin/ops_log.html", context)


def _compute_duration(started_at: str | None, ended_at: str | None) -> str:
    """Compute human-readable duration between two ISO timestamps."""
    if not started_at or not ended_at:
        return "—"
    try:
        start = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
        end = datetime.fromisoformat(ended_at.replace("Z", "+00:00"))
        diff = (end - start).total_seconds()
        if diff < 0:
            return "—"
        if diff < 1:
            return f"{int(diff * 1000)}ms"
        if diff < 60:
            return f"{diff:.1f}s"
        minutes = int(diff // 60)
        secs = int(diff % 60)
        return f"{minutes}m {secs}s"
    except (ValueError, TypeError):
        return "—"


def _relative_time(iso_str: str | None) -> str:
    """Convert an ISO timestamp to a relative time string like '2 minutes ago'."""
    if not iso_str:
        return "—"
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        now = datetime.now(timezone.utc)
        diff = (now - dt).total_seconds()
        if diff < 0:
            return "just now"
        if diff < 60:
            return "just now"
        if diff < 3600:
            minutes = int(diff // 60)
            return f"{minutes} minute{'s' if minutes != 1 else ''} ago"
        if diff < 86400:
            hours = int(diff // 3600)
            return f"{hours} hour{'s' if hours != 1 else ''} ago"
        days = int(diff // 86400)
        if days == 1:
            return "yesterday"
        if days < 30:
            return f"{days} days ago"
        return dt.strftime("%Y-%m-%d %H:%M")
    except (ValueError, TypeError):
        return "—"


@router.get("/models")
async def admin_models(
    request: Request,
    user: User = Depends(require_role("owner")),
    model_service: ModelService = Depends(get_model_service),
    ontology_service: OntologyService = Depends(get_ontology_service),
):
    """Render model management page with table of installed models."""
    models = await model_service.list_models()
    try:
        gist_summary = await ontology_service.get_gist_summary()
    except Exception:
        logger.warning("Failed to load gist summary for admin page", exc_info=True)
        gist_summary = None
    try:
        custom_types = await ontology_service.list_user_types()
    except Exception:
        logger.warning("Failed to load custom types for admin page", exc_info=True)
        custom_types = {"classes": [], "object_properties": [], "datatype_properties": []}
    all_properties = list(custom_types.get("object_properties", [])) + list(custom_types.get("datatype_properties", []))
    installed_ids = {m.model_id for m in models}
    available_models = scan_available_models("/app/models", installed_ids)

    # Check for marketplace updates
    registry_service = getattr(request.app.state, "registry_service", None)
    update_status: dict = {}
    if registry_service is not None and registry_service.enabled:
        try:
            update_status = await registry_service.check_updates(models)
        except Exception:
            logger.warning("Failed to check marketplace updates", exc_info=True)

    context = {
        "request": request,
        "models": models,
        "available_models": available_models,
        "user": user,
        "gist": gist_summary,
        "custom_types": custom_types,
        "all_properties": all_properties,
        "update_status": update_status,
        "disk_upgrades": scan_disk_upgrades(models),
    }
    if _is_htmx_request(request):
        return templates_response(request, "admin/models.html", context, block_name="content")
    return templates_response(request, "admin/models.html", context)


# --- Marketplace catalog (must be registered before /models/{model_id}) ---


@router.get("/models/marketplace")
async def admin_models_marketplace(
    request: Request,
    user: User = Depends(require_role("owner")),
    model_service: ModelService = Depends(get_model_service),
):
    """Fetch marketplace catalog and render marketplace partial.

    Returns an HTML fragment with model cards for htmx lazy-load.
    """
    registry_service = getattr(request.app.state, "registry_service", None)
    if registry_service is None or not registry_service.enabled:
        return HTMLResponse(
            '<p class="marketplace-disabled">Marketplace not configured.</p>'
        )

    try:
        catalog = await registry_service.fetch_catalog()
    except Exception:
        logger.warning("Marketplace catalog fetch failed", exc_info=True)
        catalog = []

    installed_models = await model_service.list_models()
    installed_ids = {m.model_id for m in installed_models}

    # Check for marketplace updates on installed models
    update_status: dict = {}
    try:
        update_status = await registry_service.check_updates(installed_models)
    except Exception:
        logger.warning("Failed to check marketplace updates", exc_info=True)

    context = {
        "request": request,
        "catalog": catalog,
        "installed_ids": installed_ids,
        "update_status": update_status,
    }
    return templates_response(request, "admin/_marketplace.html", context)


# --- Model Detail helpers (humanized type badges + parallel SPARQL loading) ---

_XSD_TYPE_DISPLAY: dict[str, tuple[str, str, str]] = {
    "xsd:string": ("Text", "type", "#64748b"),
    "xsd:normalizedString": ("Text", "type", "#64748b"),
    "xsd:token": ("Token", "type", "#64748b"),
    "xsd:integer": ("Integer", "hash", "#0ea5e9"),
    "xsd:int": ("Integer", "hash", "#0ea5e9"),
    "xsd:long": ("Integer", "hash", "#0ea5e9"),
    "xsd:nonNegativeInteger": ("Integer", "hash", "#0ea5e9"),
    "xsd:positiveInteger": ("Integer", "hash", "#0ea5e9"),
    "xsd:decimal": ("Decimal", "hash", "#0ea5e9"),
    "xsd:float": ("Number", "hash", "#0ea5e9"),
    "xsd:double": ("Number", "hash", "#0ea5e9"),
    "xsd:boolean": ("Boolean", "toggle-left", "#10b981"),
    "xsd:date": ("Date", "calendar", "#f59e0b"),
    "xsd:dateTime": ("Date & Time", "clock", "#f59e0b"),
    "xsd:dateTimeStamp": ("Timestamp", "clock", "#f59e0b"),
    "xsd:time": ("Time", "clock", "#f59e0b"),
    "xsd:duration": ("Duration", "timer", "#f59e0b"),
    "xsd:anyURI": ("URL / URI", "globe", "#8b5cf6"),
    "rdf:HTML": ("HTML", "code-2", "#ec4899"),
    "rdf:langString": ("Localized Text", "languages", "#64748b"),
}


def _describe_field_type(
    raw_type: str, type_meta_by_local: dict[str, dict]
) -> dict[str, str]:
    """Return structured display metadata (kind, label, raw, icon, color) for a field/range type."""
    raw = (raw_type or "").strip()
    if not raw:
        return {
            "kind": "any",
            "label": "Any",
            "raw": "",
            "icon": "circle-dashed",
            "color": "#94a3b8",
        }

    is_ref = raw.endswith(" (ref)")
    clean_ref = raw[:-6].strip() if is_ref else raw

    if is_ref or clean_ref in type_meta_by_local:
        meta = type_meta_by_local.get(clean_ref)
        if meta:
            return {
                "kind": "ref",
                "label": meta.get("label") or humanize_local_name(clean_ref),
                "raw": raw,
                "icon": meta.get("icon") or "link-2",
                "color": meta.get("color") or "#6366f1",
            }
        return {
            "kind": "ref",
            "label": humanize_local_name(clean_ref),
            "raw": raw,
            "icon": "link-2",
            "color": "#6366f1",
        }

    if raw in _XSD_TYPE_DISPLAY:
        label, icon, color = _XSD_TYPE_DISPLAY[raw]
        return {
            "kind": "datatype",
            "label": label,
            "raw": raw,
            "icon": icon,
            "color": color,
        }

    # Unknown datatype or QName (e.g. xsd:gYear, dcterms:Agent)
    local_part = raw.split(":", 1)[-1] if ":" in raw else raw
    return {
        "kind": "datatype",
        "label": humanize_local_name(local_part),
        "raw": raw,
        "icon": "tag",
        "color": "#64748b",
    }


def _is_real_model_service(model_service: ModelService) -> bool:
    """Return True when *model_service* is a live ModelService rather than a test mock."""
    if not isinstance(model_service, ModelService):
        return False
    if isinstance(getattr(model_service, "get_model_detail", None), MagicMock):
        return False
    if isinstance(getattr(model_service, "get_type_analytics", None), MagicMock):
        return False
    return getattr(model_service, "_client", None) is not None


async def _query_shapes_batched(
    client: TriplestoreClient, shapes_graph: str, namespace: str
) -> list[dict]:
    """Fetch all SHACL NodeShapes and their PropertyShapes in a single SPARQL query.

    Replaces the 1 + N sequential query loop in ``ModelService._query_shapes``
    so models with dozens of shapes (e.g. business-planning with 33 NodeShapes)
    load in one triplestore round-trip.
    """
    sparql = f"""SELECT ?shape ?shapeLabel ?targetClass ?name ?path ?datatype ?class ?minCount ?maxCount ?groupLabel ?order WHERE {{
  GRAPH <{shapes_graph}> {{
    ?shape a <http://www.w3.org/ns/shacl#NodeShape> ;
           <http://www.w3.org/2000/01/rdf-schema#label> ?shapeLabel .
    OPTIONAL {{ ?shape <http://www.w3.org/ns/shacl#targetClass> ?targetClass }}
    OPTIONAL {{
      ?shape <http://www.w3.org/ns/shacl#property> ?prop .
      ?prop <http://www.w3.org/ns/shacl#name> ?name .
      OPTIONAL {{ ?prop <http://www.w3.org/ns/shacl#path> ?path }}
      OPTIONAL {{ ?prop <http://www.w3.org/ns/shacl#datatype> ?datatype }}
      OPTIONAL {{ ?prop <http://www.w3.org/ns/shacl#class> ?class }}
      OPTIONAL {{ ?prop <http://www.w3.org/ns/shacl#minCount> ?minCount }}
      OPTIONAL {{ ?prop <http://www.w3.org/ns/shacl#maxCount> ?maxCount }}
      OPTIONAL {{ ?prop <http://www.w3.org/ns/shacl#order> ?order }}
      OPTIONAL {{
        ?prop <http://www.w3.org/ns/shacl#group> ?group .
        ?group <http://www.w3.org/2000/01/rdf-schema#label> ?groupLabel .
      }}
    }}
  }}
}} ORDER BY ?shapeLabel ?order ?name"""
    result = await client.query(sparql)
    bindings = result.get("results", {}).get("bindings", [])

    def _short_iri(iri: str) -> str:
        if not iri:
            return ""
        for prefix_map in (
            (namespace, ""),
            ("http://www.w3.org/2001/XMLSchema#", "xsd:"),
            ("http://purl.org/dc/terms/", "dcterms:"),
            ("https://schema.org/", "schema:"),
            ("http://xmlns.com/foaf/0.1/", "foaf:"),
            ("http://www.w3.org/2004/02/skos/core#", "skos:"),
            ("http://www.w3.org/1999/02/22-rdf-syntax-ns#", "rdf:"),
            ("http://www.w3.org/2000/01/rdf-schema#", "rdfs:"),
        ):
            if prefix_map[0] and iri.startswith(prefix_map[0]):
                return prefix_map[1] + iri[len(prefix_map[0]):]
        return iri.rsplit("/", 1)[-1].rsplit("#", 1)[-1]

    shapes_by_iri: dict[str, dict] = {}
    seen_props: dict[str, set[tuple[str, str]]] = {}

    for b in bindings:
        shape_iri = b["shape"]["value"]
        if shape_iri not in shapes_by_iri:
            target = b.get("targetClass", {}).get("value", "")
            target_short = target.replace(namespace, "") if namespace and target else target
            shapes_by_iri[shape_iri] = {
                "iri": shape_iri,
                "label": b["shapeLabel"]["value"],
                "target_class": target_short,
                "target_class_iri": target,
                "property_count": 0,
                "properties": [],
            }
            seen_props[shape_iri] = set()

        prop_name = b.get("name", {}).get("value", "")
        if not prop_name:
            continue

        path_short = _short_iri(b.get("path", {}).get("value", ""))
        dedup_key = (prop_name, path_short)
        if dedup_key in seen_props[shape_iri]:
            continue
        seen_props[shape_iri].add(dedup_key)

        dt = b.get("datatype", {}).get("value", "")
        cls = b.get("class", {}).get("value", "")
        min_c = b.get("minCount", {}).get("value", "")
        max_c = b.get("maxCount", {}).get("value", "")

        cardinality = ""
        if min_c and max_c:
            cardinality = f"{min_c}..{max_c}"
        elif min_c:
            cardinality = f"{min_c}..*"
        elif max_c:
            cardinality = f"0..{max_c}"

        order_raw = b.get("order", {}).get("value", "")
        try:
            order_sort = float(order_raw) if order_raw else 9999.0
        except ValueError:
            order_sort = 9999.0

        shapes_by_iri[shape_iri]["properties"].append({
            "name": prop_name,
            "path": path_short,
            "type": _short_iri(dt) if dt else (_short_iri(cls) + " (ref)" if cls else ""),
            "cardinality": cardinality,
            "group": b.get("groupLabel", {}).get("value", ""),
            "required": min_c == "1",
            "_order": order_sort,
        })

    shapes: list[dict] = []
    for shape in shapes_by_iri.values():
        shape["properties"].sort(key=lambda p: (p["_order"], p["name"]))
        for p in shape["properties"]:
            p.pop("_order", None)
        shape["property_count"] = len(shape["properties"])
        shapes.append(shape)

    shapes.sort(key=lambda s: s["label"].lower())
    return shapes


async def _fetch_type_counts_fast(
    client: TriplestoreClient, type_iris: list[str]
) -> dict[str, int]:
    """Fetch instance counts for a list of type IRIs in one SPARQL query."""
    counts = {iri: 0 for iri in type_iris}
    if not type_iris:
        return counts
    values = " ".join(f"<{iri}>" for iri in type_iris)
    sparql = f"""SELECT ?type (COUNT(DISTINCT ?s) AS ?count) WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    ?s a ?type .
  }}
  VALUES ?type {{ {values} }}
}} GROUP BY ?type"""
    try:
        result = await client.query(sparql)
        for b in result.get("results", {}).get("bindings", []):
            t_iri = b["type"]["value"]
            if t_iri in counts:
                counts[t_iri] = int(b["count"]["value"])
    except Exception:
        logger.warning("Batch type count query failed", exc_info=True)
    return counts


def _resolve_growth_window(
    week_counts: dict[str, int], now: datetime
) -> tuple[list[dict[str, object]], str]:
    """Build an 8-week growth trend, anchoring to the latest active week if older.

    When objects have been created within the last 8 weeks relative to *now*,
    returns the standard trailing 8-week window ("last 8 weeks"). When all dated
    objects predate the trailing window (e.g. bundled seed data or older records),
    anchors the 8-week window to the most recent creation week so the growth chart
    displays real historical creation counts instead of a flat zero line.
    """
    recent = _pad_weekly_trend(week_counts, now)
    if sum(int(pt.get("count", 0)) for pt in recent) > 0 or not week_counts:
        return recent, "last 8 weeks"

    latest_key = max(week_counts.keys())
    try:
        year_str, week_str = latest_key.split("-W", 1)
        anchor_dt = datetime.fromisocalendar(int(year_str), int(week_str), 1).replace(
            tzinfo=timezone.utc
        )
        return (
            _pad_weekly_trend(week_counts, anchor_dt),
            f"8 weeks to {anchor_dt.strftime('%b %Y')}",
        )
    except (ValueError, TypeError):
        return recent, "last 8 weeks"


async def _fetch_type_analytics_fast(
    client: TriplestoreClient, type_iris: list[str]
) -> dict[str, dict]:
    """Fetch per-type analytics using batched + concurrent SPARQL queries.

    Optimizations over sequential per-type queries:
    - Batch instance counts, ``dcterms:modified``, ``dcterms:created`` growth,
      and ``object.create`` event growth into 4 single queries instead of 4*N.
    - Falls back from ``object.create`` events to ``dcterms:created`` timestamps
      so seed data and newly created types display accurate 8-week growth charts.
    - Computes ``avg_connections`` directly from ``link_distribution`` counts
      (eliminating N redundant UNION queries) and runs per-type top-nodes +
      link-distribution queries concurrently via ``asyncio.gather``.
    """
    now = datetime.now(timezone.utc)
    analytics: dict[str, dict] = {
        iri: {
            "count": 0,
            "top_nodes": [],
            "avg_connections": 0.0,
            "last_modified": None,
            "growth_trend": _pad_weekly_trend({}, now),
            "growth_window_label": "last 8 weeks",
            "link_distribution": [],
        }
        for iri in type_iris
    }
    if not type_iris:
        return analytics

    counts = await _fetch_type_counts_fast(client, type_iris)
    for iri, cnt in counts.items():
        analytics[iri]["count"] = cnt

    populated_iris = [iri for iri in type_iris if counts.get(iri, 0) > 0]
    if not populated_iris:
        return analytics

    pop_values = " ".join(f"<{iri}>" for iri in populated_iris)

    async def _batch_last_modified() -> dict[str, str]:
        sparql = f"""SELECT ?type (MAX(?mod) AS ?lastMod) WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    ?s a ?type .
    OPTIONAL {{ ?s <http://purl.org/dc/terms/modified> ?m }}
    OPTIONAL {{ ?s <http://purl.org/dc/terms/created> ?c }}
    BIND(COALESCE(?m, ?c) AS ?mod)
    FILTER(BOUND(?mod))
  }}
  VALUES ?type {{ {pop_values} }}
}} GROUP BY ?type"""
        out: dict[str, str] = {}
        try:
            res = await client.query(sparql)
            for b in res.get("results", {}).get("bindings", []):
                t_iri = b.get("type", {}).get("value", "")
                val = b.get("lastMod", {}).get("value", "")
                if t_iri and val:
                    out[t_iri] = val
        except Exception:
            logger.warning("Batch last_modified query failed", exc_info=True)
        return out

    async def _batch_event_growth() -> dict[str, dict[str, int]]:
        sparql = f"""SELECT ?type ?ts WHERE {{
  GRAPH ?ev {{
    ?ev <urn:sempkm:operationType> ?op ;
        <urn:sempkm:affectedIRI> ?aff ;
        <http://www.w3.org/ns/prov#startedAtTime> ?ts .
    FILTER(CONTAINS(STR(?op), "object.create"))
  }}
  FILTER(STRSTARTS(STR(?ev), "urn:sempkm:event:"))
  GRAPH <{CURRENT_GRAPH}> {{
    ?aff a ?type .
  }}
  VALUES ?type {{ {pop_values} }}
}}"""
        out: dict[str, dict[str, int]] = {}
        try:
            res = await client.query(sparql)
            for b in res.get("results", {}).get("bindings", []):
                t_iri = b.get("type", {}).get("value", "")
                ts_str = b.get("ts", {}).get("value", "")
                wk = _iso_week_key(ts_str) if ts_str else None
                if t_iri and wk:
                    bucket = out.setdefault(t_iri, {})
                    bucket[wk] = bucket.get(wk, 0) + 1
        except Exception:
            logger.warning("Batch event growth query failed", exc_info=True)
        return out

    async def _batch_created_growth() -> dict[str, dict[str, int]]:
        sparql = f"""SELECT ?type ?ts WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    ?s a ?type ;
       <http://purl.org/dc/terms/created> ?ts .
  }}
  VALUES ?type {{ {pop_values} }}
}}"""
        out: dict[str, dict[str, int]] = {}
        try:
            res = await client.query(sparql)
            for b in res.get("results", {}).get("bindings", []):
                t_iri = b.get("type", {}).get("value", "")
                ts_str = b.get("ts", {}).get("value", "")
                wk = _iso_week_key(ts_str) if ts_str else None
                if t_iri and wk:
                    bucket = out.setdefault(t_iri, {})
                    bucket[wk] = bucket.get(wk, 0) + 1
        except Exception:
            logger.warning("Batch dcterms:created growth query failed", exc_info=True)
        return out

    sem = asyncio.Semaphore(6)

    async def _fetch_top_and_links(iri: str) -> tuple[str, list[dict], list[int]]:
        top_sparql = f"""SELECT ?s (SAMPLE(?lbl) AS ?label) (COUNT(DISTINCT ?ref) AS ?linkCount) WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    ?s a <{iri}> .
    OPTIONAL {{
      ?ref ?p ?s .
      FILTER(?p != <http://www.w3.org/1999/02/22-rdf-syntax-ns#type>)
    }}
    OPTIONAL {{ ?s <http://purl.org/dc/terms/title> ?t }}
    OPTIONAL {{ ?s <http://xmlns.com/foaf/0.1/name> ?n }}
    OPTIONAL {{ ?s <http://www.w3.org/2004/02/skos/core#prefLabel> ?l }}
  }}
  BIND(COALESCE(?t, ?n, ?l, REPLACE(STR(?s), "^.*/", "")) AS ?lbl)
}} GROUP BY ?s ORDER BY DESC(?linkCount) LIMIT 5"""

        link_dist_sparql = f"""SELECT ?s (COUNT(?link) AS ?linkCount) WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    ?s a <{iri}> .
    {{
      ?s ?p ?o .
      FILTER(?p != <http://www.w3.org/1999/02/22-rdf-syntax-ns#type>)
      BIND(?p AS ?link)
    }} UNION {{
      ?o2 ?p2 ?s .
      FILTER(?p2 != <http://www.w3.org/1999/02/22-rdf-syntax-ns#type>)
      BIND(?p2 AS ?link)
    }}
  }}
}} GROUP BY ?s"""

        async with sem:
            top_nodes: list[dict] = []
            link_counts: list[int] = []
            top_res, link_res = await asyncio.gather(
                client.query(top_sparql),
                client.query(link_dist_sparql),
                return_exceptions=True,
            )
            if not isinstance(top_res, Exception):
                for b in top_res.get("results", {}).get("bindings", []):
                    top_nodes.append({
                        "label": b.get("label", {}).get("value", "?"),
                        "link_count": int(b.get("linkCount", {}).get("value", "0")),
                    })
            if not isinstance(link_res, Exception):
                for b in link_res.get("results", {}).get("bindings", []):
                    link_counts.append(
                        int(b.get("linkCount", {}).get("value", "0"))
                    )
            return iri, top_nodes, link_counts

    last_mod_map, event_growth_map, created_growth_map, *per_type_results = await asyncio.gather(
        _batch_last_modified(),
        _batch_event_growth(),
        _batch_created_growth(),
        *(_fetch_top_and_links(iri) for iri in populated_iris),
    )

    for iri in populated_iris:
        if iri in last_mod_map:
            analytics[iri]["last_modified"] = last_mod_map[iri]

        # Prefer event-log object.create growth, falling back to dcterms:created
        # so seed data and newly created objects render accurately in growth charts.
        event_weeks = event_growth_map.get(iri, {})
        created_weeks = created_growth_map.get(iri, {})
        merged_weeks = dict(created_weeks)
        for wk, cnt in event_weeks.items():
            merged_weeks[wk] = max(merged_weeks.get(wk, 0), cnt)
        trend, window_label = _resolve_growth_window(merged_weeks, now)
        analytics[iri]["growth_trend"] = trend
        analytics[iri]["growth_window_label"] = window_label

    for iri, top_nodes, link_counts in per_type_results:
        inst_count = analytics[iri]["count"]
        analytics[iri]["top_nodes"] = top_nodes
        if link_counts or inst_count > 0:
            zero_link_count = max(0, inst_count - len(link_counts))
            full_counts = list(link_counts) + [0] * zero_link_count
            analytics[iri]["link_distribution"] = _bucket_link_counts(full_counts)
            if inst_count > 0:
                analytics[iri]["avg_connections"] = round(
                    sum(link_counts) / inst_count, 1
                )

    return analytics


async def _load_model_detail_fast(
    model_service: ModelService, model_id: str
) -> dict | None:
    """Load model detail using parallelized SPARQL queries when using live ModelService."""
    if not _is_real_model_service(model_service):
        detail = await model_service.get_model_detail(model_id)
        if detail is not None:
            detail.setdefault("is_installed", True)
            return detail
        if hasattr(model_service, "get_available_model_detail"):
            return model_service.get_available_model_detail(model_id)
        return None

    models = await model_service.list_models()
    model_info = next((m for m in models if m.model_id == model_id), None)
    if not model_info:
        return model_service.get_available_model_detail(model_id)

    graphs = ModelGraphs(model_id)
    namespace = model_info.namespace

    types, properties, views, shapes, subclass_edges = await asyncio.gather(
        model_service._query_types(graphs.ontology, namespace),
        model_service._query_properties(graphs.ontology, namespace),
        model_service._query_views(graphs.views),
        _query_shapes_batched(model_service._client, graphs.shapes, namespace),
        model_service._query_subclass_edges(graphs.ontology, namespace),
    )

    return {
        "info": model_info,
        "types": types,
        "properties": properties,
        "views": views,
        "shapes": shapes,
        "prefixes": {},
        "subclass_edges": subclass_edges,
        "is_installed": True,
    }


async def _prepare_model_detail(
    model_service: ModelService, model_id: str
) -> dict | None:
    """Load and enrich model detail for the Admin Model Detail dashboard."""
    detail = await _load_model_detail_fast(model_service, model_id)
    if detail is None:
        return None

    # Get icon data from IconService
    from app.services.icons import IconService

    icon_svc = IconService(
        models_dir="/app/models", extra_dirs=[settings.marketplace_models_dir]
    )
    icon_map = icon_svc.get_icon_map("tree")

    # Attach icon/color to each type and build local-name lookup
    type_meta_by_local: dict[str, dict] = {}
    for t in detail["types"]:
        icon_info = icon_map.get(t["iri"], {"icon": "circle", "color": "#999"})
        t["icon"] = icon_info["icon"]
        t["color"] = icon_info["color"]
        type_meta_by_local[t["local_name"]] = t

    # Build type-centric detail: merge shapes, views, relationships per type
    type_map: dict[str, dict] = {}
    for t in detail["types"]:
        type_map[t["local_name"]] = {
            **t,
            "fields": [],
            "field_count": 0,
            "views": [],
            "relationships": [],
        }

    # Enrich SHACL shapes with humanized labels, target-class icons, and typed property badges
    for shape in detail["shapes"]:
        tc = shape.get("target_class", "")
        tc_meta = type_meta_by_local.get(tc)
        shape["raw_label"] = shape.get("label", "")
        shape["display_label"] = strip_shape_suffix(shape.get("label", "")) or shape.get("label", "")
        shape["target_type_label"] = (
            tc_meta["label"] if tc_meta else (humanize_local_name(tc) if tc else "")
        )
        shape["target_type_icon"] = tc_meta["icon"] if tc_meta else "box"
        shape["target_type_color"] = tc_meta["color"] if tc_meta else "#64748b"

        enriched_props = []
        for prop in shape.get("properties", []):
            enriched = {
                **prop,
                "type_badge": _describe_field_type(prop.get("type", ""), type_meta_by_local),
            }
            enriched_props.append(enriched)
        shape["properties"] = enriched_props
        shape["property_count"] = len(enriched_props)

        if tc in type_map:
            type_map[tc]["fields"] = enriched_props
            type_map[tc]["field_count"] = len(enriched_props)

    for v in detail["views"]:
        tc = v["target_class"]
        if tc in type_map:
            type_map[tc]["views"].append(v)

    for p in detail["properties"]:
        p["range_badge"] = _describe_field_type(p.get("range", ""), type_meta_by_local)
        if p["prop_type"] == "Object":
            domain = p["domain"]
            if domain in type_map:
                type_map[domain]["relationships"].append(p)

    # Fetch live analytics (installed models only; uninstalled previews skip triplestore queries)
    is_installed = detail.get("is_installed", True)
    type_iris = [t["iri"] for t in detail["types"]]
    if not is_installed:
        analytics = {}
    elif _is_real_model_service(model_service):
        analytics = await _fetch_type_analytics_fast(model_service._client, type_iris)
    else:
        analytics = await model_service.get_type_analytics(type_iris)

    now = datetime.now(timezone.utc)
    default_trend = _pad_weekly_trend({}, now)
    for td in type_map.values():
        a = analytics.get(
            td["iri"],
            {
                "count": 0,
                "top_nodes": [],
                "avg_connections": 0.0,
                "last_modified": None,
                "growth_trend": default_trend,
                "link_distribution": [],
            },
        )
        trend = a.get("growth_trend") or default_trend
        td["instance_count"] = a["count"]
        td["top_nodes"] = a["top_nodes"]
        td["avg_connections"] = a["avg_connections"]
        td["total_links"] = int(round(a["avg_connections"] * a["count"]))
        td["last_modified"] = a["last_modified"]
        td["growth_trend"] = trend
        td["growth_window_label"] = a.get("growth_window_label") or "last 8 weeks"
        td["growth_total"] = sum(int(pt.get("count", 0)) for pt in trend)
        td["link_distribution"] = a["link_distribution"]

    detail["type_details"] = list(type_map.values())
    detail["stats"] = {
        "types": len(detail["types"]),
        "properties": len(detail["properties"]),
        "views": len(detail["views"]),
        "shapes": len(detail["shapes"]),
    }
    return detail


@router.get("/models/{model_id}")
async def admin_model_detail(
    request: Request,
    model_id: str,
    user: User = Depends(require_role("owner")),
    model_service: ModelService = Depends(get_model_service),
):
    """Render read-only detail dashboard for an installed Mental Model."""
    detail = await _prepare_model_detail(model_service, model_id)
    if detail is None:
        models = await model_service.list_models()
        context = {"request": request, "models": models, "error": f"Model '{model_id}' not found.", "user": user}
        return templates_response(request, "admin/models.html", context)

    context = {"request": request, "detail": detail, "user": user}
    if _is_htmx_request(request):
        return templates_response(request, "admin/model_detail.html", context, block_name="content")
    return templates_response(request, "admin/model_detail.html", context)


@router.get("/models/{model_id}/docs")
async def admin_model_docs(
    request: Request,
    model_id: str,
    user: User = Depends(require_role("owner")),
    model_service: ModelService = Depends(get_model_service),
):
    """Render the Documentation tab partial for an installed or available model.

    The Markdown source is embedded in the partial as JSON and rendered
    client-side via SemPKM.renderMarkdownJson (marked + DOMPurify).
    """
    models = await model_service.list_models()
    info = next((m for m in models if m.model_id == model_id), None)
    if info is None and hasattr(model_service, "_resolve_model_dir"):
        model_dir = model_service._resolve_model_dir(model_id)
        if model_dir is not None:
            try:
                manifest = parse_manifest(model_dir)
                from app.models.registry import InstalledModel
                info = InstalledModel(
                    model_id=manifest.modelId,
                    version=manifest.version,
                    name=manifest.name,
                    description=manifest.description,
                    namespace=manifest.namespace or "",
                    installed_at="",
                )
            except Exception:
                info = None
    if info is None:
        safe_id = html.escape(model_id)
        return HTMLResponse(
            f'<div class="error-box">Model \'{safe_id}\' not found.</div>', status_code=404
        )
    docs = model_service.get_model_docs(model_id)
    context = {"request": request, "info": info, "docs": docs}
    return templates_response(request, "admin/model_docs.html", context)


@router.get("/models/{model_id}/migrations")
async def admin_model_migrations(
    request: Request,
    model_id: str,
    user: User = Depends(require_role("owner")),
    model_service: ModelService = Depends(get_model_service),
):
    """Render the Migrations tab partial for an installed model."""
    models = await model_service.list_models()
    info = next((m for m in models if m.model_id == model_id), None)
    if info is None:
        safe_id = html.escape(model_id)
        return HTMLResponse(
            f'<div class="error-box">Model \'{safe_id}\' not found.</div>',
            status_code=404,
        )
    entries = await model_service.list_applied_migrations(model_id)
    context = {"request": request, "info": info, "migrations": entries}
    return templates_response(request, "admin/model_migrations.html", context)


@router.post("/models/{model_id}/migrations/{version}/rollback")
async def admin_model_migration_rollback(
    request: Request,
    model_id: str,
    version: str,
    user: User = Depends(require_role("owner")),
    model_service: ModelService = Depends(get_model_service),
    ops_log: OperationsLogService = Depends(get_ops_log_service),
):
    """Reverse one applied migration and re-render the Migrations tab.

    Rolls the migration's instance-data changes back from its journal. The
    service refuses anything but the most recently applied migration, so the
    button is only offered on that one.
    """
    result = await model_service.rollback_migration(model_id, version, user.id)

    models = await model_service.list_models()
    info = next((m for m in models if m.model_id == model_id), None)
    entries = await model_service.list_applied_migrations(model_id)
    context = {"request": request, "info": info, "migrations": entries}

    if result.success:
        context["success"] = (
            f"Rolled back migration {version}: {result.triples_restored} "
            f"triple(s) restored, {result.triples_removed} removed. The "
            "model's schema and version are unchanged."
        )
        status = "success"
    else:
        context["error"] = f"Rollback of {version} failed: " + "; ".join(result.errors)
        status = "failure"
        logger.warning(
            "model.migration_rollback failed: model=%s version=%s errors=%s",
            model_id,
            version,
            result.errors,
        )

    try:
        await ops_log.log_activity(
            activity_type="model.migration_rollback",
            label=f"Rolled back migration {version} of '{model_id}'",
            actor=f"urn:sempkm:user:{user.id}",
            used_iris=[f"urn:sempkm:model:{model_id}"],
            status=status,
        )
    except Exception:
        logger.warning(
            "Failed to write ops log for migration rollback", exc_info=True
        )

    await _security_audit(
        request,
        "model_migration_rolled_back",
        user_id=user.id,
        detail={
            "model_id": model_id,
            "version": version,
            "success": result.success,
            "triples_restored": result.triples_restored,
            "triples_removed": result.triples_removed,
        },
    )

    return templates_response(request, "admin/model_migrations.html", context)


@router.get("/models/{model_id}/ontology-diagram")
async def admin_model_ontology_diagram(
    request: Request,
    model_id: str,
    user: User = Depends(require_role("owner")),
    model_service: ModelService = Depends(get_model_service),
):
    """Render Cytoscape.js ontology relationship diagram for a model.

    Shows type-to-type relationships derived from OWL ObjectProperties.
    Returns an htmx partial with Cytoscape container and inline JS initialization.
    """
    detail = await _load_model_detail_fast(model_service, model_id)
    if detail is None:
        return HTMLResponse(
            '<div class="diagram-empty"><p>Model not found.</p></div>',
            status_code=404,
        )

    # Get icon data from IconService for type colors
    from app.services.icons import IconService
    icon_svc = IconService(models_dir="/app/models", extra_dirs=[settings.marketplace_models_dir])
    icon_map = icon_svc.get_icon_map("tree")

    # Build nodes list: one dict per type
    node_ids = set()
    nodes = []
    for t in detail["types"]:
        icon_data = icon_map.get(t["iri"], {"icon": "circle", "color": "#999"})
        nodes.append({
            "id": t["local_name"],
            "label": t["label"],
            "color": icon_data["color"],
            "external": False,
        })
        node_ids.add(t["local_name"])

    # Build edges list: one dict per ObjectProperty
    # Only include edges where both endpoints exist as nodes
    edges = []
    for idx, p in enumerate(detail["properties"]):
        if p["prop_type"] == "Object" and p["domain"] and p["range"]:
            if p["domain"] not in node_ids or p["range"] not in node_ids:
                continue
            edges.append({
                "id": f"edge-{idx}-{p['domain']}-{p['range']}",
                "source": p["domain"],
                "target": p["range"],
                "label": p["label"],
                "description": p.get("comment", ""),
                "domain_label": p.get("domain", ""),
                "range_label": p.get("range", ""),
                "edge_type": "object_property",
            })

    # Build subclass edges and add external superclass nodes
    subclass_edges = detail.get("subclass_edges", [])
    for sc in subclass_edges:
        # Add external parent nodes (e.g. gist:Category, gist:Collection)
        if sc["parent_external"] and sc["parent_local"] not in node_ids:
            nodes.append({
                "id": sc["parent_local"],
                "label": sc["parent_label"],
                "color": "#94a3b8",  # slate-400, neutral for external types
                "external": True,
            })
            node_ids.add(sc["parent_local"])

        edges.append({
            "id": f"subclass-{sc['child_local']}-{sc['parent_local']}",
            "source": sc["child_local"],
            "target": sc["parent_local"],
            "label": "",
            "description": f"{sc['child_label']} is a subclass of {sc['parent_label']}",
            "domain_label": sc["child_label"],
            "range_label": sc["parent_label"],
            "edge_type": "subclass",
        })

    # Build SHACL property lookup from shapes
    shape_props: dict[str, list] = {}
    for shape in detail["shapes"]:
        tc = shape["target_class"]
        shape_props[tc] = shape["properties"]

    # Fetch instance counts (lightweight single query for installed models only)
    type_iris = [t["iri"] for t in detail["types"]]
    if not detail.get("is_installed", True):
        counts_map = {}
    elif _is_real_model_service(model_service):
        counts_map = await _fetch_type_counts_fast(model_service._client, type_iris)
    else:
        analytics = await model_service.get_type_analytics(type_iris)
        counts_map = {iri: analytics.get(iri, {}).get("count", 0) for iri in type_iris}

    # Build node_data dict for hover popovers
    node_data = {}
    for t in detail["types"]:
        local_name = t["local_name"]
        icon_data = icon_map.get(t["iri"], {"icon": "circle", "color": "#999"})
        props = shape_props.get(local_name, [])[:6]
        count = counts_map.get(t["iri"], 0)
        node_data[local_name] = {
            "label": t["label"],
            "color": icon_data["color"],
            "instance_count": count,
            "properties": [{"name": p["name"], "type": p.get("type", "any")} for p in props],
            "external": False,
        }

    # Add node_data entries for external superclass nodes
    for sc in subclass_edges:
        if sc["parent_external"] and sc["parent_local"] not in node_data:
            node_data[sc["parent_local"]] = {
                "label": sc["parent_label"],
                "color": "#94a3b8",
                "instance_count": 0,
                "properties": [],
                "external": True,
            }

    context = {
        "request": request,
        "user": user,
        "model_id": model_id,
        "nodes": nodes,
        "edges": edges,
        "node_data": node_data,
        "has_edges": len(edges) > 0,
    }
    if _is_htmx_request(request):
        return templates_response(request, "admin/model_ontology_diagram.html", context)
    return templates_response(request, "admin/model_ontology_diagram_page.html", context)


@router.post("/models/install")
async def admin_models_install(
    request: Request,
    user: User = Depends(require_role("owner")),
    model_service: ModelService = Depends(get_model_service),
    ops_log: OperationsLogService = Depends(get_ops_log_service),
    path: str = Form(...),
    skip_seed: bool | None = Form(None),
    include_seed: bool | None = Form(None),
    return_to: str | None = Form(None),
):
    """Install a Mental Model from a filesystem path.

    Returns the updated model table partial for htmx swap.
    """
    if (
        skip_seed is not None
        and include_seed is not None
        and skip_seed == include_seed
    ):
        flag_val = "true" if skip_seed else "false"
        raise HTTPException(
            status_code=400,
            detail=f"Cannot specify both skip_seed={flag_val} and include_seed={flag_val}",
        )

    effective_skip_seed = (
        skip_seed if skip_seed is not None else (include_seed is False)
    )
    result = await model_service.install(
        Path(path), user_id=user.id, skip_seed=effective_skip_seed
    )
    models = await model_service.list_models()
    installed_ids = {m.model_id for m in models}
    available_models = scan_available_models("/app/models", installed_ids)
    context = {"request": request, "models": models, "available_models": available_models}

    if not result.success:
        error_msg = "; ".join(result.errors)
        context["error"] = error_msg
        logger.warning("Model install failed: %s", error_msg)
        # Log failed install to ops log (fire-and-forget)
        try:
            await ops_log.log_activity(
                activity_type="model.install",
                label=f"Install model from {path}",
                actor=f"urn:sempkm:user:{user.id}",
                used_iris=[path],
                status="failed",
                error_message=error_msg,
            )
        except Exception:
            logger.warning("Failed to write ops log for model install failure", exc_info=True)
    else:
        # Invalidate ViewSpec, ValidationService & ShapesService caches after successful model install
        request.app.state.view_spec_service.invalidate_cache()
        if getattr(request.app.state, "validation_service", None) is not None:
            request.app.state.validation_service.invalidate_cache()
        if getattr(request.app.state, "shapes_service", None) is not None:
            request.app.state.shapes_service.clear_cache()
        context["success"] = f"Model '{result.model_id}' installed successfully."
        if effective_skip_seed:
            context["success"] += " (Seed data skipped.)"
        if result.warnings:
            context["success"] += " Warnings: " + "; ".join(result.warnings)
        # Log successful install to ops log (fire-and-forget)
        try:
            model_iri = f"urn:sempkm:model:{result.model_id}"
            await ops_log.log_activity(
                activity_type="model.install",
                label=f"Installed model '{result.model_id}'",
                actor=f"urn:sempkm:user:{user.id}",
                used_iris=[model_iri],
                status="success",
            )
        except Exception:
            logger.warning("Failed to write ops log for model install", exc_info=True)
        # Security audit log (fire-and-forget)
        await _security_audit(
            request, "model_installed",
            user_id=user.id,
            detail={
                "model_id": result.model_id,
                "path": path,
                "skip_seed": effective_skip_seed,
            },
        )

    if return_to == "detail" and result.model_id:
        detail = await _prepare_model_detail(model_service, result.model_id)
        if detail is not None:
            detail_ctx = {
                "request": request,
                "detail": detail,
                "user": user,
            }
            if "error" in context:
                detail_ctx["error"] = context["error"]
            elif "success" in context:
                detail_ctx["success"] = context["success"]
            block = "content" if _is_htmx_request(request) else None
            return templates_response(request, "admin/model_detail.html", detail_ctx, block_name=block)

    return templates_response(request, "admin/models.html", context, block_name="model_table")


@router.post("/models/marketplace-install")
async def admin_models_marketplace_install(
    request: Request,
    user: User = Depends(require_role("owner")),
    model_service: ModelService = Depends(get_model_service),
    ops_log: OperationsLogService = Depends(get_ops_log_service),
    model_id: str = Form(...),
    skip_seed: bool | None = Form(None),
    include_seed: bool | None = Form(None),
):
    """Download, verify, extract, and install a marketplace model.

    Returns the updated model table partial for htmx swap.
    """
    if (
        skip_seed is not None
        and include_seed is not None
        and skip_seed == include_seed
    ):
        flag_val = "true" if skip_seed else "false"
        raise HTTPException(
            status_code=400,
            detail=f"Cannot specify both skip_seed={flag_val} and include_seed={flag_val}",
        )

    effective_skip_seed = (
        skip_seed if skip_seed is not None else (include_seed is False)
    )
    registry_service = getattr(request.app.state, "registry_service", None)
    models = await model_service.list_models()
    installed_ids = {m.model_id for m in models}
    available_models = scan_available_models("/app/models", installed_ids)
    context = {"request": request, "models": models, "available_models": available_models}

    if registry_service is None or not registry_service.enabled:
        context["error"] = "Marketplace is not configured."
        return templates_response(request, "admin/models.html", context, block_name="model_table")

    t0 = time.monotonic()
    try:
        result = await registry_service.download_and_install(
            model_id, model_service, user.id, skip_seed=effective_skip_seed
        )
    except ValueError as exc:
        error_msg = str(exc)
        context["error"] = f"Marketplace install failed: {error_msg}"
        logger.warning("Marketplace install failed for '%s': %s", model_id, error_msg)
        try:
            await ops_log.log_activity(
                activity_type="model.marketplace_install",
                label=f"Marketplace install '{model_id}'",
                actor=f"urn:sempkm:user:{user.id}",
                status="failed",
                error_message=error_msg,
            )
        except Exception:
            logger.warning("Failed to write ops log for marketplace install failure", exc_info=True)
        return templates_response(request, "admin/models.html", context, block_name="model_table")
    except Exception as exc:
        context["error"] = f"Marketplace install failed: unexpected error"
        logger.error("Marketplace install unexpected error for '%s'", model_id, exc_info=True)
        return templates_response(request, "admin/models.html", context, block_name="model_table")

    duration_ms = (time.monotonic() - t0) * 1000

    # Refresh model list after install
    models = await model_service.list_models()
    installed_ids = {m.model_id for m in models}
    available_models = scan_available_models("/app/models", installed_ids)
    context = {"request": request, "models": models, "available_models": available_models}

    # Invalidate ViewSpec, ValidationService & ShapesService caches
    request.app.state.view_spec_service.invalidate_cache()
    if getattr(request.app.state, "validation_service", None) is not None:
        request.app.state.validation_service.invalidate_cache()
    if getattr(request.app.state, "shapes_service", None) is not None:
        request.app.state.shapes_service.clear_cache()

    context["success"] = f"Model '{model_id}' installed from marketplace."
    if effective_skip_seed:
        context["success"] += " (Seed data skipped.)"

    try:
        await ops_log.log_activity(
            activity_type="model.marketplace_install",
            label=f"Installed '{model_id}' from marketplace",
            actor=f"urn:sempkm:user:{user.id}",
            used_iris=[f"urn:sempkm:model:{model_id}"],
            status="success",
        )
    except Exception:
        logger.warning("Failed to write ops log for marketplace install", exc_info=True)

    await _security_audit(
        request, "model_marketplace_installed",
        user_id=user.id,
        detail={
            "model_id": model_id,
            "duration_ms": round(duration_ms),
            "skip_seed": effective_skip_seed,
        },
    )

    logger.info(
        "marketplace.install ok: model=%s duration_ms=%.0f",
        model_id,
        duration_ms,
    )

    return templates_response(request, "admin/models.html", context, block_name="model_table")


async def _models_table_context(request: Request, model_service: ModelService) -> dict:
    """Build the context the model-table partial needs after an action."""
    models = await model_service.list_models()
    installed_ids = {m.model_id for m in models}
    return {
        "request": request,
        "models": models,
        "available_models": scan_available_models("/app/models", installed_ids),
        "disk_upgrades": scan_disk_upgrades(models),
    }


@router.post("/models/{model_id}/upgrade-preview")
async def admin_models_upgrade_preview(
    request: Request,
    model_id: str,
    user: User = Depends(require_role("owner")),
    model_service: ModelService = Depends(get_model_service),
):
    """Show what upgrading a model would change, without changing anything.

    Every query behind this is a SELECT, so it is safe to run repeatedly.
    """
    context = await _models_table_context(request, model_service)
    plan = await model_service.plan_upgrade(model_id)
    context["upgrade_plan"] = plan
    if not plan.success:
        context["error"] = (
            f"Could not plan an upgrade for '{model_id}': "
            f"{'; '.join(plan.errors)}"
        )
    return templates_response(
        request, "admin/models.html", context, block_name="model_table"
    )


@router.post("/models/{model_id}/upgrade")
async def admin_models_upgrade(
    request: Request,
    model_id: str,
    user: User = Depends(require_role("owner")),
    model_service: ModelService = Depends(get_model_service),
    ops_log: OperationsLogService = Depends(get_ops_log_service),
    db: AsyncSession = Depends(get_db_session),
):
    """Upgrade an installed model from its on-disk archive, migrating data.

    This is the non-marketplace counterpart to ``admin_models_update``: the
    archive is already on disk, either bundled or downloaded earlier, and has
    moved ahead of the installed version.
    """
    t0 = time.monotonic()
    result = await model_service.upgrade(model_id, user.id)
    duration_ms = (time.monotonic() - t0) * 1000

    context = await _models_table_context(request, model_service)

    if not result.success:
        context["error"] = (
            f"Upgrade of '{model_id}' failed: {'; '.join(result.errors)}"
        )
        logger.warning(
            "model.upgrade failed: model=%s errors=%s", model_id, result.errors
        )
        return templates_response(
            request, "admin/models.html", context, block_name="model_table"
        )

    await _reset_inference_state(db, model_id)
    request.app.state.view_spec_service.invalidate_cache()
    if getattr(request.app.state, "validation_service", None) is not None:
        request.app.state.validation_service.invalidate_cache()

    summary = (
        f"Model '{model_id}' upgraded from v{result.from_version} to "
        f"v{result.to_version}."
    )
    if result.migrations_applied:
        summary += (
            f" Applied {len(result.migrations_applied)} migration(s) "
            f"({', '.join(result.migrations_applied)}): "
            f"{result.triples_deleted} triple(s) removed, "
            f"{result.triples_inserted} added."
        )
    else:
        summary += " No instance data needed migrating."
    if result.warnings:
        summary += " " + " ".join(result.warnings)
    context["success"] = summary

    try:
        await ops_log.log_activity(
            activity_type="model.upgrade",
            label=(
                f"Upgraded '{model_id}' from v{result.from_version} to "
                f"v{result.to_version}"
            ),
            actor=f"urn:sempkm:user:{user.id}",
            used_iris=[f"urn:sempkm:model:{model_id}"],
            status="success",
        )
    except Exception:
        logger.warning("Failed to write ops log for model upgrade", exc_info=True)

    await _security_audit(
        request,
        "model_upgraded",
        user_id=user.id,
        detail={
            "model_id": model_id,
            "old_version": result.from_version,
            "new_version": result.to_version,
            "migrations_applied": result.migrations_applied,
            "triples_deleted": result.triples_deleted,
            "triples_inserted": result.triples_inserted,
            "duration_ms": round(duration_ms),
        },
    )

    logger.info(
        "model.upgrade ok: model=%s old=%s new=%s migrations=%d duration_ms=%.0f",
        model_id,
        result.from_version,
        result.to_version,
        len(result.migrations_applied),
        duration_ms,
    )
    return templates_response(
        request, "admin/models.html", context, block_name="model_table"
    )


@router.post("/models/{model_id}/update")
async def admin_models_update(
    request: Request,
    model_id: str,
    user: User = Depends(require_role("owner")),
    model_service: ModelService = Depends(get_model_service),
    client: TriplestoreClient = Depends(get_triplestore_client),
    ops_log: OperationsLogService = Depends(get_ops_log_service),
    db: AsyncSession = Depends(get_db_session),
):
    """Update an installed model to the latest marketplace version.

    Safe ordering: download and verify the new archive BEFORE uninstalling
    the old version. This prevents data loss if the download fails.
    Returns the updated model table partial for htmx swap.
    """
    registry_service = getattr(request.app.state, "registry_service", None)
    models = await model_service.list_models()
    installed_ids = {m.model_id for m in models}
    available_models = scan_available_models("/app/models", installed_ids)
    context: dict = {"request": request, "models": models, "available_models": available_models}

    if registry_service is None or not registry_service.enabled:
        context["error"] = "Marketplace is not configured."
        return templates_response(request, "admin/models.html", context, block_name="model_table")

    # Verify model is actually installed
    current = next((m for m in models if m.model_id == model_id), None)
    if current is None:
        context["error"] = f"Model '{model_id}' is not installed."
        return templates_response(request, "admin/models.html", context, block_name="model_table")

    t0 = time.monotonic()
    tmpdir = None
    try:
        import hashlib as _hashlib
        import tempfile as _tempfile
        import shutil as _shutil

        # Fetch catalog entry
        catalog = await registry_service.fetch_catalog()
        entry = next((m for m in catalog if m.get("id") == model_id), None)
        if entry is None:
            raise ValueError(f"Model '{model_id}' not found in marketplace catalog")

        archive_url = entry.get("archive_url", "")
        expected_sha = entry.get("sha256", "")
        if not archive_url:
            raise ValueError(f"Model '{model_id}' has no archive_url in catalog")

        # SSRF check
        from app.security.ssrf import validate_outbound_url
        validate_outbound_url(archive_url)

        # Download to tmpdir
        tmpdir = Path(_tempfile.mkdtemp(prefix="sempkm-update-"))
        archive_path = tmpdir / f"{model_id}.tar.gz"

        async with httpx.AsyncClient() as http_client:
            resp = await http_client.get(
                archive_url, timeout=30.0, follow_redirects=True,
            )
            resp.raise_for_status()
            archive_bytes = resp.content

        # SHA-256 verification
        actual_sha = _hashlib.sha256(archive_bytes).hexdigest()
        if expected_sha and actual_sha != expected_sha:
            raise ValueError(
                f"SHA-256 mismatch for '{model_id}': "
                f"expected {expected_sha}, got {actual_sha}"
            )

        # Extract and validate
        archive_path.write_bytes(archive_bytes)
        extract_dir = tmpdir / "extracted"
        from app.security.tar_validator import safe_extract
        safe_extract(archive_path, extract_dir)

        manifest_candidates = list(extract_dir.rglob("manifest.yaml"))
        if not manifest_candidates:
            raise ValueError(
                f"Extracted archive for '{model_id}' contains no manifest.yaml"
            )
        model_dir = manifest_candidates[0].parent

        # Archive downloaded and verified. Upgrade in place rather than
        # remove-then-reinstall: remove() refuses to run once instances of the
        # model's types exist, which used to make any model in real use
        # impossible to update. upgrade() refreshes the schema artifacts and
        # migrates instance data instead, and never deletes user data.
        upgrade_result = await model_service.upgrade(
            model_id, user.id, model_dir=model_dir
        )
        if not upgrade_result.success:
            raise ValueError(
                f"Upgrade failed: {'; '.join(upgrade_result.errors)}"
            )

        # upgrade() drops the inferred graph; clear the incremental-inference
        # bookkeeping alongside it so the next recompute starts clean. The
        # model's entailment settings are kept, unlike on uninstall.
        await _reset_inference_state(db, model_id)

        # Persist to models_data_dir only once the upgrade has succeeded, so a
        # failed update leaves the previous archive on disk intact.
        dest = registry_service._models_data_dir / model_id
        if dest.exists():
            _shutil.rmtree(dest)
        registry_service._models_data_dir.mkdir(parents=True, exist_ok=True)
        _shutil.copytree(model_dir, dest)

        # Invalidate ViewSpec & ValidationService caches
        request.app.state.view_spec_service.invalidate_cache()
        if getattr(request.app.state, "validation_service", None) is not None:
            request.app.state.validation_service.invalidate_cache()

        duration_ms = (time.monotonic() - t0) * 1000

        # Refresh model list
        models = await model_service.list_models()
        installed_ids = {m.model_id for m in models}
        available_models = scan_available_models("/app/models", installed_ids)
        context = {"request": request, "models": models, "available_models": available_models}

        old_ver = current.version
        new_ver = entry.get("version", "unknown")
        summary = f"Model '{model_id}' updated from v{old_ver} to v{new_ver}."
        if upgrade_result.migrations_applied:
            summary += (
                f" Applied {len(upgrade_result.migrations_applied)} migration(s) "
                f"({', '.join(upgrade_result.migrations_applied)}): "
                f"{upgrade_result.triples_deleted} triple(s) removed, "
                f"{upgrade_result.triples_inserted} added."
            )
        if upgrade_result.warnings:
            summary += " " + " ".join(upgrade_result.warnings)
        context["success"] = summary

        # Ops log
        try:
            model_iri = f"urn:sempkm:model:{model_id}"
            await ops_log.log_activity(
                activity_type="model.marketplace_update",
                label=f"Updated '{model_id}' from v{old_ver} to v{new_ver}",
                actor=f"urn:sempkm:user:{user.id}",
                used_iris=[model_iri],
                status="success",
            )
        except Exception:
            logger.warning("Failed to write ops log for model update", exc_info=True)

        # Security audit
        await _security_audit(
            request, "model_marketplace_updated",
            user_id=user.id,
            detail={
                "model_id": model_id,
                "old_version": old_ver,
                "new_version": new_ver,
                "duration_ms": round(duration_ms),
            },
        )

        logger.info(
            "marketplace.update ok: model=%s old=%s new=%s duration_ms=%.0f",
            model_id, old_ver, new_ver, duration_ms,
        )

        return templates_response(request, "admin/models.html", context, block_name="model_table")

    except ValueError as exc:
        error_msg = str(exc)
        context["error"] = f"Model update failed: {error_msg}"
        logger.warning("Model update failed for '%s': %s", model_id, error_msg)
        try:
            await ops_log.log_activity(
                activity_type="model.marketplace_update",
                label=f"Update '{model_id}'",
                actor=f"urn:sempkm:user:{user.id}",
                status="failed",
                error_message=error_msg,
            )
        except Exception:
            logger.warning("Failed to write ops log for model update failure", exc_info=True)
        return templates_response(request, "admin/models.html", context, block_name="model_table")
    except Exception:
        context["error"] = "Model update failed: unexpected error"
        logger.error("Model update unexpected error for '%s'", model_id, exc_info=True)
        return templates_response(request, "admin/models.html", context, block_name="model_table")
    finally:
        if tmpdir and tmpdir.exists():
            import shutil as _shutil
            _shutil.rmtree(tmpdir, ignore_errors=True)


@router.delete("/models/{model_id}")
async def admin_models_remove(
    request: Request,
    model_id: str,
    user: User = Depends(require_role("owner")),
    model_service: ModelService = Depends(get_model_service),
    client: TriplestoreClient = Depends(get_triplestore_client),
    ops_log: OperationsLogService = Depends(get_ops_log_service),
    db: AsyncSession = Depends(get_db_session),
):
    """Remove an installed Mental Model.

    Returns the updated model table partial for htmx swap.
    Handles 404 (not installed) and 409 (user data exists) errors.
    Also cleans up inference artifacts: inferred graph, triple state, settings.
    """
    result = await model_service.remove(model_id)
    models = await model_service.list_models()
    installed_ids = {m.model_id for m in models}
    available_models = scan_available_models("/app/models", installed_ids)
    context = {"request": request, "models": models, "available_models": available_models}

    if not result.success:
        error_msg = "; ".join(result.errors)
        context["error"] = error_msg
        logger.warning("Model remove failed for '%s': %s", model_id, error_msg)
        # Log failed removal to ops log (fire-and-forget)
        try:
            model_iri = f"urn:sempkm:model:{model_id}"
            await ops_log.log_activity(
                activity_type="model.remove",
                label=f"Remove model '{model_id}'",
                actor=f"urn:sempkm:user:{user.id}",
                used_iris=[model_iri],
                status="failed",
                error_message=error_msg,
            )
        except Exception:
            logger.warning("Failed to write ops log for model remove failure", exc_info=True)
    else:
        # Clean up inference artifacts
        await _cleanup_inference_on_uninstall(client, db, user.id, model_id)

        # Invalidate ViewSpec & ValidationService caches after successful model removal
        request.app.state.view_spec_service.invalidate_cache()
        if getattr(request.app.state, "validation_service", None) is not None:
            request.app.state.validation_service.invalidate_cache()

        context["success"] = f"Model '{model_id}' removed."
        # Log successful removal to ops log (fire-and-forget)
        try:
            model_iri = f"urn:sempkm:model:{model_id}"
            await ops_log.log_activity(
                activity_type="model.remove",
                label=f"Removed model '{model_id}'",
                actor=f"urn:sempkm:user:{user.id}",
                used_iris=[model_iri],
                status="success",
            )
        except Exception:
            logger.warning("Failed to write ops log for model remove", exc_info=True)
        # Security audit log (fire-and-forget)
        await _security_audit(
            request, "model_uninstalled",
            user_id=user.id,
            detail={"model_id": model_id},
        )

    return templates_response(request, "admin/models.html", context, block_name="model_table")


@router.post("/models/{model_id}/refresh-artifacts")
async def admin_models_refresh_artifacts(
    request: Request,
    model_id: str,
    user: User = Depends(require_role("owner")),
    model_service: ModelService = Depends(get_model_service),
    ops_log: OperationsLogService = Depends(get_ops_log_service),
):
    """Refresh a model's artifact graphs (ontology, shapes, views, rules) from disk.

    Reloads artifact files without touching user data or requiring uninstall/reinstall.
    Returns model table partial (list page) or model detail content (detail page)
    depending on the htmx target.
    """
    result = await model_service.refresh_artifacts(model_id)
    model_iri = f"urn:sempkm:model:{model_id}"

    if not result.success:
        error_msg = "; ".join(result.errors)
        logger.warning("Model artifact refresh failed for '%s': %s", model_id, error_msg)
        # Log failed refresh to ops log (fire-and-forget)
        try:
            await ops_log.log_activity(
                activity_type="model.refresh",
                label=f"Refresh artifacts for model '{model_id}'",
                actor=f"urn:sempkm:user:{user.id}",
                used_iris=[model_iri],
                status="failed",
                error_message=error_msg,
            )
        except Exception:
            logger.warning("Failed to write ops log for model refresh failure", exc_info=True)

        # Return appropriate partial based on htmx target
        hx_target = request.headers.get("HX-Target", "")
        if hx_target == "app-content":
            # Detail page — re-render full detail view with error
            return await _refresh_detail_response(request, model_id, model_service, user, error=error_msg)
        else:
            # List page — return model table partial
            models = await model_service.list_models()
            installed_ids = {m.model_id for m in models}
            available_models = scan_available_models("/app/models", installed_ids)
            context = {"request": request, "models": models, "available_models": available_models, "error": error_msg}
            return templates_response(request, "admin/models.html", context, block_name="model_table")
    else:
        # Invalidate ViewSpec & ValidationService caches after successful artifact refresh
        request.app.state.view_spec_service.invalidate_cache()
        if getattr(request.app.state, "validation_service", None) is not None:
            request.app.state.validation_service.invalidate_cache()
        graphs_str = ", ".join(result.graphs_refreshed)
        success_msg = f"Model '{model_id}' artifacts refreshed ({graphs_str})."
        # Log successful refresh to ops log (fire-and-forget)
        try:
            await ops_log.log_activity(
                activity_type="model.refresh",
                label=f"Refreshed artifacts for model '{model_id}'",
                actor=f"urn:sempkm:user:{user.id}",
                used_iris=[model_iri],
                status="success",
            )
        except Exception:
            logger.warning("Failed to write ops log for model refresh", exc_info=True)

        # Return appropriate partial based on htmx target
        hx_target = request.headers.get("HX-Target", "")
        if hx_target == "app-content":
            # Detail page — re-render full detail view with success
            return await _refresh_detail_response(request, model_id, model_service, user, success=success_msg)
        else:
            # List page — return model table partial
            models = await model_service.list_models()
            installed_ids = {m.model_id for m in models}
            available_models = scan_available_models("/app/models", installed_ids)
            context = {"request": request, "models": models, "available_models": available_models, "success": success_msg}
            return templates_response(request, "admin/models.html", context, block_name="model_table")


async def _refresh_detail_response(
    request: Request,
    model_id: str,
    model_service: ModelService,
    user: User,
    error: str | None = None,
    success: str | None = None,
):
    """Build the model detail response for a refresh triggered from the detail page.

    Re-uses the same enrichment and parallel loading pipeline as admin_model_detail().
    """
    detail = await _prepare_model_detail(model_service, model_id)
    if detail is None:
        models = await model_service.list_models()
        context = {"request": request, "models": models, "error": f"Model '{model_id}' not found.", "user": user}
        return templates_response(request, "admin/models.html", context, block_name="content")

    context = {"request": request, "detail": detail, "user": user}
    if error:
        context["error"] = error
    if success:
        context["success"] = success

    return templates_response(request, "admin/model_detail.html", context, block_name="content")


# ---- Inference cleanup on model uninstall ----


async def _reset_inference_state(db: AsyncSession, model_id: str) -> None:
    """Clear incremental-inference bookkeeping after a model's ontology changed.

    Unlike :func:`_cleanup_inference_on_uninstall`, this keeps the model's
    entailment settings — an upgrade is the same model, so the user's choice
    of which entailments to run still applies.
    """
    from app.inference.models import InferenceTripleState
    from sqlalchemy import delete

    try:
        await db.execute(delete(InferenceTripleState))
        logger.info(
            "Cleared inference_triple_state after upgrading model '%s'", model_id
        )
    except Exception:
        logger.warning(
            "Failed to clear inference_triple_state after upgrading model '%s'",
            model_id,
            exc_info=True,
        )


async def _cleanup_inference_on_uninstall(
    client: TriplestoreClient,
    db: AsyncSession,
    user_id,
    model_id: str,
) -> None:
    """Clean up all inference artifacts when a model is uninstalled.

    1. Drop urn:sempkm:inferred graph (inferred triples may cross-reference
       multiple models' ontology axioms; full recompute is the correct approach)
    2. Delete all inference_triple_state SQLite records
    3. Remove entailment settings for this model from user settings

    Args:
        client: Triplestore client for SPARQL graph cleanup.
        db: Database session for SQLite cleanup.
        user_id: User ID for settings cleanup.
        model_id: The model being uninstalled.
    """
    from app.models.registry import clear_inferred_graph
    from app.inference.models import InferenceTripleState
    from sqlalchemy import delete

    # 1. Drop inferred graph
    try:
        await clear_inferred_graph(client)
        logger.info("Cleared urn:sempkm:inferred graph during model uninstall")
    except Exception as e:
        logger.warning("Failed to clear inferred graph: %s", e)

    # 2. Delete all inference_triple_state records
    try:
        await db.execute(delete(InferenceTripleState))
        logger.info("Cleared inference_triple_state table during model uninstall")
    except Exception as e:
        logger.warning("Failed to clear inference_triple_state: %s", e)

    # 3. Remove entailment settings for this model
    try:
        settings_svc = SettingsService()
        for manifest_key in MANIFEST_KEY_TO_TYPE:
            settings_key = f"inference.{model_id}.{manifest_key}"
            await settings_svc.reset_override(user_id, settings_key, db)
        logger.info("Removed entailment settings for model '%s'", model_id)
    except Exception as e:
        logger.warning("Failed to remove entailment settings: %s", e)


# ---- Entailment Config endpoints ----

# Display names, descriptions, and tooltip hints for each entailment type
ENTAILMENT_DISPLAY = {
    "owl:inverseOf": {
        "display_name": "Inverse Properties",
        "description": "When A relates to B via a property, the symmetric inverse relation from B back to A is automatically materialized.",
        "tooltip": "Bidirectional link derivation: asserting (A, p, B) automatically infers (B, q, A).",
    },
    "rdfs:subClassOf": {
        "display_name": "Class Hierarchy",
        "description": "Instances of a more specific subclass are automatically inferred to also be instances of its parent superclass.",
        "tooltip": "Type inheritance: asserting (X, rdf:type, SubClass) infers (X, rdf:type, SuperClass).",
    },
    "rdfs:subPropertyOf": {
        "display_name": "Property Hierarchy",
        "description": "When a specialized sub-property connects two resources, the broader super-property relation is inferred as well.",
        "tooltip": "Property generalization: asserting (A, subProp, B) infers (A, superProp, B).",
    },
    "owl:TransitiveProperty": {
        "display_name": "Transitive Properties",
        "description": "If A relates to B and B relates to C through a transitive property, the direct chain A to C is inferred.",
        "tooltip": "Transitive closure: (A, p, B) and (B, p, C) infers (A, p, C).",
    },
    "rdfs:domain/rdfs:range": {
        "display_name": "Domain/Range Type Inference",
        "description": "Resource types are inferred automatically from a property's declared subject domain and object range.",
        "tooltip": "Schema typing: using a property infers the subject's domain type and object's range type.",
    },
    "sh:rule": {
        "display_name": "SHACL Rules",
        "description": "SHACL Advanced Features (SHACL-AF) rules declared in the model's rules file. These express custom derivations beyond OWL 2 RL axioms.",
        "tooltip": "Custom SPARQL/triple derivation rules shipped in the model's rules graph.",
    },
}


async def _query_entailment_examples(
    client: TriplestoreClient,
    model_id: str,
    label_service: LabelService,
) -> dict[str, list[dict]]:
    """Query the model's ontology and rules graphs concurrently for entailment examples.

    Returns a dict mapping entailment type labels to lists of example dicts
    (each with ``label_a``, ``label_b``, and ``tooltip``).
    """
    ontology_graph = f"urn:sempkm:model:{model_id}:ontology"
    rules_graph = f"urn:sempkm:model:{model_id}:rules"

    sparql_inverse = f"""SELECT ?p ?q WHERE {{
  GRAPH <{ontology_graph}> {{
    ?p <http://www.w3.org/2002/07/owl#inverseOf> ?q .
  }}
}}"""
    sparql_subclass = f"""SELECT ?sub ?super WHERE {{
  GRAPH <{ontology_graph}> {{
    ?sub <http://www.w3.org/2000/01/rdf-schema#subClassOf> ?super .
    FILTER(!isBlank(?sub)) FILTER(!isBlank(?super))
  }}
}}"""
    sparql_subprop = f"""SELECT ?sub ?super WHERE {{
  GRAPH <{ontology_graph}> {{
    ?sub <http://www.w3.org/2000/01/rdf-schema#subPropertyOf> ?super .
    FILTER(!isBlank(?sub)) FILTER(!isBlank(?super))
  }}
}}"""
    sparql_transitive = f"""SELECT ?p WHERE {{
  GRAPH <{ontology_graph}> {{
    ?p a <http://www.w3.org/2002/07/owl#TransitiveProperty> .
  }}
}}"""
    sparql_domain_range = f"""SELECT ?p ?domain ?range WHERE {{
  GRAPH <{ontology_graph}> {{
    OPTIONAL {{ ?p <http://www.w3.org/2000/01/rdf-schema#domain> ?domain }}
    OPTIONAL {{ ?p <http://www.w3.org/2000/01/rdf-schema#range> ?range }}
    FILTER(BOUND(?domain) || BOUND(?range))
  }}
}} LIMIT 10"""
    sparql_rules = f"""SELECT ?label WHERE {{
  GRAPH <{rules_graph}> {{
    ?shape <http://www.w3.org/ns/shacl#rule> ?ruleNode .
    ?ruleNode <http://www.w3.org/2000/01/rdf-schema#label> ?label .
  }}
}}"""

    results = await asyncio.gather(
        client.query(sparql_inverse),
        client.query(sparql_subclass),
        client.query(sparql_subprop),
        client.query(sparql_transitive),
        client.query(sparql_domain_range),
        client.query(sparql_rules),
        return_exceptions=True,
    )

    def _bindings(res) -> list[dict]:
        if isinstance(res, Exception) or not isinstance(res, dict):
            return []
        return res.get("results", {}).get("bindings", [])

    inv_rows = [(b["p"]["value"], b["q"]["value"]) for b in _bindings(results[0])]
    sub_rows = [(b["sub"]["value"], b["super"]["value"]) for b in _bindings(results[1])]
    subp_rows = [(b["sub"]["value"], b["super"]["value"]) for b in _bindings(results[2])]
    trans_rows = [b["p"]["value"] for b in _bindings(results[3])]
    dr_rows = [
        (
            b["p"]["value"],
            b.get("domain", {}).get("value", ""),
            b.get("range", {}).get("value", ""),
        )
        for b in _bindings(results[4])
    ]
    rule_labels = [b["label"]["value"] for b in _bindings(results[5])]

    # Batch-resolve every IRI across all 5 ontology axiom groups in ONE LabelService call
    all_iris: list[str] = []
    for p, q in inv_rows:
        all_iris.extend((p, q))
    for s, sp in sub_rows:
        all_iris.extend((s, sp))
    for s, sp in subp_rows:
        all_iris.extend((s, sp))
    all_iris.extend(trans_rows)
    for p, d, r in dr_rows:
        all_iris.append(p)
        if d:
            all_iris.append(d)
        if r:
            all_iris.append(r)

    unique_iris = list(dict.fromkeys(all_iris))
    labels: dict[str, str] = {}
    if unique_iris:
        try:
            labels = await label_service.resolve_batch(unique_iris)
        except Exception:
            labels = {}

    examples: dict[str, list[dict]] = {}

    if inv_rows:
        examples["owl:inverseOf"] = [
            {
                "label_a": labels.get(p, p),
                "label_b": labels.get(q, q),
                "tooltip": (
                    f"Asserting '{labels.get(p, p)}' from A to B automatically "
                    f"infers '{labels.get(q, q)}' from B to A."
                ),
            }
            for p, q in inv_rows
        ]

    if sub_rows:
        examples["rdfs:subClassOf"] = [
            {
                "label_a": labels.get(s, s),
                "label_b": labels.get(sp, sp),
                "tooltip": (
                    f"Every instance of '{labels.get(s, s)}' is also inferred "
                    f"to be a '{labels.get(sp, sp)}'."
                ),
            }
            for s, sp in sub_rows
        ]

    if subp_rows:
        examples["rdfs:subPropertyOf"] = [
            {
                "label_a": labels.get(s, s),
                "label_b": labels.get(sp, sp),
                "tooltip": (
                    f"Any link using '{labels.get(s, s)}' also implies "
                    f"the parent relation '{labels.get(sp, sp)}'."
                ),
            }
            for s, sp in subp_rows
        ]

    if trans_rows:
        examples["owl:TransitiveProperty"] = [
            {
                "label_a": labels.get(p, p),
                "label_b": "transitive",
                "tooltip": (
                    f"Chains of '{labels.get(p, p)}' (A -> B -> C) automatically "
                    f"infer the direct link (A -> C)."
                ),
            }
            for p in trans_rows
        ]

    if dr_rows:
        dr_examples = []
        for p, d, r in dr_rows:
            p_label = labels.get(p, p)
            parts = []
            tip_parts = []
            if d:
                d_label = labels.get(d, d)
                parts.append(f"domain: {d_label}")
                tip_parts.append(f"subject is inferred as '{d_label}'")
            if r:
                r_label = labels.get(r, r)
                parts.append(f"range: {r_label}")
                tip_parts.append(f"object is inferred as '{r_label}'")
            if parts:
                dr_examples.append({
                    "label_a": p_label,
                    "label_b": ", ".join(parts),
                    "tooltip": f"When '{p_label}' is used, " + " and ".join(tip_parts) + ".",
                })
        if dr_examples:
            examples["rdfs:domain/rdfs:range"] = dr_examples

    if rule_labels:
        examples["sh:rule"] = [
            {
                "label_a": lbl,
                "label_b": "",
                "tooltip": f"SHACL-AF derivation rule: {lbl}",
            }
            for lbl in rule_labels
        ]

    return examples


def _load_entailment_defaults(model_id: str) -> dict[str, bool]:
    """Load entailment defaults from a model's manifest.yaml.

    Returns a dict mapping manifest keys (e.g., 'owl_inverseOf') to booleans.
    Falls back to all-disabled if manifest cannot be read.
    """
    from app.models.manifest import parse_manifest
    from app.models.paths import resolve_model_dir

    defaults = {key: False for key in MANIFEST_KEY_TO_TYPE}

    model_dir = resolve_model_dir(model_id)
    if model_dir is None:
        return defaults

    try:
        manifest = parse_manifest(model_dir)
    except Exception:
        logger.warning(
            "Failed to parse manifest for model '%s' when loading entailment defaults",
            model_id,
            exc_info=True,
        )
        return defaults

    for key, val in manifest.entailment_defaults.items():
        if key in MANIFEST_KEY_TO_TYPE:
            defaults[key] = val

    return defaults


async def _get_entailment_config_for_model(
    model_id: str, user_id, db: AsyncSession
) -> dict[str, bool]:
    """Resolve entailment config: manifest defaults + user overrides.

    Returns dict mapping manifest keys to enabled booleans.
    """
    defaults = _load_entailment_defaults(model_id)

    # Check for user overrides via SettingsService
    settings_svc = SettingsService()
    overrides = await settings_svc.get_user_overrides(user_id, db)

    for manifest_key in MANIFEST_KEY_TO_TYPE:
        settings_key = f"inference.{model_id}.{manifest_key}"
        if settings_key in overrides:
            defaults[manifest_key] = overrides[settings_key] == "true"

    return defaults


@router.get("/models/{model_id}/entailment")
async def admin_model_entailment(
    request: Request,
    model_id: str,
    user: User = Depends(require_role("owner")),
    model_service: ModelService = Depends(get_model_service),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    db: AsyncSession = Depends(get_db_session),
):
    """Render entailment configuration page for a model.

    Shows toggles for each entailment type with concrete examples
    from the model's ontology.
    """
    # Verify model exists
    models = await model_service.list_models()
    model_info = next((m for m in models if m.model_id == model_id), None)
    if model_info is None:
        return HTMLResponse(
            '<div class="error-box">Model not found.</div>',
            status_code=404,
        )

    # Get current config (manifest defaults + user overrides)
    config = await _get_entailment_config_for_model(model_id, user.id, db)

    # Query ontology for concrete examples
    examples = await _query_entailment_examples(client, model_id, label_service)

    # Build entailment_types list for the template
    entailment_types = []
    for etype in ENTAILMENT_TYPES:
        manifest_key = TYPE_TO_MANIFEST_KEY[etype]
        display = ENTAILMENT_DISPLAY.get(etype, {})
        entailment_types.append({
            "key": manifest_key,
            "type_label": etype,
            "display_name": display.get("display_name", etype),
            "description": display.get("description", ""),
            "enabled": config.get(manifest_key, False),
            "examples": examples.get(etype, []),
        })

    context = {
        "request": request,
        "model": model_info,
        "entailment_types": entailment_types,
        "user": user,
        "success": request.query_params.get("saved"),
    }

    if _is_htmx_request(request):
        return templates_response(
            request, "admin/model_entailment_config.html", context, block_name="content"
        )
    return templates_response(request, "admin/model_entailment_config.html", context)


@router.post("/models/{model_id}/entailment")
async def admin_model_entailment_save(
    request: Request,
    model_id: str,
    user: User = Depends(require_role("owner")),
    model_service: ModelService = Depends(get_model_service),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    db: AsyncSession = Depends(get_db_session),
):
    """Save entailment configuration for a model.

    Reads form checkboxes and persists as user settings overrides.
    """
    # Verify model exists
    models = await model_service.list_models()
    model_info = next((m for m in models if m.model_id == model_id), None)
    if model_info is None:
        return HTMLResponse(
            '<div class="error-box">Model not found.</div>',
            status_code=404,
        )

    form_data = await request.form()
    settings_svc = SettingsService()

    for manifest_key in MANIFEST_KEY_TO_TYPE:
        settings_key = f"inference.{model_id}.{manifest_key}"
        # Checkbox: present in form data = true, absent = false
        enabled = manifest_key in form_data
        await settings_svc.set_override(user.id, settings_key, str(enabled).lower(), db)

    # Re-render the page with success message
    config = await _get_entailment_config_for_model(model_id, user.id, db)
    examples = await _query_entailment_examples(client, model_id, label_service)

    entailment_types = []
    for etype in ENTAILMENT_TYPES:
        mk = TYPE_TO_MANIFEST_KEY[etype]
        display = ENTAILMENT_DISPLAY.get(etype, {})
        entailment_types.append({
            "key": mk,
            "type_label": etype,
            "display_name": display.get("display_name", etype),
            "description": display.get("description", ""),
            "enabled": config.get(mk, False),
            "examples": examples.get(etype, []),
        })

    context = {
        "request": request,
        "model": model_info,
        "entailment_types": entailment_types,
        "user": user,
        "success": "Configuration saved. Changes take effect on the next inference run.",
    }

    if _is_htmx_request(request):
        return templates_response(
            request, "admin/model_entailment_config.html", context, block_name="content"
        )
    return templates_response(request, "admin/model_entailment_config.html", context)


def _get_auth_service(request: Request) -> AuthService:
    """Get AuthService from app state (same session factory as auth router)."""
    return request.app.state.auth_service


# ---- API Key management endpoints ----


@router.get("/api-keys")
async def admin_api_keys(
    request: Request,
    user: User = Depends(require_role("owner")),
):
    """Render API key management page with token list and create form."""
    auth_service = _get_auth_service(request)
    tokens = await auth_service.list_api_tokens(user.id)
    context = {
        "request": request,
        "tokens": tokens,
        "user": user,
    }
    if _is_htmx_request(request):
        return templates_response(request, "admin/api_tokens.html", context, block_name="content")
    return templates_response(request, "admin/api_tokens.html", context)


@router.post("/api-keys")
async def admin_api_keys_create(
    request: Request,
    user: User = Depends(require_role("owner")),
    name: str = Form(...),
    scopes: list[str] = Form(default=[]),
):
    """Create a new API token with optional scope restriction.

    Returns the updated token list partial with the plaintext token displayed
    once in a success banner. The plaintext is never stored — this is the only
    time it's visible.
    """
    from app.auth.models import VALID_SCOPES

    # Build scope string from checkbox selections
    if scopes:
        invalid = set(scopes) - VALID_SCOPES
        if invalid:
            auth_service = _get_auth_service(request)
            tokens = await auth_service.list_api_tokens(user.id)
            context = {
                "request": request,
                "user": user,
                "tokens": tokens,
                "error": f"Invalid scope(s): {', '.join(sorted(invalid))}",
            }
            return templates_response(request, "admin/api_tokens.html", context, block_name="token_list")
        scope = ",".join(sorted(scopes))
    else:
        scope = "*"

    auth_service = _get_auth_service(request)
    context: dict = {"request": request, "user": user}

    try:
        plaintext, token_obj = await auth_service.create_api_token(
            user_id=user.id, name=name, scope=scope,
        )
        context["new_token"] = plaintext
        context["new_token_name"] = token_obj.name
        context["new_token_scope"] = token_obj.scope
        logger.info("API token '%s' created via admin UI for user %s (scope=%s)", name, user.id, scope)
    except Exception as e:
        context["error"] = f"Failed to create API key: {e}"
        logger.warning("API token creation failed: %s", e)

    tokens = await auth_service.list_api_tokens(user.id)
    context["tokens"] = tokens
    return templates_response(request, "admin/api_tokens.html", context, block_name="token_list")


@router.delete("/api-keys/{token_id}")
async def admin_api_keys_delete(
    request: Request,
    token_id: uuid.UUID,
    user: User = Depends(require_role("owner")),
):
    """Revoke (delete) an API token.

    Returns the updated token list partial for htmx swap.
    """
    auth_service = _get_auth_service(request)
    context: dict = {"request": request, "user": user}

    deleted = await auth_service.revoke_api_token(user.id, token_id)
    if not deleted:
        context["error"] = "API key not found."
    else:
        context["success"] = "API key deleted."
        logger.info("API token %s revoked via admin UI for user %s", token_id, user.id)

    tokens = await auth_service.list_api_tokens(user.id)
    context["tokens"] = tokens
    return templates_response(request, "admin/api_tokens.html", context, block_name="token_list")


# ---- Webhook endpoints ----


@router.get("/webhooks")
async def admin_webhooks(
    request: Request,
    user: User = Depends(require_role("owner")),
    webhook_service: WebhookService = Depends(get_webhook_service),
):
    """Render webhook configuration page with list of configured webhooks."""
    webhooks = await webhook_service.list_configs()
    context = {
        "request": request,
        "webhooks": webhooks,
        "event_types": WEBHOOK_EVENT_TYPES,
        "user": user,
    }
    if _is_htmx_request(request):
        return templates_response(request, "admin/webhooks.html", context, block_name="content")
    return templates_response(request, "admin/webhooks.html", context)


@router.post("/webhooks")
async def admin_webhooks_create(
    request: Request,
    user: User = Depends(require_role("owner")),
    webhook_service: WebhookService = Depends(get_webhook_service),
    target_url: str = Form(...),
    events: list[str] = Form(default=[]),
    filters: str = Form(default=""),
):
    """Create a new webhook configuration.

    Accepts target URL, event types (multi-select), and optional filters.
    Returns updated webhook list partial for htmx swap.
    """
    # Parse comma-separated filters into list
    filter_list = [f.strip() for f in filters.split(",") if f.strip()] if filters else []

    context: dict = {
        "request": request,
        "event_types": WEBHOOK_EVENT_TYPES,
    }

    if not events:
        webhooks = await webhook_service.list_configs()
        context["webhooks"] = webhooks
        context["error"] = "Please select at least one event type."
        return templates_response(request, "admin/webhooks.html", context, block_name="webhook_list")

    try:
        await webhook_service.create_config(
            target_url=target_url,
            events=events,
            filters=filter_list if filter_list else None,
        )
        context["success"] = f"Webhook created for {target_url}."
    except Exception as e:
        context["error"] = f"Failed to create webhook: {e}"
        logger.warning("Webhook creation failed: %s", e)

    webhooks = await webhook_service.list_configs()
    context["webhooks"] = webhooks
    return templates_response(request, "admin/webhooks.html", context, block_name="webhook_list")


@router.delete("/webhooks/{webhook_id}")
async def admin_webhooks_delete(
    request: Request,
    webhook_id: str,
    user: User = Depends(require_role("owner")),
    webhook_service: WebhookService = Depends(get_webhook_service),
):
    """Delete a webhook configuration.

    Returns updated webhook list partial for htmx swap.
    """
    context: dict = {
        "request": request,
        "event_types": WEBHOOK_EVENT_TYPES,
    }

    deleted = await webhook_service.delete_config(webhook_id)
    if not deleted:
        context["error"] = f"Webhook '{webhook_id}' not found."
    else:
        context["success"] = "Webhook deleted."

    webhooks = await webhook_service.list_configs()
    context["webhooks"] = webhooks
    return templates_response(request, "admin/webhooks.html", context, block_name="webhook_list")


@router.post("/webhooks/{webhook_id}/toggle")
async def admin_webhooks_toggle(
    request: Request,
    webhook_id: str,
    user: User = Depends(require_role("owner")),
    webhook_service: WebhookService = Depends(get_webhook_service),
):
    """Toggle a webhook's enabled/disabled state.

    Returns updated webhook list partial for htmx swap.
    """
    context: dict = {
        "request": request,
        "event_types": WEBHOOK_EVENT_TYPES,
    }

    try:
        current = await webhook_service.get_config(webhook_id)
        if current is None:
            context["error"] = f"Webhook '{webhook_id}' not found."
        else:
            new_enabled = not current.enabled
            await webhook_service.update_config(webhook_id, enabled=new_enabled)
            state = "enabled" if new_enabled else "disabled"
            context["success"] = f"Webhook {state}."
    except Exception as e:
        context["error"] = f"Failed to toggle webhook: {e}"
        logger.warning("Webhook toggle failed for '%s': %s", webhook_id, e)

    webhooks = await webhook_service.list_configs()
    context["webhooks"] = webhooks
    return templates_response(request, "admin/webhooks.html", context, block_name="webhook_list")


@router.get("/sparql")
async def admin_sparql(request: Request, user: User = Depends(require_role("owner", "member"))):
    """Redirect to workspace with SPARQL panel auto-opened.

    Previously rendered the Yasgui SPARQL console; now redirects to the
    integrated SPARQL panel in the workspace bottom panel.
    """
    from fastapi.responses import RedirectResponse
    return RedirectResponse("/browser?panel=sparql", status_code=302)


# ---- Federation endpoint management ----


@router.get("/federation")
async def admin_federation(
    request: Request,
    user: User = Depends(require_role("owner")),
):
    """Render the federation endpoint management page."""
    from app.sparql.federation_config import get_merged_endpoints

    endpoints = get_merged_endpoints()
    context = {
        "request": request,
        "endpoints": endpoints,
        "user": user,
    }
    if _is_htmx_request(request):
        return templates_response(
            request, "admin/federation.html", context, block_name="content"
        )
    return templates_response(request, "admin/federation.html", context)


@router.post("/federation/add")
async def admin_federation_add(
    request: Request,
    user: User = Depends(require_role("owner")),
    endpoint_url: str = Form(...),
):
    """Add a federation endpoint via the admin UI.

    Returns the updated endpoint list partial for htmx swap.
    """
    from app.sparql.federation_config import add_endpoint, get_merged_endpoints

    url = endpoint_url.strip()
    context: dict = {"request": request, "user": user}

    if not url.startswith(("http://", "https://")):
        context["error"] = "Invalid URL: must start with http:// or https://"
        context["endpoints"] = get_merged_endpoints()
        return templates_response(
            request, "admin/federation.html", context, block_name="endpoint_list"
        )

    try:
        merged = add_endpoint(url)
        context["success"] = f"Endpoint added: {url}"
        context["endpoints"] = merged
        logger.info(
            "Federation endpoint added via admin: %s (user: %s)",
            url,
            user.email,
        )
    except Exception as e:
        context["error"] = f"Failed to add endpoint: {e}"
        context["endpoints"] = get_merged_endpoints()
        logger.warning("Federation endpoint add failed: %s", e)

    return templates_response(
        request, "admin/federation.html", context, block_name="endpoint_list"
    )


@router.delete("/federation/remove")
async def admin_federation_remove(
    request: Request,
    url: str,
    user: User = Depends(require_role("owner")),
):
    """Remove an admin-added federation endpoint via the admin UI.

    Accepts the URL as a query parameter. Returns the updated endpoint
    list partial for htmx swap.
    """
    from app.sparql.federation_config import get_merged_endpoints, remove_endpoint

    context: dict = {"request": request, "user": user}

    try:
        merged = remove_endpoint(url.strip())
        context["success"] = "Endpoint removed."
        context["endpoints"] = merged
        logger.info(
            "Federation endpoint removed via admin: %s (user: %s)",
            url,
            user.email,
        )
    except ValueError as exc:
        context["error"] = str(exc)
        context["endpoints"] = get_merged_endpoints()
    except Exception as e:
        context["error"] = f"Failed to remove endpoint: {e}"
        context["endpoints"] = get_merged_endpoints()
        logger.warning("Federation endpoint remove failed: %s", e)

    return templates_response(
        request, "admin/federation.html", context, block_name="endpoint_list"
    )


def templates_response(request: Request, template: str, context: dict, block_name: str | None = None):
    """Render a template with optional block-level rendering."""
    templates = request.app.state.templates
    if block_name:
        return templates.TemplateResponse(request, template, context, block_name=block_name)
    return templates.TemplateResponse(request, template, context)
