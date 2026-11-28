"""Canvas API & Explorer endpoints for save/load, semantic enrichment, and sessions."""

import logging
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.browser._helpers import get_icon_service
from app.canvas.schemas import (
    BatchEdge,
    BatchEdgesRequest,
    BatchEdgesResponse,
    CanvasPutBody,
    CanvasResponse,
    NodeMetaEntry,
    NodesMetaRequest,
    NodesMetaResponse,
    SessionCreateBody,
    SessionListResponse,
    SessionRenameBody,
    SessionRenameResponse,
    WikilinkResolveRequest,
    WikilinkResolveResponse,
)
from app.canvas.service import CanvasService, RevisionConflictError
from app.db.session import get_db_session
from app.dependencies import (
    get_label_service,
    get_shapes_service,
    get_triplestore_client,
    get_view_spec_service,
)
from app.rdf.namespaces import CURRENT_GRAPH, INFERRED_GRAPH, MIRRORED_GRAPH
from app.services.icons import IconService
from app.services.labels import LabelService, humanize_iri, strip_shape_suffix
from app.services.shapes import NodeShapeForm, PropertyShape, ShapesService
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
):
    """Create a new named canvas session."""
    session_id = await service.save_session_as(user.id, body.name, body.document, db)
    return {"session_id": session_id, "name": body.name}


@api_router.patch("/sessions/{session_id}", response_model=SessionRenameResponse)
async def rename_canvas_session(
    session_id: str,
    body: SessionRenameBody,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    service: CanvasService = Depends(get_canvas_service),
):
    """Rename an existing saved canvas session."""
    updated = await service.rename_session(user.id, session_id, body.name, db)
    if not updated:
        raise HTTPException(status_code=404, detail="Session not found")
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
):
    """Delete a saved canvas session."""
    deleted = await service.delete_session(user.id, session_id, db)
    if not deleted:
        raise HTTPException(status_code=404, detail="Session not found")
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
