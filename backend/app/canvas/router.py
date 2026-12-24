"""Canvas API & Explorer endpoints for save/load, semantic enrichment, and sessions."""

import base64
import binascii
import html
import inspect
import json
import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import TypeAdapter
from rdflib import URIRef
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.browser._helpers import get_icon_service
from app.canvas.convo import stream_convo_turn
from app.canvas.jsoncanvas import (
    canvas_document_to_jsoncanvas,
    jsoncanvas_to_canvas_document,
    slugify_canvas_filename,
)
from app.canvas.rdf_sync import (
    SEMPKM_CANVAS_TYPE,
    delete_canvas_from_rdf,
    sync_canvas_to_rdf,
    sync_trails_to_rdf,
    trail_resource_iri,
)
from app.canvas.schemas import (
    AttachmentUploadResponse,
    BatchEdge,
    BatchEdgesRequest,
    BatchEdgesResponse,
    BatchPromoteRequest,
    BatchPromoteResponse,
    BatchPromoteResultEntry,
    CanvasPutBody,
    CanvasNudgeItem,
    CanvasNudgesResponse,
    CanvasOpLogEntry,
    CanvasResponse,
    CanvasShelfPayload,
    CanvasTimelineResponse,
    ConvoTurnRequest,
    DiscoursePresetRequest,
    DiscoursePresetResponse,
    EvaluateRulesRequest,
    EvaluateRulesResponse,
    ExpandFacetGroup,
    ExpandFacetItem,
    ExpandFacetsResponse,
    ExtractedPropertyChip,
    ExtractPropertyRequest,
    ExtractPropertyResponse,
    GenerateDiagramRequest,
    GenerateDiagramResponse,
    GraphDiffCommitRequest,
    GraphDiffCommitResponse,
    GraphDiffItem,
    GraphDiffRequest,
    GraphDiffResponse,
    InboundCountResponse,
    InboundSampleSource,
    JsonCanvasImportRequest,
    JsonCanvasImportResponse,
    LensFrameRunRequest,
    LensFrameRunResponse,
    LinearizeRequest,
    LinearizeResponse,
    NarrowToSectionRequest,
    NarrowToSectionResponse,
    NodeMetaEntry,
    NodePropertyEntry,
    NodesMetaRequest,
    NodesMetaResponse,
    NodesPropertiesRequest,
    NodesPropertiesResponse,
    OutlineToTreeRequest,
    OutlineToTreeResponse,
    PatternDetectRequest,
    PatternDetectResponse,
    PredicateSuggestion,
    PromotionEdgeSuggestion,
    PromotionPropertySuggestion,
    PromotionTypeOption,
    ProtoShapeEntry,
    ProtoShapesResponse,
    RuleMatchSummary,
    SessionCreateBody,
    SessionListResponse,
    SessionRenameBody,
    SessionRenameResponse,
    ShaclChip,
    SinceLastVisitResponse,
    SmartFrameNodeEntry,
    SmartFramePresetProperty,
    SmartFramePresetType,
    SmartFramePresetsResponse,
    SmartFrameQueryRequest,
    SmartFrameQueryResponse,
    SnapshotCreateRequest,
    SnapshotCreateResponse,
    SnapshotListResponse,
    SnapshotRestoreResponse,
    SnapshotSummary,
    SourceExcerptItem,
    SourceExcerptsResponse,
    StructureAcceptRequest,
    StructureAcceptResponse,
    StructureCandidate,
    StructureLensRequest,
    StructureLensResponse,
    SuggestPredicatesResponse,
    SuggestPromotionRequest,
    SuggestPromotionResponse,
    TrailCreateRequest,
    TrailListResponse,
    TrailMutationResponse,
    TrailUpdateRequest,
    WikilinkResolveRequest,
    WikilinkResolveResponse,
)
from app.canvas.service import (
    CANVAS_SHAPE_VOCAB_PRED,
    PROTO_SHAPE_HEURISTICS,
    VALID_CANVAS_SHAPES,
    AttachmentNotFoundError,
    AttachmentValidationError,
    CanvasService,
    RevisionConflictError,
    RuleValidationError,
    _is_ephemeral_node,
    _snap24,
    build_brain_layout_diagram,
    build_canvas_timeline,
    build_discourse_synthesis_document,
    build_shacl_class_diagram,
    build_transitive_tree_diagram,
    compute_canvas_graph_diff,
    compute_canvas_nudges,
    detect_canvas_structures,
    detect_recurring_patterns,
    evaluate_canvas_style_rules,
    extract_markdown_section,
    linearize_canvas_to_markdown,
    load_canvas_attachment,
    parse_outline_to_tree,
    run_lens_frame,
    save_canvas_attachment,
)
from app.commands.dispatcher import dispatch
from app.commands.schemas import Command
from app.config import settings
from app.db.session import get_db_session
from app.dependencies import (
    get_event_store,
    get_label_service,
    get_shapes_service,
    get_triplestore_client,
    get_validation_queue,
    get_view_spec_service,
)
from app.events.store import EventStore, Operation
from app.rdf.namespaces import CURRENT_GRAPH, INFERRED_GRAPH, MIRRORED_GRAPH, QUERIES_GRAPH
from app.services import class_hierarchy
from app.services.icons import IconService
from app.services.labels import LabelService, humanize_iri, strip_shape_suffix
from app.services.prefixes import PrefixRegistry
from app.services.shapes import NodeShapeForm, PropertyShape, ShapesService
from app.sparql.builder import safe_iri
from app.sparql.client import (
    _strip_sparql_strings,
    check_member_query_safety,
    inject_prefixes,
    scope_to_current_graph,
)
from app.triplestore.client import TriplestoreClient
from app.views.service import ViewSpecService

logger = logging.getLogger(__name__)

api_router = APIRouter(prefix="/api/canvas", tags=["canvas"])
browser_router = APIRouter(prefix="/browser/canvas", tags=["canvas-browser"])

# Generic meta-types that should not shadow a concrete domain rdf:type
_GENERIC_RDF_TYPES = {
    "http://www.w3.org/2002/07/owl#NamedIndividual",
    "http://www.w3.org/2002/07/owl#Thing",
    "http://www.w3.org/2000/01/rdf-schema#Resource",
}


def _is_valid_iri(value: str) -> bool:
    """Validate a basic IRI shape before SPARQL interpolation."""
    if not value:
        return False
    parsed = urlparse(value)
    if not parsed.scheme:
        return False
    if any(ch in value for ch in '<>"\n\r\t '):
        return False
    if parsed.scheme in ("http", "https"):
        return bool(parsed.netloc)
    if parsed.scheme == "urn":
        return bool(parsed.path)
    return False


def get_canvas_service() -> CanvasService:
    """FastAPI dependency returning a CanvasService instance."""
    return CanvasService()


def get_canvas_icon_service(request: Request) -> IconService:
    """FastAPI dependency returning IconService with user-type overrides."""
    return get_icon_service(request)


def get_canvas_prefix_registry(request: Request) -> PrefixRegistry:
    """FastAPI dependency returning PrefixRegistry from app state with built-in fallback."""
    reg = getattr(request.app.state, "prefix_registry", None)
    if reg is not None:
        return reg
    return PrefixRegistry()


async def _resolve_optional_dep(request: Request, dep_fn, state_attr: str):
    """Resolve an optional dependency via dependency_overrides or app.state without failing."""
    override = request.app.dependency_overrides.get(dep_fn)
    if override is not None:
        try:
            sig = inspect.signature(override)
            res = override(request) if len(sig.parameters) >= 1 else override()
        except (TypeError, ValueError):
            res = override()
        if inspect.isawaitable(res):
            return await res
        return res
    return getattr(request.app.state, state_attr, None)


async def get_optional_triplestore_client(request: Request) -> TriplestoreClient | None:
    """Return TriplestoreClient when configured or overridden, else None."""
    return await _resolve_optional_dep(request, get_triplestore_client, "triplestore_client")


async def get_optional_label_service(request: Request) -> LabelService | None:
    """Return LabelService when configured or overridden, else None."""
    return await _resolve_optional_dep(request, get_label_service, "label_service")


async def get_optional_shapes_service(request: Request) -> ShapesService | None:
    """Return ShapesService when configured or overridden, else None."""
    return await _resolve_optional_dep(request, get_shapes_service, "shapes_service")


async def get_optional_event_store(request: Request) -> EventStore | None:
    """Return EventStore when configured or overridden, else None."""
    return await _resolve_optional_dep(request, get_event_store, "event_store")


async def get_optional_validation_queue(request: Request):
    """Return AsyncValidationQueue when configured or overridden, else None."""
    return await _resolve_optional_dep(request, get_validation_queue, "validation_queue")


_canvas_batch_adapter = TypeAdapter(list[Command])
_CANVAS_SLOT_FIELDS: dict[str, tuple[str, ...]] = {
    "edge.create": ("source", "target"),
    "body.set": ("iri",),
    "body.diff": ("iri",),
    "object.patch": ("iri",),
    "object.upsert": ("iri",),
    "object.delete": ("iri",),
}


async def _execute_canvas_command_batch(
    *,
    raw_commands: list[dict[str, Any]],
    user: User,
    client: TriplestoreClient | None,
    shapes_service: ShapesService | None,
    event_store: EventStore | None,
    validation_queue: Any = None,
) -> tuple[str | None, list[dict[str, str]]]:
    """Dispatch and commit a list of SemPKM commands as ONE atomic EventStore transaction."""
    if not raw_commands:
        return None, []

    commands = _canvas_batch_adapter.validate_python(raw_commands)
    operations: list[Operation] = []
    command_iris: list[tuple[str, str]] = []
    slot_map: dict[str, str] = {}
    batch_types: dict[str, list[str] | str] = {}

    for cmd in commands:
        fields = _CANVAS_SLOT_FIELDS.get(cmd.command, ())
        for field_name in fields:
            val = getattr(cmd.params, field_name)
            if isinstance(val, str) and val.startswith("@slot:"):
                slot_name = val[6:]
                if slot_name not in slot_map:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Unresolved slot reference: @slot:{slot_name}",
                    )
                object.__setattr__(cmd.params, field_name, slot_map[slot_name])

        op = await dispatch(
            cmd,
            settings.base_namespace,
            client=client,
            shapes_service=shapes_service,
            batch_types=batch_types,
            pending_operations=operations,
        )
        primary_iri = op.affected_iris[0] if op.affected_iris else ""
        operations.append(op)
        command_iris.append((primary_iri, cmd.command))
        if cmd.command in ("object.create", "object.upsert") and getattr(cmd, "slot", None):
            slot_map[cmd.slot] = primary_iri

    store = event_store if event_store is not None else (EventStore(client) if client is not None else None)
    event_iri_str: str | None = None
    if store is not None:
        event_res = await store.commit(
            operations,
            performed_by=URIRef(f"urn:sempkm:user:{user.id}"),
            performed_by_role=user.role,
        )
        event_iri_str = str(event_res.event_iri)
        if validation_queue is not None:
            try:
                await validation_queue.enqueue(
                    event_iri=event_iri_str,
                    timestamp=event_res.timestamp,
                )
            except Exception:
                logger.warning("Failed to enqueue validation after canvas batch", exc_info=True)

    results = [
        {"iri": iri, "command": cmd_type, "event_iri": event_iri_str or ""}
        for iri, cmd_type in command_iris
    ]
    return event_iri_str, results


def _clean_type_label(type_iri: str, resolved_label: str | None) -> str:
    """Return a clean human-readable type label with no raw QName or ' Shape' leak."""
    if resolved_label:
        cleaned = strip_shape_suffix(resolved_label).strip()
        if cleaned and ":" not in cleaned and not cleaned.startswith(("http://", "https://", "urn:")):
            return cleaned
    return humanize_iri(type_iri)


def _select_primary_type(candidates: list[tuple[str, str]]) -> str | None:
    """Choose the best primary rdf:type from (source_graph, type_iri) pairs.

    Prefers concrete domain types over generic OWL/RDFS meta-types and
    prefers current > inferred > mirrored graph provenance.
    """
    if not candidates:
        return None
    priority = {"current": 0, "inferred": 1, "mirrored": 2}
    sorted_candidates = sorted(
        candidates,
        key=lambda item: (
            1 if item[1] in _GENERIC_RDF_TYPES else 0,
            priority.get(item[0], 3),
        ),
    )
    return sorted_candidates[0][1]


def enrich_node_with_type_meta(
    node: dict,
    type_labels: dict[str, str],
    icon_service: IconService,
) -> dict:
    """Attach additive semantic metadata (typeIri, typeLabel, typeIcon, typeColor) to a node dict.

    Preserves every existing field on *node* for 100% backward compatibility.
    """
    enriched = dict(node)
    type_iri = enriched.get("type") or enriched.get("typeIri") or None
    if type_iri:
        clean_label = _clean_type_label(
            type_iri,
            type_labels.get(type_iri) or enriched.get("type_label"),
        )
        icon_info = icon_service.get_type_icon(type_iri, "tree")
        enriched["type_label"] = clean_label
        enriched["typeIri"] = type_iri
        enriched["typeLabel"] = clean_label
        enriched["typeIcon"] = icon_info["icon"]
        enriched["typeColor"] = icon_info["color"]
    else:
        enriched["typeIri"] = None
        enriched["typeLabel"] = None
        enriched["typeIcon"] = None
        enriched["typeColor"] = None
    return enriched


@api_router.get("/subgraph")
async def get_canvas_subgraph(
    root_uri: str = Query(..., description="Root resource URI"),
    depth: int = Query(1, ge=1, le=2),
    user: User = Depends(get_current_user),
    client: TriplestoreClient | None = Depends(get_optional_triplestore_client),
    view_spec_service: ViewSpecService = Depends(get_view_spec_service),
    label_service: LabelService = Depends(get_label_service),
    icon_service: IconService = Depends(get_canvas_icon_service),
):
    """Return a neighborhood subgraph for canvas expansion with semantic metadata."""
    if not _is_valid_iri(root_uri):
        raise HTTPException(status_code=400, detail="Invalid root_uri")

    frontier = {root_uri}
    expanded: set[str] = set()
    seen_nodes: dict[str, dict] = {}
    seen_edges: dict[tuple[str, str, str], dict] = {}

    for _ in range(depth):
        if not frontier:
            break

        next_frontier: set[str] = set()
        for iri in frontier:
            if iri in expanded:
                continue
            expanded.add(iri)

            result = await view_spec_service.expand_neighbors(iri)
            for node in result.get("nodes", []):
                node_id = node.get("id")
                if node_id and node_id not in seen_nodes:
                    seen_nodes[node_id] = dict(node)
                if node_id and node_id not in expanded:
                    next_frontier.add(node_id)
            for edge in result.get("edges", []):
                source = edge.get("source", "")
                target = edge.get("target", "")
                predicate = edge.get("predicate", "")
                key = (source, target, predicate)
                if not (source and target):
                    continue
                is_inferred = bool(edge.get("inferred", False))
                is_mirrored = bool(edge.get("mirrored", False))
                label = edge.get("predicate_label") or predicate
                if key not in seen_edges:
                    seen_edges[key] = {
                        "predicate_label": label,
                        "inferred": is_inferred,
                        "mirrored": is_mirrored,
                    }
                else:
                    # Asserted (not inferred and not mirrored) wins over inferred/mirrored
                    existing = seen_edges[key]
                    if not is_inferred and not is_mirrored:
                        existing["inferred"] = False
                        existing["mirrored"] = False
                    elif is_inferred and not existing["inferred"] and existing["mirrored"]:
                        existing["inferred"] = True
                        existing["mirrored"] = False

        frontier = next_frontier

    # Hydrate missing rdf:type for expanded neighbor nodes (expand_neighbors CONSTRUCT
    # only returns triples incident to root_uri, not neighbor rdf:type triples).
    untyped_iris = [
        node_id
        for node_id, node in seen_nodes.items()
        if not (node.get("type") or node.get("typeIri")) and _is_valid_iri(node_id)
    ]
    if untyped_iris and client is not None:
        try:
            type_candidates = await _fetch_types_for_iris(client, untyped_iris)
            for node_id in untyped_iris:
                primary = _select_primary_type(type_candidates.get(node_id, []))
                if primary:
                    seen_nodes[node_id]["type"] = primary
        except Exception:
            logger.warning("Failed to hydrate subgraph neighbor types", exc_info=True)

    # Batch-resolve humanized type labels for all node types
    type_iris: list[str] = []
    seen_types: set[str] = set()
    for node in seen_nodes.values():
        t_iri = node.get("type") or node.get("typeIri")
        if t_iri and t_iri not in seen_types:
            seen_types.add(t_iri)
            type_iris.append(t_iri)

    type_labels: dict[str, str] = {}
    if type_iris:
        try:
            type_labels = await label_service.resolve_batch(type_iris)
        except Exception:
            logger.warning("Failed to resolve subgraph type labels", exc_info=True)
            type_labels = {}

    nodes_out = [
        enrich_node_with_type_meta(node, type_labels, icon_service)
        for node in seen_nodes.values()
    ]

    edges_out = [
        {
            "source": s,
            "target": t,
            "predicate": p,
            "predicate_label": info["predicate_label"],
            "inferred": info["inferred"],
            "mirrored": info["mirrored"],
        }
        for ((s, t, p), info) in seen_edges.items()
    ]

    return {
        "root_uri": root_uri,
        "depth": depth,
        "nodes": nodes_out,
        "edges": edges_out,
    }


@api_router.post("/nodes-meta", response_model=NodesMetaResponse)
async def get_nodes_meta(
    body: NodesMetaRequest,
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    icon_service: IconService = Depends(get_canvas_icon_service),
):
    """Batch-hydrate semantic type metadata (typeIri/typeLabel/typeIcon/typeColor) for node IRIs."""
    valid_iris: list[str] = []
    seen_iris: set[str] = set()
    for iri in body.iris:
        if _is_valid_iri(iri) and iri not in seen_iris:
            seen_iris.add(iri)
            valid_iris.append(iri)

    if not valid_iris:
        return NodesMetaResponse(nodes={})

    values_clause = " ".join(f"<{iri}>" for iri in valid_iris)
    sparql = f"""
    SELECT ?s ?type ?src WHERE {{
      VALUES ?s {{ {values_clause} }}
      {{
        GRAPH <{CURRENT_GRAPH}> {{
          ?s <{RDF_TYPE}> ?type .
        }}
        BIND("current" AS ?src)
      }}
      UNION
      {{
        GRAPH <{INFERRED_GRAPH}> {{
          ?s <{RDF_TYPE}> ?type .
        }}
        BIND("inferred" AS ?src)
      }}
      UNION
      {{
        GRAPH <{MIRRORED_GRAPH}> {{
          ?s <{RDF_TYPE}> ?type .
        }}
        BIND("mirrored" AS ?src)
      }}
      FILTER(isIRI(?type))
    }}
    """

    candidates_by_iri: dict[str, list[tuple[str, str]]] = {iri: [] for iri in valid_iris}
    try:
        result = await client.query(sparql)
        for binding in result.get("results", {}).get("bindings", []):
            s_val = binding.get("s", {}).get("value", "")
            t_val = binding.get("type", {}).get("value", "")
            src_val = binding.get("src", {}).get("value", "current")
            if s_val in candidates_by_iri and t_val:
                candidates_by_iri[s_val].append((src_val, t_val))
    except Exception:
        logger.warning("Failed to query node types for /api/canvas/nodes-meta", exc_info=True)

    primary_types: dict[str, str | None] = {}
    unique_type_iris: list[str] = []
    seen_types: set[str] = set()
    for iri in valid_iris:
        primary = _select_primary_type(candidates_by_iri[iri])
        primary_types[iri] = primary
        if primary and primary not in seen_types:
            seen_types.add(primary)
            unique_type_iris.append(primary)

    resolved_type_labels: dict[str, str] = {}
    if unique_type_iris:
        try:
            resolved_type_labels = await label_service.resolve_batch(unique_type_iris)
        except Exception:
            logger.warning("Failed to resolve type labels for /api/canvas/nodes-meta", exc_info=True)

    nodes_map: dict[str, NodeMetaEntry] = {}
    for iri in valid_iris:
        t_iri = primary_types[iri]
        if t_iri:
            type_label = _clean_type_label(t_iri, resolved_type_labels.get(t_iri))
            icon_info = icon_service.get_type_icon(t_iri, "tree")
            nodes_map[iri] = NodeMetaEntry(
                iri=iri,
                typeIri=t_iri,
                typeLabel=type_label,
                typeIcon=icon_info["icon"],
                typeColor=icon_info["color"],
            )
        else:
            nodes_map[iri] = NodeMetaEntry(iri=iri)

    return NodesMetaResponse(nodes=nodes_map)


