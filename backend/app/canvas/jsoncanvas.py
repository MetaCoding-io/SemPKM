"""Lossless Obsidian JSON Canvas 1.0 export and import helpers for Spatial Canvas.

Implements the open JSON Canvas 1.0 specification (https://jsoncanvas.org/spec/1.0/)
with additive ``sempkm`` metadata so SemPKM Spatial Canvases export cleanly to
Obsidian / standard JSON Canvas tools AND round-trip back into SemPKM losslessly.
"""

from __future__ import annotations

import os
import re
import uuid
from typing import Any
from urllib.parse import urlparse

_MAX_IMPORT_NODES = 2000
_MAX_IMPORT_EDGES = 5000

_SLUG_UNSAFE_RE = re.compile(r"[^a-zA-Z0-9._-]+")
_HEX6_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_HEX3_RE = re.compile(r"^#[0-9a-fA-F]{3}$")
_HEX8_RE = re.compile(r"^#[0-9a-fA-F]{8}$")

_JSONCANVAS_PRESETS = {"1", "2", "3", "4", "5", "6"}
_COLOR_NAME_TO_JSONCANVAS = {
    "red": "1",
    "rose": "1",
    "crimson": "1",
    "orange": "2",
    "amber": "3",
    "yellow": "3",
    "gold": "3",
    "green": "4",
    "emerald": "4",
    "teal": "5",
    "cyan": "5",
    "blue": "5",
    "sky": "5",
    "aqua": "5",
    "violet": "6",
    "purple": "6",
    "indigo": "6",
    "magenta": "6",
}
_IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".avif")
_VALID_SIDES = {"top", "right", "bottom", "left"}
_VALID_ENDS = {"none", "arrow"}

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
    "file",
    "subpath",
    "url",
    "imageSrc",
)

_EDGE_SEMPKM_KEYS = (
    "predicate",
    "edgeKind",
    "inferred",
    "mirrored",
    "wikilink",
)

_FRAME_SEMPKM_KEYS = (
    "mode",
    "queryConfig",
    "assertConfig",
    "collapsed",
)


def normalize_jsoncanvas_color(raw_color: Any) -> str | None:
    """Normalize a color value strictly to JSON Canvas 1.0 ``\"1\"``–``\"6\"`` or ``#RRGGBB`` hex.

    Named SemPKM palette tokens (e.g. ``teal``, ``amber``) are mapped to spec
    preset numbers; neutral/unknown values like ``slate`` return ``None`` so
    exported ``.canvas`` files never carry invalid color strings.
    """
    if raw_color is None or not isinstance(raw_color, str):
        return None
    cleaned = raw_color.strip()
    if not cleaned:
        return None
    if cleaned in _JSONCANVAS_PRESETS:
        return cleaned
    if _HEX6_RE.match(cleaned):
        return cleaned.lower()
    if _HEX3_RE.match(cleaned):
        r, g, b = cleaned[1], cleaned[2], cleaned[3]
        return f"#{r}{r}{g}{g}{b}{b}".lower()
    if _HEX8_RE.match(cleaned):
        return f"#{cleaned[1:7].lower()}"
    return _COLOR_NAME_TO_JSONCANVAS.get(cleaned.lower())


def _is_image_path(path_or_url: str) -> bool:
    clean = (path_or_url or "").split("?", 1)[0].split("#", 1)[0].strip().lower()
    return any(clean.endswith(ext) for ext in _IMAGE_EXTENSIONS)


def _derive_file_title(file_path: str, subpath: str = "") -> str:
    clean = (file_path or "").strip()
    if not clean:
        return "Imported File"
    base = os.path.basename(clean.rstrip("/")) or clean
    if subpath:
        return f"{base}{subpath}"[:120]
    return base[:120]


