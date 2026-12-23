"""Fields block for object pages: edit the open object's own properties in place.

Model-agnostic. ``groups`` is a list of ``{"title"?, "help"?, "fields": [...]}``.
A field is one of:

- ``{"property", "label", "help"?, "kind"}`` with kind ``text`` (default), ``line``
  or ``rating`` (``max``, default 5)
- ``{"property", "label", "kind": "checks", "options": [...]}``: ticked options are
  stored as the property's values, so one property can span several groups
- ``{"question": "..."}``: the answer is its own object, described by the
  block's ``answers`` ``{"item_class", "link_property", "answer_property"}``;
  the question is that object's title

Read-only: the browser writes through ``POST /api/commands``.
"""

from __future__ import annotations

from typing import Any

from app.dashboard.checkin import DCTERMS_TITLE, _rows
from app.rdf.namespaces import CURRENT_GRAPH
from app.sparql.builder import safe_iri

KINDS = {"text", "line", "rating", "checks"}


def _all_fields(config: dict[str, Any]) -> list[dict[str, Any]]:
    return [f for g in config["groups"] for f in g["fields"]]


def validate_fields_config(config: dict[str, Any]) -> None:
    """Raise ``ValueError`` when the config cannot be rendered."""
    groups = config.get("groups")
    if not isinstance(groups, list) or not groups or not all(
        isinstance(g, dict) and isinstance(g.get("fields"), list) for g in groups
    ):
        raise ValueError("fields config needs 'groups', each with a 'fields' list")
    for field in _all_fields(config):
        if field.get("question"):
            for key in ("item_class", "link_property", "answer_property"):
                safe_iri((config.get("answers") or {}).get(key) or "")
            continue
        safe_iri(field.get("property") or "")
        if not field.get("label") or field.get("kind", "text") not in KINDS:
            raise ValueError("Each field needs a 'label' and a known 'kind'")
        if field.get("kind") == "checks" and not field.get("options"):
            raise ValueError(f"Field '{field['label']}' needs 'options'")


async def load_fields(client: Any, config: dict[str, Any], iri: str) -> dict[str, Any]:
    """Stored ``values`` ``{property: [text]}`` and ``answers`` ``{question: {iri, text}}``."""
    graph, subject = safe_iri(CURRENT_GRAPH), safe_iri(iri)
    wanted = {f["property"] for f in _all_fields(config) if f.get("property")}
    values: dict[str, list[str]] = {}
    for row in _rows(await client.query(
        f"SELECT ?p ?o WHERE {{ GRAPH {graph} {{ {subject} ?p ?o }} }}"
    )):
        if row["p"] in wanted:
            values.setdefault(row["p"], []).append(row["o"])
    answers: dict[str, dict[str, str]] = {}
    if any(f.get("question") for f in _all_fields(config)):
        spec = config["answers"]
        for row in _rows(await client.query(
            f"SELECT ?s ?q ?a WHERE {{ GRAPH {graph} {{ ?s a {safe_iri(spec['item_class'])} ; "
            f"{safe_iri(spec['link_property'])} {subject} ; <{DCTERMS_TITLE}> ?q . "
            f"OPTIONAL {{ ?s {safe_iri(spec['answer_property'])} ?a }} }} }} ORDER BY ?s"
        )):
            answers.setdefault(row["q"], {"iri": row["s"], "text": row.get("a", "")})
    return {"values": values, "answers": answers}
