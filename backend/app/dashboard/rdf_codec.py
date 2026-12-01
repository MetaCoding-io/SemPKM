"""Lossless RDF (Turtle / JSON-LD) serialization and import for dashboards.

Maps SemPKM block-based dashboards and custom multi-object ``form-group``
screens onto a clean RDF vocabulary in the ``urn:sempkm:`` namespace:

- ``sempkm:Dashboard`` — top-level dashboard / custom screen definition
- ``sempkm:Block`` — GridStack or legacy block with type, geometry, config
- ``sempkm:FormSlot`` — slot inside a ``form-group`` block (targetClass,
  colSpan, repeatable, curated fields, widget overrides, defaults)
- ``sempkm:SlotField`` — ordered field entry with optional widget & default
- ``sempkm:FormEdge`` — relationship edge linking two ``sempkm:FormSlot``s
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import DCTERMS, RDF, RDFS, XSD

from app.dashboard.models import VALID_LAYOUTS
from app.dashboard.registry import BLOCK_REGISTRY
from app.dashboard.service import DashboardData

SEMPKM = Namespace("urn:sempkm:")
DASH_BASE = "urn:sempkm:dashboard:"

_TURTLE_TYPES = {"turtle", "ttl", "text/turtle"}
_JSONLD_TYPES = {"json-ld", "jsonld", "application/ld+json"}


def _is_iri(value: str) -> bool:
    return value.startswith(("http://", "https://", "urn:"))


def _term_for_iri_or_literal(value: str) -> URIRef | Literal:
    if _is_iri(value):
        return URIRef(value)
    return Literal(value, datatype=XSD.string)


def _encode_typed_value(value: Any) -> tuple[str, str]:
    if isinstance(value, bool):
        return ("bool", "true" if value else "false")
    if isinstance(value, int):
        return ("int", str(value))
    if isinstance(value, float):
        return ("float", repr(value))
    if isinstance(value, str):
        return ("str", value)
    return ("json", json.dumps(value, separators=(",", ":"), sort_keys=True))


def _decode_typed_value(value_type: str, raw: str) -> Any:
    if value_type == "bool":
        return raw.lower() == "true"
    if value_type == "int":
        return int(raw)
    if value_type == "float":
        return float(raw)
    if value_type == "json":
        return json.loads(raw)
    return raw


def _first_str(graph: Graph, subj: URIRef, pred: URIRef) -> str | None:
    for obj in graph.objects(subj, pred):
        return str(obj)
    return None


def _first_int(graph: Graph, subj: URIRef, pred: URIRef) -> int | None:
    for obj in graph.objects(subj, pred):
        try:
            return int(str(obj))
        except (TypeError, ValueError):
            return None
    return None


def _first_bool(graph: Graph, subj: URIRef, pred: URIRef) -> bool | None:
    for obj in graph.objects(subj, pred):
        if hasattr(obj, "toPython"):
            py = obj.toPython()
            if isinstance(py, bool):
                return py
        return str(obj).lower() == "true"
    return None


def dashboard_to_graph(dashboard: DashboardData | dict[str, Any]) -> Graph:
    """Convert a ``DashboardData`` or dashboard dict to an ``rdflib.Graph``."""
    if isinstance(dashboard, DashboardData):
        dash_id = dashboard.id or str(uuid.uuid4())
        name = dashboard.name
        description = dashboard.description or ""
        layout = dashboard.layout
        blocks = dashboard.blocks or []
        source_model = dashboard.source_model
    else:
        dash_id = str(dashboard.get("id") or uuid.uuid4())
        name = str(dashboard.get("name") or "")
        description = str(dashboard.get("description") or "")
        layout = str(dashboard.get("layout") or "gridstack")
        blocks = list(dashboard.get("blocks") or [])
        source_model = dashboard.get("source_model")

    g = Graph()
    g.bind("sempkm", SEMPKM)
    g.bind("dcterms", DCTERMS)
    g.bind("rdfs", RDFS)
    g.bind("xsd", XSD)

    dash_uri = URIRef(f"{DASH_BASE}{dash_id}")
    g.add((dash_uri, RDF.type, SEMPKM.Dashboard))
    g.add((dash_uri, SEMPKM.dashboardId, Literal(dash_id, datatype=XSD.string)))
    g.add((dash_uri, DCTERMS.title, Literal(name, datatype=XSD.string)))
    g.add((dash_uri, RDFS.label, Literal(name, datatype=XSD.string)))
    if description:
        g.add((dash_uri, DCTERMS.description, Literal(description, datatype=XSD.string)))
    g.add((dash_uri, SEMPKM.layout, Literal(layout, datatype=XSD.string)))
    if source_model:
        g.add((dash_uri, SEMPKM.sourceModel, Literal(str(source_model), datatype=XSD.string)))

    for b_idx, block in enumerate(blocks):
        block_uri = URIRef(f"{DASH_BASE}{dash_id}:block:{b_idx}")
        block_type = str(block.get("type") or "divider")
        g.add((dash_uri, SEMPKM.hasBlock, block_uri))
        g.add((block_uri, RDF.type, SEMPKM.Block))
        g.add((block_uri, SEMPKM.blockOrder, Literal(b_idx, datatype=XSD.integer)))
        g.add((block_uri, SEMPKM.blockType, Literal(block_type, datatype=XSD.string)))

        for pos_key, pred in (
            ("x", SEMPKM.gridX),
            ("y", SEMPKM.gridY),
            ("w", SEMPKM.gridW),
            ("h", SEMPKM.gridH),
        ):
            if pos_key in block and block[pos_key] is not None:
                g.add((block_uri, pred, Literal(int(block[pos_key]), datatype=XSD.integer)))

        if "slot" in block and block["slot"] is not None:
            g.add((block_uri, SEMPKM.gridSlot, Literal(str(block["slot"]), datatype=XSD.string)))

        config = block.get("config") or {}
        if block_type == "form-group":
            _encode_form_group_block(g, block_uri, dash_id, b_idx, config)
        else:
            _encode_generic_config(g, block_uri, f"{DASH_BASE}{dash_id}:block:{b_idx}", config)

    return g


def _encode_generic_config(
    g: Graph,
    parent_uri: URIRef,
    base_uri: str,
    config: dict[str, Any],
    *,
    skip_keys: frozenset[str] = frozenset(),
) -> None:
    c_idx = 0
    for key in sorted(config.keys()):
        if key in skip_keys:
            continue
        val = config[key]
        cfg_uri = URIRef(f"{base_uri}:cfg:{c_idx}")
        c_idx += 1
        val_type, val_str = _encode_typed_value(val)
        g.add((parent_uri, SEMPKM.hasConfigEntry, cfg_uri))
        g.add((cfg_uri, RDF.type, SEMPKM.ConfigEntry))
        g.add((cfg_uri, SEMPKM.configKey, Literal(str(key), datatype=XSD.string)))
        g.add((cfg_uri, SEMPKM.configValueType, Literal(val_type, datatype=XSD.string)))
        g.add((cfg_uri, SEMPKM.configValue, Literal(val_str, datatype=XSD.string)))


def _encode_form_group_block(
    g: Graph,
    block_uri: URIRef,
    dash_id: str,
    b_idx: int,
    config: dict[str, Any],
) -> None:
    if "submit_label" in config and config["submit_label"] is not None:
        g.add((block_uri, SEMPKM.submitLabel, Literal(str(config["submit_label"]), datatype=XSD.string)))
    if "columns" in config and config["columns"] is not None:
        g.add((block_uri, SEMPKM.columns, Literal(int(config["columns"]), datatype=XSD.integer)))

    slots = config.get("slots") or []
    for s_idx, slot in enumerate(slots):
        slot_uri = URIRef(f"{DASH_BASE}{dash_id}:block:{b_idx}:slot:{s_idx}")
        g.add((block_uri, SEMPKM.hasSlot, slot_uri))
        g.add((slot_uri, RDF.type, SEMPKM.FormSlot))
        g.add((slot_uri, SEMPKM.slotOrder, Literal(s_idx, datatype=XSD.integer)))
        g.add((slot_uri, SEMPKM.slotName, Literal(str(slot.get("name", "")), datatype=XSD.string)))

        target_class = str(slot.get("target_class", ""))
        if target_class:
            g.add((slot_uri, SEMPKM.targetClass, _term_for_iri_or_literal(target_class)))

        if "label" in slot and slot["label"] is not None:
            g.add((slot_uri, SEMPKM.slotLabel, Literal(str(slot["label"]), datatype=XSD.string)))
        if "col_span" in slot and slot["col_span"] is not None:
            g.add((slot_uri, SEMPKM.colSpan, Literal(int(slot["col_span"]), datatype=XSD.integer)))
        if "repeatable" in slot:
            g.add((slot_uri, SEMPKM.repeatable, Literal(bool(slot["repeatable"]), datatype=XSD.boolean)))
        if "min_rows" in slot and slot["min_rows"] is not None:
            g.add((slot_uri, SEMPKM.minRows, Literal(int(slot["min_rows"]), datatype=XSD.integer)))
        if "max_rows" in slot and slot["max_rows"] is not None:
            g.add((slot_uri, SEMPKM.maxRows, Literal(int(slot["max_rows"]), datatype=XSD.integer)))

        has_fields_key = "fields" in slot and slot["fields"] is not None
        g.add((slot_uri, SEMPKM.hasCuratedFields, Literal(has_fields_key, datatype=XSD.boolean)))

        fields_list: list[str] = list(slot.get("fields") or [])
        widgets_map: dict[str, str] = dict(slot.get("widgets") or {})
        options_map: dict[str, Any] = dict(slot.get("widget_options") or {})
        defaults_map: dict[str, Any] = dict(slot.get("defaults") or {})

        ordered_paths: list[tuple[str, bool]] = [(p, True) for p in fields_list]
        seen = set(fields_list)
        for extra_map in (widgets_map, options_map, defaults_map):
            for p in extra_map.keys():
                if p not in seen:
                    seen.add(p)
                    ordered_paths.append((p, False))

        for f_idx, (path, in_subset) in enumerate(ordered_paths):
            field_uri = URIRef(
                f"{DASH_BASE}{dash_id}:block:{b_idx}:slot:{s_idx}:field:{f_idx}"
            )
            g.add((slot_uri, SEMPKM.hasField, field_uri))
            g.add((field_uri, RDF.type, SEMPKM.SlotField))
            g.add((field_uri, SEMPKM.fieldOrder, Literal(f_idx, datatype=XSD.integer)))
            g.add((field_uri, SEMPKM.fieldPath, _term_for_iri_or_literal(path)))
            g.add((field_uri, SEMPKM.inFieldSubset, Literal(in_subset, datatype=XSD.boolean)))
            if path in widgets_map:
                g.add((field_uri, SEMPKM.widget, Literal(str(widgets_map[path]), datatype=XSD.string)))
            if path in defaults_map:
                def_type, def_str = _encode_typed_value(defaults_map[path])
                g.add((field_uri, SEMPKM.defaultValueType, Literal(def_type, datatype=XSD.string)))
                g.add((field_uri, SEMPKM.defaultValue, Literal(def_str, datatype=XSD.string)))
            if path in options_map:
                g.add((
                    field_uri,
                    SEMPKM.widgetOptionsJson,
                    Literal(json.dumps(options_map[path], separators=(",", ":"), sort_keys=True), datatype=XSD.string),
                ))

    edges = config.get("edges") or []
    for e_idx, edge in enumerate(edges):
        edge_uri = URIRef(f"{DASH_BASE}{dash_id}:block:{b_idx}:edge:{e_idx}")
        g.add((block_uri, SEMPKM.hasEdge, edge_uri))
        g.add((edge_uri, RDF.type, SEMPKM.FormEdge))
        g.add((edge_uri, SEMPKM.edgeOrder, Literal(e_idx, datatype=XSD.integer)))

        uses_legacy = "source" in edge and "source_slot" not in edge
        src = str(edge.get("source_slot") or edge.get("source") or "")
        tgt = str(edge.get("target_slot") or edge.get("target") or "")
        pred = str(edge.get("predicate") or "")
        if uses_legacy:
            g.add((edge_uri, SEMPKM.usesLegacyKeys, Literal(True, datatype=XSD.boolean)))
        if src:
            g.add((edge_uri, SEMPKM.sourceSlot, Literal(src, datatype=XSD.string)))
        if tgt:
            g.add((edge_uri, SEMPKM.targetSlot, Literal(tgt, datatype=XSD.string)))
        if pred:
            g.add((edge_uri, SEMPKM.edgePredicate, _term_for_iri_or_literal(pred)))

    _encode_generic_config(
        g,
        block_uri,
        f"{DASH_BASE}{dash_id}:block:{b_idx}",
        config,
        skip_keys=frozenset({"slots", "edges", "submit_label", "columns"}),
    )


def normalize_rdf_format(rdf_format: str | None) -> str:
    """Normalize format aliases to ``'turtle'`` or ``'json-ld'``."""
    fmt = (rdf_format or "turtle").strip().lower().split(";")[0].strip()
    if fmt in _TURTLE_TYPES:
        return "turtle"
    if fmt in _JSONLD_TYPES:
        return "json-ld"
    raise ValueError(
        f"Unsupported RDF format '{rdf_format}'. Must be 'turtle' or 'json-ld'."
    )


def serialize_dashboard_rdf(
    dashboard: DashboardData | dict[str, Any],
    rdf_format: str = "turtle",
) -> tuple[str, str]:
    """Serialize *dashboard* to Turtle or JSON-LD.

    Returns ``(serialized_text, media_type)``.
    """
    fmt = normalize_rdf_format(rdf_format)
    graph = dashboard_to_graph(dashboard)
    if fmt == "json-ld":
        text = graph.serialize(format="json-ld", indent=2)
        return (text, "application/ld+json")
    text = graph.serialize(format="turtle")
    return (text, "text/turtle")


def _detect_rdf_format(data: str, rdf_format: str | None) -> str:
    if rdf_format and rdf_format.strip().lower() != "auto":
        return normalize_rdf_format(rdf_format)
    stripped = data.lstrip()
    if stripped.startswith(("{", "[")):
        return "json-ld"
    return "turtle"


def _decode_generic_config(graph: Graph, parent_uri: URIRef) -> dict[str, Any]:
    config: dict[str, Any] = {}
    for cfg_node in graph.objects(parent_uri, SEMPKM.hasConfigEntry):
        if not isinstance(cfg_node, URIRef):
            continue
        key = _first_str(graph, cfg_node, SEMPKM.configKey)
        val_raw = _first_str(graph, cfg_node, SEMPKM.configValue)
        val_type = _first_str(graph, cfg_node, SEMPKM.configValueType) or "str"
        if key is not None and val_raw is not None:
            config[key] = _decode_typed_value(val_type, val_raw)
    return config


def _decode_form_group_block(graph: Graph, block_uri: URIRef) -> dict[str, Any]:
    config = _decode_generic_config(graph, block_uri)

    submit_label = _first_str(graph, block_uri, SEMPKM.submitLabel)
    if submit_label is not None:
        config["submit_label"] = submit_label
    columns = _first_int(graph, block_uri, SEMPKM.columns)
    if columns is not None:
        config["columns"] = columns

    slot_nodes = []
    for s_node in graph.objects(block_uri, SEMPKM.hasSlot):
        if isinstance(s_node, URIRef):
            order = _first_int(graph, s_node, SEMPKM.slotOrder)
            slot_nodes.append((order if order is not None else 0, s_node))
    slot_nodes.sort(key=lambda item: item[0])

    slots: list[dict[str, Any]] = []
    for _, s_node in slot_nodes:
        slot: dict[str, Any] = {
            "name": _first_str(graph, s_node, SEMPKM.slotName) or "",
            "target_class": _first_str(graph, s_node, SEMPKM.targetClass) or "",
        }
        slot_label = _first_str(graph, s_node, SEMPKM.slotLabel)
        if slot_label is not None:
            slot["label"] = slot_label
        col_span = _first_int(graph, s_node, SEMPKM.colSpan)
        if col_span is not None:
            slot["col_span"] = col_span
        repeatable = _first_bool(graph, s_node, SEMPKM.repeatable)
        if repeatable is not None:
            slot["repeatable"] = repeatable
        min_rows = _first_int(graph, s_node, SEMPKM.minRows)
        if min_rows is not None:
            slot["min_rows"] = min_rows
        max_rows = _first_int(graph, s_node, SEMPKM.maxRows)
        if max_rows is not None:
            slot["max_rows"] = max_rows

        has_curated_fields = _first_bool(graph, s_node, SEMPKM.hasCuratedFields)
        field_nodes = []
        for f_node in graph.objects(s_node, SEMPKM.hasField):
            if isinstance(f_node, URIRef):
                f_order = _first_int(graph, f_node, SEMPKM.fieldOrder)
                field_nodes.append((f_order if f_order is not None else 0, f_node))
        field_nodes.sort(key=lambda item: item[0])

        fields: list[str] = []
        widgets: dict[str, str] = {}
        defaults: dict[str, Any] = {}
        widget_options: dict[str, Any] = {}

        for _, f_node in field_nodes:
            path = _first_str(graph, f_node, SEMPKM.fieldPath)
            if not path:
                continue
            in_subset = _first_bool(graph, f_node, SEMPKM.inFieldSubset)
            if in_subset is not False:
                fields.append(path)
            widget = _first_str(graph, f_node, SEMPKM.widget)
            if widget:
                widgets[path] = widget
            def_val = _first_str(graph, f_node, SEMPKM.defaultValue)
            if def_val is not None:
                def_type = _first_str(graph, f_node, SEMPKM.defaultValueType) or "str"
                defaults[path] = _decode_typed_value(def_type, def_val)
            opts_raw = _first_str(graph, f_node, SEMPKM.widgetOptionsJson)
            if opts_raw:
                widget_options[path] = json.loads(opts_raw)

        if has_curated_fields or fields:
            slot["fields"] = fields
        if widgets:
            slot["widgets"] = widgets
        if defaults:
            slot["defaults"] = defaults
        if widget_options:
            slot["widget_options"] = widget_options

        slots.append(slot)

    edge_nodes = []
    for e_node in graph.objects(block_uri, SEMPKM.hasEdge):
        if isinstance(e_node, URIRef):
            e_order = _first_int(graph, e_node, SEMPKM.edgeOrder)
            edge_nodes.append((e_order if e_order is not None else 0, e_node))
    edge_nodes.sort(key=lambda item: item[0])

    edges: list[dict[str, Any]] = []
    for _, e_node in edge_nodes:
        src = _first_str(graph, e_node, SEMPKM.sourceSlot) or ""
        tgt = _first_str(graph, e_node, SEMPKM.targetSlot) or ""
        pred = _first_str(graph, e_node, SEMPKM.edgePredicate) or ""
        uses_legacy = _first_bool(graph, e_node, SEMPKM.usesLegacyKeys)
        if uses_legacy:
            edges.append({"source": src, "target": tgt, "predicate": pred})
        else:
            edges.append({"source_slot": src, "target_slot": tgt, "predicate": pred})

    config["slots"] = slots
    config["edges"] = edges
    return config


def parse_dashboard_rdf(
    data: str,
    rdf_format: str = "auto",
) -> dict[str, Any]:
    """Parse Turtle or JSON-LD RDF into a validated dashboard creation payload.

    Returns ``{"name", "description", "layout", "blocks", "source_model"}``.
    Raises ``ValueError`` if parsing or schema validation fails.
    """
    if not isinstance(data, str) or not data.strip():
        raise ValueError("RDF payload must be a non-empty string")

    fmt = _detect_rdf_format(data, rdf_format)
    graph = Graph()
    try:
        graph.parse(data=data, format=fmt)
    except Exception as exc:
        raise ValueError(f"Failed to parse {fmt} RDF payload: {exc}") from exc

    dash_nodes = [
        subj for subj in graph.subjects(RDF.type, SEMPKM.Dashboard)
        if isinstance(subj, URIRef)
    ]
    if not dash_nodes:
        raise ValueError("RDF graph does not contain a sempkm:Dashboard resource")

    dash_uri = dash_nodes[0]
    name = (
        _first_str(graph, dash_uri, DCTERMS.title)
        or _first_str(graph, dash_uri, RDFS.label)
        or ""
    ).strip()
    if not name:
        raise ValueError("sempkm:Dashboard resource is missing dcterms:title / rdfs:label")

    description = _first_str(graph, dash_uri, DCTERMS.description) or ""
    layout = _first_str(graph, dash_uri, SEMPKM.layout) or "gridstack"
    if layout not in VALID_LAYOUTS:
        raise ValueError(f"Invalid dashboard layout '{layout}' in RDF")

    source_model = _first_str(graph, dash_uri, SEMPKM.sourceModel)

    block_nodes = []
    for b_node in graph.objects(dash_uri, SEMPKM.hasBlock):
        if isinstance(b_node, URIRef):
            order = _first_int(graph, b_node, SEMPKM.blockOrder)
            block_nodes.append((order if order is not None else 0, b_node))
    block_nodes.sort(key=lambda item: item[0])

    blocks: list[dict[str, Any]] = []
    for _, b_node in block_nodes:
        block_type = _first_str(graph, b_node, SEMPKM.blockType)
        if not block_type:
            raise ValueError("sempkm:Block is missing sempkm:blockType")

        if block_type == "form-group":
            config = _decode_form_group_block(graph, b_node)
        else:
            config = _decode_generic_config(graph, b_node)

        block: dict[str, Any] = {
            "type": block_type,
            "config": config,
        }
        for pos_key, pred in (
            ("x", SEMPKM.gridX),
            ("y", SEMPKM.gridY),
            ("w", SEMPKM.gridW),
            ("h", SEMPKM.gridH),
        ):
            pos_val = _first_int(graph, b_node, pred)
            if pos_val is not None:
                block[pos_key] = pos_val

        grid_slot = _first_str(graph, b_node, SEMPKM.gridSlot)
        if grid_slot is not None:
            block["slot"] = grid_slot

        BLOCK_REGISTRY.validate_block(block)
        if layout == "gridstack" and "x" in block:
            BLOCK_REGISTRY.validate_position(block)
        blocks.append(block)

    return {
        "name": name,
        "description": description,
        "layout": layout,
        "blocks": blocks,
        "source_model": source_model,
    }
