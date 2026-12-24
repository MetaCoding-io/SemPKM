"""Sections dashboard block: collapsible sections, each with one or more tabs.

Model-agnostic: rows come from the model's own ViewSpecs, and the block config
says how to present them. A tab is one of:

- a *list*: ``spec_iri`` plus ``layout`` (``table``, ``board`` or ``text``) and
  ``columns`` ``[{"var", "label"?, "as"?}]`` (``as``: text, chip, progress, date)
- an *embed*: ``embed`` with a view reference such as ``generic:calendar:<type>``

List options: ``hide`` / ``only`` ``{var: [values]}``, ``sort`` ``["status",
"-startDate"]``, ``group_by`` (board), ``limit`` and ``empty``. Block-level
``orders`` ``{var: [values]}`` ranks values for sorting and board columns;
``tones`` ``{value: success|info|warning|muted}`` colours chips, and ``labels``
``{value: text}`` replaces stored values such as ``on-hold`` with readable text.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any

from app.sparql.builder import safe_iri

LAYOUTS = {"table", "board", "text", "stats"}
COLUMN_KINDS = {"text", "chip", "progress", "date"}
MAX_ROWS = 500
MAX_RELATED_SCAN = 10_000
MAX_INLINE_SUBJECTS = 200


def validate_sections_config(config: dict[str, Any]) -> None:
    """Raise ``ValueError`` when the config cannot be rendered."""
    sections = config.get("sections")
    if not isinstance(sections, list) or not sections:
        raise ValueError("sections config needs a non-empty 'sections' list")
    for section in sections:
        if not isinstance(section, dict) or not section.get("title"):
            raise ValueError("Each section needs a 'title'")
        tabs = section.get("tabs")
        if not isinstance(tabs, list) or not tabs:
            raise ValueError(f"Section '{section['title']}' needs at least one tab")
        for tab in tabs:
            if not isinstance(tab, dict) or not (tab.get("spec_iri") or tab.get("embed")):
                raise ValueError(f"A tab in '{section['title']}' needs 'spec_iri' or 'embed'")
            if tab.get("layout", "table") not in LAYOUTS:
                raise ValueError(f"Unknown section layout '{tab['layout']}'")
            if tab.get("layout") == "board" and not tab.get("group_by"):
                raise ValueError(f"A board in '{section['title']}' needs 'group_by'")
            for col in tab.get("columns", []):
                if not isinstance(col, dict) or not col.get("var"):
                    raise ValueError(f"A column in '{section['title']}' needs a 'var'")
                if col.get("as", "text") not in COLUMN_KINDS:
                    raise ValueError(f"Unknown column kind '{col['as']}'")


def _limit_to(query: str, subjects: set[str]) -> str:
    """Ask the triplestore only for a short list of subjects instead of scanning them all."""
    if len(subjects) > MAX_INLINE_SUBJECTS:
        return query
    values = " ".join(safe_iri(s) for s in sorted(subjects))
    return re.sub(r"(?i)\bWHERE\s*\{", lambda m: f"{m.group()} VALUES ?s {{ {values} }}", query, count=1)


def _sort_key(value: str, order: list[str]) -> tuple:
    """Listed values first, then numbers, then text."""
    if value in order:
        return (0, order.index(value), "")
    try:
        return (1, float(value), "")
    except ValueError:
        return (2, 0, value.lower())


def arrange_rows(
    rows: list[dict[str, str]], tab: dict[str, Any], orders: dict[str, list[str]]
) -> list[dict[str, str]]:
    """Filter, sort and limit rows. Blank values always sort last."""
    kept = [
        r for r in rows
        if all(r.get(var, "") not in values for var, values in tab.get("hide", {}).items())
        and all(r.get(var, "") in values for var, values in tab.get("only", {}).items())
    ]
    # Python's sort is stable, so applying keys last-to-first gives a multi-key sort.
    for key in reversed([*tab.get("sort", []), "title"]):
        var, descending = key.lstrip("-"), key.startswith("-")
        filled = [r for r in kept if r.get(var)]
        blank = [r for r in kept if not r.get(var)]
        filled.sort(key=lambda r: _sort_key(r[var], orders.get(var, [])), reverse=descending)
        kept = filled + blank
    return kept[: int(tab.get("limit") or MAX_ROWS)]


def group_rows(
    rows: list[dict[str, str]], tab: dict[str, Any], orders: dict[str, list[str]]
) -> list[dict[str, Any]]:
    """Board columns in configured order, then any others, then ungrouped rows."""
    var = tab["group_by"]
    order = orders.get(var, [])
    names = sorted({r[var] for r in rows if r.get(var)}, key=lambda n: _sort_key(n, order))
    groups = [{"name": n, "rows": [r for r in rows if r.get(var) == n]} for n in names]
    loose = [r for r in rows if not r.get(var)]
    return groups + ([{"name": "", "rows": loose}] if loose else [])


async def load_tab(
    view_spec_service: Any, config: dict[str, Any], tab: dict[str, Any], user_id: Any = None,
    subjects: set[str] | None = None,
) -> dict[str, Any]:
    """Run a list tab's ViewSpec and return ``{"rows", "groups", "columns"}``.

    *subjects* limits the rows to those object IRIs.
    """
    spec = await view_spec_service.get_view_spec_by_iri(tab["spec_iri"], user_id=user_id)
    if spec is None:
        raise LookupError(f"View not found: {tab['spec_iri']}")
    if subjects is not None:
        spec = replace(spec, sparql_query=_limit_to(spec.sparql_query, subjects))
    result = {"rows": [], "total": 0} if subjects is not None and not subjects else await view_spec_service.execute_table_query(spec, page_size=MAX_ROWS if subjects is None else MAX_RELATED_SCAN)
    orders = config.get("orders", {})
    found = [r for r in result["rows"] if subjects is None or r["s"] in subjects]
    rows = arrange_rows(found, tab, orders)
    known = set(spec.columns)
    return {
        "rows": rows,
        "groups": group_rows(rows, tab, orders) if tab.get("layout") == "board" else [],
        "columns": [c for c in tab.get("columns", []) if c["var"] in known],
        "truncated": result["total"] > (MAX_ROWS if subjects is None else MAX_RELATED_SCAN),
    }
