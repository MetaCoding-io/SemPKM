"""Extensible renderer registry for view spec rendering.

Provides a module-level registry of renderer types (table, card, graph)
with support for Mental Model custom renderer registration. Models declare
custom renderers in their views JSONLD using sempkm:customRenderer entries
and register them at installation time via register_renderer().

The ViewSpecService consults this registry when resolving which renderer
template to use for a given view spec. The view toolbar dynamically lists
whatever types are registered.
"""

import logging

logger = logging.getLogger(__name__)

# Built-in renderer types. Each entry maps a renderer type string to a dict
# containing at minimum 'type' and 'template' (Jinja2 template path).
RENDERER_REGISTRY: dict[str, dict] = {
    "table": {
        "type": "table",
        "template": "browser/table_view.html",
    },
    "card": {
        "type": "card",
        "template": "browser/card_view.html",
    },
    "graph": {
        "type": "graph",
        "template": "browser/graph_view.html",
    },
    "graph-3d": {
        "type": "graph-3d",
        "template": "browser/graph_3d_view.html",
    },
    "kanban": {
        "type": "kanban",
        "template": "browser/kanban_view.html",
    },
    "quadrant": {
        "type": "quadrant",
        "template": "browser/quadrant_view.html",
    },
    "bmc": {
        "type": "bmc",
        "template": "browser/bmc_view.html",
    },
    "okr": {
        "type": "okr",
        "template": "browser/okr_view.html",
    },
    "decision-matrix": {
        "type": "decision-matrix",
        "template": "browser/decision_matrix_view.html",
    },
    "tree": {
        "type": "tree",
        "template": "browser/tree_view.html",
    },
}


_BUILTIN_RENDERERS: frozenset[str] = frozenset(RENDERER_REGISTRY.keys())

DEFAULT_CUSTOM_ELEMENT_TEMPLATE = "browser/custom_element_view.html"


def register_renderer(type_str: str, handler: dict) -> None:
    """Register a custom renderer type in the registry.

    Called by ModelService during model installation/startup for any custom
    renderers the model declares (e.g., timeline, kanban, zettel-deck).

    Args:
        type_str: The renderer type identifier (e.g., 'zettel-deck').
        handler: Dict with 'type' (str) and 'template' (str) and/or 'element' (str).
    """
    if "type" not in handler or ("template" not in handler and "element" not in handler):
        raise ValueError(
            f"Renderer handler must contain 'type' and 'template' or 'element' keys, got: {handler}"
        )
    normalized = dict(handler)
    if not normalized.get("template"):
        normalized["template"] = DEFAULT_CUSTOM_ELEMENT_TEMPLATE
    RENDERER_REGISTRY[type_str] = normalized
    logger.info(
        "Registered custom renderer: %s -> %s (element=%s, model=%s)",
        type_str,
        normalized.get("template"),
        normalized.get("element"),
        normalized.get("model_id"),
    )


def unregister_renderer(type_str: str) -> bool:
    """Remove a non-builtin custom renderer from the registry."""
    if type_str in _BUILTIN_RENDERERS:
        logger.warning("Refusing to unregister built-in renderer '%s'", type_str)
        return False
    removed = RENDERER_REGISTRY.pop(type_str, None)
    if removed is not None:
        logger.info("Unregistered custom renderer: %s", type_str)
        return True
    return False


def unregister_model_renderers(model_id: str) -> list[str]:
    """Unregister all custom renderers owned by ``model_id``."""
    to_remove = [
        rtype
        for rtype, handler in RENDERER_REGISTRY.items()
        if rtype not in _BUILTIN_RENDERERS and handler.get("model_id") == model_id
    ]
    for rtype in to_remove:
        RENDERER_REGISTRY.pop(rtype, None)
        logger.info("Unregistered custom renderer '%s' for model '%s'", rtype, model_id)
    return to_remove


def sync_model_renderers(model_id: str, renderers: list[dict]) -> list[str]:
    """Replace custom renderers for ``model_id`` with ``renderers``."""
    unregister_model_renderers(model_id)
    registered: list[str] = []
    for rend in renderers:
        rtype = rend.get("type")
        if not rtype:
            continue
        if rtype in _BUILTIN_RENDERERS:
            logger.warning(
                "Model '%s' attempted to override built-in renderer '%s'; skipping",
                model_id,
                rtype,
            )
            continue
        handler = {
            "type": rtype,
            "template": rend.get("template") or DEFAULT_CUSTOM_ELEMENT_TEMPLATE,
            "element": rend.get("element"),
            "model_id": model_id,
            "custom": True,
        }
        register_renderer(rtype, handler)
        registered.append(rtype)
    return registered


def get_renderer(type_str: str) -> dict | None:
    """Return a single registered renderer entry, or None."""
    return RENDERER_REGISTRY.get(type_str)


def get_registered_renderers() -> dict[str, dict]:
    """Return the current registry contents (built-in + model-contributed).

    Returns:
        Dict mapping renderer type strings to handler dicts.
    """
    return dict(RENDERER_REGISTRY)
