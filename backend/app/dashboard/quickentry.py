"""Quick entry dashboard block: type a title, press Enter, get a new object.

Model-agnostic: ``entries`` is a list of boxes, each with

- ``label`` and ``item_class``: required
- ``title_property``: where the typed text goes (default ``dcterms:title``)
- ``properties`` ``{iri: value}``: fixed values every new object gets
- ``date_property``: set to the viewer's local date
- ``link_property``: on an object page, links the new object to the open one
- ``placeholder``, and ``missing``: text shown when ``item_class`` is not installed

The browser writes through ``POST /api/commands``.
"""

from __future__ import annotations

from typing import Any

from app.sparql.builder import safe_iri


def validate_quickentry_config(config: dict[str, Any]) -> None:
    """Raise ``ValueError`` when the config cannot be rendered."""
    entries = config.get("entries")
    if not isinstance(entries, list) or not entries:
        raise ValueError("quick-entry config needs a non-empty 'entries' list")
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("label") or not entry.get("item_class"):
            raise ValueError("Each quick-entry item needs a 'label' and an 'item_class'")
        properties = entry.get("properties", {})
        if not isinstance(properties, dict):
            raise ValueError("quick-entry 'properties' must be a dict")
        for iri in (entry["item_class"], entry.get("title_property"),
                    entry.get("date_property"), entry.get("link_property"), *properties):
            if iri:
                safe_iri(iri)
        if not all(isinstance(v, (str, int, float, bool)) for v in properties.values()):
            raise ValueError("quick-entry property values must be text, numbers or true/false")


async def available_entries(shapes_service: Any, config: dict[str, Any]) -> list[dict[str, Any]]:
    """The entries, each with ``available``: whether its type is installed."""
    return [
        {**e, "available": shapes_service is None
         or await shapes_service.get_form_for_type(e["item_class"]) is not None}
        for e in config["entries"]
    ]
