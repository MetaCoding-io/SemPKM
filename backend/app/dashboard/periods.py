"""Periods dashboard block: open or start this week's (month's, ...) object.

Model-agnostic. ``cycles`` lists the periods from longest to shortest, each with

- ``label``, ``unit`` (``year``, ``quarter``, ``month``, ``week``) and ``item_class``
- ``start_property`` / ``end_property``: ``xsd:date`` bounds of the period
- ``title`` and ``properties`` ``{iri: text}``, which may use ``{start}``, ``{month}``,
  ``{quarter}`` and ``{year}``
- ``parent_property``: links to the period above it in the list

Read-only: each button carries the objects to create, longest period first, and
the browser writes them through ``POST /api/commands``. Weeks start on Monday.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.dashboard.checkin import DCTERMS_TITLE, _rows
from app.rdf.namespaces import CURRENT_GRAPH
from app.sparql.builder import safe_iri

MONTHS = {"month": 1, "quarter": 3, "year": 12}


def validate_periods_config(config: dict[str, Any]) -> None:
    """Raise ``ValueError`` when the config cannot be rendered."""
    cycles = config.get("cycles")
    if not isinstance(cycles, list) or not cycles:
        raise ValueError("periods config needs a non-empty 'cycles' list")
    for cycle in cycles:
        if not isinstance(cycle, dict) or not cycle.get("label") or not cycle.get("title"):
            raise ValueError("Each cycle needs a 'label' and a 'title'")
        if cycle.get("unit") not in ("week", *MONTHS):
            raise ValueError(f"Unknown period unit '{cycle.get('unit')}'")
        for key in ("item_class", "start_property", "end_property"):
            safe_iri(cycle.get(key) or "")
        for iri in (cycle.get("parent_property"), *cycle.get("properties", {})):
            if iri:
                safe_iri(iri)


def period_bounds(unit: str, day: date) -> tuple[date, date]:
    """First and last day of the period containing *day*."""
    if unit == "week":
        start = day - timedelta(days=day.weekday())
        return start, start + timedelta(days=6)
    size = MONTHS[unit]
    start = date(day.year, (day.month - 1) // size * size + 1, 1)
    months = start.month - 1 + size
    return start, date(start.year + months // 12, months % 12 + 1, 1) - timedelta(days=1)


def _fill(text: str, start: date) -> str:
    return (text.replace("{start}", f"{start:%B} {start.day}, {start.year}")
            .replace("{month}", f"{start:%B}")
            .replace("{quarter}", f"Q{(start.month + 2) // 3}")
            .replace("{year}", str(start.year)))


async def load_periods(client: Any, config: dict[str, Any], today: date) -> list[dict[str, Any]]:
    """One row per cycle, shortest first: the current and the next period."""
    validate_periods_config(config)
    cycles = config["cycles"]
    known: list[list[tuple[str, str]]] = []
    for cycle in cycles:
        rows = _rows(await client.query(
            f"SELECT ?s ?start WHERE {{ GRAPH {safe_iri(CURRENT_GRAPH)} {{ "
            f"?s a {safe_iri(cycle['item_class'])} ; {safe_iri(cycle['start_property'])} ?start }} }}"
        ))
        known.append(sorted((r["start"][:10], r["s"]) for r in rows))

    def find(index: int, day: date) -> tuple[date, str]:
        """The period's first day, and its object's IRI if there is one."""
        start, end = period_bounds(cycles[index]["unit"], day)
        # Compare by start date: a hand-made week may start on a Tuesday.
        return start, next((iri for s, iri in known[index]
                            if start.isoformat() <= s <= end.isoformat()), "")

    def plan(index: int, day: date) -> dict[str, Any]:
        """The object's IRI, or everything to create, starting at the longest period."""
        steps: list[dict[str, Any]] = []
        iri = ""
        for i in range(index, -1, -1):
            start, iri = find(i, day)
            if iri:
                break
            cycle = cycles[i]
            steps.insert(0, {
                "type": cycle["item_class"],
                "parent_property": cycle.get("parent_property", ""),
                "properties": {
                    DCTERMS_TITLE: _fill(cycle["title"], start),
                    cycle["start_property"]: start.isoformat(),
                    cycle["end_property"]: period_bounds(cycle["unit"], day)[1].isoformat(),
                    **{k: _fill(v, start) for k, v in cycle.get("properties", {}).items()},
                },
            })
            if not cycle.get("parent_property"):
                break
        title = _fill(cycles[index]["title"], period_bounds(cycles[index]["unit"], day)[0])
        # With steps left, iri is the existing parent of the first one.
        return {"iri": "" if steps else iri, "title": title,
                "parent": iri if steps else "", "create": steps}

    result = []
    for index in range(len(cycles) - 1, -1, -1):
        end = period_bounds(cycles[index]["unit"], today)[1]
        result.append({"label": cycles[index]["label"], "current": plan(index, today),
                       "next": plan(index, end + timedelta(days=1))})
    return result
