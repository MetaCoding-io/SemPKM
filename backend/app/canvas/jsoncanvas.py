"""Lossless Obsidian JSON Canvas 1.0 export and import helpers for Spatial Canvas.

Implements the open JSON Canvas 1.0 specification (https://jsoncanvas.org/spec/1.0/)
with additive ``sempkm`` metadata so SemPKM Spatial Canvases export cleanly to
Obsidian / standard JSON Canvas tools AND round-trip back into SemPKM losslessly.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

_MAX_IMPORT_NODES = 2000
_MAX_IMPORT_EDGES = 5000

_SLUG_UNSAFE_RE = re.compile(r"[^a-zA-Z0-9._-]+")

# Node metadata keys preserved inside ``sempkm`` for lossless SemPKM round-trip
_NODE_SEMPKM_KEYS = (
    "uri",
    "storage",
    "nodeType",
    "parentId",
    "collapsed",
    "showProperties",
    "marginNotes",
    "convoMeta",
    "portalSessionId",
    "portalMeta",
    "blockType",
    "blockConfig",
    "embedConfig",
    "detachedFromUri",
    "shaclChips",
    "typeIri",
    "typeLabel",
    "typeIcon",
    "typeColor",
)

_EDGE_SEMPKM_KEYS = (
    "predicate",
    "edgeKind",
    "inferred",
    "mirrored",
)

_FRAME_SEMPKM_KEYS = (
    "mode",
    "queryConfig",
    "assertConfig",
    "collapsed",
)


def slugify_canvas_filename(name: str, fallback: str = "canvas") -> str:
    """Return a clean ASCII filename stem safe for Content-Disposition headers."""
    cleaned = (name or "").strip().lower()
    cleaned = _SLUG_UNSAFE_RE.sub("-", cleaned).strip("-.")
    if not cleaned:
        return fallback
    return cleaned[:80]


def _coerce_number(val: Any, default: float) -> int | float:
    """Coerce a coordinate/dimension to a clean JSON number."""
    if isinstance(val, bool):
        return default
    if isinstance(val, (int, float)):
        if float(val).is_integer():
            return int(val)
        return round(float(val), 2)
    try:
        num = float(val)
        return int(num) if num.is_integer() else round(num, 2)
    except (TypeError, ValueError):
        return default


def _format_node_text(title: str, markdown: str | None) -> str:
    """Combine node title and markdown into standard JSON Canvas 1.0 ``text``."""
    clean_title = (title or "").strip()
    clean_md = (markdown or "").strip()
    if clean_title and clean_md:
        first_line = clean_md.splitlines()[0].strip()
        if first_line == f"# {clean_title}" or first_line == clean_title:
            return clean_md
        return f"# {clean_title}\n\n{clean_md}"
    if clean_md:
        return clean_md
    if clean_title:
        return f"# {clean_title}"
    return ""


def _parse_text_to_title_and_markdown(raw_text: str) -> tuple[str, str]:
    """Split standard JSON Canvas ``text`` into (title, markdown)."""
    text = (raw_text or "").strip()
    if not text:
        return "Imported Note", ""

    lines = text.splitlines()
    first = lines[0].strip()
    if first.startswith("#"):
        heading = first.lstrip("#").strip()
        rest = "\n".join(lines[1:]).strip()
        return (heading[:120] or "Imported Note"), rest

    title = first[:80] if first else "Imported Note"
    return title, text


def canvas_document_to_jsoncanvas(
    document: dict[str, Any] | None,
    *,
    name: str | None = None,
) -> dict[str, Any]:
    """Convert a SemPKM canvas document to valid Obsidian JSON Canvas 1.0."""
    doc = document if isinstance(document, dict) else {}
    raw_frames = doc.get("frames") if isinstance(doc.get("frames"), list) else []
    raw_nodes = doc.get("nodes") if isinstance(doc.get("nodes"), list) else []
    raw_edges = doc.get("edges") if isinstance(doc.get("edges"), list) else []

    jc_nodes: list[dict[str, Any]] = []

    # 1. Frames -> JSON Canvas 1.0 group nodes (placed first so cards render above groups)
    for idx, frame in enumerate(raw_frames):
        if not isinstance(frame, dict):
            continue
        frame_id = str(frame.get("id") or f"group_{idx + 1}")
        label = str(frame.get("title") or "")
        jc_group: dict[str, Any] = {
            "id": frame_id,
            "type": "group",
            "x": _coerce_number(frame.get("x"), 0),
            "y": _coerce_number(frame.get("y"), 0),
            "width": _coerce_number(frame.get("width"), 400),
            "height": _coerce_number(frame.get("height"), 300),
            "label": label,
            "text": label,
        }
        if frame.get("color"):
            jc_group["color"] = str(frame["color"])

        frame_meta: dict[str, Any] = {}
        for key in _FRAME_SEMPKM_KEYS:
            if frame.get(key) is not None:
                frame_meta[key] = frame[key]
        if frame_meta:
            jc_group["sempkm"] = frame_meta

        jc_nodes.append(jc_group)

    # 2. Nodes -> JSON Canvas 1.0 text nodes with lossless sempkm metadata
    for idx, node in enumerate(raw_nodes):
        if not isinstance(node, dict):
            continue
        node_id = str(node.get("id") or f"node_{idx + 1}")
        title = str(node.get("title") or "")
        markdown = node.get("markdown")

        jc_node: dict[str, Any] = {
            "id": node_id,
            "type": "text",
            "x": _coerce_number(node.get("x"), 0),
            "y": _coerce_number(node.get("y"), 0),
            "width": _coerce_number(node.get("width"), 260),
            "height": _coerce_number(node.get("height"), 160),
            "text": _format_node_text(title, markdown if isinstance(markdown, str) else None),
        }

        color = node.get("color") or node.get("typeColor")
        if color:
            jc_node["color"] = str(color)

        sempkm_meta: dict[str, Any] = {}
        if title:
            sempkm_meta["title"] = title
        if markdown is not None:
            sempkm_meta["markdown"] = markdown
        for key in _NODE_SEMPKM_KEYS:
            if key in node and node[key] is not None:
                sempkm_meta[key] = node[key]
        if sempkm_meta:
            jc_node["sempkm"] = sempkm_meta

        jc_nodes.append(jc_node)

    # 3. Edges -> JSON Canvas 1.0 edges with lossless sempkm metadata
    jc_edges: list[dict[str, Any]] = []
    for idx, edge in enumerate(raw_edges):
        if not isinstance(edge, dict):
            continue
        source = str(edge.get("source") or "").strip()
        target = str(edge.get("target") or "").strip()
        if not source or not target:
            continue

        edge_id = str(edge.get("id") or f"edge_{idx + 1}")
        jc_edge: dict[str, Any] = {
            "id": edge_id,
            "fromNode": source,
            "toNode": target,
        }
        if edge.get("label"):
            jc_edge["label"] = str(edge["label"])

        edge_meta: dict[str, Any] = {}
        for key in _EDGE_SEMPKM_KEYS:
            if key in edge and edge[key] is not None:
                edge_meta[key] = edge[key]
        if edge_meta:
            jc_edge["sempkm"] = edge_meta

        jc_edges.append(jc_edge)

    result: dict[str, Any] = {
        "nodes": jc_nodes,
        "edges": jc_edges,
    }

    doc_meta: dict[str, Any] = {}
    if name:
        doc_meta["name"] = name
    if isinstance(doc.get("viewport"), dict):
        doc_meta["viewport"] = doc["viewport"]
    if doc.get("schemaVersion"):
        doc_meta["schemaVersion"] = doc["schemaVersion"]
    if doc_meta:
        result["sempkm"] = doc_meta

    return result


def jsoncanvas_to_canvas_document(
    json_canvas: Any,
) -> tuple[dict[str, Any], dict[str, int]]:
    """Validate and convert an Obsidian JSON Canvas 1.0 payload into a SemPKM canvas document.

    Returns ``(document, stats)`` where ``stats`` has ``node_count``, ``edge_count``,
    and ``frame_count``. Raises ``ValueError`` for malformed top-level payloads.
    """
    if not isinstance(json_canvas, dict):
        raise ValueError("jsonCanvas must be a JSON object")

    raw_nodes = json_canvas.get("nodes", [])
    raw_edges = json_canvas.get("edges", [])

    if raw_nodes is None:
        raw_nodes = []
    if raw_edges is None:
        raw_edges = []

    if not isinstance(raw_nodes, list):
        raise ValueError("jsonCanvas.nodes must be an array")
    if not isinstance(raw_edges, list):
        raise ValueError("jsonCanvas.edges must be an array")
    if len(raw_nodes) > _MAX_IMPORT_NODES:
        raise ValueError(f"jsonCanvas exceeds maximum of {_MAX_IMPORT_NODES} nodes")
    if len(raw_edges) > _MAX_IMPORT_EDGES:
        raise ValueError(f"jsonCanvas exceeds maximum of {_MAX_IMPORT_EDGES} edges")

    nodes: list[dict[str, Any]] = []
    frames: list[dict[str, Any]] = []
    seen_node_ids: set[str] = set()

    for idx, raw in enumerate(raw_nodes):
        if not isinstance(raw, dict):
            continue

        node_id = str(raw.get("id") or f"imp_{uuid.uuid4().hex[:8]}").strip()
        if not node_id or node_id in seen_node_ids:
            node_id = f"imp_{idx + 1}_{uuid.uuid4().hex[:6]}"
        seen_node_ids.add(node_id)

        raw_type = str(raw.get("type") or "text").strip().lower()
        x = _coerce_number(raw.get("x"), 0)
        y = _coerce_number(raw.get("y"), 0)
        sempkm_meta = raw.get("sempkm") if isinstance(raw.get("sempkm"), dict) else {}

        if raw_type == "group":
            width = _coerce_number(raw.get("width"), 400)
            height = _coerce_number(raw.get("height"), 300)
            title = str(raw.get("label") or raw.get("text") or "Group").strip() or "Group"
            mode = str(sempkm_meta.get("mode") or "group").strip().lower()
            if mode not in ("group", "pull", "push"):
                mode = "group"

            frame: dict[str, Any] = {
                "id": node_id,
                "title": title,
                "mode": mode,
                "x": x,
                "y": y,
                "width": width,
                "height": height,
            }
            if raw.get("color"):
                frame["color"] = str(raw["color"])
            for key in ("queryConfig", "assertConfig", "collapsed"):
                if sempkm_meta.get(key) is not None:
                    frame[key] = sempkm_meta[key]
            frames.append(frame)
            continue

        # Standard text / file / link node
        width = _coerce_number(raw.get("width"), 260)
        height = _coerce_number(raw.get("height"), 160)

        if raw_type == "file":
            raw_text = str(raw.get("file") or raw.get("text") or "")
        elif raw_type == "link":
            raw_text = str(raw.get("url") or raw.get("text") or "")
        else:
            raw_text = str(raw.get("text") or "")

        parsed_title, parsed_md = _parse_text_to_title_and_markdown(raw_text)
        sempkm_uri = str(sempkm_meta.get("uri") or "").strip()

        if sempkm_uri:
            # Lossless RDF node restoration
            node: dict[str, Any] = {
                "id": node_id,
                "x": x,
                "y": y,
                "title": str(sempkm_meta.get("title") or parsed_title),
                "uri": sempkm_uri,
            }
            if raw.get("width") is not None:
                node["width"] = width
            if raw.get("height") is not None:
                node["height"] = height
            if "markdown" in sempkm_meta and sempkm_meta["markdown"] is not None:
                node["markdown"] = str(sempkm_meta["markdown"])
            elif parsed_md:
                node["markdown"] = parsed_md

            for key in _NODE_SEMPKM_KEYS:
                if key == "uri":
                    continue
                if key in sempkm_meta and sempkm_meta[key] is not None:
                    node[key] = sempkm_meta[key]
            if "color" not in node and raw.get("color"):
                node["color"] = str(raw["color"])
        else:
            # Plain JSON Canvas card -> Ephemeral Draft node (or restored convo/portal/block)
            storage = str(sempkm_meta.get("storage") or "ephemeral")
            node_type = str(sempkm_meta.get("nodeType") or "mindmap")
            title = str(sempkm_meta.get("title") or parsed_title)
            markdown = (
                str(sempkm_meta["markdown"])
                if "markdown" in sempkm_meta and sempkm_meta["markdown"] is not None
                else parsed_md
            )
            node = {
                "id": node_id,
                "x": x,
                "y": y,
                "width": width,
                "height": height,
                "title": title,
                "uri": "",
                "storage": storage,
                "nodeType": node_type,
                "markdown": markdown,
            }
            if raw.get("color"):
                node["color"] = str(raw["color"])
            for key in _NODE_SEMPKM_KEYS:
                if key in ("uri", "storage", "nodeType"):
                    continue
                if key in sempkm_meta and sempkm_meta[key] is not None:
                    node[key] = sempkm_meta[key]

        nodes.append(node)

    edges: list[dict[str, Any]] = []
    for idx, raw_edge in enumerate(raw_edges):
        if not isinstance(raw_edge, dict):
            continue
        src = str(raw_edge.get("fromNode") or raw_edge.get("source") or "").strip()
        tgt = str(raw_edge.get("toNode") or raw_edge.get("target") or "").strip()
        if not src or not tgt:
            continue

        edge_meta = raw_edge.get("sempkm") if isinstance(raw_edge.get("sempkm"), dict) else {}
        edge: dict[str, Any] = {
            "id": str(raw_edge.get("id") or f"edge_{idx + 1}"),
            "source": src,
            "target": tgt,
        }
        if raw_edge.get("label"):
            edge["label"] = str(raw_edge["label"])
        for key in _EDGE_SEMPKM_KEYS:
            if key in edge_meta and edge_meta[key] is not None:
                edge[key] = edge_meta[key]

        edges.append(edge)

    top_meta = json_canvas.get("sempkm") if isinstance(json_canvas.get("sempkm"), dict) else {}
    viewport = (
        top_meta["viewport"]
        if isinstance(top_meta.get("viewport"), dict)
        else {"x": 0, "y": 0, "zoom": 1}
    )

    document: dict[str, Any] = {
        "nodes": nodes,
        "edges": edges,
        "viewport": viewport,
        "schemaVersion": str(top_meta.get("schemaVersion") or "2.0"),
    }
    if frames:
        document["frames"] = frames

    stats = {
        "node_count": len(nodes),
        "edge_count": len(edges),
        "frame_count": len(frames),
    }
    return document, stats