@api_router.get("/body")
async def get_node_body(
    iri: str = Query(..., description="Object IRI"),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    """Return the urn:sempkm:body text for a given object IRI."""
    if not _is_valid_iri(iri):
        raise HTTPException(status_code=400, detail="Invalid IRI")

    sparql = f"""
    SELECT ?body WHERE {{
      GRAPH <{CURRENT_GRAPH}> {{
        <{iri}> ?p ?body .
        FILTER(STRENDS(STR(?p), ":body") || STR(?p) = "urn:sempkm:body")
      }}
    }} LIMIT 1
    """
    try:
        result = await client.query(sparql)
        bindings = result.get("results", {}).get("bindings", [])
        body = bindings[0]["body"]["value"] if bindings else ""
    except Exception:
        body = ""

    return {"iri": iri, "body": body}


# ------------------------------------------------------------------
# Property building (pure-function helper, unit-testable)
# ------------------------------------------------------------------

RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
SEMPKM_BODY = "urn:sempkm:body"

# Well-known predicates excluded from unmatched output
_SKIP_PREDICATES = {RDF_TYPE, SEMPKM_BODY}


def _local_name(iri: str) -> str:
    """Extract local name from an IRI (fragment or last path segment)."""
    if "#" in iri:
        return iri.rsplit("#", 1)[-1]
    if "/" in iri:
        return iri.rsplit("/", 1)[-1]
    return iri


def _is_body_property(prop: PropertyShape) -> bool:
    """Check if a SHACL property represents a body field."""
    return bool(prop.name and prop.name.lower() == "body")


def build_property_list(
    bindings: list[dict],
    inferred_bindings: list[dict],
    form: NodeShapeForm | None,
    labels: dict[str, str],
) -> list[dict]:
    """Build the property list from SPARQL bindings, SHACL form, and resolved labels.

    This is a pure function — all I/O (SPARQL queries, label resolution) happens
    in the calling endpoint. This function only transforms data.

    Args:
        bindings: SPARQL results from urn:sempkm:current graph
        inferred_bindings: SPARQL results from urn:sempkm:inferred graph
        form: SHACL NodeShapeForm (or None if no type matched)
        labels: Pre-resolved IRI→label mapping for reference values

    Returns:
        List of property dicts with name, path, values, datatype, source keys.
    """
    # --- Parse current-graph bindings ---
    values: dict[str, list[dict]] = {}
    type_iris: list[str] = []
    matched_predicates: set[str] = set()

    for b in bindings:
        pred = b["p"]["value"]
        obj = b["o"]
        obj_val = obj["value"]
        obj_type = obj.get("type", "literal")

        if pred == RDF_TYPE:
            type_iris.append(obj_val)
            continue
        if pred == SEMPKM_BODY:
            continue

        entry = {"value": obj_val}
        if obj_type == "uri":
            ref_label = labels.get(obj_val)
            if ref_label:
                entry["ref_label"] = ref_label
        values.setdefault(pred, []).append(entry)

    # --- Parse inferred-graph bindings (deduplicate against current) ---
    inferred_values: dict[str, list[dict]] = {}
    current_triples = set()
    for pred, val_list in values.items():
        for v in val_list:
            current_triples.add((pred, v["value"]))

    for b in inferred_bindings:
        pred = b["p"]["value"]
        obj = b["o"]
        obj_val = obj["value"]
        obj_type = obj.get("type", "literal")

        if pred == RDF_TYPE or pred == SEMPKM_BODY:
            continue
        if (pred, obj_val) in current_triples:
            continue

        entry = {"value": obj_val}
        if obj_type == "uri":
            ref_label = labels.get(obj_val)
            if ref_label:
                entry["ref_label"] = ref_label
        inferred_values.setdefault(pred, []).append(entry)

    # --- Build properties from SHACL form (ordered by sh:order) ---
    properties: list[dict] = []

    if form:
        for prop in form.properties:
            if _is_body_property(prop):
                matched_predicates.add(prop.path)
                continue
            prop_vals = values.get(prop.path, [])
            if not prop_vals:
                continue
            matched_predicates.add(prop.path)
            properties.append({
                "name": prop.name,
                "path": prop.path,
                "values": prop_vals,
                "datatype": prop.datatype,
                "source": "current",
            })

    # --- Unmatched current predicates (in graph but not in SHACL form) ---
    for pred, val_list in values.items():
        if pred in matched_predicates or pred in _SKIP_PREDICATES:
            continue
        properties.append({
            "name": _local_name(pred),
            "path": pred,
            "values": val_list,
            "datatype": None,
            "source": "current",
        })

    # --- Inferred properties ---
    for pred, val_list in inferred_values.items():
        if pred in matched_predicates or pred in _SKIP_PREDICATES:
            continue
        properties.append({
            "name": _local_name(pred),
            "path": pred,
            "values": val_list,
            "datatype": None,
            "source": "inferred",
        })

    return properties


@api_router.get("/properties")
async def get_node_properties(
    iri: str = Query(..., description="Object IRI"),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
    shapes_service: ShapesService = Depends(get_shapes_service),
    label_service: LabelService = Depends(get_label_service),
    icon_service: IconService = Depends(get_canvas_icon_service),
):
    """Return SHACL-derived property data for an object node."""
    if not _is_valid_iri(iri):
        raise HTTPException(status_code=400, detail="Invalid IRI")

    # --- Query current graph ---
    current_sparql = f"""
    SELECT ?p ?o WHERE {{
      GRAPH <{CURRENT_GRAPH}> {{
        <{iri}> ?p ?o .
      }}
    }}
    """
    try:
        result = await client.query(current_sparql)
        bindings = result.get("results", {}).get("bindings", [])
    except Exception:
        logger.warning("Failed to query properties for %s", iri, exc_info=True)
        bindings = []

    # --- Query inferred graph ---
    inferred_sparql = f"""
    SELECT ?p ?o WHERE {{
      GRAPH <{INFERRED_GRAPH}> {{
        <{iri}> ?p ?o .
      }}
    }}
    """
    try:
        inf_result = await client.query(inferred_sparql)
        inferred_bindings = inf_result.get("results", {}).get("bindings", [])
    except Exception:
        logger.warning(
            "Failed to query inferred properties for %s", iri, exc_info=True
        )
        inferred_bindings = []

    # --- Extract type IRIs and resolve SHACL form ---
    type_iris: list[str] = []
    for b in bindings:
        if b["p"]["value"] == RDF_TYPE:
            type_iris.append(b["o"]["value"])

    form: NodeShapeForm | None = None
    if type_iris:
        for type_iri in type_iris:
            form = await shapes_service.get_form_for_type(type_iri)
            if form:
                break

    # --- Resolve type label and icon metadata ---
    primary_type_iri = _select_primary_type([("current", t) for t in type_iris])
    type_label: str | None = None
    type_icon: str | None = None
    type_color: str | None = None
    if type_iris:
        type_labels = await label_service.resolve_batch(type_iris)
        chosen = primary_type_iri or type_iris[0]
        type_label = _clean_type_label(chosen, type_labels.get(chosen))
        icon_info = icon_service.get_type_icon(chosen, "tree")
        type_icon = icon_info["icon"]
        type_color = icon_info["color"]

    # --- Collect all IRI values for label resolution ---
    all_iri_values: list[str] = []
    for b in bindings + inferred_bindings:
        if b["o"].get("type") == "uri" and b["p"]["value"] != RDF_TYPE:
            all_iri_values.append(b["o"]["value"])

    ref_labels: dict[str, str] = {}
    if all_iri_values:
        ref_labels = await label_service.resolve_batch(all_iri_values)

    # --- Build property list ---
    properties = build_property_list(bindings, inferred_bindings, form, ref_labels)

    return {
        "type_label": type_label,
        "type_iri": primary_type_iri,
        "type_icon": type_icon,
        "type_color": type_color,
        "properties": properties,
    }


# ------------------------------------------------------------------
# Session management endpoints (MUST be before /{canvas_id} routes)
# ------------------------------------------------------------------


@api_router.get("/sessions/list", response_model=SessionListResponse)
async def list_canvas_sessions(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
):
    """List all saved canvas sessions, with one-time migration of default canvas."""
    await service.migrate_default_canvas(user.id, db)
    sessions = await service.list_sessions(user.id, db)
    active = await service.get_active_session_id(user.id, db)
    return SessionListResponse(sessions=sessions, active_session_id=active)


@api_router.post("/sessions")
async def create_canvas_session(
    body: SessionCreateBody,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
    client: TriplestoreClient | None = Depends(get_optional_triplestore_client),
):
    """Create a new named canvas session."""
    session_id = await service.save_session_as(user.id, body.name, body.document, db)
    await sync_canvas_to_rdf(client, session_id, body.name, body.document, user_id=user.id)
    return {"session_id": session_id, "name": body.name, "revision": 1}


@api_router.post("/sessions/import-jsoncanvas", response_model=JsonCanvasImportResponse)
async def import_jsoncanvas_session(
    body: JsonCanvasImportRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
    client: TriplestoreClient | None = Depends(get_optional_triplestore_client),
):
    """Import an Obsidian JSON Canvas 1.0 payload into a new saved canvas session."""
    try:
        document, stats = jsoncanvas_to_canvas_document(body.jsonCanvas)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    service.validate_document(document)
    session_id = await service.create_session(user.id, body.name, document, db)
    await sync_canvas_to_rdf(client, session_id, body.name, document, user_id=user.id)
    return JsonCanvasImportResponse(
        session_id=session_id,
        name=body.name,
        node_count=stats["node_count"],
        edge_count=stats["edge_count"],
        frame_count=stats["frame_count"],
    )


@api_router.get("/sessions/{session_id}/export-jsoncanvas")
async def export_jsoncanvas_session(
    session_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
):
    """Export a saved canvas session as a valid Obsidian JSON Canvas 1.0 ``.canvas`` file."""
    entry = await service.get_session_entry(user.id, session_id, db)
    document, _, _ = await service.load_document_with_meta(user.id, session_id, db)

    if entry is None and session_id != "default" and not document.get("nodes"):
        raise HTTPException(status_code=404, detail="Session not found")

    canvas_name = (
        entry.get("name")
        if entry and entry.get("name")
        else ("My Canvas" if session_id == "default" else session_id)
    )
    payload = canvas_document_to_jsoncanvas(document, name=canvas_name)
    slug = slugify_canvas_filename(canvas_name, fallback=session_id)
    return JSONResponse(
        content=payload,
        headers={
            "Content-Disposition": f'attachment; filename="{slug}.canvas"',
        },
    )


@api_router.patch("/sessions/{session_id}", response_model=SessionRenameResponse)
async def rename_canvas_session(
    session_id: str,
    body: SessionRenameBody,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
    client: TriplestoreClient | None = Depends(get_optional_triplestore_client),
):
    """Rename an existing saved canvas session."""
    updated = await service.rename_session(user.id, session_id, body.name, db)
    if not updated:
        raise HTTPException(status_code=404, detail="Session not found")
    document, _, _ = await service.load_document_with_meta(user.id, session_id, db)
    await sync_canvas_to_rdf(client, session_id, updated["name"], document, user_id=user.id)
    return SessionRenameResponse(
        session_id=updated["id"],
        id=updated["id"],
        name=updated["name"],
        updated_at=updated["updated_at"],
    )


@api_router.delete("/sessions/{session_id}")
async def delete_canvas_session(
    session_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
    client: TriplestoreClient | None = Depends(get_optional_triplestore_client),
):
    """Delete a saved canvas session."""
    deleted = await service.delete_session(user.id, session_id, db)
    if not deleted:
        raise HTTPException(status_code=404, detail="Session not found")
    await delete_canvas_from_rdf(client, session_id, user_id=user.id)
    return {"deleted": True}


@api_router.put("/sessions/{session_id}/activate")
async def activate_canvas_session(
    session_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
):
    """Set a session as the active canvas session."""
    await service.set_active_session(user.id, session_id, db)
    return {"active_session_id": session_id}


# ------------------------------------------------------------------
# Cross-Canvas Shelf
# ------------------------------------------------------------------


@api_router.get("/shelf", response_model=CanvasShelfPayload)
async def get_canvas_shelf(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
):
    """Return staged Cross-Canvas Shelf items for the authenticated user."""
    items = await service.load_shelf(user.id, db)
    return CanvasShelfPayload(items=items)


@api_router.put("/shelf", response_model=CanvasShelfPayload)
async def put_canvas_shelf(
    body: CanvasShelfPayload,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
):
    """Persist staged Cross-Canvas Shelf items for the authenticated user."""
    items = await service.save_shelf(user.id, body.items, db)
    return CanvasShelfPayload(items=items)


# ------------------------------------------------------------------
# Wiki-link resolution
# ------------------------------------------------------------------


@api_router.post("/resolve-wikilinks", response_model=WikilinkResolveResponse)
async def resolve_wikilinks(
    body: WikilinkResolveRequest,
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    """Resolve wiki-link title text to object IRIs via label matching."""
    if not body.titles:
        return WikilinkResolveResponse(resolved={})

    # Build SPARQL string literals for each title (properly escaped)
    escaped_titles = []
    for title in body.titles:
        safe = title.replace("\\", "\\\\").replace('"', '\\"')
        escaped_titles.append(f'"{safe}"')
    titles_list = ", ".join(escaped_titles)

    sparql = f"""
    SELECT ?title ?iri WHERE {{
      GRAPH <{CURRENT_GRAPH}> {{
        ?iri ?labelProp ?title .
        VALUES ?labelProp {{
          <http://purl.org/dc/terms/title>
          <http://www.w3.org/2000/01/rdf-schema#label>
          <http://www.w3.org/2004/02/skos/core#prefLabel>
          <https://schema.org/name>
          <http://xmlns.com/foaf/0.1/name>
        }}
      }}
      FILTER(?title IN ({titles_list}))
    }}
    """

    resolved: dict[str, str | None] = {t: None for t in body.titles}

    try:
        result = await client.query(sparql)
        bindings = result.get("results", {}).get("bindings", [])
        for binding in bindings:
            title_val = binding.get("title", {}).get("value", "")
            iri_val = binding.get("iri", {}).get("value", "")
            # First match wins (don't overwrite if already resolved)
            if title_val in resolved and resolved[title_val] is None and iri_val:
                resolved[title_val] = iri_val
    except Exception:
        pass  # Return what we have (all None if query failed)

    return WikilinkResolveResponse(resolved=resolved)


# ------------------------------------------------------------------
# Batch edge discovery
# ------------------------------------------------------------------


@api_router.post("/batch-edges", response_model=BatchEdgesResponse)
async def batch_edges(
    body: BatchEdgesRequest,
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    """Find all RDF edges between a given set of IRIs with graph provenance flags."""
    # Validate IRIs and build SPARQL VALUES entries
    valid_iris = [iri for iri in body.iris if _is_valid_iri(iri)]
    if not valid_iris:
        return BatchEdgesResponse(edges=[])

    values_clause = " ".join(f"<{iri}>" for iri in valid_iris)

    sparql = f"""
    SELECT DISTINCT ?s ?p ?o ?plabel ?graph_src WHERE {{
      {{
        GRAPH <{CURRENT_GRAPH}> {{
          ?s ?p ?o .
          FILTER(isIRI(?o))
        }}
        BIND("current" AS ?graph_src)
      }}
      UNION
      {{
        GRAPH <{INFERRED_GRAPH}> {{
          ?s ?p ?o .
          FILTER(isIRI(?o))
        }}
        BIND("inferred" AS ?graph_src)
      }}
      UNION
      {{
        GRAPH <{MIRRORED_GRAPH}> {{
          ?s ?p ?o .
          FILTER(isIRI(?o))
        }}
        BIND("mirrored" AS ?graph_src)
      }}
      VALUES ?s {{ {values_clause} }}
      VALUES ?o {{ {values_clause} }}
      OPTIONAL {{
        GRAPH <{CURRENT_GRAPH}> {{
          ?p <http://www.w3.org/2000/01/rdf-schema#label> ?plabel .
        }}
      }}
    }}
    """

    edge_order: list[tuple[str, str, str]] = []
    edge_labels: dict[tuple[str, str, str], str] = {}
    edge_sources: dict[tuple[str, str, str], set[str]] = {}

    try:
        result = await client.query(sparql)
        bindings = result.get("results", {}).get("bindings", [])
        for binding in bindings:
            s = binding.get("s", {}).get("value", "")
            p = binding.get("p", {}).get("value", "")
            o = binding.get("o", {}).get("value", "")
            if not (s and p and o):
                continue
            key = (s, p, o)
            graph_src = binding.get("graph_src", {}).get("value", "current") or "current"

            if key not in edge_sources:
                edge_order.append(key)
                edge_sources[key] = set()
            edge_sources[key].add(graph_src)

            plabel = binding.get("plabel", {}).get("value", "")
            if plabel and key not in edge_labels:
                edge_labels[key] = plabel
            elif key not in edge_labels:
                if "#" in p:
                    edge_labels[key] = p.rsplit("#", 1)[-1]
                elif "/" in p:
                    edge_labels[key] = p.rsplit("/", 1)[-1]
                else:
                    edge_labels[key] = p
    except Exception:
        pass  # Return whatever we collected

    edges: list[BatchEdge] = []
    for key in edge_order:
        s, p, o = key
        sources = edge_sources[key]
        is_inferred = ("inferred" in sources) and ("current" not in sources)
        is_mirrored = (
            ("mirrored" in sources)
            and ("current" not in sources)
            and ("inferred" not in sources)
        )
        edges.append(
            BatchEdge(
                source=s,
                target=o,
                predicate=p,
                predicate_label=edge_labels[key],
                inferred=is_inferred,
                mirrored=is_mirrored,
            )
        )

    return BatchEdgesResponse(edges=edges)


# ------------------------------------------------------------------
# Stage 3 Spatial Canvas 2.0 + 2.1 endpoints (MUST be before /{canvas_id})
# ------------------------------------------------------------------

_LABEL_PREDICATES = {
    "http://purl.org/dc/terms/title",
    "http://www.w3.org/2000/01/rdf-schema#label",
    "http://www.w3.org/2004/02/skos/core#prefLabel",
    "https://schema.org/name",
    "http://xmlns.com/foaf/0.1/name",
}

_LITERAL_DEFAULT_PREDICATES = _LABEL_PREDICATES | {
    "http://www.w3.org/2000/01/rdf-schema#comment",
    "http://purl.org/dc/terms/description",
    "http://purl.org/dc/terms/created",
    "http://purl.org/dc/terms/modified",
    "https://schema.org/description",
}

_COMMON_PREDICATE_FALLBACKS: list[tuple[str, str, str]] = [
    ("http://purl.org/dc/terms/references", "References", "dcterms:references"),
    ("http://www.w3.org/2000/01/rdf-schema#seeAlso", "See Also", "rdfs:seeAlso"),
    ("http://www.w3.org/2004/02/skos/core#related", "Related To", "skos:related"),
    ("http://purl.org/dc/terms/isPartOf", "Is Part Of", "dcterms:isPartOf"),
    ("http://www.w3.org/ns/prov#wasDerivedFrom", "Derived From", "prov:wasDerivedFrom"),
]

_SPARQL_MUTATION_RE = re.compile(
    r"\b(INSERT|DELETE|DROP|CLEAR|LOAD|CREATE|COPY|MOVE|ADD)\b",
    re.IGNORECASE,
)
_SPARQL_SELECT_RE = re.compile(r"\bSELECT\b", re.IGNORECASE)
_SPARQL_LIMIT_OR_OFFSET_RE = re.compile(r"\b(LIMIT|OFFSET)\b", re.IGNORECASE)
_HASHTAG_RE = re.compile(r"(?<!\w)#([A-Za-z][A-Za-z0-9_-]{1,32})")

_PREFERRED_SUBJECT_VARS = ("s", "iri", "subject", "item", "node", "uri")


def _escape_sparql_literal(value: str) -> str:
    """Escape a string literal safely for SPARQL double-quoted interpolation."""
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )


def _clean_predicate_label(pred_iri: str, resolved_label: str | None) -> str:
    """Return a clean human-readable predicate label with no raw URI or QName leak."""
    if resolved_label:
        cleaned = resolved_label.strip()
        if cleaned and ":" not in cleaned and not cleaned.startswith(("http://", "https://", "urn:")):
            return cleaned
    return humanize_iri(pred_iri)


def _compact_qname(iri: str, prefix_registry: PrefixRegistry) -> str:
    """Compact an IRI to a QName using PrefixRegistry, falling back to the raw IRI."""
    try:
        return prefix_registry.compact(iri)
    except Exception:
        return iri


def _is_object_ref_property(prop: PropertyShape) -> bool:
    """Return True if a SHACL PropertyShape represents an object-to-object RDF link."""
    if prop.path in _SKIP_PREDICATES or _is_body_property(prop):
        return False
    if prop.target_class:
        return True
    if prop.datatype is not None or prop.in_values:
        return False
    if prop.path in _LITERAL_DEFAULT_PREDICATES:
        return False
    return True


def _validate_readonly_select_sparql(query: str) -> str:
    """Validate that *query* is a read-only SELECT SPARQL query with no mutations."""
    cleaned = (query or "").strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="SPARQL query must not be empty")
    stripped = _strip_sparql_strings(cleaned)
    mut_match = _SPARQL_MUTATION_RE.search(stripped)
    if mut_match:
        raise HTTPException(
            status_code=400,
            detail=f"SPARQL mutation keyword '{mut_match.group(1).upper()}' is not allowed in Smart Frame queries",
        )
    if not _SPARQL_SELECT_RE.search(stripped):
        raise HTTPException(
            status_code=400,
            detail="Smart Frame custom queries must be read-only SELECT statements",
        )
    return cleaned


def _resolve_filter_iri(raw: str, prefix_registry: PrefixRegistry) -> str:
    """Resolve an IRI or QName for structured Smart Frame filters, raising 400 if invalid."""
    candidate = (raw or "").strip()
    if _is_valid_iri(candidate):
        return candidate
    if ":" in candidate:
        expanded = prefix_registry.expand(candidate)
        if expanded and _is_valid_iri(expanded):
            return expanded
    raise HTTPException(status_code=400, detail=f"Invalid IRI: {raw}")


async def _fetch_types_for_iris(
    client: TriplestoreClient, iris: list[str]
) -> dict[str, list[tuple[str, str]]]:
    """Query rdf:type provenance pairs across current/inferred/mirrored graphs for *iris*."""
    candidates_by_iri: dict[str, list[tuple[str, str]]] = {iri: [] for iri in iris}
    if not iris:
        return candidates_by_iri

    values_clause = " ".join(f"<{iri}>" for iri in iris)
    sparql = f"""
    SELECT ?s ?type ?src WHERE {{
      VALUES ?s {{ {values_clause} }}
      {{
        GRAPH <{CURRENT_GRAPH}> {{
          ?s <{RDF_TYPE}> ?type .
        }}
        BIND("current" AS ?src)
      }}
      UNION
      {{
        GRAPH <{INFERRED_GRAPH}> {{
          ?s <{RDF_TYPE}> ?type .
        }}
        BIND("inferred" AS ?src)
      }}
      UNION
      {{
        GRAPH <{MIRRORED_GRAPH}> {{
          ?s <{RDF_TYPE}> ?type .
        }}
        BIND("mirrored" AS ?src)
      }}
      FILTER(isIRI(?type))
    }}
    """
    try:
        result = await client.query(sparql)
        for binding in result.get("results", {}).get("bindings", []):
            s_val = binding.get("s", {}).get("value", "")
            t_val = binding.get("type", {}).get("value", "")
            src_val = binding.get("src", {}).get("value", "current")
            if s_val in candidates_by_iri and t_val:
                candidates_by_iri[s_val].append((src_val, t_val))
    except Exception:
        logger.warning("Failed to query node rdf:type metadata", exc_info=True)

    return candidates_by_iri


def _build_shacl_chips(
    prop_literals: dict[str, str],
    form: NodeShapeForm | None,
    *,
    max_chips: int = 3,
) -> list[ShaclChip]:
    """Build up to *max_chips* compact scalar SHACL chips for a node."""
    chips: list[ShaclChip] = []
    used_paths: set[str] = set()

    if form:
        ordered_props = sorted(
            form.properties,
            key=lambda p: (0 if p.in_values else 1, p.order),
        )
        for prop in ordered_props:
            if len(chips) >= max_chips:
                break
            if prop.path in _SKIP_PREDICATES or prop.path in _LABEL_PREDICATES or _is_body_property(prop):
                continue
            raw_val = prop_literals.get(prop.path)
            if not raw_val:
                continue
            used_paths.add(prop.path)
            display_val = raw_val if len(raw_val) <= 48 else raw_val[:45].rstrip() + "..."
            chips.append(
                ShaclChip(
                    label=_clean_predicate_label(prop.path, prop.name),
                    value=display_val,
                )
            )

    if len(chips) < max_chips:
        for pred, raw_val in prop_literals.items():
            if len(chips) >= max_chips:
                break
            if pred in used_paths or pred in _SKIP_PREDICATES or pred in _LABEL_PREDICATES:
                continue
            display_val = raw_val if len(raw_val) <= 48 else raw_val[:45].rstrip() + "..."
            chips.append(
                ShaclChip(
                    label=humanize_iri(pred),
                    value=display_val,
                )
            )

    return chips


def _extract_target_frame_hints(
    target_frame: dict | None,
) -> tuple[str | None, str | None, str | None]:
    """Extract optional (type_iri, property_path, property_value) from a Smart Frame payload."""
    if not isinstance(target_frame, dict):
        return None, None, None
    assert_cfg = (
        target_frame.get("assertConfig")
        if isinstance(target_frame.get("assertConfig"), dict)
        else {}
    )
    query_cfg = (
        target_frame.get("queryConfig")
        if isinstance(target_frame.get("queryConfig"), dict)
        else {}
    )

    type_iri = (
        target_frame.get("typeIri")
        or assert_cfg.get("typeIri")
        or query_cfg.get("filterType")
        or None
    )
    prop_path = (
        target_frame.get("property")
        or assert_cfg.get("property")
        or query_cfg.get("filterProperty")
        or None
    )
    prop_val = target_frame.get("value")
    if prop_val is None:
        prop_val = assert_cfg.get("value")
    if prop_val is None:
        prop_val = query_cfg.get("filterValue")

    return (
        str(type_iri).strip() if type_iri else None,
        str(prop_path).strip() if prop_path else None,
        str(prop_val).strip() if prop_val is not None and str(prop_val).strip() != "" else None,
    )


def _pick_heuristic_type(
    title: str,
    markdown: str,
    available_types: list[PromotionTypeOption],
) -> PromotionTypeOption:
    """Select the best matching installed type using lightweight deterministic heuristics."""
    combined = f"{title}\n{markdown}".lower()

    def _find_type(keywords: tuple[str, ...]) -> PromotionTypeOption | None:
        for opt in available_types:
            haystack = f"{opt.label} {_local_name(opt.iri)}".lower()
            if any(kw in haystack for kw in keywords):
                return opt
        return None

    # Checklist / action indicators -> Task / ActionItem
    if (
        "- [ ]" in combined
        or "- [x]" in combined
        or any(
            kw in combined
            for kw in ("todo:", "action item", "due:", "deadline", "next step", "task:")
        )
    ):
        found = _find_type(("task", "action", "todo"))
        if found:
            return found

    # Meeting / calendar indicators -> Event / Meeting
    if any(
        kw in combined
        for kw in ("meeting", "agenda", "attendees", "minutes", "standup", "1:1", "sync call")
    ):
        found = _find_type(("event", "meeting"))
        if found:
            return found

    # Person / contact indicators -> Person / Contact
    if any(kw in combined for kw in ("email:", "phone:", "role:", "contact:", "ceo", "founder")):
        found = _find_type(("person", "contact"))
        if found:
            return found

    # Project / roadmap indicators -> Project
    if any(
        kw in combined
        for kw in ("milestone", "roadmap", "deliverable", "okr", "project:", "sprint", "epic")
    ):
        found = _find_type(("project",))
        if found:
            return found

    # Concept / definition indicators -> Concept
    if any(kw in combined for kw in ("definition:", "principle:", "concept:", "framework", "theory")):
        found = _find_type(("concept",))
        if found:
            return found

    # Default to Note if installed, else first available type
    default_note = _find_type(("note",))
    if default_note:
        return default_note
    return available_types[0]


@api_router.get("/suggest-predicates", response_model=SuggestPredicatesResponse)
async def suggest_predicates(
    source_iri: str = Query(..., description="Source node IRI"),
    target_iri: str | None = Query(None, description="Optional target node IRI"),
    label: str | None = Query(None, description="Optional arrow label to rank matching predicates first"),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
    shapes_service: ShapesService = Depends(get_shapes_service),
    label_service: LabelService = Depends(get_label_service),
    prefix_registry: PrefixRegistry = Depends(get_canvas_prefix_registry),
):
    """Suggest ranked RDF predicates for linking source_iri -> target_iri."""
    if not _is_valid_iri(source_iri):
        raise HTTPException(status_code=400, detail="Invalid source_iri")
    if target_iri is not None and target_iri != "" and not _is_valid_iri(target_iri):
        raise HTTPException(status_code=400, detail="Invalid target_iri")

    query_iris = [source_iri]
    if target_iri and target_iri != source_iri:
        query_iris.append(target_iri)

    type_candidates = await _fetch_types_for_iris(client, query_iris)

    # Prioritize concrete domain types for source and target
    source_types_raw = [t for _, t in type_candidates.get(source_iri, [])]
    source_types = sorted(
        dict.fromkeys(source_types_raw),
        key=lambda t: 1 if t in _GENERIC_RDF_TYPES else 0,
    )
    target_types = {
        t
        for _, t in type_candidates.get(target_iri or "", [])
        if t not in _GENERIC_RDF_TYPES
    }

    target_types = await class_hierarchy.with_superclasses(target_types)

    # Tiered candidates: (predicate_iri, initial_label, target_class_iri)
    shacl_target_matches: list[tuple[str, str | None, str | None]] = []
    shacl_general_refs: list[tuple[str, str | None, str | None]] = []
    rbox_candidates: list[tuple[str, str | None, str | None]] = []

    for s_type in source_types:
        if s_type in _GENERIC_RDF_TYPES:
            continue
        try:
            form = await shapes_service.get_form_for_type(s_type)
        except Exception:
            logger.warning("Failed to load SHACL form for %s", s_type, exc_info=True)
            form = None
        if not form:
            continue
        for prop in form.properties:
            if not _is_object_ref_property(prop):
                continue
            if prop.target_class and prop.target_class in target_types:
                shacl_target_matches.append((prop.path, prop.name, prop.target_class))
            else:
                shacl_general_refs.append((prop.path, prop.name, prop.target_class))

    # Discover additional RBOX predicates from installed shapes matching target type
    if target_types:
        try:
            all_forms = await shapes_service.get_node_shapes()
            for form in all_forms:
                if form.target_class in source_types:
                    continue
                for prop in form.properties:
                    if prop.target_class and prop.target_class in target_types:
                        rbox_candidates.append((prop.path, prop.name, prop.target_class))
        except Exception:
            pass

    # Discover existing RBOX object predicates used on instances of source's primary type
    primary_source_type = _select_primary_type(type_candidates.get(source_iri, []))
    if primary_source_type and primary_source_type not in _GENERIC_RDF_TYPES:
        rbox_sparql = f"""
        SELECT DISTINCT ?p WHERE {{
          GRAPH <{CURRENT_GRAPH}> {{
            ?x <{RDF_TYPE}> <{primary_source_type}> ;
               ?p ?y .
            FILTER(isIRI(?y) && ?p != <{RDF_TYPE}>)
          }}
        }} LIMIT 15
        """
        try:
            rbox_res = await client.query(rbox_sparql)
            for b in rbox_res.get("results", {}).get("bindings", []):
                p_val = b.get("p", {}).get("value", "")
                if p_val and _is_valid_iri(p_val) and p_val not in _SKIP_PREDICATES:
                    rbox_candidates.append((p_val, None, None))
        except Exception:
            logger.warning("Failed to query RBOX predicates for %s", primary_source_type, exc_info=True)

    # Merge with strict precedence and deduplication: SHACL (target match -> general) > RBOX > Common
    ordered_entries: list[tuple[str, str | None, str, str | None, str | None]] = []
    seen_preds: set[str] = set()

    for pred_iri, raw_label, target_cls in shacl_target_matches + shacl_general_refs:
        if pred_iri not in seen_preds:
            seen_preds.add(pred_iri)
            ordered_entries.append((pred_iri, raw_label, "shacl", None, target_cls))

    for pred_iri, raw_label, target_cls in rbox_candidates:
        if pred_iri not in seen_preds:
            seen_preds.add(pred_iri)
            ordered_entries.append((pred_iri, raw_label, "rbox", None, target_cls))

    for pred_iri, fallback_label, fallback_qname in _COMMON_PREDICATE_FALLBACKS:
        if pred_iri not in seen_preds:
            seen_preds.add(pred_iri)
            ordered_entries.append((pred_iri, fallback_label, "common", fallback_qname, None))

    # Batch resolve missing predicate labels and target class labels via LabelService
    unresolved_iris = list(
        dict.fromkeys(
            [p for p, lbl, _, _, _ in ordered_entries if not lbl]
            + [tc for _, _, _, _, tc in ordered_entries if tc]
        )
    )
    resolved_labels: dict[str, str] = {}
    if unresolved_iris:
        try:
            resolved_labels = await label_service.resolve_batch(unresolved_iris)
        except Exception:
            logger.warning("Failed to resolve predicate labels", exc_info=True)

    suggestions: list[PredicateSuggestion] = []
    for pred_iri, initial_label, source_kind, fallback_qname, target_cls in ordered_entries:
        pred_label = _clean_predicate_label(
            pred_iri,
            initial_label or resolved_labels.get(pred_iri),
        )
        qname = _compact_qname(pred_iri, prefix_registry)
        if qname == pred_iri and fallback_qname:
            qname = fallback_qname
        target_cls_label = (
            _clean_type_label(target_cls, resolved_labels.get(target_cls))
            if target_cls
            else None
        )
        suggestions.append(
            PredicateSuggestion(
                predicate=pred_iri,
                label=pred_label,
                qname=qname,
                source=source_kind,
                targetClass=target_cls,
                targetClassLabel=target_cls_label,
            )
        )

    needle = (label or "").strip().lower()
    if needle:
        needle_tokens = [tok for tok in re.split(r"[\s:_-]+", needle) if tok]

        def _label_match_rank(item: PredicateSuggestion) -> tuple[int, int]:
            candidates = [
                (item.label or "").strip().lower(),
                _local_name(item.predicate).lower(),
                (item.qname or "").strip().lower(),
            ]
            # 0: exact match, 1: prefix match, 2: substring match, 3: token overlap, 4: no match
            for c in candidates:
                if c == needle:
                    return (0, 0)
            for c in candidates:
                if c.startswith(needle):
                    return (1, 0)
            for c in candidates:
                if needle in c or (c and c in needle):
                    return (2, 0)
            if needle_tokens:
                joined = " ".join(candidates)
                hits = sum(1 for tok in needle_tokens if tok in joined)
                if hits > 0:
                    return (3, -hits)
            return (4, 0)

        suggestions.sort(key=_label_match_rank)

    return SuggestPredicatesResponse(predicates=suggestions)


@api_router.get("/smart-frame/presets", response_model=SmartFramePresetsResponse)
async def get_smart_frame_presets(
    user: User = Depends(get_current_user),
    shapes_service: ShapesService = Depends(get_shapes_service),
    label_service: LabelService = Depends(get_label_service),
    icon_service: IconService = Depends(get_canvas_icon_service),
):
    """Return installed Mental Model types and key/enum SHACL properties for Smart Frames."""
    try:
        forms = await shapes_service.get_node_shapes()
    except Exception:
        logger.warning("Failed to load SHACL node shapes for smart-frame presets", exc_info=True)
        forms = []

    forms_by_type: dict[str, NodeShapeForm] = {}
    for form in forms:
        if form.target_class and form.target_class not in forms_by_type:
            forms_by_type[form.target_class] = form

    type_iris = list(forms_by_type.keys())
    resolved_labels: dict[str, str] = {}
    if type_iris:
        try:
            resolved_labels = await label_service.resolve_batch(type_iris)
        except Exception:
            logger.warning("Failed to resolve type labels for smart-frame presets", exc_info=True)

    preset_types: list[SmartFramePresetType] = []
    for type_iri, form in forms_by_type.items():
        clean_label = _clean_type_label(type_iri, resolved_labels.get(type_iri) or form.label)
        icon_info = icon_service.get_type_icon(type_iri, "tree")

        ordered_props = sorted(
            form.properties,
            key=lambda p: (0 if p.in_values else 1, p.order),
        )
        props_out: list[SmartFramePresetProperty] = []
        seen_paths: set[str] = set()
        for prop in ordered_props:
            if (
                prop.path in seen_paths
                or prop.path in _SKIP_PREDICATES
                or _is_body_property(prop)
            ):
                continue
            seen_paths.add(prop.path)
            props_out.append(
                SmartFramePresetProperty(
                    path=prop.path,
                    label=_clean_predicate_label(prop.path, prop.name),
                    values=list(prop.in_values),
                )
            )

        preset_types.append(
            SmartFramePresetType(
                iri=type_iri,
                label=clean_label,
                icon=icon_info["icon"],
                color=icon_info["color"],
                properties=props_out,
            )
        )

    preset_types.sort(key=lambda item: item.label.lower())
    return SmartFramePresetsResponse(types=preset_types)


@api_router.post("/smart-frame/query", response_model=SmartFrameQueryResponse)
async def query_smart_frame(
    body: SmartFrameQueryRequest,
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
    shapes_service: ShapesService = Depends(get_shapes_service),
    label_service: LabelService = Depends(get_label_service),
    icon_service: IconService = Depends(get_canvas_icon_service),
    prefix_registry: PrefixRegistry = Depends(get_canvas_prefix_registry),
):
    """Execute a structured or read-only SELECT SPARQL pull query for a Smart Frame."""
    resolved_filter_type: str | None = None

    if body.sparql is not None and body.sparql.strip():
        raw_sparql = _validate_readonly_select_sparql(body.sparql)
        if user.role == "member":
            check_member_query_safety(raw_sparql)
        scoped_sparql = scope_to_current_graph(
            raw_sparql,
            include_inferred=True,
            include_mirrored=False,
        )
        scoped_sparql = inject_prefixes(scoped_sparql)
        if not _SPARQL_LIMIT_OR_OFFSET_RE.search(_strip_sparql_strings(scoped_sparql)):
            scoped_sparql = f"{scoped_sparql}\nLIMIT 200"
        try:
            query_result = await client.query(scoped_sparql)
        except HTTPException:
            raise
        except Exception as exc:
            logger.warning("Custom Smart Frame SPARQL query failed", exc_info=True)
            raise HTTPException(status_code=400, detail=f"SPARQL query failed: {exc}") from exc

        head_vars = query_result.get("head", {}).get("vars", [])
        bindings = query_result.get("results", {}).get("bindings", [])
        all_iris: list[str] = []
        seen_iris: set[str] = set()
        for row in bindings:
            chosen_iri: str | None = None
            for pref_var in _PREFERRED_SUBJECT_VARS:
                cell = row.get(pref_var)
                if cell and cell.get("type") == "uri" and _is_valid_iri(cell.get("value", "")):
                    chosen_iri = cell["value"]
                    break
            if chosen_iri is None:
                search_keys = head_vars if head_vars else list(row.keys())
                for key in search_keys:
                    cell = row.get(key)
                    if cell and cell.get("type") == "uri" and _is_valid_iri(cell.get("value", "")):
                        chosen_iri = cell["value"]
                        break
            if chosen_iri and chosen_iri not in seen_iris:
                seen_iris.add(chosen_iri)
                all_iris.append(chosen_iri)
    else:
        if not body.filterType and not body.filterProperty:
            raise HTTPException(
                status_code=400,
                detail="Provide either sparql or at least one of filterType / filterProperty",
            )

        triple_patterns: list[str] = []
        if body.filterType:
            resolved_filter_type = _resolve_filter_iri(body.filterType, prefix_registry)
            triple_patterns.append(f"?s <{RDF_TYPE}> <{resolved_filter_type}> .")

        if body.filterProperty:
            resolved_prop = _resolve_filter_iri(body.filterProperty, prefix_registry)
            triple_patterns.append(f"?s <{resolved_prop}> ?val .")
            if body.filterValue is not None and str(body.filterValue).strip() != "":
                escaped_val = _escape_sparql_literal(str(body.filterValue).strip())
                triple_patterns.append(
                    f'FILTER(STR(?val) = "{escaped_val}" || LCASE(STR(?val)) = LCASE("{escaped_val}"))'
                )
        elif body.filterValue is not None and str(body.filterValue).strip() != "":
            escaped_val = _escape_sparql_literal(str(body.filterValue).strip())
            triple_patterns.append("?s ?anyProp ?val .")
            triple_patterns.append(
                f'FILTER(STR(?val) = "{escaped_val}" || LCASE(STR(?val)) = LCASE("{escaped_val}"))'
            )

        patterns_block = "\n          ".join(triple_patterns)
        structured_sparql = f"""
        SELECT DISTINCT ?s WHERE {{
          GRAPH <{CURRENT_GRAPH}> {{
            {patterns_block}
          }}
          FILTER(isIRI(?s))
        }} LIMIT 200
        """
        try:
            query_result = await client.query(structured_sparql)
        except Exception as exc:
            logger.warning("Structured Smart Frame query failed", exc_info=True)
            raise HTTPException(status_code=400, detail=f"Smart Frame query failed: {exc}") from exc

        all_iris = []
        seen_iris = set()
        for row in query_result.get("results", {}).get("bindings", []):
            s_val = row.get("s", {}).get("value", "")
            if _is_valid_iri(s_val) and s_val not in seen_iris:
                seen_iris.add(s_val)
                all_iris.append(s_val)

    total = len(all_iris)
    page_iris = all_iris[: body.limit]
    if not page_iris:
        return SmartFrameQueryResponse(nodes=[], total=0)

    # Hydrate titles, rdf:type, and scalar properties for returned nodes
    values_clause = " ".join(f"<{iri}>" for iri in page_iris)
    details_sparql = f"""
    SELECT ?s ?p ?o WHERE {{
      VALUES ?s {{ {values_clause} }}
      GRAPH <{CURRENT_GRAPH}> {{
        ?s ?p ?o .
      }}
    }}
    """
    type_candidates_by_node: dict[str, list[tuple[str, str]]] = {iri: [] for iri in page_iris}
    literal_props_by_node: dict[str, dict[str, str]] = {iri: {} for iri in page_iris}

    try:
        details_res = await client.query(details_sparql)
        for row in details_res.get("results", {}).get("bindings", []):
            s_val = row.get("s", {}).get("value", "")
            p_val = row.get("p", {}).get("value", "")
            o_cell = row.get("o", {})
            o_val = o_cell.get("value", "")
            o_type = o_cell.get("type", "literal")
            if s_val not in type_candidates_by_node or not p_val or not o_val:
                continue
            if p_val == RDF_TYPE and o_type == "uri":
                type_candidates_by_node[s_val].append(("current", o_val))
            elif o_type != "uri" and p_val not in _SKIP_PREDICATES and p_val not in _LABEL_PREDICATES:
                literal_props_by_node[s_val].setdefault(p_val, o_val.strip())
    except Exception:
        logger.warning("Failed to hydrate Smart Frame node properties", exc_info=True)

    primary_types: dict[str, str | None] = {}
    unique_type_iris: list[str] = []
    seen_types: set[str] = set()
    for iri in page_iris:
        primary = _select_primary_type(type_candidates_by_node[iri]) or resolved_filter_type
        primary_types[iri] = primary
        if primary and primary not in seen_types:
            seen_types.add(primary)
            unique_type_iris.append(primary)

    # Resolve titles + type labels via LabelService
    labels_to_resolve = list(dict.fromkeys(page_iris + unique_type_iris))
    resolved_labels: dict[str, str] = {}
    if labels_to_resolve:
        try:
            resolved_labels = await label_service.resolve_batch(labels_to_resolve)
        except Exception:
            logger.warning("Failed to resolve Smart Frame labels", exc_info=True)

    # Cache SHACL forms per type for chip ordering
    forms_by_type: dict[str, NodeShapeForm | None] = {}
    for t_iri in unique_type_iris:
        try:
            forms_by_type[t_iri] = await shapes_service.get_form_for_type(t_iri)
        except Exception:
            forms_by_type[t_iri] = None

    nodes_out: list[SmartFrameNodeEntry] = []
    for iri in page_iris:
        t_iri = primary_types[iri]
        title = resolved_labels.get(iri) or humanize_iri(iri)
        if t_iri:
            type_label = _clean_type_label(t_iri, resolved_labels.get(t_iri))
            icon_info = icon_service.get_type_icon(t_iri, "tree")
            type_icon = icon_info["icon"]
            type_color = icon_info["color"]
        else:
            type_label = None
            type_icon = None
            type_color = None

        chips = _build_shacl_chips(
            literal_props_by_node[iri],
            forms_by_type.get(t_iri) if t_iri else None,
            max_chips=3,
        )
        nodes_out.append(
            SmartFrameNodeEntry(
                id=iri,
                title=title,
                typeIri=t_iri,
                typeLabel=type_label,
                typeIcon=type_icon,
                typeColor=type_color,
                shaclChips=chips,
            )
        )

    return SmartFrameQueryResponse(nodes=nodes_out, total=total)


@api_router.post("/suggest-promotion", response_model=SuggestPromotionResponse)
async def suggest_promotion(
    body: SuggestPromotionRequest,
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
    shapes_service: ShapesService = Depends(get_shapes_service),
    label_service: LabelService = Depends(get_label_service),
    icon_service: IconService = Depends(get_canvas_icon_service),
):
    """Suggest RDF type, SHACL properties, and neighbor edges to promote an ephemeral draft."""
    try:
        forms = await shapes_service.get_node_shapes()
    except Exception:
        logger.warning("Failed to load SHACL shapes for suggest-promotion", exc_info=True)
        forms = []

    forms_by_type: dict[str, NodeShapeForm] = {}
    for form in forms:
        if form.target_class and form.target_class not in forms_by_type:
            forms_by_type[form.target_class] = form

    frame_type_iri, frame_prop_path, frame_prop_val = _extract_target_frame_hints(
        body.targetFrame
    )

    type_iris_to_resolve = list(forms_by_type.keys())
    if frame_type_iri and frame_type_iri not in forms_by_type:
        type_iris_to_resolve.append(frame_type_iri)

    resolved_type_labels: dict[str, str] = {}
    if type_iris_to_resolve:
        try:
            resolved_type_labels = await label_service.resolve_batch(type_iris_to_resolve)
        except Exception:
            logger.warning("Failed to resolve type labels for suggest-promotion", exc_info=True)

    available_types: list[PromotionTypeOption] = []
    for type_iri, form in forms_by_type.items():
        clean_label = _clean_type_label(
            type_iri, resolved_type_labels.get(type_iri) or form.label
        )
        icon_info = icon_service.get_type_icon(type_iri, "tree")
        available_types.append(
            PromotionTypeOption(
                iri=type_iri,
                label=clean_label,
                icon=icon_info["icon"],
                color=icon_info["color"],
            )
        )
    available_types.sort(key=lambda t: t.label.lower())

    if not available_types:
        fallback_iri = frame_type_iri or "urn:sempkm:model:basic-pkm:Note"
        fallback_icon = icon_service.get_type_icon(fallback_iri, "tree")
        available_types.append(
            PromotionTypeOption(
                iri=fallback_iri,
                label=_clean_type_label(fallback_iri, resolved_type_labels.get(fallback_iri)),
                icon=fallback_icon["icon"],
                color=fallback_icon["color"],
            )
        )

    # Honor targetFrame.typeIri first, then shape proto-type, then deterministic text heuristics
    suggested_type: PromotionTypeOption | None = None
    if frame_type_iri:
        for opt in available_types:
            if opt.iri == frame_type_iri:
                suggested_type = opt
                break
        if suggested_type is None:
            icon_info = icon_service.get_type_icon(frame_type_iri, "tree")
            suggested_type = PromotionTypeOption(
                iri=frame_type_iri,
                label=_clean_type_label(frame_type_iri, resolved_type_labels.get(frame_type_iri)),
                icon=icon_info["icon"],
                color=icon_info["color"],
            )
            available_types.insert(0, suggested_type)
    else:
        shape_name = (body.shape or "").strip().lower()
        if shape_name in VALID_CANVAS_SHAPES:
            proto_entries = await _resolve_proto_shape_entries(
                client=client,
                shapes_service=shapes_service,
                label_service=label_service,
                icon_service=icon_service,
            )
            matched_proto = next((p for p in proto_entries if p.shape == shape_name), None)
            if matched_proto is not None:
                for opt in available_types:
                    if opt.iri == matched_proto.typeIri:
                        suggested_type = opt
                        break
                if suggested_type is None:
                    suggested_type = PromotionTypeOption(
                        iri=matched_proto.typeIri,
                        label=matched_proto.typeLabel,
                        icon=matched_proto.typeIcon,
                        color=matched_proto.typeColor,
                    )
                    available_types.insert(0, suggested_type)
        if suggested_type is None:
            suggested_type = _pick_heuristic_type(body.title, body.markdown, available_types)

    # Build suggested SHACL properties for the chosen type
    chosen_form = forms_by_type.get(suggested_type.iri)
    if chosen_form is None:
        try:
            chosen_form = await shapes_service.get_form_for_type(suggested_type.iri)
        except Exception:
            chosen_form = None

    combined_lower = f"{body.title}\n{body.markdown}".lower()
    extracted_tags = list(dict.fromkeys(_HASHTAG_RE.findall(body.markdown or "")))

    suggested_props: list[PromotionPropertySuggestion] = []
    seen_prop_paths: set[str] = set()

    if chosen_form:
        for prop in chosen_form.properties:
            if (
                prop.path in seen_prop_paths
                or prop.path in _SKIP_PREDICATES
                or _is_body_property(prop)
            ):
                continue
            # Skip object-reference properties here (they belong in suggestedEdges)
            if prop.target_class:
                continue
            seen_prop_paths.add(prop.path)

            prefill = ""
            if frame_prop_path and prop.path == frame_prop_path and frame_prop_val is not None:
                prefill = frame_prop_val
            elif prop.path == "http://purl.org/dc/terms/title":
                prefill = body.title.strip()
            elif prop.in_values:
                matched_opt = next(
                    (opt for opt in prop.in_values if opt.lower() in combined_lower),
                    None,
                )
                if matched_opt is not None:
                    prefill = matched_opt
                elif prop.default_value:
                    prefill = prop.default_value
            elif _local_name(prop.path).lower() in ("tags", "tag", "keywords") and extracted_tags:
                prefill = ", ".join(extracted_tags[:5])
            elif prop.default_value:
                prefill = prop.default_value

            suggested_props.append(
                PromotionPropertySuggestion(
                    path=prop.path,
                    label=_clean_predicate_label(prop.path, prop.name),
                    value=prefill,
                    options=list(prop.in_values),
                )
            )

    # Ensure Drop-to-Promote frame assertion property is always present
    if frame_prop_path and frame_prop_path not in seen_prop_paths:
        suggested_props.insert(
            0,
            PromotionPropertySuggestion(
                path=frame_prop_path,
                label=humanize_iri(frame_prop_path),
                value=frame_prop_val or "",
                options=[],
            ),
        )

    # Build suggestedEdges for connected RDF neighbor IRIs
    valid_connected: list[str] = []
    seen_conn: set[str] = set()
    for iri in body.connectedRdfIris:
        if _is_valid_iri(iri) and iri not in seen_conn:
            seen_conn.add(iri)
            valid_connected.append(iri)

    suggested_edges: list[PromotionEdgeSuggestion] = []
    if valid_connected:
        conn_labels: dict[str, str] = {}
        try:
            conn_labels = await label_service.resolve_batch(valid_connected)
        except Exception:
            logger.warning("Failed to resolve connected IRI labels for suggest-promotion", exc_info=True)

        conn_types_map = await _fetch_types_for_iris(client, valid_connected)
        form_ref_props = (
            [p for p in chosen_form.properties if _is_object_ref_property(p)]
            if chosen_form
            else []
        )

        for target_iri in valid_connected:
            target_type_set = {
                t
                for _, t in conn_types_map.get(target_iri, [])
                if t not in _GENERIC_RDF_TYPES
            }
            target_type_set = await class_hierarchy.with_superclasses(target_type_set)
            matched_prop: PropertyShape | None = None
            for prop in form_ref_props:
                if prop.target_class and prop.target_class in target_type_set:
                    matched_prop = prop
                    break

            if matched_prop is not None:
                pred_iri = matched_prop.path
                pred_label = _clean_predicate_label(matched_prop.path, matched_prop.name)
            else:
                pred_iri = "http://purl.org/dc/terms/references"
                pred_label = "References"

            suggested_edges.append(
                PromotionEdgeSuggestion(
                    targetIri=target_iri,
                    targetLabel=conn_labels.get(target_iri) or humanize_iri(target_iri),
                    predicate=pred_iri,
                    predicateLabel=pred_label,
                )
            )

    return SuggestPromotionResponse(
        suggestedType=suggested_type,
        availableTypes=available_types,
        suggestedProperties=suggested_props,
        suggestedEdges=suggested_edges,
    )


@api_router.get("/inbound-count", response_model=InboundCountResponse)
async def get_inbound_count(
    iri: str = Query(..., description="Target object IRI"),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
):
    """Return distinct inbound referencing object count and up to 5 sample sources."""
    if not _is_valid_iri(iri):
        raise HTTPException(status_code=400, detail="Invalid IRI")

    sparql = f"""
    SELECT DISTINCT ?s WHERE {{
      GRAPH <{CURRENT_GRAPH}> {{
        ?s ?p <{iri}> .
        FILTER(isIRI(?s) && ?s != <{iri}>)
      }}
    }}
    """
    unique_subjects: list[str] = []
    seen_subjects: set[str] = set()
    try:
        result = await client.query(sparql)
        for row in result.get("results", {}).get("bindings", []):
            s_val = row.get("s", {}).get("value", "")
            if _is_valid_iri(s_val) and s_val != iri and s_val not in seen_subjects:
                seen_subjects.add(s_val)
                unique_subjects.append(s_val)
    except Exception:
        logger.warning("Failed to query inbound references for %s", iri, exc_info=True)

    sample_iris = unique_subjects[:5]
    resolved_labels: dict[str, str] = {}
    if sample_iris:
        try:
            resolved_labels = await label_service.resolve_batch(sample_iris)
        except Exception:
            logger.warning("Failed to resolve inbound sample labels for %s", iri, exc_info=True)

    sample_sources = [
        InboundSampleSource(
            iri=src_iri,
            label=resolved_labels.get(src_iri) or humanize_iri(src_iri),
        )
        for src_iri in sample_iris
    ]

    return InboundCountResponse(
        iri=iri,
        inboundCount=len(unique_subjects),
        sampleSources=sample_sources,
    )


@api_router.get("/expand-facets", response_model=ExpandFacetsResponse)
async def get_expand_facets(
    iri: str = Query(..., description="Root object IRI to inspect 1-hop neighbor facets"),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
    shapes_service: ShapesService = Depends(get_shapes_service),
    label_service: LabelService = Depends(get_label_service),
    icon_service: IconService = Depends(get_canvas_icon_service),
):
    """Return 1-hop neighbors grouped by (predicate, direction) across current and inferred graphs."""
    if not _is_valid_iri(iri):
        raise HTTPException(status_code=400, detail="Invalid IRI")

    sparql = f"""
    SELECT DISTINCT ?p ?neighbor ?dir ?src WHERE {{
      {{
        GRAPH <{CURRENT_GRAPH}> {{
          <{iri}> ?p ?neighbor .
          FILTER(isIRI(?neighbor) && ?p != <{RDF_TYPE}> && ?neighbor != <{iri}>)
        }}
        BIND("out" AS ?dir)
        BIND("current" AS ?src)
      }}
      UNION
      {{
        GRAPH <{INFERRED_GRAPH}> {{
          <{iri}> ?p ?neighbor .
          FILTER(isIRI(?neighbor) && ?p != <{RDF_TYPE}> && ?neighbor != <{iri}>)
        }}
        BIND("out" AS ?dir)
        BIND("inferred" AS ?src)
      }}
      UNION
      {{
        GRAPH <{CURRENT_GRAPH}> {{
          ?neighbor ?p <{iri}> .
          FILTER(isIRI(?neighbor) && ?p != <{RDF_TYPE}> && ?neighbor != <{iri}>)
        }}
        BIND("in" AS ?dir)
        BIND("current" AS ?src)
      }}
      UNION
      {{
        GRAPH <{INFERRED_GRAPH}> {{
          ?neighbor ?p <{iri}> .
          FILTER(isIRI(?neighbor) && ?p != <{RDF_TYPE}> && ?neighbor != <{iri}>)
        }}
        BIND("in" AS ?dir)
        BIND("inferred" AS ?src)
      }}
    }}
    """

    # Deduplicate (predicate, direction, neighbor) while preserving provenance
    triple_sources: dict[tuple[str, str, str], set[str]] = {}
    try:
        result = await client.query(sparql)
        for row in result.get("results", {}).get("bindings", []):
            p_val = row.get("p", {}).get("value", "")
            n_val = row.get("neighbor", {}).get("value", "")
            dir_val = row.get("dir", {}).get("value", "")
            src_val = row.get("src", {}).get("value", "current") or "current"
            if (
                not p_val
                or p_val == RDF_TYPE
                or not _is_valid_iri(n_val)
                or n_val == iri
                or dir_val not in ("out", "in")
            ):
                continue
            triple_sources.setdefault((p_val, dir_val, n_val), set()).add(src_val)
    except Exception:
        logger.warning("Failed to query expand facets for %s", iri, exc_info=True)

    if not triple_sources:
        return ExpandFacetsResponse(iri=iri, total=0, facets=[])

    unique_neighbors = list(dict.fromkeys(n for _, _, n in triple_sources))
    unique_predicates = list(dict.fromkeys(p for p, _, _ in triple_sources))

    # Hydrate neighbor rdf:types
    type_candidates = await _fetch_types_for_iris(client, unique_neighbors)
    primary_types: dict[str, str | None] = {}
    unique_types: list[str] = []
    seen_types: set[str] = set()
    for n_iri in unique_neighbors:
        primary = _select_primary_type(type_candidates.get(n_iri, []))
        primary_types[n_iri] = primary
        if primary and primary not in seen_types:
            seen_types.add(primary)
            unique_types.append(primary)

    # Resolve predicate labels from SHACL shapes first, then batch-resolve all labels
    shacl_pred_labels: dict[str, str] = {}
    try:
        shacl_pred_labels = await shapes_service.get_labels_for_predicates(unique_predicates)
    except Exception:
        logger.warning("Failed to resolve SHACL predicate labels for expand-facets", exc_info=True)

    all_label_iris = list(dict.fromkeys(unique_neighbors + unique_types + unique_predicates))
    resolved_labels: dict[str, str] = {}
    if all_label_iris:
        try:
            resolved_labels = await label_service.resolve_batch(all_label_iris)
        except Exception:
            logger.warning("Failed to resolve labels for expand-facets", exc_info=True)

    # Group into (predicate, direction) facets
    facets_map: dict[tuple[str, str], list[ExpandFacetItem]] = {}
    for (pred, direction, n_iri), srcs in triple_sources.items():
        is_inferred = ("inferred" in srcs) and ("current" not in srcs)
        t_iri = primary_types.get(n_iri)
        if t_iri:
            type_label = _clean_type_label(t_iri, resolved_labels.get(t_iri))
            icon_info = icon_service.get_type_icon(t_iri, "tree")
            type_icon = icon_info["icon"]
            type_color = icon_info["color"]
        else:
            type_label = None
            type_icon = None
            type_color = None

        item = ExpandFacetItem(
            iri=n_iri,
            label=resolved_labels.get(n_iri) or humanize_iri(n_iri),
            typeIri=t_iri,
            typeLabel=type_label,
            typeIcon=type_icon,
            typeColor=type_color,
            inferred=is_inferred,
        )
        facets_map.setdefault((pred, direction), []).append(item)

    facets_out: list[ExpandFacetGroup] = []
    for (pred, direction), items in facets_map.items():
        items.sort(key=lambda x: x.label.lower())
        pred_label = _clean_predicate_label(
            pred,
            shacl_pred_labels.get(pred) or resolved_labels.get(pred),
        )
        facets_out.append(
            ExpandFacetGroup(
                predicate=pred,
                label=pred_label,
                direction=direction,
                count=len(items),
                items=items,
            )
        )

    facets_out.sort(
        key=lambda f: (-f.count, 0 if f.direction == "out" else 1, f.label.lower())
    )
    total = sum(f.count for f in facets_out)
    return ExpandFacetsResponse(iri=iri, total=total, facets=facets_out)


# ------------------------------------------------------------------
# Stage 4 Spatial Canvas M-C4 endpoints (MUST be before /{canvas_id})
# ------------------------------------------------------------------


@api_router.post("/convo/turn")
async def canvas_convo_turn(
    body: ConvoTurnRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
):
    """Stream an AI Convo Note turn as typed SSE (`markdown_delta`, `canvas_op`, `done`)."""
    return StreamingResponse(
        stream_convo_turn(body, db),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


def _open_tab_onclick(iri: str, label: str) -> str:
    js_iri = json.dumps(iri)
    js_label = json.dumps(label)
    return html.escape(
        f"if(window.SemPKM&&window.SemPKM.openTab){{window.SemPKM.openTab({js_iri},{js_label});}}return false;",
        quote=True,
    )


@api_router.get("/htmx-block", response_class=HTMLResponse)
async def get_canvas_htmx_block(
    block_type: str = Query("stat-card", description="Block type: stat-card | object-embed | sparql-summary"),
    iri: str | None = Query(None, description="Optional target object IRI, type IRI, or saved query IRI"),
    type_iri: str | None = Query(None, description="Optional rdf:type IRI filter"),
    query_id: str | None = Query(None, description="Optional saved query ID for sparql-summary"),
    label: str | None = Query(None, description="Optional display title override"),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
    shapes_service: ShapesService | None = Depends(get_optional_shapes_service),
    label_service: LabelService | None = Depends(get_optional_label_service),
    icon_service: IconService = Depends(get_canvas_icon_service),
    prefix_registry: PrefixRegistry = Depends(get_canvas_prefix_registry),
):
    """Return a compact, themed, zero-iframe HTML fragment for htmx-native canvas blocks."""
    normalized_type = (block_type or "").strip().lower()
    if normalized_type not in ("stat-card", "object-embed", "sparql-summary"):
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported block_type '{block_type}'. Expected stat-card, object-embed, or sparql-summary.",
        )

    # ── 1. stat-card ────────────────────────────────────────────────
    if normalized_type == "stat-card":
        raw_filter = (type_iri or iri or "").strip()
        resolved_type: str | None = None
        if raw_filter:
            resolved_type = _resolve_filter_iri(raw_filter, prefix_registry)

        objects_count = 0
        types_count = 0
        edges_count = 0

        if resolved_type:
            counts_sparql = f"""
            SELECT (COUNT(DISTINCT ?s) AS ?objects) WHERE {{
              GRAPH <{CURRENT_GRAPH}> {{
                ?s <{RDF_TYPE}> <{resolved_type}> .
                FILTER(isIRI(?s))
              }}
            }}
            """
            edges_sparql = f"""
            SELECT (COUNT(*) AS ?edges) WHERE {{
              GRAPH <{CURRENT_GRAPH}> {{
                ?s <{RDF_TYPE}> <{resolved_type}> ;
                   ?p ?o .
                FILTER(isIRI(?s) && isIRI(?o) && ?p != <{RDF_TYPE}>)
              }}
            }}
            """
            types_count = 1
        else:
            counts_sparql = f"""
            SELECT (COUNT(DISTINCT ?s) AS ?objects) (COUNT(DISTINCT ?t) AS ?types) WHERE {{
              GRAPH <{CURRENT_GRAPH}> {{
                ?s <{RDF_TYPE}> ?t .
                FILTER(isIRI(?s) && isIRI(?t))
              }}
            }}
            """
            edges_sparql = f"""
            SELECT (COUNT(*) AS ?edges) WHERE {{
              GRAPH <{CURRENT_GRAPH}> {{
                ?s ?p ?o .
                FILTER(isIRI(?s) && isIRI(?o) && ?p != <{RDF_TYPE}>)
              }}
            }}
            """

        try:
            res_counts = await client.query(counts_sparql)
            b_counts = res_counts.get("results", {}).get("bindings", [])
            if b_counts:
                row = b_counts[0]
                objects_count = int(row.get("objects", {}).get("value", 0) or 0)
                if "types" in row:
                    types_count = int(row.get("types", {}).get("value", 0) or 0)
                if "edges" in row:
                    edges_count = int(row.get("edges", {}).get("value", 0) or 0)
        except Exception:
            logger.warning("canvas.htmx_block.stat_card counts query failed", exc_info=True)

        if edges_count == 0:
            try:
                res_edges = await client.query(edges_sparql)
                b_edges = res_edges.get("results", {}).get("bindings", [])
                if b_edges:
                    edges_count = int(b_edges[0].get("edges", {}).get("value", 0) or 0)
            except Exception:
                logger.warning("canvas.htmx_block.stat_card edges query failed", exc_info=True)

        header_title = (label or "").strip()
        if not header_title:
            if resolved_type:
                resolved_map = {}
                if label_service is not None:
                    try:
                        resolved_map = await label_service.resolve_batch([resolved_type])
                    except Exception:
                        resolved_map = {}
                header_title = f"{_clean_type_label(resolved_type, resolved_map.get(resolved_type))} Stats"
            else:
                header_title = "Knowledge Graph Stats"

        fragment = (
            f'<div class="canvas-htmx-block canvas-htmx-stat-card" data-block-type="stat-card">'
            f'<div class="canvas-htmx-header">'
            f'<span class="canvas-htmx-title">{html.escape(header_title)}</span>'
            f'<span class="canvas-htmx-badge">Live</span>'
            f'</div>'
            f'<div class="canvas-htmx-stats-grid">'
            f'<div class="canvas-htmx-stat">'
            f'<span class="canvas-htmx-stat-value" data-metric="objects">{objects_count}</span>'
            f'<span class="canvas-htmx-stat-label">Objects</span>'
            f'</div>'
            f'<div class="canvas-htmx-stat">'
            f'<span class="canvas-htmx-stat-value" data-metric="types">{types_count}</span>'
            f'<span class="canvas-htmx-stat-label">Types</span>'
            f'</div>'
            f'<div class="canvas-htmx-stat">'
            f'<span class="canvas-htmx-stat-value" data-metric="edges">{edges_count}</span>'
            f'<span class="canvas-htmx-stat-label">Edges</span>'
            f'</div>'
            f'</div>'
            f'</div>'
        )
        return HTMLResponse(content=fragment, headers={"Cache-Control": "no-cache"})

    # ── 2. object-embed ─────────────────────────────────────────────
    if normalized_type == "object-embed":
        target_iri = (iri or "").strip()
        if not _is_valid_iri(target_iri):
            raise HTTPException(status_code=400, detail="Valid iri is required for object-embed")

        obj_sparql = f"""
        SELECT ?p ?o WHERE {{
          GRAPH <{CURRENT_GRAPH}> {{
            <{target_iri}> ?p ?o .
          }}
        }}
        """
        bindings: list[dict] = []
        try:
            res_obj = await client.query(obj_sparql)
            bindings = res_obj.get("results", {}).get("bindings", [])
        except Exception:
            logger.warning("canvas.htmx_block.object_embed query failed for %s", target_iri, exc_info=True)

        type_iris: list[str] = []
        body_text = ""
        title_from_graph = ""
        ref_iris: list[str] = []

        for b in bindings:
            pred = b.get("p", {}).get("value", "")
            o_cell = b.get("o", {})
            o_val = o_cell.get("value", "")
            o_type = o_cell.get("type", "literal")
            if pred == RDF_TYPE and o_val:
                type_iris.append(o_val)
            elif pred == SEMPKM_BODY or pred.endswith(":body"):
                if not body_text and o_val:
                    body_text = o_val
            elif pred in _LABEL_PREDICATES and not title_from_graph and o_val:
                title_from_graph = o_val
            elif o_type == "uri" and o_val:
                ref_iris.append(o_val)

        primary_type = _select_primary_type([("current", t) for t in type_iris])
        form: NodeShapeForm | None = None
        if primary_type and shapes_service is not None:
            try:
                form = await shapes_service.get_form_for_type(primary_type)
            except Exception:
                form = None

        iris_to_resolve = list(
            dict.fromkeys(([target_iri] if not title_from_graph else []) + type_iris + ref_iris)
        )
        resolved_labels: dict[str, str] = {}
        if iris_to_resolve and label_service is not None:
            try:
                resolved_labels = await label_service.resolve_batch(iris_to_resolve)
            except Exception:
                resolved_labels = {}

        obj_title = (
            (label or "").strip()
            or resolved_labels.get(target_iri)
            or title_from_graph
            or humanize_iri(target_iri)
        )
        type_label = (
            _clean_type_label(primary_type, resolved_labels.get(primary_type))
            if primary_type
            else "Object"
        )
        type_color = (
            icon_service.get_type_icon(primary_type, "tree")["color"]
            if primary_type
            else "var(--color-accent)"
        )

        all_props = build_property_list(bindings, [], form, resolved_labels)
        top_props = [p for p in all_props if p.get("path") not in _LABEL_PREDICATES][:4]

        prop_rows_html: list[str] = []
        for prop in top_props:
            p_name = html.escape(str(prop.get("name") or ""))
            val_parts = [
                str(v.get("ref_label") or v.get("value") or "")
                for v in prop.get("values", [])[:3]
            ]
            p_val = html.escape(", ".join(v for v in val_parts if v)[:96])
            if p_val:
                prop_rows_html.append(
                    f'<div class="canvas-htmx-prop-row">'
                    f'<span class="canvas-htmx-prop-key">{p_name}</span>'
                    f'<span class="canvas-htmx-prop-val">{p_val}</span>'
                    f'</div>'
                )

        excerpt_clean = " ".join((body_text or "").split())
        if len(excerpt_clean) > 200:
            excerpt_clean = excerpt_clean[:197].rstrip() + "..."
        excerpt_html = (
            f'<p class="canvas-htmx-excerpt">{html.escape(excerpt_clean)}</p>'
            if excerpt_clean
            else ""
        )
        props_section = (
            f'<div class="canvas-htmx-props">{"".join(prop_rows_html)}</div>'
            if prop_rows_html
            else ""
        )
        fragment = (
            f'<div class="canvas-htmx-block canvas-htmx-object-embed" data-block-type="object-embed" '
            f'data-iri="{html.escape(target_iri, quote=True)}">'
            f'<div class="canvas-htmx-header">'
            f'<span class="canvas-htmx-type-badge" style="--badge-color:{html.escape(str(type_color), quote=True)}">'
            f'{html.escape(type_label)}</span>'
            f'<button type="button" class="canvas-htmx-open-btn" data-action="open-tab" '
            f'data-iri="{html.escape(target_iri, quote=True)}" data-label="{html.escape(obj_title, quote=True)}">Open</button>'
            f'</div>'
            f'<div class="canvas-htmx-obj-title">{html.escape(obj_title)}</div>'
            f'{props_section}'
            f'{excerpt_html}'
            f'</div>'
        )
        return HTMLResponse(content=fragment, headers={"Cache-Control": "no-cache"})

    # ── 3. sparql-summary ───────────────────────────────────────────
    query_iri: str | None = None
    if query_id and query_id.strip():
        raw_qid = query_id.strip()
        query_iri = raw_qid if raw_qid.startswith("urn:sempkm:query:") else f"urn:sempkm:query:{raw_qid}"
    elif iri and iri.strip().startswith("urn:sempkm:query:"):
        query_iri = iri.strip()

    header_title = (label or "").strip()
    summary_iris: list[str] = []

    if query_iri:
        if not _is_valid_iri(query_iri):
            raise HTTPException(status_code=400, detail="Invalid query IRI")
        lookup_sparql = f"""
        SELECT ?qtext ?qlabel WHERE {{
          GRAPH <{QUERIES_GRAPH}> {{
            <{query_iri}> <urn:sempkm:vocab:queryText> ?qtext .
            OPTIONAL {{ <{query_iri}> <http://www.w3.org/2000/01/rdf-schema#label> ?qlabel . }}
          }}
        }} LIMIT 1
        """
        saved_query_text = ""
        try:
            q_res = await client.query(lookup_sparql)
            q_bindings = q_res.get("results", {}).get("bindings", [])
            if q_bindings:
                saved_query_text = q_bindings[0].get("qtext", {}).get("value", "")
                if not header_title:
                    header_title = q_bindings[0].get("qlabel", {}).get("value", "") or "Saved Query"
        except Exception:
            logger.warning("canvas.htmx_block.sparql_summary query lookup failed for %s", query_iri, exc_info=True)

        if saved_query_text:
            clean_sparql = _validate_readonly_select_sparql(saved_query_text)
            if user.role == "member":
                check_member_query_safety(clean_sparql)
            scoped = scope_to_current_graph(clean_sparql, include_inferred=True, include_mirrored=False)
            scoped = inject_prefixes(scoped)
            if not _SPARQL_LIMIT_OR_OFFSET_RE.search(_strip_sparql_strings(scoped)):
                scoped = f"{scoped}\nLIMIT 8"
            try:
                exec_res = await client.query(scoped)
                head_vars = exec_res.get("head", {}).get("vars", [])
                seen: set[str] = set()
                for row in exec_res.get("results", {}).get("bindings", []):
                    chosen = None
                    for pv in _PREFERRED_SUBJECT_VARS:
                        cell = row.get(pv)
                        if cell and cell.get("type") == "uri" and _is_valid_iri(cell.get("value", "")):
                            chosen = cell["value"]
                            break
                    if chosen is None:
                        for k in (head_vars or list(row.keys())):
                            cell = row.get(k)
                            if cell and cell.get("type") == "uri" and _is_valid_iri(cell.get("value", "")):
                                chosen = cell["value"]
                                break
                    if chosen and chosen not in seen:
                        seen.add(chosen)
                        summary_iris.append(chosen)
                        if len(summary_iris) >= 8:
                            break
            except Exception:
                logger.warning("canvas.htmx_block.sparql_summary execution failed", exc_info=True)
    else:
        raw_type_filter = (type_iri or iri or "").strip()
        resolved_type: str | None = None
        if raw_type_filter:
            resolved_type = _resolve_filter_iri(raw_type_filter, prefix_registry)

        if resolved_type:
            list_sparql = f"""
            SELECT DISTINCT ?s WHERE {{
              GRAPH <{CURRENT_GRAPH}> {{
                ?s <{RDF_TYPE}> <{resolved_type}> .
                FILTER(isIRI(?s))
              }}
            }} LIMIT 8
            """
            if not header_title:
                t_labels = {}
                if label_service is not None:
                    try:
                        t_labels = await label_service.resolve_batch([resolved_type])
                    except Exception:
                        t_labels = {}
                header_title = f"{_clean_type_label(resolved_type, t_labels.get(resolved_type))} Summary"
        else:
            list_sparql = f"""
            SELECT DISTINCT ?s WHERE {{
              GRAPH <{CURRENT_GRAPH}> {{
                ?s <{RDF_TYPE}> ?t .
                FILTER(isIRI(?s) && isIRI(?t) && ?t != <{SEMPKM_CANVAS_TYPE}>)
              }}
            }} LIMIT 8
            """
            if not header_title:
                header_title = "Live Graph Summary"

        try:
            list_res = await client.query(list_sparql)
            seen = set()
            for row in list_res.get("results", {}).get("bindings", []):
                s_val = row.get("s", {}).get("value", "")
                if _is_valid_iri(s_val) and s_val not in seen:
                    seen.add(s_val)
                    summary_iris.append(s_val)
                    if len(summary_iris) >= 8:
                        break
        except Exception:
            logger.warning("canvas.htmx_block.sparql_summary list query failed", exc_info=True)

    summary_iris = summary_iris[:8]
    type_map: dict[str, str | None] = {}
    unique_types: list[str] = []
    if summary_iris:
        type_candidates = await _fetch_types_for_iris(client, summary_iris)
        seen_t: set[str] = set()
        for item_iri in summary_iris:
            primary = _select_primary_type(type_candidates.get(item_iri, []))
            type_map[item_iri] = primary
            if primary and primary not in seen_t:
                seen_t.add(primary)
                unique_types.append(primary)

    resolved_all: dict[str, str] = {}
    if (summary_iris or unique_types) and label_service is not None:
        try:
            resolved_all = await label_service.resolve_batch(
                list(dict.fromkeys(summary_iris + unique_types))
            )
        except Exception:
            resolved_all = {}

    rows_html: list[str] = []
    for item_iri in summary_iris:
        item_label = resolved_all.get(item_iri) or humanize_iri(item_iri)
        t_iri = type_map.get(item_iri)
        t_label = _clean_type_label(t_iri, resolved_all.get(t_iri)) if t_iri else "Object"
        rows_html.append(
            f'<tr>'
            f'<td><a href="#" class="canvas-htmx-link" data-action="open-tab" '
            f'data-iri="{html.escape(item_iri, quote=True)}" data-label="{html.escape(item_label, quote=True)}">{html.escape(item_label)}</a></td>'
            f'<td><span class="canvas-htmx-type-pill">{html.escape(t_label)}</span></td>'
            f'</tr>'
        )

    if rows_html:
        body_html = (
            '<table class="canvas-htmx-table">'
            '<thead><tr><th>Object</th><th>Type</th></tr></thead>'
            f'<tbody>{"".join(rows_html)}</tbody>'
            '</table>'
        )
    else:
        body_html = '<div class="canvas-htmx-empty">No matching objects found.</div>'

    fragment = (
        f'<div class="canvas-htmx-block canvas-htmx-sparql-summary" data-block-type="sparql-summary">'
        f'<div class="canvas-htmx-header">'
        f'<span class="canvas-htmx-title">{html.escape(header_title or "Graph Summary")}</span>'
        f'<span class="canvas-htmx-badge">{len(summary_iris)}</span>'
        f'</div>'
        f'{body_html}'
        f'</div>'
    )
    return HTMLResponse(content=fragment, headers={"Cache-Control": "no-cache"})


# ------------------------------------------------------------------
# Spatial Canvas v3.0 Freeform Vocabulary (Pillar B) endpoints
# (MUST be declared before wildcard /{canvas_id} routes!)
# ------------------------------------------------------------------


async def _resolve_proto_shape_entries(
    *,
    client: TriplestoreClient | None,
    shapes_service: ShapesService | None,
    label_service: LabelService | None,
    icon_service: IconService,
) -> list[ProtoShapeEntry]:
    """Resolve shape -> RDF type mappings from ontology/shapes + heuristic defaults."""
    forms: list[NodeShapeForm] = []
    if shapes_service is not None:
        try:
            forms = await shapes_service.get_node_shapes()
        except Exception:
            logger.warning("Failed to load SHACL forms for proto-shapes", exc_info=True)
            forms = []

    forms_by_type: dict[str, NodeShapeForm] = {}
    for form in forms:
        if form.target_class and form.target_class not in forms_by_type:
            forms_by_type[form.target_class] = form

    # 1. Read urn:sempkm:vocab:canvasShape declarations from shapes graph and triplestore
    ontology_map: dict[str, str] = {}
    if shapes_service is not None and hasattr(shapes_service, "_fetch_shapes_graph"):
        try:
            graph = await shapes_service._fetch_shapes_graph()
            if graph is not None:
                pred_ref = URIRef(CANVAS_SHAPE_VOCAB_PRED)
                sh_target_class = URIRef("http://www.w3.org/ns/shacl#targetClass")
                for subj, _, obj in graph.triples((None, pred_ref, None)):
                    shape_val = str(obj).strip().lower()
                    if shape_val not in VALID_CANVAS_SHAPES:
                        continue
                    tcs = list(graph.objects(subj, sh_target_class))
                    target_iri = str(tcs[0]) if tcs else str(subj)
                    if _is_valid_iri(target_iri) and shape_val not in ontology_map:
                        ontology_map[shape_val] = target_iri
        except Exception:
            logger.warning("Failed to inspect shapes graph for canvasShape", exc_info=True)

    if client is not None:
        shape_sparql = f"""
        SELECT ?target ?tc ?shape WHERE {{
          GRAPH ?g {{
            ?target <{CANVAS_SHAPE_VOCAB_PRED}> ?shape .
            OPTIONAL {{ ?target <http://www.w3.org/ns/shacl#targetClass> ?tc . }}
          }}
        }} LIMIT 100
        """
        try:
            res = await client.query(shape_sparql)
            for row in res.get("results", {}).get("bindings", []):
                shape_val = row.get("shape", {}).get("value", "").strip().lower()
                if shape_val not in VALID_CANVAS_SHAPES:
                    continue
                target_iri = (
                    row.get("tc", {}).get("value", "")
                    or row.get("target", {}).get("value", "")
                ).strip()
                if _is_valid_iri(target_iri) and shape_val not in ontology_map:
                    ontology_map[shape_val] = target_iri
        except Exception:
            logger.warning("Failed to query triplestore for canvasShape annotations", exc_info=True)

    # 2. Match heuristic fallbacks against actually installed NodeShape target classes
    resolved_labels: dict[str, str] = {}
    all_type_iris = list(dict.fromkeys(list(forms_by_type.keys()) + list(ontology_map.values())))
    if all_type_iris and label_service is not None:
        try:
            resolved_labels = await label_service.resolve_batch(all_type_iris)
        except Exception:
            resolved_labels = {}

    entries: list[ProtoShapeEntry] = []
    for shape_name, keywords, fallback_label, fallback_icon, fallback_color in PROTO_SHAPE_HEURISTICS:
        if shape_name in ontology_map:
            t_iri = ontology_map[shape_name]
            form = forms_by_type.get(t_iri)
            t_label = _clean_type_label(
                t_iri,
                resolved_labels.get(t_iri) or (form.label if form else None),
            )
            icon_info = icon_service.get_type_icon(t_iri, "tree")
            entries.append(
                ProtoShapeEntry(
                    shape=shape_name,
                    typeIri=t_iri,
                    typeLabel=t_label,
                    typeIcon=icon_info.get("icon") or fallback_icon,
                    typeColor=icon_info.get("color") or fallback_color,
                    source="ontology",
                )
            )
            continue

        matched_form: NodeShapeForm | None = None
        for kw in keywords:
            for form in forms:
                lbl = (resolved_labels.get(form.target_class) or form.label or "").lower()
                local = _local_name(form.target_class).lower()
                if kw in lbl or kw in local:
                    matched_form = form
                    break
            if matched_form is not None:
                break

        if matched_form is not None:
            t_iri = matched_form.target_class
            t_label = _clean_type_label(
                t_iri,
                resolved_labels.get(t_iri) or matched_form.label,
            )
            icon_info = icon_service.get_type_icon(t_iri, "tree")
            entries.append(
                ProtoShapeEntry(
                    shape=shape_name,
                    typeIri=t_iri,
                    typeLabel=t_label,
                    typeIcon=icon_info.get("icon") or fallback_icon,
                    typeColor=icon_info.get("color") or fallback_color,
                    source="heuristic",
                )
            )
        else:
            fallback_iri = f"urn:sempkm:model:basic-pkm:{fallback_label}"
            entries.append(
                ProtoShapeEntry(
                    shape=shape_name,
                    typeIri=fallback_iri,
                    typeLabel=fallback_label,
                    typeIcon=fallback_icon,
                    typeColor=fallback_color,
                    source="heuristic",
                )
            )

    return entries


@api_router.get("/proto-shapes", response_model=ProtoShapesResponse)
async def get_proto_shapes(
    user: User = Depends(get_current_user),
    client: TriplestoreClient | None = Depends(get_optional_triplestore_client),
    shapes_service: ShapesService | None = Depends(get_optional_shapes_service),
    label_service: LabelService | None = Depends(get_optional_label_service),
    icon_service: IconService = Depends(get_canvas_icon_service),
):
    """Return Shapes-as-Proto-Types mappings from installed ontology/shapes or heuristics."""
    entries = await _resolve_proto_shape_entries(
        client=client,
        shapes_service=shapes_service,
        label_service=label_service,
        icon_service=icon_service,
    )
    return ProtoShapesResponse(shapes=entries)


@api_router.post("/attachments", response_model=AttachmentUploadResponse)
async def upload_canvas_attachment(
    request: Request,
    user: User = Depends(get_current_user),
):
    """Upload and validate an image or PDF attachment for Spatial Canvas cards."""
    content_type = (request.headers.get("content-type") or "").lower()
    raw_bytes: bytes = b""
    filename: str | None = None
    declared_mime: str | None = None

    if "multipart/form-data" in content_type:
        form = await request.form()
        file_obj = form.get("file")
        if file_obj is None or not hasattr(file_obj, "read"):
            raise HTTPException(status_code=400, detail="Missing 'file' upload field")
        raw_bytes = await file_obj.read()
        filename = getattr(file_obj, "filename", None)
        declared_mime = getattr(file_obj, "content_type", None)
    elif "application/json" in content_type:
        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON attachment payload") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Attachment JSON payload must be an object")
        filename = payload.get("filename")
        declared_mime = payload.get("mimeType") or payload.get("contentType")
        raw_data = payload.get("data")
        if not isinstance(raw_data, str) or not raw_data.strip():
            raise HTTPException(status_code=400, detail="Missing base64 'data' field")
        b64_str = raw_data.strip()
        if b64_str.startswith("data:"):
            header, _, rest = b64_str.partition(",")
            if not declared_mime and ";" in header:
                declared_mime = header[5:].split(";", 1)[0].strip()
            b64_str = rest
        try:
            raw_bytes = base64.b64decode(b64_str, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Invalid base64 attachment payload") from exc
    else:
        raw_bytes = await request.body()
        filename = request.headers.get("x-attachment-filename")
        declared_mime = content_type.split(";", 1)[0].strip() or None

    try:
        saved = save_canvas_attachment(
            raw_bytes,
            filename=filename,
            declared_mime=declared_mime,
            user_id=str(user.id),
        )
    except AttachmentValidationError as exc:
        msg = str(exc)
        status = 413 if "exceeds 10 MB" in msg else (415 if "Unsupported MIME" in msg else 400)
        raise HTTPException(status_code=status, detail=msg) from exc

    return AttachmentUploadResponse(**saved)


@api_router.get("/attachments/{attachment_id}")
async def get_canvas_attachment(
    attachment_id: str,
    user: User = Depends(get_current_user),
):
    """Serve a validated canvas attachment with strict path-containment checks."""
    try:
        blob_path, meta = load_canvas_attachment(attachment_id)
    except AttachmentValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AttachmentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    mime_type = str(meta.get("mimeType") or "application/octet-stream")
    filename = str(meta.get("filename") or attachment_id)
    headers = {
        "Content-Disposition": f'inline; filename="{filename}"',
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, max-age=86400",
    }
    if mime_type == "image/svg+xml":
        headers["Content-Security-Policy"] = "sandbox"

    return Response(
        content=blob_path.read_bytes(),
        media_type=mime_type,
        headers=headers,
    )


# ------------------------------------------------------------------
# Spatial Canvas v3.0-3 Semantic Lens (Pillar C / NG-3) endpoints
# ------------------------------------------------------------------


@api_router.post("/nodes-properties", response_model=NodesPropertiesResponse)
async def get_nodes_properties_batch(
    body: NodesPropertiesRequest,
    user: User = Depends(get_current_user),
    client: TriplestoreClient | None = Depends(get_optional_triplestore_client),
    shapes_service: ShapesService | None = Depends(get_optional_shapes_service),
    label_service: LabelService | None = Depends(get_optional_label_service),
):
    """Batch-fetch scalar properties and SHACL field metadata for configurable card chips."""
    valid_iris: list[str] = []
    seen_iris: set[str] = set()
    for raw in body.iris:
        cleaned = (raw or "").strip()
        if not cleaned or cleaned in seen_iris:
            continue
        try:
            safe_iri(cleaned)
        except ValueError:
            continue
        seen_iris.add(cleaned)
        valid_iris.append(cleaned)

    if not valid_iris:
        return NodesPropertiesResponse(propertiesByIri={}, availablePropertiesByType={})

    type_by_iri: dict[str, str | None] = {iri: None for iri in valid_iris}
    raw_props_by_iri: dict[str, dict[str, list[tuple[str, str]]]] = {iri: {} for iri in valid_iris}
    ref_iris: list[str] = []
    pred_iris: list[str] = []

    if client is not None:
        values_clause = " ".join(safe_iri(iri) for iri in valid_iris)
        sparql = f"""
        SELECT ?s ?p ?o ?src WHERE {{
          VALUES ?s {{ {values_clause} }}
          {{
            GRAPH <{CURRENT_GRAPH}> {{ ?s ?p ?o . }}
            BIND("current" AS ?src)
          }}
          UNION
          {{
            GRAPH <{INFERRED_GRAPH}> {{ ?s ?p ?o . }}
            BIND("inferred" AS ?src)
          }}
        }}
        """
        type_cands: dict[str, list[tuple[str, str]]] = {iri: [] for iri in valid_iris}
        try:
            res = await client.query(sparql)
            for row in res.get("results", {}).get("bindings", []):
                s_val = row.get("s", {}).get("value", "")
                p_val = row.get("p", {}).get("value", "")
                o_cell = row.get("o", {})
                o_val = o_cell.get("value", "")
                o_type = o_cell.get("type", "literal")
                src_val = row.get("src", {}).get("value", "current") or "current"
                if s_val not in raw_props_by_iri or not p_val or not o_val:
                    continue
                if p_val == RDF_TYPE and o_type == "uri":
                    type_cands[s_val].append((src_val, o_val))
                    continue
                if p_val in _SKIP_PREDICATES:
                    continue
                raw_props_by_iri[s_val].setdefault(p_val, []).append((o_val, src_val))
                if p_val not in pred_iris:
                    pred_iris.append(p_val)
                if o_type == "uri" and _is_valid_iri(o_val) and o_val not in ref_iris:
                    ref_iris.append(o_val)
            for iri in valid_iris:
                type_by_iri[iri] = _select_primary_type(type_cands[iri])
        except Exception:
            logger.warning("Failed batch property query for /api/canvas/nodes-properties", exc_info=True)

    forms_by_type: dict[str, NodeShapeForm | None] = {}
    if shapes_service is not None:
        for t_iri in set(type_by_iri.values()):
            if t_iri:
                try:
                    forms_by_type[t_iri] = await shapes_service.get_form_for_type(t_iri)
                except Exception:
                    forms_by_type[t_iri] = None

    resolved_labels: dict[str, str] = {}
    to_resolve = list(dict.fromkeys(pred_iris + ref_iris))
    if to_resolve and label_service is not None:
        try:
            resolved_labels = await label_service.resolve_batch(to_resolve)
        except Exception:
            resolved_labels = {}

    available_by_type: dict[str, list[dict[str, Any]]] = {}
    for t_iri, form in forms_by_type.items():
        if not form:
            continue
        entries_for_type: list[dict[str, Any]] = []
        for prop in form.properties:
            if prop.path in _SKIP_PREDICATES or _is_body_property(prop):
                continue
            entries_for_type.append({
                "path": prop.path,
                "label": _clean_predicate_label(prop.path, prop.name),
                "datatype": prop.datatype,
            })
        available_by_type[t_iri] = entries_for_type

    props_out: dict[str, list[NodePropertyEntry]] = {}
    for iri in valid_iris:
        t_iri = type_by_iri.get(iri)
        form = forms_by_type.get(t_iri) if t_iri else None
        prop_meta_by_path: dict[str, PropertyShape] = {}
        if form:
            for prop in form.properties:
                prop_meta_by_path[prop.path] = prop

        node_entries: list[NodePropertyEntry] = []
        for pred_path, val_tuples in raw_props_by_iri[iri].items():
            shape_prop = prop_meta_by_path.get(pred_path)
            p_label = (
                _clean_predicate_label(pred_path, shape_prop.name)
                if shape_prop
                else _clean_predicate_label(pred_path, resolved_labels.get(pred_path))
            )
            display_vals = [
                resolved_labels.get(v, v) if v in resolved_labels else v
                for v, _ in val_tuples
            ]
            joined_val = ", ".join(display_vals[:3])
            num_val: float | None = None
            if len(val_tuples) == 1:
                try:
                    num_val = float(val_tuples[0][0])
                except (TypeError, ValueError):
                    num_val = None
            src = "inferred" if all(s == "inferred" for _, s in val_tuples) else "current"
            node_entries.append(
                NodePropertyEntry(
                    path=pred_path,
                    label=p_label,
                    value=joined_val,
                    datatype=shape_prop.datatype if shape_prop else None,
                    numericValue=num_val,
                    source=src,
                )
            )
            if t_iri and t_iri not in available_by_type:
                available_by_type.setdefault(t_iri, [])
            if t_iri and not any(x["path"] == pred_path for x in available_by_type[t_iri]):
                available_by_type[t_iri].append({
                    "path": pred_path,
                    "label": p_label,
                    "datatype": shape_prop.datatype if shape_prop else None,
                })
        props_out[iri] = node_entries

    return NodesPropertiesResponse(
        propertiesByIri=props_out,
        availablePropertiesByType=available_by_type,
    )


@api_router.post("/{canvas_id}/evaluate-rules", response_model=EvaluateRulesResponse)
async def evaluate_canvas_rules(
    canvas_id: str,
    body: EvaluateRulesRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
    client: TriplestoreClient | None = Depends(get_optional_triplestore_client),
    prefix_registry: PrefixRegistry = Depends(get_canvas_prefix_registry),
):
    """Evaluate data-driven style rules & named lenses server-side for a canvas."""
    if body.document is not None:
        doc = body.document
    else:
        doc, _, _ = await service.load_document_with_meta(user.id, canvas_id, db)

    try:
        result = await evaluate_canvas_style_rules(
            doc,
            style_rules=body.styleRules,
            active_lens_names=body.activeLensNames,
            client=client,
            prefix_registry=prefix_registry,
            user_role=user.role,
        )
    except RuleValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return EvaluateRulesResponse(
        canvas_id=canvas_id,
        nodeStyles=result["nodeStyles"],
        edgeStyles=result["edgeStyles"],
        ruleResults=[RuleMatchSummary(**r) for r in result["ruleResults"]],
        legend=result["legend"],
    )


# ------------------------------------------------------------------
# Spatial Canvas v3.0-4 Formalize & Narrate (Pillars D & E / NG-4)
# (MUST be declared before wildcard /{canvas_id} routes!)
# ------------------------------------------------------------------


@api_router.post("/presets/discourse", response_model=DiscoursePresetResponse)
async def create_discourse_preset(
    body: DiscoursePresetRequest | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
    client: TriplestoreClient | None = Depends(get_optional_triplestore_client),
):
    """Create a one-click Discourse Synthesis Canvas preset session."""
    req = body or DiscoursePresetRequest()
    document = build_discourse_synthesis_document(req.focusQuestion)
    service.validate_document(document)
    session_id = await service.save_session_as(user.id, req.name.strip() or "Discourse Synthesis", document, db)
    await sync_canvas_to_rdf(client, session_id, req.name.strip() or "Discourse Synthesis", document, user_id=user.id)
    return DiscoursePresetResponse(
        session_id=session_id,
        name=req.name.strip() or "Discourse Synthesis",
        revision=1,
        document=document,
    )


@api_router.post("/{canvas_id}/structure-lens", response_model=StructureLensResponse)
async def analyze_structure_lens(
    canvas_id: str,
    body: StructureLensRequest | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
):
    """Detect spatial lists, stacks, and proximity clusters without writing RDF."""
    if body and body.document is not None:
        doc = body.document
    else:
        doc, _, _ = await service.load_document_with_meta(user.id, canvas_id, db)

    raw_candidates = detect_canvas_structures(doc)
    candidates = [StructureCandidate(**c) for c in raw_candidates]
    return StructureLensResponse(
        canvas_id=canvas_id,
        candidates=candidates,
        summary={
            "total": len(candidates),
            "stacks": sum(1 for c in candidates if c.kind in ("vertical_stack", "horizontal_stack", "spatial_list")),
            "clusters": sum(1 for c in candidates if c.kind == "proximity_cluster"),
        },
    )


@api_router.post("/{canvas_id}/structure-lens/accept", response_model=StructureAcceptResponse)
async def accept_structure_candidate(
    canvas_id: str,
    body: StructureAcceptRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
    client: TriplestoreClient | None = Depends(get_optional_triplestore_client),
    shapes_service: ShapesService | None = Depends(get_optional_shapes_service),
    event_store: EventStore | None = Depends(get_optional_event_store),
    validation_queue: Any = Depends(get_optional_validation_queue),
):
    """Accept a Structure Lens candidate: create frame, ordering, and/or atomic RDF edge batch."""
    if body.document is not None:
        doc = body.document
    else:
        doc, _, _ = await service.load_document_with_meta(user.id, canvas_id, db)

    nodes = doc.get("nodes") if isinstance(doc.get("nodes"), list) else []
    node_by_id = {str(n["id"]): n for n in nodes if isinstance(n, dict) and n.get("id")}
    ordered_ids = [nid for nid in body.nodeIds if nid in node_by_id]

    created_frame: dict[str, Any] | None = None
    if body.action in ("frame", "all") and body.bounds:
        created_frame = {
            "id": f"frame_{uuid.uuid4().hex[:8]}",
            "title": (body.frameTitle or "Structure Frame").strip()[:100],
            "mode": "group",
            "x": float(body.bounds.get("x", 0)),
            "y": float(body.bounds.get("y", 0)),
            "width": float(body.bounds.get("width", 360)),
            "height": float(body.bounds.get("height", 300)),
        }

    raw_commands: list[dict[str, Any]] = []
    created_edges: list[dict[str, Any]] = []
    if body.action in ("ordering", "edge.create", "all"):
        edge_specs = list(body.edges)
        if not edge_specs and len(ordered_ids) >= 2:
            default_pred = (body.predicate or "http://purl.org/dc/terms/references").strip()
            for idx in range(len(ordered_ids) - 1):
                edge_specs.append({
                    "source": ordered_ids[idx],
                    "target": ordered_ids[idx + 1],
                    "predicate": default_pred,
                })

        for idx, spec in enumerate(edge_specs):
            src = str(spec.get("source") or "")
            tgt = str(spec.get("target") or "")
            if src not in node_by_id or tgt not in node_by_id:
                continue
            src_node = node_by_id[src]
            tgt_node = node_by_id[tgt]
            pred = str(spec.get("predicate") or body.predicate or "http://purl.org/dc/terms/references").strip()
            both_rdf = not _is_ephemeral_node(src_node) and not _is_ephemeral_node(tgt_node)
            if both_rdf and _is_valid_iri(pred):
                src_iri = str(src_node.get("uri") or src)
                tgt_iri = str(tgt_node.get("uri") or tgt)
                raw_commands.append({
                    "command": "edge.create",
                    "params": {"source": src_iri, "target": tgt_iri, "predicate": pred},
                })
                created_edges.append({
                    "id": f"edge_{src}->{tgt}:{pred}",
                    "source": src,
                    "target": tgt,
                    "predicate": pred,
                    "label": _local_name(pred),
                    "edgeKind": "rdf-asserted",
                })
            else:
                created_edges.append({
                    "id": f"ann_{uuid.uuid4().hex[:8]}",
                    "source": src,
                    "target": tgt,
                    "predicate": None,
                    "label": str(spec.get("label") or "next"),
                    "edgeKind": "annotation",
                })

    event_iri_str: str | None = None
    if raw_commands:
        event_iri_str, _ = await _execute_canvas_command_batch(
            raw_commands=raw_commands,
            user=user,
            client=client,
            shapes_service=shapes_service,
            event_store=event_store,
            validation_queue=validation_queue,
        )

    return StructureAcceptResponse(
        canvas_id=canvas_id,
        action=body.action,
        frame=created_frame,
        ordering=ordered_ids if body.action in ("ordering", "all") else [],
        createdEdges=created_edges,
        event_iri=event_iri_str,
    )


@api_router.post("/{canvas_id}/batch-promote", response_model=BatchPromoteResponse)
async def batch_promote_nodes(
    canvas_id: str,
    body: BatchPromoteRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
    client: TriplestoreClient | None = Depends(get_optional_triplestore_client),
    shapes_service: ShapesService | None = Depends(get_optional_shapes_service),
    event_store: EventStore | None = Depends(get_optional_event_store),
    validation_queue: Any = Depends(get_optional_validation_queue),
):
    """Promote a multi-selection or frame's draft/shape contents in one atomic EventStore batch."""
    if body.document is not None:
        doc = body.document
    else:
        doc, _, _ = await service.load_document_with_meta(user.id, canvas_id, db)

    nodes = doc.get("nodes") if isinstance(doc.get("nodes"), list) else []
    edges = doc.get("edges") if isinstance(doc.get("edges"), list) else []
    frames = doc.get("frames") if isinstance(doc.get("frames"), list) else []
    from app.canvas.service import classify_frame_overlap

    target_nodes: list[dict[str, Any]] = []
    if body.nodeIds:
        wanted = set(body.nodeIds)
        for n in nodes:
            if isinstance(n, dict) and n.get("id") in wanted and _is_ephemeral_node(n):
                target_nodes.append(n)
    elif body.frameId:
        frame = next((f for f in frames if isinstance(f, dict) and f.get("id") == body.frameId), None)
        if not frame:
            raise HTTPException(status_code=404, detail="Frame not found")
        for n in nodes:
            if isinstance(n, dict) and _is_ephemeral_node(n) and classify_frame_overlap(n, frame) != "outside":
                target_nodes.append(n)
    else:
        raise HTTPException(status_code=400, detail="Provide nodeIds or frameId for batch-promote")

    if not target_nodes:
        return BatchPromoteResponse(canvas_id=canvas_id, count=0, promoted=[], upgradedEdges=0)

    raw_commands: list[dict[str, Any]] = []
    slot_to_node: dict[str, dict[str, Any]] = {}
    node_id_to_slot: dict[str, str] = {}

    for idx, n in enumerate(target_nodes):
        nid = str(n["id"])
        slot = f"batch_{idx}"
        slot_to_node[slot] = n
        node_id_to_slot[nid] = slot
        title = str(n.get("title") or "Untitled").strip() or "Untitled"
        props: dict[str, Any] = {"http://purl.org/dc/terms/title": title}
        for pk, pv in (body.defaultProperties or {}).items():
            if pk and pv is not None and str(pv).strip() != "":
                props[pk] = pv
        for ep in (n.get("extractedProperties") or []):
            if isinstance(ep, dict) and ep.get("path") and ep.get("value") is not None:
                props.setdefault(str(ep["path"]), str(ep["value"]))
        raw_commands.append({
            "command": "object.create",
            "slot": slot,
            "params": {"type": body.typeIri, "properties": props},
        })
        md = str(n.get("markdown") or "").strip()
        if md:
            raw_commands.append({
                "command": "body.set",
                "params": {"iri": f"@slot:{slot}", "body": md},
            })

    upgraded_edges_count = 0
    if body.upgradeEdges:
        node_by_id = {str(n["id"]): n for n in nodes if isinstance(n, dict) and n.get("id")}
        for e in edges:
            if not isinstance(e, dict):
                continue
            src = str(e.get("source") or "")
            tgt = str(e.get("target") or "")
            if src not in node_by_id or tgt not in node_by_id:
                continue
            src_ref = f"@slot:{node_id_to_slot[src]}" if src in node_id_to_slot else (str(node_by_id[src].get("uri") or "") if not _is_ephemeral_node(node_by_id[src]) else "")
            tgt_ref = f"@slot:{node_id_to_slot[tgt]}" if tgt in node_id_to_slot else (str(node_by_id[tgt].get("uri") or "") if not _is_ephemeral_node(node_by_id[tgt]) else "")
            if src_ref and tgt_ref and (src in node_id_to_slot or tgt in node_id_to_slot):
                pred = str(e.get("predicate") or "http://purl.org/dc/terms/references")
                if not _is_valid_iri(pred):
                    pred = "http://purl.org/dc/terms/references"
                raw_commands.append({
                    "command": "edge.create",
                    "params": {"source": src_ref, "target": tgt_ref, "predicate": pred},
                })
                upgraded_edges_count += 1

    event_iri_str, results = await _execute_canvas_command_batch(
        raw_commands=raw_commands,
        user=user,
        client=client,
        shapes_service=shapes_service,
        event_store=event_store,
        validation_queue=validation_queue,
    )

    promoted_entries: list[BatchPromoteResultEntry] = []
    create_results = [r for r in results if r["command"] == "object.create"]
    for idx, n in enumerate(target_nodes):
        minted_iri = create_results[idx]["iri"] if idx < len(create_results) else ""
        promoted_entries.append(
            BatchPromoteResultEntry(
                nodeId=str(n["id"]),
                iri=minted_iri,
                title=str(n.get("title") or "Untitled"),
                typeIri=body.typeIri,
            )
        )

    return BatchPromoteResponse(
        canvas_id=canvas_id,
        event_iri=event_iri_str,
        count=len(promoted_entries),
        promoted=promoted_entries,
        upgradedEdges=upgraded_edges_count,
    )


@api_router.post("/{canvas_id}/extract-property", response_model=ExtractPropertyResponse)
async def extract_property_chip(
    canvas_id: str,
    body: ExtractPropertyRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
):
    """Extract selected text from a draft card into a typed property chip without promoting the card."""
    doc, _, _ = await service.load_document_with_meta(user.id, canvas_id, db)
    nodes = doc.get("nodes") if isinstance(doc.get("nodes"), list) else []
    target_node = next((n for n in nodes if isinstance(n, dict) and n.get("id") == body.nodeId), None)

    prop_path = body.propertyPath.strip()
    prop_label = (body.propertyLabel or _local_name(prop_path) or prop_path).strip()
    val = (body.value if body.value is not None else body.selectedText).strip()
    datatype = (body.datatype or "xsd:string").strip()

    chip = ExtractedPropertyChip(
        path=prop_path,
        label=prop_label,
        value=val,
        datatype=datatype,
        extractedFromText=body.selectedText.strip(),
    )

    existing_chips: list[dict[str, Any]] = []
    if target_node is not None:
        raw_existing = target_node.get("extractedProperties")
        if isinstance(raw_existing, list):
            existing_chips = [c for c in raw_existing if isinstance(c, dict) and c.get("path") != prop_path]
        existing_chips.append(chip.model_dump())
        target_node["extractedProperties"] = existing_chips
        await service.save_document_with_meta(user.id, canvas_id, doc, db)
    else:
        existing_chips = [chip.model_dump()]

    return ExtractPropertyResponse(
        canvas_id=canvas_id,
        nodeId=body.nodeId,
        promoted=False,
        chip=chip,
        extractedProperties=[ExtractedPropertyChip(**c) for c in existing_chips],
    )


@api_router.get("/{canvas_id}/graph-diff", response_model=GraphDiffResponse)
async def get_canvas_graph_diff(
    canvas_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
    client: TriplestoreClient | None = Depends(get_optional_triplestore_client),
):
    """List everything the canvas implies that urn:sempkm:current does not yet hold."""
    doc, _, _ = await service.load_document_with_meta(user.id, canvas_id, db)
    diff = await compute_canvas_graph_diff(doc, client=client)
    return GraphDiffResponse(
        canvas_id=canvas_id,
        totalCount=diff["totalCount"],
        counts=diff["counts"],
        items=[GraphDiffItem(**item) for item in diff["items"]],
    )


@api_router.post("/{canvas_id}/graph-diff", response_model=GraphDiffResponse)
async def post_canvas_graph_diff(
    canvas_id: str,
    body: GraphDiffRequest | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
    client: TriplestoreClient | None = Depends(get_optional_triplestore_client),
):
    """Compute Assert-vs-Graph diff against an optional live document payload."""
    if body and body.document is not None:
        doc = body.document
    else:
        doc, _, _ = await service.load_document_with_meta(user.id, canvas_id, db)
    diff = await compute_canvas_graph_diff(doc, client=client)
    return GraphDiffResponse(
        canvas_id=canvas_id,
        totalCount=diff["totalCount"],
        counts=diff["counts"],
        items=[GraphDiffItem(**item) for item in diff["items"]],
    )


@api_router.post("/{canvas_id}/graph-diff/commit", response_model=GraphDiffCommitResponse)
async def commit_canvas_graph_diff(
    canvas_id: str,
    body: GraphDiffCommitRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
    client: TriplestoreClient | None = Depends(get_optional_triplestore_client),
    shapes_service: ShapesService | None = Depends(get_optional_shapes_service),
    event_store: EventStore | None = Depends(get_optional_event_store),
    validation_queue: Any = Depends(get_optional_validation_queue),
):
    """Selectively commit Assert-vs-Graph diff items in one atomic EventStore batch."""
    if body.document is not None:
        doc = body.document
    else:
        doc, _, _ = await service.load_document_with_meta(user.id, canvas_id, db)

    diff = await compute_canvas_graph_diff(doc, client=client)
    wanted = set(body.itemIds) if body.itemIds else {i["id"] for i in diff["items"]}
    selected_items = [i for i in diff["items"] if i["id"] in wanted]
    if not selected_items:
        return GraphDiffCommitResponse(canvas_id=canvas_id, committedCount=0)

    nodes = doc.get("nodes") if isinstance(doc.get("nodes"), list) else []
    node_by_id = {str(n["id"]): n for n in nodes if isinstance(n, dict) and n.get("id")}

    raw_commands: list[dict[str, Any]] = []
    promoted_meta: list[tuple[str, str, str]] = []
    upgraded_edge_ids: list[str] = []
    asserted_members: list[dict[str, Any]] = []
    slot_by_node_id: dict[str, str] = {}

    for idx, item in enumerate(selected_items):
        if item["diffKind"] == "unpromoted_node" and item.get("nodeId") in node_by_id:
            nid = item["nodeId"]
            n = node_by_id[nid]
            slot = f"diff_{idx}"
            slot_by_node_id[nid] = slot
            t_iri = item.get("suggestedTypeIri") or body.defaultTypeIri
            title = str(n.get("title") or "Untitled").strip() or "Untitled"
            props = {"http://purl.org/dc/terms/title": title}
            for ep in (n.get("extractedProperties") or []):
                if isinstance(ep, dict) and ep.get("path") and ep.get("value") is not None:
                    props.setdefault(str(ep["path"]), str(ep["value"]))
            raw_commands.append({
                "command": "object.create",
                "slot": slot,
                "params": {"type": t_iri, "properties": props},
            })
            md = str(n.get("markdown") or "").strip()
            if md:
                raw_commands.append({
                    "command": "body.set",
                    "params": {"iri": f"@slot:{slot}", "body": md},
                })
            promoted_meta.append((nid, title, t_iri))
        elif item["diffKind"] == "untyped_edge" and item.get("source") and item.get("target"):
            pred = item.get("suggestedPredicate") or body.defaultPredicate
            raw_commands.append({
                "command": "edge.create",
                "params": {"source": item["source"], "target": item["target"], "predicate": pred},
            })
            if item.get("edgeId"):
                upgraded_edge_ids.append(item["edgeId"])
        elif item["diffKind"] == "tentative_frame_assertion" and item.get("nodeId") in node_by_id:
            nid = item["nodeId"]
            n = node_by_id[nid]
            prop_path = item.get("propertyPath")
            prop_val = item.get("propertyValue")
            if prop_path:
                target_iri = f"@slot:{slot_by_node_id[nid]}" if nid in slot_by_node_id else (str(n.get("uri") or nid) if not _is_ephemeral_node(n) else "")
                if target_iri:
                    raw_commands.append({
                        "command": "object.patch",
                        "params": {"iri": target_iri, "properties": {prop_path: prop_val}},
                    })
                    asserted_members.append({
                        "nodeId": nid,
                        "frameId": item.get("frameId"),
                        "property": prop_path,
                        "value": prop_val,
                    })

    event_iri_str, results = await _execute_canvas_command_batch(
        raw_commands=raw_commands,
        user=user,
        client=client,
        shapes_service=shapes_service,
        event_store=event_store,
        validation_queue=validation_queue,
    )
    create_results = [r for r in results if r["command"] == "object.create"]
    promoted_out: list[BatchPromoteResultEntry] = []
    for idx, (nid, title, t_iri) in enumerate(promoted_meta):
        minted = create_results[idx]["iri"] if idx < len(create_results) else ""
        promoted_out.append(BatchPromoteResultEntry(nodeId=nid, iri=minted, title=title, typeIri=t_iri))

    return GraphDiffCommitResponse(
        canvas_id=canvas_id,
        committedCount=len(selected_items),
        event_iri=event_iri_str,
        promoted=promoted_out,
        upgradedEdgeIds=upgraded_edge_ids,
        assertedMembers=asserted_members,
    )


@api_router.post("/{canvas_id}/patterns/detect", response_model=PatternDetectResponse)
async def detect_canvas_patterns(
    canvas_id: str,
    body: PatternDetectRequest | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
):
    """Detect recurring subgraph motifs on a canvas for Stamp Recurring Pattern."""
    if body and body.document is not None:
        doc = body.document
    else:
        doc, _, _ = await service.load_document_with_meta(user.id, canvas_id, db)
    patterns = detect_recurring_patterns(doc)
    return PatternDetectResponse(canvas_id=canvas_id, patterns=patterns)


@api_router.get("/{canvas_id}/trails", response_model=TrailListResponse)
async def list_canvas_trails(
    canvas_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
):
    """List ordered Narrative Trails persisted on *canvas_id*."""
    doc, _, _ = await service.load_document_with_meta(user.id, canvas_id, db)
    trails = doc.get("trails") if isinstance(doc.get("trails"), list) else []
    return TrailListResponse(canvas_id=canvas_id, trails=trails)


@api_router.post("/{canvas_id}/trails", response_model=TrailMutationResponse)
async def create_canvas_trail(
    canvas_id: str,
    body: TrailCreateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
    client: TriplestoreClient | None = Depends(get_optional_triplestore_client),
):
    """Create a named Narrative Trail and sync it to urn:sempkm:vocab:Trail in RDF."""
    doc, _, _ = await service.load_document_with_meta(user.id, canvas_id, db)
    trails = list(doc.get("trails") or []) if isinstance(doc.get("trails"), list) else []
    now_iso = datetime.now(tz=timezone.utc).isoformat()
    trail_id = (body.id or f"trail_{uuid.uuid4().hex[:8]}").strip()
    trail_obj = {
        "id": trail_id,
        "title": body.title.strip(),
        "description": body.description.strip(),
        "stops": [s.model_dump() for s in body.stops],
        "createdAt": now_iso,
        "updatedAt": now_iso,
        "rdfIri": trail_resource_iri(canvas_id, trail_id, user_id=user.id),
    }
    trails = [t for t in trails if not (isinstance(t, dict) and t.get("id") == trail_id)]
    trails.append(trail_obj)
    doc["trails"] = trails
    _, revision = await service.save_document_with_meta(user.id, canvas_id, doc, db)
    rdf_ok = await sync_trails_to_rdf(client, canvas_id, doc, user_id=user.id)
    return TrailMutationResponse(
        canvas_id=canvas_id,
        trail=trail_obj,
        trails=trails,
        revision=revision,
        rdfSynced=rdf_ok,
    )


@api_router.patch("/{canvas_id}/trails/{trail_id}", response_model=TrailMutationResponse)
async def update_canvas_trail(
    canvas_id: str,
    trail_id: str,
    body: TrailUpdateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
    client: TriplestoreClient | None = Depends(get_optional_triplestore_client),
):
    """Update a named Narrative Trail and re-sync RDF."""
    doc, _, _ = await service.load_document_with_meta(user.id, canvas_id, db)
    trails = list(doc.get("trails") or []) if isinstance(doc.get("trails"), list) else []
    target = next((t for t in trails if isinstance(t, dict) and t.get("id") == trail_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail="Trail not found")
    if body.title is not None:
        target["title"] = body.title.strip()
    if body.description is not None:
        target["description"] = body.description.strip()
    if body.stops is not None:
        target["stops"] = [s.model_dump() for s in body.stops]
    target["updatedAt"] = datetime.now(tz=timezone.utc).isoformat()
    target["rdfIri"] = trail_resource_iri(canvas_id, trail_id, user_id=user.id)
    doc["trails"] = trails
    _, revision = await service.save_document_with_meta(user.id, canvas_id, doc, db)
    rdf_ok = await sync_trails_to_rdf(client, canvas_id, doc, user_id=user.id)
    return TrailMutationResponse(
        canvas_id=canvas_id,
        trail=target,
        trails=trails,
        revision=revision,
        rdfSynced=rdf_ok,
    )


@api_router.delete("/{canvas_id}/trails/{trail_id}", response_model=TrailMutationResponse)
async def delete_canvas_trail(
    canvas_id: str,
    trail_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
    client: TriplestoreClient | None = Depends(get_optional_triplestore_client),
):
    """Delete a named Narrative Trail and clean up its RDF triples."""
    doc, _, _ = await service.load_document_with_meta(user.id, canvas_id, db)
    trails = list(doc.get("trails") or []) if isinstance(doc.get("trails"), list) else []
    next_trails = [t for t in trails if not (isinstance(t, dict) and t.get("id") == trail_id)]
    if len(next_trails) == len(trails):
        raise HTTPException(status_code=404, detail="Trail not found")
    doc["trails"] = next_trails
    _, revision = await service.save_document_with_meta(user.id, canvas_id, doc, db)
    rdf_ok = await sync_trails_to_rdf(client, canvas_id, doc, user_id=user.id)
    return TrailMutationResponse(
        canvas_id=canvas_id,
        trail=None,
        trails=next_trails,
        revision=revision,
        rdfSynced=rdf_ok,
    )


@api_router.post("/{canvas_id}/linearize", response_model=LinearizeResponse)
async def linearize_canvas(
    canvas_id: str,
    body: LinearizeRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
    client: TriplestoreClient | None = Depends(get_optional_triplestore_client),
    shapes_service: ShapesService | None = Depends(get_optional_shapes_service),
    event_store: EventStore | None = Depends(get_optional_event_store),
    validation_queue: Any = Depends(get_optional_validation_queue),
):
    """Export a Trail, Frame, or selected tree to structured Markdown with [[wikilink]] / IRI refs."""
    if body.document is not None:
        doc = body.document
    else:
        doc, _, _ = await service.load_document_with_meta(user.id, canvas_id, db)

    result = linearize_canvas_to_markdown(
        doc,
        source_type=body.sourceType,
        trail_id=body.trailId,
        frame_id=body.frameId,
        node_ids=body.nodeIds,
        title=body.title,
    )

    saved_note_iri: str | None = None
    event_iri_str: str | None = None
    if body.saveAsDraftNote:
        raw_commands = [
            {
                "command": "object.create",
                "slot": "lin_note",
                "params": {
                    "type": body.noteTypeIri,
                    "properties": {"http://purl.org/dc/terms/title": result["title"]},
                },
            },
            {
                "command": "body.set",
                "params": {"iri": "@slot:lin_note", "body": result["markdown"]},
            },
        ]
        event_iri_str, cmd_results = await _execute_canvas_command_batch(
            raw_commands=raw_commands,
            user=user,
            client=client,
            shapes_service=shapes_service,
            event_store=event_store,
            validation_queue=validation_queue,
        )
        if cmd_results:
            saved_note_iri = cmd_results[0]["iri"]

    return LinearizeResponse(
        canvas_id=canvas_id,
        title=result["title"],
        markdown=result["markdown"],
        itemCount=result["itemCount"],
        backReferences=result["backReferences"],
        savedNoteIri=saved_note_iri,
        event_iri=event_iri_str,
    )


@api_router.post("/{canvas_id}/outline-to-tree", response_model=OutlineToTreeResponse)
async def outline_to_tree(
    canvas_id: str,
    body: OutlineToTreeRequest,
    user: User = Depends(get_current_user),
):
    """Convert an indented Markdown outline into a hierarchical tree of draft cards and annotation arrows."""
    parsed = parse_outline_to_tree(
        body.markdown,
        origin_x=body.originX,
        origin_y=body.originY,
        edge_kind=body.edgeKind,
    )
    return OutlineToTreeResponse(
        canvas_id=canvas_id,
        nodes=parsed["nodes"],
        edges=parsed["edges"],
        rootIds=parsed["rootIds"],
    )


@api_router.get("/{canvas_id}/snapshots", response_model=SnapshotListResponse)
async def list_canvas_snapshots(
    canvas_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
):
    """List named immutable snapshots for *canvas_id*."""
    snaps = await service.list_snapshots(user.id, canvas_id, db)
    return SnapshotListResponse(
        canvas_id=canvas_id,
        snapshots=[SnapshotSummary(**s) for s in snaps],
    )


@api_router.post("/{canvas_id}/snapshots", response_model=SnapshotCreateResponse)
async def create_canvas_snapshot(
    canvas_id: str,
    body: SnapshotCreateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
):
    """Capture a named immutable snapshot for *canvas_id*."""
    stored_doc, _, revision = await service.load_document_with_meta(user.id, canvas_id, db)
    doc = body.document if body.document is not None else stored_doc
    summary = await service.create_snapshot(
        user.id,
        canvas_id,
        body.name,
        doc,
        db,
        revision=revision,
    )
    return SnapshotCreateResponse(canvas_id=canvas_id, snapshot=SnapshotSummary(**summary))


@api_router.get("/{canvas_id}/snapshots/{snap_id}/restore", response_model=SnapshotRestoreResponse)
async def inspect_snapshot_for_restore(
    canvas_id: str,
    snap_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
):
    """Inspect a named snapshot's immutable document payload before restoring."""
    snap = await service.get_snapshot(user.id, canvas_id, snap_id, db)
    if snap is None:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    summary = SnapshotSummary(
        id=str(snap["id"]),
        name=str(snap["name"]),
        created_at=str(snap["created_at"]),
        revision=int(snap.get("revision") or 0),
        node_count=int(snap.get("node_count") or 0),
        edge_count=int(snap.get("edge_count") or 0),
    )
    return SnapshotRestoreResponse(
        canvas_id=canvas_id,
        snapshot=summary,
        document=snap.get("document") or {},
    )


@api_router.post("/{canvas_id}/snapshots/{snap_id}/restore", response_model=SnapshotRestoreResponse)
async def restore_canvas_snapshot(
    canvas_id: str,
    snap_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
    client: TriplestoreClient | None = Depends(get_optional_triplestore_client),
):
    """Restore *snap_id* as active canvas document, returning previous_document for single-step undo."""
    restored = await service.restore_snapshot(user.id, canvas_id, snap_id, db)
    if restored is None:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    summary, restored_doc, prev_doc, new_rev = restored
    entry = await service.get_session_entry(user.id, canvas_id, db)
    canvas_name = (
        entry.get("name")
        if entry and entry.get("name")
        else ("My Canvas" if canvas_id == "default" else canvas_id)
    )
    await sync_canvas_to_rdf(client, canvas_id, canvas_name, restored_doc, user_id=user.id)
    return SnapshotRestoreResponse(
        canvas_id=canvas_id,
        snapshot=SnapshotSummary(**summary),
        document=restored_doc,
        previous_document=prev_doc,
        revision=new_rev,
    )


@api_router.get("/{canvas_id}/since-last-visit", response_model=SinceLastVisitResponse)
async def get_since_last_visit_diff(
    canvas_id: str,
    baseline_snapshot_id: str | None = Query(None, description="Optional snapshot ID baseline"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
):
    """Compute Since-Last-Visit highlight diff (added, moved, promoted cards)."""
    doc, _, _ = await service.load_document_with_meta(user.id, canvas_id, db)
    diff = await service.compute_since_last_visit(
        user.id,
        canvas_id,
        doc,
        db,
        baseline_snapshot_id=baseline_snapshot_id,
    )
    return SinceLastVisitResponse(canvas_id=canvas_id, **diff)


@api_router.post("/{canvas_id}/visit")
async def record_canvas_visit(
    canvas_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
):
    """Record current canvas state as the baseline for future Since-Last-Visit diffs."""
    doc, _, _ = await service.load_document_with_meta(user.id, canvas_id, db)
    visited_at = await service.record_visit(user.id, canvas_id, doc, db)
    return {"canvas_id": canvas_id, "visitedAt": visited_at}


async def _render_canvas_embed_response(
    *,
    request: Request,
    canvas_id: str,
    node: str | None,
    frame: str | None,
    trail: str | None,
    interactive: bool,
    user: User,
    db: AsyncSession,
    service: CanvasService,
) -> HTMLResponse:
    document, _, _ = await service.load_document_with_meta(user.id, canvas_id, db)
    entry = await service.get_session_entry(user.id, canvas_id, db)
    canvas_title = (
        entry.get("name")
        if entry and entry.get("name")
        else ("Spatial Canvas" if canvas_id == "default" else canvas_id)
    )
    templates = request.app.state.templates
    return templates.TemplateResponse(
        request,
        "browser/canvas_embed.html",
        {
            "request": request,
            "user": user,
            "canvas_id": canvas_id,
            "canvas_title": canvas_title,
            "canvas_document": document,
            "focus_node": node or "",
            "focus_frame": frame or "",
            "focus_trail": trail or "",
            "interactive": interactive,
        },
    )


@api_router.get("/{canvas_id}/embed", response_class=HTMLResponse)
async def get_canvas_embed(
    request: Request,
    canvas_id: str,
    node: str | None = Query(None, description="Optional node ID to focus and highlight"),
    frame: str | None = Query(None, description="Optional frame ID to focus and highlight"),
    trail: str | None = Query(None, description="Optional trail ID to start"),
    interactive: bool = Query(False, description="Allow interactive pan/zoom/trail controls"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
):
    """Render strict-CSP canvas embed HTML for dashboards or object pages."""
    return await _render_canvas_embed_response(
        request=request,
        canvas_id=canvas_id,
        node=node,
        frame=frame,
        trail=trail,
        interactive=interactive,
        user=user,
        db=db,
        service=service,
    )


@browser_router.get("/{canvas_id}/embed", response_class=HTMLResponse)
async def get_browser_canvas_embed(
    request: Request,
    canvas_id: str,
    node: str | None = Query(None, description="Optional node ID to focus and highlight"),
    frame: str | None = Query(None, description="Optional frame ID to focus and highlight"),
    trail: str | None = Query(None, description="Optional trail ID to start"),
    interactive: bool = Query(False, description="Allow interactive pan/zoom/trail controls"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
):
    """Same-origin iframeable canvas embed route under /browser/canvas/{id}/embed."""
    return await _render_canvas_embed_response(
        request=request,
        canvas_id=canvas_id,
        node=node,
        frame=frame,
        trail=trail,
        interactive=interactive,
        user=user,
        db=db,
        service=service,
    )


# ------------------------------------------------------------------
# Spatial Canvas v3.0-5 Pillar F & NG-5 Later endpoints
# (Static /source-excerpts MUST precede wildcard /{canvas_id}!)
# ------------------------------------------------------------------

_OA_NS = "http://www.w3.org/ns/oa#"
_RES_NS = "urn:sempkm:model:research:"


@api_router.get("/source-excerpts", response_model=SourceExcerptsResponse)
async def get_canvas_source_excerpts(
    q: str | None = Query(None, description="Optional text filter on quote, title, comment, or source URI"),
    source_uri: str | None = Query(None, description="Optional source URI filter"),
    limit: int = Query(50, ge=1, le=200),
    user: User = Depends(get_current_user),
    client: TriplestoreClient | None = Depends(get_optional_triplestore_client),
):
    """Query Web/PDF oa:Annotation highlights from urn:sempkm:current for canvas placement."""
    if client is None:
        return SourceExcerptsResponse(excerpts=[], total=0)

    sparql = f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX dcterms: <http://purl.org/dc/terms/>
PREFIX oa: <{_OA_NS}>
PREFIX res: <{_RES_NS}>
PREFIX sempkm: <urn:sempkm:>
PREFIX bpkm: <urn:sempkm:model:basic-pkm:>

SELECT ?ann ?title ?bodyValue ?targetUri ?docUri ?hasSource ?created ?exact ?prefix ?suffix ?pageNum ?tag ?resource
WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    ?ann a oa:Annotation .
    OPTIONAL {{ ?ann dcterms:title ?title . }}
    OPTIONAL {{ ?ann oa:bodyValue ?bodyValue . }}
    OPTIONAL {{ ?ann res:targetUri ?targetUri . }}
    OPTIONAL {{ ?ann sempkm:docUri ?docUri . }}
    OPTIONAL {{ ?ann dcterms:created ?created . }}
    OPTIONAL {{ ?ann bpkm:tags ?tag . }}
    OPTIONAL {{ ?ann res:annotatedResource ?resource . }}
    OPTIONAL {{
      ?ann oa:hasTarget ?targetRes .
      OPTIONAL {{ ?targetRes oa:hasSource ?hasSource . }}
      OPTIONAL {{ ?targetRes sempkm:pageNumber ?pageNum . }}
      OPTIONAL {{ ?targetRes oa:page ?pageNum . }}
      OPTIONAL {{
        ?targetRes oa:hasSelector ?qSel .
        ?qSel a oa:TextQuoteSelector ;
              oa:exact ?exact .
        OPTIONAL {{ ?qSel oa:prefix ?prefix . }}
        OPTIONAL {{ ?qSel oa:suffix ?suffix . }}
      }}
    }}
  }}
}}
ORDER BY DESC(?created) ?ann
LIMIT {int(limit) * 4}"""

    bindings: list[dict[str, Any]] = []
    try:
        res = await client.query(sparql)
        bindings = res.get("results", {}).get("bindings", [])
    except Exception:
        logger.warning("canvas.source_excerpts.query_failed", exc_info=True)
        return SourceExcerptsResponse(excerpts=[], total=0)

    by_iri: dict[str, dict[str, Any]] = {}
    for b in bindings:
        ann_iri = b.get("ann", {}).get("value", "")
        if not ann_iri:
            continue
        item = by_iri.get(ann_iri)
        if item is None:
            raw_source = (
                b.get("targetUri", {}).get("value", "")
                or b.get("docUri", {}).get("value", "")
                or b.get("hasSource", {}).get("value", "")
                or ""
            )
            raw_page = b.get("pageNum", {}).get("value")
            page_num: int | None = None
            if raw_page is not None and str(raw_page).strip().isdigit():
                page_num = int(str(raw_page).strip())
            exact_text = b.get("exact", {}).get("value", "")
            raw_title = b.get("title", {}).get("value", "")
            derived_title = raw_title or (exact_text[:72] if exact_text else humanize_iri(ann_iri))
            item = {
                "annotationIri": ann_iri,
                "title": derived_title,
                "comment": b.get("bodyValue", {}).get("value", ""),
                "sourceUri": raw_source,
                "selectorExact": exact_text,
                "selectorPrefix": b.get("prefix", {}).get("value", ""),
                "selectorSuffix": b.get("suffix", {}).get("value", ""),
                "pageNumber": page_num,
                "created": b.get("created", {}).get("value", ""),
                "tags": [],
                "linkedResources": [],
            }
            by_iri[ann_iri] = item

        tag = b.get("tag", {}).get("value", "")
        if tag and tag not in item["tags"]:
            item["tags"].append(tag)
        res_lnk = b.get("resource", {}).get("value", "")
        if res_lnk and res_lnk not in item["linkedResources"]:
            item["linkedResources"].append(res_lnk)
        if not item["sourceUri"] and res_lnk:
            item["sourceUri"] = res_lnk

    items = list(by_iri.values())
    if source_uri and source_uri.strip():
        src_filter = source_uri.strip().lower()
        items = [
            it for it in items
            if src_filter in (it["sourceUri"] or "").lower()
            or any(src_filter in lr.lower() for lr in it["linkedResources"])
        ]
    if q and q.strip():
        ql = q.strip().lower()
        items = [
            it for it in items
            if ql in (it["title"] or "").lower()
            or ql in (it["comment"] or "").lower()
            or ql in (it["selectorExact"] or "").lower()
            or ql in (it["sourceUri"] or "").lower()
        ]

    sliced = items[:limit]
    return SourceExcerptsResponse(
        excerpts=[SourceExcerptItem(**it) for it in sliced],
        total=len(sliced),
    )


@api_router.post("/{canvas_id}/narrow-to-section", response_model=NarrowToSectionResponse)
async def narrow_canvas_card_to_section(
    canvas_id: str,
    body: NarrowToSectionRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
    client: TriplestoreClient | None = Depends(get_optional_triplestore_client),
):
    """Extract a single Markdown heading section from an object/node into a focused section card."""
    doc = body.document
    if doc is None:
        doc, _, _ = await service.load_document_with_meta(user.id, canvas_id, db)

    nodes = doc.get("nodes") if isinstance(doc, dict) and isinstance(doc.get("nodes"), list) else []
    source_node = None
    if body.nodeId:
        source_node = next((n for n in nodes if isinstance(n, dict) and n.get("id") == body.nodeId), None)

    markdown_text = (body.markdown or "").strip()
    source_uri = (body.sourceUri or (source_node.get("uri") if source_node else "") or (source_node.get("id") if source_node else "") or "").strip()
    source_title = str((source_node.get("title") if source_node else "") or source_uri or "Source").strip()

    if not markdown_text and source_node is not None:
        markdown_text = str(source_node.get("markdown") or "").strip()

    if not markdown_text and source_uri and _is_valid_iri(source_uri) and client is not None:
        try:
            iri_ref = safe_iri(source_uri)
            body_sparql = f"""
            SELECT ?body WHERE {{
              GRAPH <{CURRENT_GRAPH}> {{
                {iri_ref} ?p ?body .
                FILTER(STRENDS(STR(?p), ":body") || STR(?p) = "urn:sempkm:body")
              }}
            }} LIMIT 1
            """
            res = await client.query(body_sparql)
            bindings = res.get("results", {}).get("bindings", [])
            if bindings:
                markdown_text = bindings[0].get("body", {}).get("value", "") or ""
        except Exception:
            logger.warning("canvas.narrow_to_section.body_lookup_failed", exc_info=True)

    if not markdown_text:
        raise HTTPException(status_code=404, detail="No Markdown body available to extract section from")

    extracted = extract_markdown_section(markdown_text, body.heading)
    if not extracted["found"]:
        raise HTTPException(
            status_code=404,
            detail=f"Heading '{body.heading}' not found",
        )

    sec_heading = extracted["heading"]
    base_x = body.originX if body.originX is not None else (
        float(source_node.get("x") or 120) + float(source_node.get("width") or 260) + 72
        if source_node
        else 144.0
    )
    base_y = body.originY if body.originY is not None else (
        float(source_node.get("y") or 120) if source_node else 144.0
    )

    new_id = f"sec_{uuid.uuid4().hex[:8]}"
    first_content = next(
        (ln.strip() for ln in extracted["body"].splitlines()[1:] if ln.strip()),
        sec_heading,
    )
    section_node: dict[str, Any] = {
        "id": new_id,
        "title": f"{source_title} § {sec_heading}"[:120],
        "uri": "",
        "x": _snap24(base_x),
        "y": _snap24(base_y),
        "width": 260,
        "height": 160,
        "markdown": extracted["body"],
        "collapsed": False,
        "storage": "ephemeral",
        "nodeType": "draft",
        "sectionHeading": sec_heading,
        "provenance": "narrow-to-section",
        "sourcePointer": {
            "sourceUri": source_uri,
            "selectorExact": first_content[:240],
        },
    }

    section_edge: dict[str, Any] | None = None
    source_edge_id = str((source_node.get("id") if source_node else None) or body.nodeId or "").strip()
    if source_edge_id:
        section_edge = {
            "id": f"sec_e_{source_edge_id}->{new_id}",
            "source": source_edge_id,
            "target": new_id,
            "label": f"§ {sec_heading[:28]}",
            "predicate": None,
            "edgeKind": "annotation",
        }

    return NarrowToSectionResponse(
        canvas_id=canvas_id,
        sectionHeading=sec_heading,
        node=section_node,
        edge=section_edge,
        availableHeadings=extracted["availableHeadings"],
    )


@api_router.post("/{canvas_id}/lens-frames/run", response_model=LensFrameRunResponse)
async def run_canvas_lens_frame(
    canvas_id: str,
    body: LensFrameRunRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
    client: TriplestoreClient | None = Depends(get_optional_triplestore_client),
):
    """Run a narrow AI Lens Frame ('extract_claims' or 'find_counter_evidence') with optional commit-then-reveal."""
    doc = body.document
    if doc is None:
        doc, _, _ = await service.load_document_with_meta(user.id, canvas_id, db)

    graph_counter_items: list[dict[str, Any]] = []
    if body.lensKind == "find_counter_evidence" and client is not None:
        try:
            counter_q = f"""PREFIX dcterms: <http://purl.org/dc/terms/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT DISTINCT ?s ?lbl WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    {{ ?s <urn:sempkm:vocab:opposes> ?other . }}
    UNION
    {{ ?s a <urn:sempkm:vocab:Evidence> . }}
    OPTIONAL {{ ?s dcterms:title ?lbl . }}
    OPTIONAL {{ ?s rdfs:label ?lbl . }}
    FILTER(isIRI(?s))
  }}
}} LIMIT 3"""
            q_res = await client.query(counter_q)
            for row in q_res.get("results", {}).get("bindings", []):
                s_iri = row.get("s", {}).get("value", "")
                if s_iri:
                    graph_counter_items.append({
                        "iri": s_iri,
                        "title": row.get("lbl", {}).get("value", "") or humanize_iri(s_iri),
                    })
        except Exception:
            logger.warning("canvas.lens_frames.counter_query_failed", exc_info=True)

    result = run_lens_frame(
        doc,
        frame_id=body.frameId,
        lens_kind=body.lensKind,
        node_ids=body.nodeIds or None,
        commit_then_reveal=body.commit_then_reveal,
        user_edges=body.userEdges or None,
        graph_counter_items=graph_counter_items,
    )
    return LensFrameRunResponse(canvas_id=canvas_id, **result)


@api_router.get("/{canvas_id}/nudges", response_model=CanvasNudgesResponse)
async def get_canvas_nudges(
    canvas_id: str,
    dismissed: str | None = Query(None, description="Comma-separated dismissed nudge IDs"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
):
    """Return dismissible graph-grounded provocateur nudges for the current board."""
    doc, _, _ = await service.load_document_with_meta(user.id, canvas_id, db)
    extra_dismissed = {
        part.strip()
        for part in (dismissed or "").split(",")
        if part.strip()
    }
    res = compute_canvas_nudges(doc, dismissed_ids=extra_dismissed)
    return CanvasNudgesResponse(
        canvas_id=canvas_id,
        nudges=[CanvasNudgeItem(**n) for n in res["nudges"]],
        dismissedCount=res["dismissedCount"],
    )


@api_router.post("/{canvas_id}/generate-diagram", response_model=GenerateDiagramResponse)
async def generate_canvas_diagram(
    canvas_id: str,
    body: GenerateDiagramRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
    client: TriplestoreClient | None = Depends(get_optional_triplestore_client),
    shapes_service: ShapesService | None = Depends(get_optional_shapes_service),
    label_service: LabelService | None = Depends(get_optional_label_service),
    icon_service: IconService = Depends(get_canvas_icon_service),
):
    """Generate a Transitive Tree, SHACL Class Diagram, or ExcaliBrain Compass Layout."""
    if body.mode == "transitive_tree":
        if not body.rootIri or not body.predicateIri:
            raise HTTPException(
                status_code=400,
                detail="rootIri and predicateIri are required for transitive_tree mode",
            )
        try:
            root_ref = safe_iri(body.rootIri)
            pred_ref = safe_iri(body.predicateIri)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid IRI: {exc}") from exc

        clean_root = body.rootIri.strip()
        clean_pred = body.predicateIri.strip()
        edge_pairs: list[tuple[str, str]] = []
        all_iris: set[str] = {clean_root}

        if client is not None:
            frontier: list[str] = [clean_root]
            visited: set[str] = {clean_root}
            for _ in range(body.depth):
                if not frontier:
                    break
                try:
                    values_clause = " ".join(str(safe_iri(iri)) for iri in frontier[:40])
                except ValueError:
                    break
                sparql = f"""
                SELECT DISTINCT ?src ?tgt WHERE {{
                  GRAPH <{CURRENT_GRAPH}> {{
                    VALUES ?src {{ {values_clause} }}
                    ?src {pred_ref} ?tgt .
                    FILTER(isIRI(?tgt))
                  }}
                }} LIMIT 200
                """
                next_frontier: list[str] = []
                try:
                    q_res = await client.query(sparql)
                    for row in q_res.get("results", {}).get("bindings", []):
                        s_val = row.get("src", {}).get("value", "")
                        t_val = row.get("tgt", {}).get("value", "")
                        if _is_valid_iri(s_val) and _is_valid_iri(t_val):
                            edge_pairs.append((s_val, t_val))
                            all_iris.add(s_val)
                            all_iris.add(t_val)
                            if t_val not in visited:
                                visited.add(t_val)
                                next_frontier.append(t_val)
                except Exception:
                    logger.warning("canvas.generate_diagram.transitive_query_failed", exc_info=True)
                    break
                frontier = next_frontier

        labels_map: dict[str, str] = {}
        if label_service is not None:
            try:
                labels_map = await label_service.resolve_batch(list(all_iris) + [clean_pred])
            except Exception:
                labels_map = {}

        diagram = build_transitive_tree_diagram(
            clean_root,
            clean_pred,
            edge_pairs,
            labels_map,
            predicate_label=labels_map.get(clean_pred, ""),
            origin_x=body.originX,
            origin_y=body.originY,
        )

        # Enrich generated RDF nodes with type metadata if available
        if client is not None and diagram["nodes"]:
            try:
                iri_list = [n["uri"] for n in diagram["nodes"] if _is_valid_iri(n.get("uri", ""))]
                type_cands = await _fetch_types_for_iris(client, iri_list) if iri_list else {}
                type_iris = list({
                    t for cands in type_cands.values()
                    for t in [_select_primary_type(cands)] if t
                })
                t_labels = await label_service.resolve_batch(type_iris) if (type_iris and label_service is not None) else {}
                for node in diagram["nodes"]:
                    t_iri = _select_primary_type(type_cands.get(node["uri"], []))
                    if t_iri:
                        enriched = enrich_node_with_type_meta({"type": t_iri}, t_labels, icon_service)
                        node["typeIri"] = enriched["typeIri"]
                        node["typeLabel"] = enriched["typeLabel"]
                        node["typeIcon"] = enriched["typeIcon"]
                        node["typeColor"] = enriched["typeColor"]
            except Exception:
                logger.warning("canvas.generate_diagram.enrich_failed", exc_info=True)

        return GenerateDiagramResponse(canvas_id=canvas_id, mode=body.mode, **diagram)

    if body.mode == "shacl_class_diagram":
        forms: list[NodeShapeForm] = []
        if shapes_service is not None:
            try:
                forms = await shapes_service.get_node_shapes()
            except Exception:
                logger.warning("canvas.generate_diagram.shapes_failed", exc_info=True)
                forms = []

        class_iris = [
            f.target_class for f in forms if getattr(f, "target_class", None)
        ]
        labels_map = {}
        if class_iris and label_service is not None:
            try:
                labels_map = await label_service.resolve_batch(class_iris)
            except Exception:
                labels_map = {}

        diagram = build_shacl_class_diagram(
            forms,
            labels_map,
            origin_x=body.originX,
            origin_y=body.originY,
        )
        return GenerateDiagramResponse(canvas_id=canvas_id, mode=body.mode, **diagram)

    # mode == "brain_layout"
    doc = body.document
    if doc is None:
        doc, _, _ = await service.load_document_with_meta(user.id, canvas_id, db)

    focus_id = (body.rootIri or "").strip()
    if not focus_id:
        nodes = doc.get("nodes") if isinstance(doc, dict) and isinstance(doc.get("nodes"), list) else []
        focus_id = str(nodes[0]["id"]) if nodes and isinstance(nodes[0], dict) and nodes[0].get("id") else ""

    diagram = build_brain_layout_diagram(
        doc,
        focus_id,
        origin_x=body.originX,
        origin_y=body.originY,
    )
    return GenerateDiagramResponse(canvas_id=canvas_id, mode=body.mode, **diagram)


@api_router.get("/{canvas_id}/timeline", response_model=CanvasTimelineResponse)
async def get_canvas_timeline(
    canvas_id: str,
    node_id: str | None = Query(None, description="Optional node ID filter"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
):
    """Return operation-log timeline records answering when cards were placed, moved, or promoted."""
    doc, _, _ = await service.load_document_with_meta(user.id, canvas_id, db)
    tl = build_canvas_timeline(doc, node_id=node_id)
    return CanvasTimelineResponse(
        canvas_id=canvas_id,
        totalOps=tl["totalOps"],
        entries=[CanvasOpLogEntry(**e) for e in tl["entries"]],
        nodeHistory={
            k: [CanvasOpLogEntry(**item) for item in v]
            for k, v in tl["nodeHistory"].items()
        },
    )


# ------------------------------------------------------------------
# Canvas document endpoints
# ------------------------------------------------------------------


@api_router.get("/{canvas_id}", response_model=CanvasResponse)
async def get_canvas_document(
    canvas_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
):
    """Load a user-scoped canvas document by canvas_id."""
    document, updated_at, revision = await service.load_document_with_meta(
        user.id, canvas_id, db
    )
    return CanvasResponse(
        canvas_id=canvas_id,
        document=document,
        updated_at=updated_at,
        revision=revision,
    )


@api_router.put("/{canvas_id}", response_model=CanvasResponse)
async def put_canvas_document(
    canvas_id: str,
    body: CanvasPutBody,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
    client: TriplestoreClient | None = Depends(get_optional_triplestore_client),
):
    """Save a user-scoped canvas document by canvas_id."""
    try:
        updated_at, revision = await service.save_document_with_meta(
            user.id,
            canvas_id,
            body.document,
            db,
            expected_revision=body.revision,
        )
    except RevisionConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail=f"Revision conflict: expected {exc.expected_revision}, current is {exc.current_revision}",
        ) from exc

    entry = await service.get_session_entry(user.id, canvas_id, db)
    canvas_name = (
        entry.get("name")
        if entry and entry.get("name")
        else ("My Canvas" if canvas_id == "default" else canvas_id)
    )
    await sync_canvas_to_rdf(client, canvas_id, canvas_name, body.document, user_id=user.id)

    return CanvasResponse(
        canvas_id=canvas_id,
        document=body.document,
        updated_at=updated_at,
        revision=revision,
    )


# ------------------------------------------------------------------
# Browser Explorer HTMX Partial (GET /browser/canvas/explorer)
# ------------------------------------------------------------------


@browser_router.get("/explorer", response_class=HTMLResponse)
async def canvases_explorer(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
):
    """Render CANVASES Explorer sidebar section listing saved canvas sessions."""
    templates = request.app.state.templates
    sessions = await service.list_sessions_with_stats(user.id, db)
    return templates.TemplateResponse(
        request,
        "browser/canvases_explorer.html",
        {
            "request": request,
            "user": user,
            "sessions": sessions,
        },
    )


# Combined router imported as `canvas_router` in app.main
router = APIRouter()
router.include_router(api_router)
router.include_router(browser_router)
