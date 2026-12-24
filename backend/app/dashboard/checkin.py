"""Daily check-in dashboard block.

A model-agnostic block that edits *one entry object per day*: a checklist of
item objects (e.g. habits) plus a few scalar fields. Everything it needs comes
from the block config, so any Mental Model can use it:

- ``entry_class`` / ``date_property``: the per-day object and its ``xsd:date``
- ``item_class`` / ``done_property``: checklist items, and entry -> item links
- ``item_flag_property``: only items with this set to ``true`` are listed
- ``item_order_property``: optional numeric sort key
- ``fields``: ``[{"property", "label", "min"?, "max"?, "step"?, "type"?}]``;
  a number unless ``type`` is ``"text"``
- ``starter_items``: titles offered when no items exist yet

This module only reads. The browser writes through ``POST /api/commands``
(``object.upsert``), so every tick is an ordinary, reversible event.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from app.rdf.namespaces import CURRENT_GRAPH
from app.sparql.builder import safe_iri

DCTERMS_TITLE = "http://purl.org/dc/terms/title"
HISTORY_DAYS = 7
REQUIRED_IRIS = (
    "entry_class",
    "date_property",
    "item_class",
    "done_property",
    "item_flag_property",
)


@dataclass
class CheckinState:
    """Everything the check-in template needs for one day."""

    day: date
    entry_iri: str
    exists: bool
    items: list[dict[str, Any]] = field(default_factory=list)
    fields: list[dict[str, Any]] = field(default_factory=list)
    history: list[dict[str, Any]] = field(default_factory=list)

    @property
    def percent(self) -> int:
        return percent_done(
            {i["iri"] for i in self.items if i["done"]}, {i["iri"] for i in self.items}
        )


def percent_done(done: set[str], tracked: set[str]) -> int:
    """Share of currently tracked items that are done, as a whole percent."""
    return round(100 * len(done & tracked) / len(tracked)) if tracked else 0


def validate_checkin_config(config: dict[str, Any]) -> None:
    """Raise ``ValueError`` when required IRIs are missing or any IRI is unsafe."""
    for key in REQUIRED_IRIS:
        if not config.get(key):
            raise ValueError(f"daily-checkin config key '{key}' is required")
    for key in (*REQUIRED_IRIS, "item_order_property"):
        if config.get(key):
            safe_iri(config[key])
    for spec in config.get("fields", []):
        if not isinstance(spec, dict) or not spec.get("property"):
            raise ValueError("Each daily-checkin field needs a 'property'")
        safe_iri(spec["property"])
        if spec.get("type", "number") not in ("number", "text"):
            raise ValueError("A daily-checkin field's 'type' is 'number' or 'text'")


def _rows(result: Any) -> list[dict[str, str]]:
    bindings = result.get("results", {}).get("bindings", [])
    return [{k: v["value"] for k, v in row.items()} for row in bindings]


async def load_checkin(
    client: Any, config: dict[str, Any], day: date, base_namespace: str
) -> CheckinState:
    """Load the checklist, the entry for *day*, and the recent history."""
    validate_checkin_config(config)
    graph = safe_iri(CURRENT_GRAPH)
    entry_class = safe_iri(config["entry_class"])
    date_prop = safe_iri(config["date_property"])
    done_prop = safe_iri(config["done_property"])
    order_prop = config.get("item_order_property")
    order_clause = f"OPTIONAL {{ ?item {safe_iri(order_prop)} ?order }}" if order_prop else ""

    item_rows = _rows(await client.query(
        f"SELECT ?item ?title ?order WHERE {{ GRAPH {graph} {{ "
        f"?item a {safe_iri(config['item_class'])} ; "
        f"{safe_iri(config['item_flag_property'])} ?flag . "
        f'FILTER(STR(?flag) = "true") '
        f"OPTIONAL {{ ?item <{DCTERMS_TITLE}> ?title }} {order_clause} }} }}"
    ))
    titles: dict[str, tuple[float, str]] = {}
    for row in item_rows:
        try:
            order = float(row.get("order", "inf"))
        except ValueError:
            order = float("inf")
        titles.setdefault(row["item"], (order, row.get("title") or row["item"]))
    ordered = sorted(titles, key=lambda iri: (titles[iri][0], titles[iri][1].lower()))
    tracked = set(ordered)

    first = day - timedelta(days=HISTORY_DAYS - 1)
    done_rows = _rows(await client.query(
        f"SELECT ?entry ?date ?item WHERE {{ GRAPH {graph} {{ "
        f"?entry a {entry_class} ; {date_prop} ?rawDate . "
        f"BIND(SUBSTR(STR(?rawDate), 1, 10) AS ?date) "
        f'FILTER(?date >= "{first.isoformat()}" && ?date <= "{day.isoformat()}") '
        f"OPTIONAL {{ ?entry {done_prop} ?item }} }} }}"
    ))
    by_date: dict[str, dict[str, set[str]]] = {}
    for row in done_rows:
        done = by_date.setdefault(row["date"], {}).setdefault(row["entry"], set())
        if row.get("item"):
            done.add(row["item"])

    # One entry per day at a predictable IRI; an entry made by hand for the
    # same date is reused instead of creating a second one.
    local_name = config["entry_class"].replace("#", "/").replace(":", "/").rsplit("/", 1)[-1]
    minted = f"{base_namespace.rstrip('/')}/{local_name}/{day.isoformat()}"

    def pick(entries: dict[str, set[str]], preferred: str = "") -> str:
        return preferred if preferred in entries else min(entries)

    today_entries = by_date.get(day.isoformat(), {})
    entry_iri = pick(today_entries, minted) if today_entries else minted
    done_today = today_entries.get(entry_iri, set())

    values: dict[str, str] = {}
    specs = config.get("fields", [])
    if today_entries and specs:
        props = " ".join(safe_iri(s["property"]) for s in specs)
        for row in _rows(await client.query(
            f"SELECT ?p ?v WHERE {{ GRAPH {graph} {{ VALUES ?p {{ {props} }} "
            f"{safe_iri(entry_iri)} ?p ?v }} }}"
        )):
            values.setdefault(row["p"], row["v"])

    history = []
    for offset in range(HISTORY_DAYS):
        d = first + timedelta(days=offset)
        entries = by_date.get(d.isoformat(), {})
        preferred = f"{minted[:-10]}{d.isoformat()}"
        done = entries[pick(entries, preferred)] if entries else set()
        history.append({"date": d, "percent": percent_done(done, tracked)})

    return CheckinState(
        day=day,
        entry_iri=entry_iri,
        exists=bool(today_entries),
        items=[
            {"iri": iri, "title": titles[iri][1], "done": iri in done_today}
            for iri in ordered
        ],
        fields=[{**s, "value": values.get(s["property"], "")} for s in specs],
        history=history,
    )
