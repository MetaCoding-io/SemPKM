"""Lossless Obsidian JSON Canvas 1.0 export and import helpers for Spatial Canvas.

Implements the open JSON Canvas 1.0 specification (https://jsoncanvas.org/spec/1.0/)
with additive ``sempkm`` metadata so SemPKM Spatial Canvases export cleanly to
Obsidian / standard JSON Canvas tools AND round-trip back into SemPKM losslessly.
"""

from __future__ import annotations

import copy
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

_VALID_SHAPES = {
    "rectangle",
    "rounded",
    "ellipse",
    "diamond",
    "pill",
    "parallelogram",
    "cylinder",
    "document",
}
_SHAPE_ALIASES = {
    "rect": "rectangle",
    "rectangle": "rectangle",
    "predefined-process": "rectangle",
    "rounded": "rounded",
    "round": "rounded",
    "ellipse": "ellipse",
    "circle": "ellipse",
    "oval": "ellipse",
    "diamond": "diamond",
    "decision": "diamond",
    "pill": "pill",
    "stadium": "pill",
    "parallelogram": "parallelogram",
    "cylinder": "cylinder",
    "database": "cylinder",
    "document": "document",
}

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
    "shape",
    "style",
    "mimeType",
    "attachmentId",
    "zIndex",
    "locked",
    "groupId",
    "chipFields",
    "ghostedInFrames",
    "parkedInFrameId",
    "tentativeFrameIds",
    "extractedProperties",
    "pinned",
    "discourseRole",
    "sourcePointer",
    "sectionHeading",
    "tentative",
    "provenance",
    "tentativeBatchId",
)

_EDGE_SEMPKM_KEYS = (
    "predicate",
    "edgeKind",
    "inferred",
    "mirrored",
    "wikilink",
    "routing",
    "waypoints",
    "labelOffset",
    "arrowheads",
    "tentative",
    "provenance",
    "batchId",
)

_FRAME_SEMPKM_KEYS = (
    "mode",
    "queryConfig",
    "assertConfig",
    "collapsed",
    "expandedHeight",
    "parentFrameId",
    "zIndex",
    "locked",
    "refreshPolicy",
    "layout",
    "layoutConfig",
    "parkingStripIds",
    "ghostedNodeIds",
    "keptNodeIds",
    "tentative",
    "provenance",
    "lensMode",
)

# Known internal SemPKM keys (anything else on node/edge/frame/doc is treated as an
# external JSON Canvas / extension key and preserved verbatim across round-trips).
_INTERNAL_NODE_KEYS = {
    "id",
    "x",
    "y",
    "width",
    "height",
    "title",
    "markdown",
    "color",
    "styleAttributes",
    *_NODE_SEMPKM_KEYS,
}
_INTERNAL_EDGE_KEYS = {
    "id",
    "source",
    "target",
    "label",
    "fromSide",
    "toSide",
    "fromEnd",
    "toEnd",
    "color",
    "styleAttributes",
    *_EDGE_SEMPKM_KEYS,
}
_INTERNAL_FRAME_KEYS = {
    "id",
    "title",
    "x",
    "y",
    "width",
    "height",
    "color",
    "styleAttributes",
    *_FRAME_SEMPKM_KEYS,
}
_DOC_SEMPKM_KEYS = (
    "styleRules",
    "lenses",
    "legend",
    "cardFields",
    "edgeFilter",
    "trails",
    "patterns",
    "focusQuestion",
    "opLog",
    "inkStrokes",
    "dismissedNudges",
)

_INTERNAL_DOC_KEYS = {
    "nodes",
    "edges",
    "frames",
    "viewport",
    "expandProvenance",
    "hiddenEdges",
    "groups",
    "schemaVersion",
    "revision",
    "metadata",
    *_DOC_SEMPKM_KEYS,
}

_KNOWN_JC_NODE_KEYS = {
    "id",
    "type",
    "x",
    "y",
    "width",
    "height",
    "color",
    "text",
    "file",
    "subpath",
    "url",
    "label",
    "sempkm",
    "styleAttributes",
    "zIndex",
    "locked",
    "collapsed",
}
_KNOWN_JC_EDGE_KEYS = {
    "id",
    "fromNode",
    "toNode",
    "fromSide",
    "toSide",
    "fromEnd",
    "toEnd",
    "color",
    "label",
    "sempkm",
    "styleAttributes",
}
_KNOWN_JC_TOP_KEYS = {
    "nodes",
    "edges",
    "sempkm",
    "metadata",
}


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


def _normalize_shape_name(raw_shape: Any) -> str | None:
    if not isinstance(raw_shape, str):
        return None
    cleaned = raw_shape.strip().lower()
    if not cleaned:
        return None
    return _SHAPE_ALIASES.get(cleaned)


def _preserve_unknown_keys(
    source: dict[str, Any],
    dest: dict[str, Any],
    known_keys: set[str],
) -> None:
    """Copy unknown extension keys verbatim from *source* to *dest*."""
    for key, val in source.items():
        if key in known_keys or key in dest:
            continue
        dest[key] = copy.deepcopy(val)