def _derive_link_title(url_val: str) -> str:
    clean = (url_val or "").strip()
    if not clean:
        return "External Link"
    parsed = urlparse(clean)
    if parsed.netloc:
        path = parsed.path.rstrip("/")
        if path and path != "/":
            return f"{parsed.netloc}{path}"[:120]
        return parsed.netloc[:120]
    return clean[:120]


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
        norm_frame_color = normalize_jsoncanvas_color(frame.get("color"))
        if norm_frame_color:
            jc_group["color"] = norm_frame_color

        frame_meta: dict[str, Any] = {}
        for key in _FRAME_SEMPKM_KEYS:
            if frame.get(key) is not None:
                frame_meta[key] = frame[key]
        if frame_meta:
            jc_group["sempkm"] = frame_meta

        jc_nodes.append(jc_group)

    # 2. Nodes -> JSON Canvas 1.0 text / file / link nodes with lossless sempkm metadata
    for idx, node in enumerate(raw_nodes):
        if not isinstance(node, dict):
            continue
        node_id = str(node.get("id") or f"node_{idx + 1}")
        title = str(node.get("title") or "")
        markdown = node.get("markdown")
        node_type = str(node.get("nodeType") or "").strip().lower()
        file_val = str(node.get("file") or node.get("imageSrc") or "").strip()
        url_val = str(node.get("url") or "").strip()

        jc_node: dict[str, Any] = {
            "id": node_id,
            "x": _coerce_number(node.get("x"), 0),
            "y": _coerce_number(node.get("y"), 0),
            "width": _coerce_number(node.get("width"), 260),
            "height": _coerce_number(node.get("height"), 160),
        }

        if (node_type == "link" or (url_val and not node.get("uri"))) and url_val:
            jc_node["type"] = "link"
            jc_node["url"] = url_val
        elif (node_type in ("file", "image") or file_val) and file_val:
            jc_node["type"] = "file"
            jc_node["file"] = file_val
            if node.get("subpath"):
                jc_node["subpath"] = str(node["subpath"])
        else:
            jc_node["type"] = "text"
            jc_node["text"] = _format_node_text(
                title, markdown if isinstance(markdown, str) else None
            )

        norm_color = normalize_jsoncanvas_color(node.get("color") or node.get("typeColor"))
        if norm_color:
            jc_node["color"] = norm_color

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
        if edge.get("fromSide"):
            jc_edge["fromSide"] = str(edge["fromSide"])
        if edge.get("toSide"):
            jc_edge["toSide"] = str(edge["toSide"])
        if edge.get("fromEnd"):
            jc_edge["fromEnd"] = str(edge["fromEnd"])
        if edge.get("toEnd"):
            jc_edge["toEnd"] = str(edge["toEnd"])
        norm_edge_color = normalize_jsoncanvas_color(edge.get("color"))
        if norm_edge_color:
            jc_edge["color"] = norm_edge_color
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

        # Standard text / file / link / image node
        width = _coerce_number(raw.get("width"), 260)
        height = _coerce_number(raw.get("height"), 160)

        file_path = str(raw.get("file") or sempkm_meta.get("file") or "").strip()
        subpath = str(raw.get("subpath") or sempkm_meta.get("subpath") or "").strip()
        url_val = str(raw.get("url") or sempkm_meta.get("url") or "").strip()

        if raw_type == "file":
            is_img = _is_image_path(file_path)
            derived_title = _derive_file_title(file_path, subpath)
            parsed_title = derived_title
            if subpath:
                parsed_md = f"`{file_path}` ({subpath})" if file_path else subpath
            else:
                parsed_md = f"`{file_path}`" if file_path else ""
        elif raw_type == "link":
            parsed_title = _derive_link_title(url_val)
            parsed_md = f"[{parsed_title}]({url_val})" if url_val else ""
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
            # Plain JSON Canvas card -> Ephemeral Draft / file / image / link / restored special node
            storage = str(sempkm_meta.get("storage") or "ephemeral")
            if sempkm_meta.get("nodeType"):
                node_type = str(sempkm_meta["nodeType"])
            elif raw_type == "file":
                node_type = "image" if _is_image_path(file_path) else "file"
            elif raw_type == "link":
                node_type = "link"
            else:
                node_type = "mindmap"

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
            if raw_type == "file" and file_path:
                node["file"] = file_path
                if subpath:
                    node["subpath"] = subpath
                if node_type == "image" or _is_image_path(file_path):
                    node["imageSrc"] = str(sempkm_meta.get("imageSrc") or file_path)
            elif raw_type == "link" and url_val:
                node["url"] = url_val
            if raw.get("color"):
                node["color"] = str(raw["color"])
            for key in _NODE_SEMPKM_KEYS:
                if key in ("uri", "storage", "nodeType"):
                    continue
                if key in sempkm_meta and sempkm_meta[key] is not None:
                    node[key] = sempkm_meta[key]

        nodes.append(node)

    nodes_by_id = {n["id"]: n for n in nodes}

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

        from_side = str(raw_edge.get("fromSide") or "").strip().lower()
        to_side = str(raw_edge.get("toSide") or "").strip().lower()
        from_end = str(raw_edge.get("fromEnd") or "").strip().lower()
        to_end = str(raw_edge.get("toEnd") or "").strip().lower()
        if from_side in _VALID_SIDES:
            edge["fromSide"] = from_side
        if to_side in _VALID_SIDES:
            edge["toSide"] = to_side
        if from_end in _VALID_ENDS:
            edge["fromEnd"] = from_end
        if to_end in _VALID_ENDS:
            edge["toEnd"] = to_end
        if raw_edge.get("color"):
            edge["color"] = str(raw_edge["color"])

        for key in _EDGE_SEMPKM_KEYS:
            if key in edge_meta and edge_meta[key] is not None:
                edge[key] = edge_meta[key]

        # Ensure non-RDF / draft / plain JSON Canvas edges do NOT masquerade as asserted RDF triples
        if not edge.get("edgeKind"):
            src_node = nodes_by_id.get(src)
            tgt_node = nodes_by_id.get(tgt)
            both_rdf = (
                src_node is not None
                and tgt_node is not None
                and src_node.get("storage") != "ephemeral"
                and tgt_node.get("storage") != "ephemeral"
                and bool(src_node.get("uri"))
                and bool(tgt_node.get("uri"))
            )
            has_rdf_triple = bool(edge.get("predicate")) or bool(edge.get("inferred")) or bool(edge.get("mirrored"))
            if not (both_rdf and has_rdf_triple) and not edge.get("wikilink"):
                edge["edgeKind"] = "annotation"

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
