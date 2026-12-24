"""Task list dashboard block: Today / Next 7 days / Waiting / All open / Done today.

Model-agnostic: every class and property comes from the block config.

- ``item_class``, ``done_property``, ``date_property`` (when to do it): required
- ``completed_property``: the ``xsd:date`` stamped when an item is ticked off
- ``status_property`` with ``active_status`` / ``waiting_status`` values
- ``priority_property`` with ``priority_order`` (highest first)
- ``parent_property``: a linked object shown beside the title (e.g. a project)

Read-only, like ``checkin``: the browser writes through ``POST /api/commands``.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.dashboard.checkin import DCTERMS_TITLE, _rows
from app.rdf.namespaces import CURRENT_GRAPH
from app.sparql.builder import safe_iri

UPCOMING_DAYS = 7
REQUIRED_IRIS = ("item_class", "done_property", "date_property")
OPTIONAL_IRIS = (
    "completed_property", "status_property", "priority_property", "parent_property",
)


def validate_tasklist_config(config: dict[str, Any]) -> None:
    """Raise ``ValueError`` when required IRIs are missing or any IRI is unsafe."""
    for key in REQUIRED_IRIS:
        if not config.get(key):
            raise ValueError(f"task-list config key '{key}' is required")
    for key in (*REQUIRED_IRIS, *OPTIONAL_IRIS):
        if config.get(key):
            safe_iri(config[key])
    if not isinstance(config.get("priority_order", []), list):
        raise ValueError("task-list config key 'priority_order' must be a list")


async def load_tasks(
    client: Any, config: dict[str, Any], today: date, subjects: set[str] | None = None
) -> list[dict[str, Any]]:
    """Return the tabs, each ``{"key", "label", "items", "empty"}``, for *today*.

    *subjects* limits the list to those item IRIs.
    """
    validate_tasklist_config(config)
    optional = [f"OPTIONAL {{ ?item <{DCTERMS_TITLE}> ?title }}"]
    for var, key in (
        ("done", "done_property"), ("rawDate", "date_property"),
        ("rawCompleted", "completed_property"), ("status", "status_property"),
        ("priority", "priority_property"),
    ):
        if config.get(key):
            optional.append(f"OPTIONAL {{ ?item {safe_iri(config[key])} ?{var} }}")
    if config.get("parent_property"):
        optional.append(
            f"OPTIONAL {{ ?item {safe_iri(config['parent_property'])} ?parent . "
            f"OPTIONAL {{ ?parent <{DCTERMS_TITLE}> ?parentTitle }} }}"
        )
    # Old finished items are dropped in the query so the list stays quick for years.
    completed = (
        f'SUBSTR(STR(?rawCompleted), 1, 10) = "{today.isoformat()}"'
        if config.get("completed_property") else "false"
    )
    rows = _rows(await client.query(
        f"SELECT * WHERE {{ GRAPH {safe_iri(CURRENT_GRAPH)} {{ "
        f"?item a {safe_iri(config['item_class'])} . {' '.join(optional)} "
        f'FILTER(!BOUND(?done) || STR(?done) != "true" || '
        f"(BOUND(?rawCompleted) && {completed})) }} }}"
    ))

    ranks = {name: i for i, name in enumerate(config.get("priority_order", []))}
    iso_today = today.isoformat()
    tasks: dict[str, dict[str, Any]] = {}
    for row in rows:
        if subjects is not None and row["item"] not in subjects:
            continue
        do_date = row.get("rawDate", "")[:10]
        done = row.get("done") == "true"
        tasks.setdefault(row["item"], {
            "iri": row["item"],
            "title": row.get("title") or row["item"],
            "done": done,
            "date": do_date,
            "overdue": bool(do_date) and do_date < iso_today and not done,
            "status": row.get("status", ""),
            "priority": row.get("priority", ""),
            "parent": row.get("parent", ""),
            "parent_title": row.get("parentTitle", ""),
        })

    def by_priority(t: dict[str, Any]) -> tuple:
        return (ranks.get(t["priority"], len(ranks)), t["date"] or "9999", t["title"].lower())

    def by_date(t: dict[str, Any]) -> tuple:
        return (t["date"] or "9999", ranks.get(t["priority"], len(ranks)), t["title"].lower())

    open_tasks = [t for t in tasks.values() if not t["done"]]
    has_status = bool(config.get("status_property"))
    active_status = config.get("active_status", "Active")
    active = [t for t in open_tasks if not has_status or t["status"] == active_status]
    horizon = (today + timedelta(days=UPCOMING_DAYS)).isoformat()

    tabs = [
        {"key": "today", "label": "Today", "empty": "Nothing left for today.",
         "items": sorted((t for t in active if t["date"] and t["date"] <= iso_today),
                         key=by_priority)},
        {"key": "upcoming", "label": f"Next {UPCOMING_DAYS} days",
         "empty": "Nothing scheduled for the coming week.",
         "items": sorted((t for t in active if iso_today < t["date"] <= horizon), key=by_date)},
    ]
    if has_status:
        waiting = config.get("waiting_status", "Waiting")
        tabs.append({"key": "waiting", "label": "Waiting", "empty": "Not waiting on anything.",
                     "items": sorted((t for t in open_tasks if t["status"] == waiting),
                                     key=by_date)})
    tabs.append({"key": "open", "label": "All open", "empty": "No open items.",
                 "items": sorted(open_tasks, key=by_date)})
    if config.get("completed_property"):
        tabs.append({"key": "done", "label": "Done today", "empty": "Nothing finished yet today.",
                     "items": sorted((t for t in tasks.values() if t["done"]),
                                     key=by_priority)})
    return tabs