def _apply_import_node_style_attributes(raw: dict[str, Any], target: dict[str, Any]) -> None:
    """Map Advanced Canvas node styleAttributes, zIndex, locked, collapsed onto SemPKM node/frame."""
    raw_sa = raw.get("styleAttributes")
    if isinstance(raw_sa, dict) and raw_sa:
        target["styleAttributes"] = copy.deepcopy(raw_sa)
        mapped_shape = _normalize_shape_name(raw_sa.get("shape"))
        if mapped_shape and not target.get("shape"):
            target["shape"] = mapped_shape
            if not target.get("uri") and target.get("nodeType") in (None, "mindmap", "draft"):
                target["nodeType"] = "shape"

        style_obj = dict(target.get("style")) if isinstance(target.get("style"), dict) else {}
        if raw_sa.get("border") and "borderStyle" not in style_obj:
            style_obj["borderStyle"] = str(raw_sa["border"])
        if raw_sa.get("textAlign") and "textAlign" not in style_obj:
            style_obj["textAlign"] = str(raw_sa["textAlign"])
        if style_obj:
            target["style"] = style_obj

    if isinstance(raw.get("zIndex"), (int, float)) and not isinstance(raw.get("zIndex"), bool):
        target["zIndex"] = int(raw["zIndex"])
    if isinstance(raw.get("locked"), bool) and raw["locked"]:
        target["locked"] = True
    if isinstance(raw.get("collapsed"), bool) and raw["collapsed"]:
        target["collapsed"] = True


def _build_export_node_style_attributes(item: dict[str, Any]) -> dict[str, Any]:
    """Build Advanced Canvas styleAttributes dict from native SemPKM node/frame fields."""
    sa: dict[str, Any] = {}
    if isinstance(item.get("styleAttributes"), dict):
        sa.update(copy.deepcopy(item["styleAttributes"]))

    shape = _normalize_shape_name(item.get("shape"))
    if shape:
        sa["shape"] = shape
    style = item.get("style") if isinstance(item.get("style"), dict) else {}
    if style.get("borderStyle"):
        sa["border"] = str(style["borderStyle"])
    if style.get("textAlign"):
        sa["textAlign"] = str(style["textAlign"])
    return sa


def _apply_import_edge_style_attributes(raw_edge: dict[str, Any], edge: dict[str, Any]) -> None:
    """Map Advanced Canvas edge styleAttributes (path, arrow, pathfindingMethod) onto SemPKM edge."""
    raw_sa = raw_edge.get("styleAttributes")
    if isinstance(raw_sa, dict) and raw_sa:
        edge["styleAttributes"] = copy.deepcopy(raw_sa)
        path_val = str(raw_sa.get("path") or "").strip().lower()
        if path_val in ("orthogonal", "elbow") and not edge.get("routing"):
            edge["routing"] = "elbow"
        elif path_val in ("straight", "curved") and not edge.get("routing"):
            edge["routing"] = path_val
        arrow_val = str(raw_sa.get("arrow") or "").strip().lower()
        if arrow_val == "none" and not edge.get("arrowheads"):
            edge["arrowheads"] = "none"
        elif arrow_val in ("both", "bidirectional") and not edge.get("arrowheads"):
            edge["arrowheads"] = "both"
        elif arrow_val in ("end", "triangle", "thin-triangle", "halved-triangle") and not edge.get("arrowheads"):
            edge["arrowheads"] = "end"


def _build_export_edge_style_attributes(edge: dict[str, Any]) -> dict[str, Any]:
    """Build Advanced Canvas edge styleAttributes dict from SemPKM edge fields."""
    sa: dict[str, Any] = {}
    if isinstance(edge.get("styleAttributes"), dict):
        sa.update(copy.deepcopy(edge["styleAttributes"]))
    routing = str(edge.get("routing") or "").strip().lower()
    if routing:
        sa["path"] = routing
    arrowheads = str(edge.get("arrowheads") or "").strip().lower()
    if arrowheads:
        if "arrow" not in sa or sa["arrow"] in ("none", "end", "both"):
            sa["arrow"] = arrowheads
    return sa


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

        if isinstance(frame.get("zIndex"), (int, float)) and not isinstance(frame.get("zIndex"), bool) and frame.get("zIndex") != 0:
            jc_group["zIndex"] = int(frame["zIndex"])
        if frame.get("locked"):
            jc_group["locked"] = True
        if frame.get("collapsed"):
            jc_group["collapsed"] = True

        frame_sa = _build_export_node_style_attributes(frame)
        if frame_sa:
            jc_group["styleAttributes"] = frame_sa

        frame_meta: dict[str, Any] = {}
        for key in _FRAME_SEMPKM_KEYS:
            if frame.get(key) is not None:
                frame_meta[key] = frame[key]
        if frame_meta:
            jc_group["sempkm"] = frame_meta

        _preserve_unknown_keys(frame, jc_group, _INTERNAL_FRAME_KEYS)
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

        if isinstance(node.get("zIndex"), (int, float)) and not isinstance(node.get("zIndex"), bool) and node.get("zIndex") != 0:
            jc_node["zIndex"] = int(node["zIndex"])
        if node.get("locked"):
            jc_node["locked"] = True
        if node.get("collapsed"):
            jc_node["collapsed"] = True

        node_sa = _build_export_node_style_attributes(node)
        if node_sa:
            jc_node["styleAttributes"] = node_sa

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

        _preserve_unknown_keys(node, jc_node, _INTERNAL_NODE_KEYS)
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

        edge_sa = _build_export_edge_style_attributes(edge)
        if edge_sa:
            jc_edge["styleAttributes"] = edge_sa

        edge_meta: dict[str, Any] = {}
        for key in _EDGE_SEMPKM_KEYS:
            if key in edge and edge[key] is not None:
                edge_meta[key] = edge[key]
        if edge_meta:
            jc_edge["sempkm"] = edge_meta

        _preserve_unknown_keys(edge, jc_edge, _INTERNAL_EDGE_KEYS)
        jc_edges.append(jc_edge)

    result: dict[str, Any] = {
        "nodes": jc_nodes,
        "edges": jc_edges,
    }

    if isinstance(doc.get("metadata"), dict):
        result["metadata"] = copy.deepcopy(doc["metadata"])

    doc_meta: dict[str, Any] = {}
    if name:
        doc_meta["name"] = name
    if isinstance(doc.get("viewport"), dict):
        doc_meta["viewport"] = doc["viewport"]
    if doc.get("schemaVersion"):
        doc_meta["schemaVersion"] = doc["schemaVersion"]
    for key in _DOC_SEMPKM_KEYS:
        if doc.get(key) is not None:
            doc_meta[key] = copy.deepcopy(doc[key])
    if doc_meta:
        result["sempkm"] = doc_meta

    _preserve_unknown_keys(doc, result, _INTERNAL_DOC_KEYS)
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
            for key in (
                "queryConfig",
                "assertConfig",
                "collapsed",
                "expandedHeight",
                "parentFrameId",
                "zIndex",
                "locked",
                "refreshPolicy",
                "layout",
                "layoutConfig",
                "parkingStripIds",
                "ghostedNodeIds",
                "keptNodeIds",
                "tentative",
                "provenance",
                "lensMode",
            ):
                if sempkm_meta.get(key) is not None:
                    frame[key] = sempkm_meta[key]
            _apply_import_node_style_attributes(raw, frame)
            _preserve_unknown_keys(raw, frame, _KNOWN_JC_NODE_KEYS)
            frames.append(frame)
            continue

        # Standard text / file / link / image node
        width = _coerce_number(raw.get("width"), 260)
        height = _coerce_number(raw.get("height"), 160)

        file_path = str(raw.get("file") or sempkm_meta.get("file") or "").strip()
        subpath = str(raw.get("subpath") or sempkm_meta.get("subpath") or "").strip()
        url_val = str(raw.get("url") or sempkm_meta.get("url") or "").strip()

        if raw_type == "file":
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
            # Plain JSON Canvas card -> Ephemeral Draft / file / image / link / shape / restored special node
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

        _apply_import_node_style_attributes(raw, node)
        _preserve_unknown_keys(raw, node, _KNOWN_JC_NODE_KEYS)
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

        _apply_import_edge_style_attributes(raw_edge, edge)
        _preserve_unknown_keys(raw_edge, edge, _KNOWN_JC_EDGE_KEYS)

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
                edge.setdefault("predicate", None)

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
    for key in _DOC_SEMPKM_KEYS:
        val = top_meta.get(key)
        if val is None:
            continue
        if key == "inkStrokes":
            if isinstance(val, list):
                valid_strokes = [
                    copy.deepcopy(st)
                    for st in val
                    if isinstance(st, dict) and isinstance(st.get("points"), list)
                ]
                if valid_strokes:
                    document[key] = valid_strokes
            continue
        if key == "opLog":
            if isinstance(val, list):
                valid_ops = [
                    copy.deepcopy(op)
                    for op in val
                    if isinstance(op, dict) and op.get("opId") and op.get("kind")
                ]
                if valid_ops:
                    document[key] = valid_ops
            continue
        if key == "dismissedNudges":
            if isinstance(val, list):
                valid_nudges = [str(n) for n in val if isinstance(n, str) and n]
                if valid_nudges:
                    document[key] = valid_nudges
            continue
        document[key] = copy.deepcopy(val)
    if isinstance(json_canvas.get("metadata"), dict):
        document["metadata"] = copy.deepcopy(json_canvas["metadata"])
    _preserve_unknown_keys(json_canvas, document, _KNOWN_JC_TOP_KEYS)

    stats = {
        "node_count": len(nodes),
        "edge_count": len(edges),
        "frame_count": len(frames),
    }
    return document, stats
