"""Object dashboards: the page a Mental Model provides for objects of its types.

A model declares them in the file named by its ``object_dashboards`` entrypoint:
``{"object_dashboards": [{"target_class": "<iri>", "blocks": [...]}]}``. Blocks
are ``task-list``, ``sections``, ``fields`` and ``quick-entry`` blocks. A ``match`` limits a list to items
related to the open object: ``{"self": true}``, ``{"in": [p1, p2]}`` (items that
reach the object along p1/p2) or ``{"out": [...]}`` (items the object reaches).
``{"during": {"date": [p1, p2], "start": p, "end": p, "next"?: true}}`` selects items
whose date, reached along p1/p2, falls between the open object's start and end dates,
or with ``next`` in the equally long period after it. ``{"linked": true}`` selects
everything linked to the object by any property in either direction, including links
stored as edge records such as ``[[wikilinks]]``; ``"types"`` keeps only those classes
and ``"not_types"`` leaves classes out, both with their subclasses.
A list of matches is a union.

Core knows nothing about any model here: types, paths and views all come from
the model's file.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from rdflib import URIRef

from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.dashboard.checkin import _rows
from app.dashboard.fields import load_fields, validate_fields_config
from app.dashboard.quickentry import validate_quickentry_config
from app.dashboard.sections import load_tab, validate_sections_config
from app.dashboard.tasklist import load_tasks, validate_tasklist_config
from app.models.manifest import parse_manifest
from app.rdf.namespaces import CURRENT_GRAPH
from app.services import class_hierarchy
from app.sparql.builder import safe_iri

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/browser/object-dashboard", tags=["object-dashboard"])
VALIDATORS = {
    "task-list": validate_tasklist_config,
    "sections": validate_sections_config,
    "fields": validate_fields_config,
    "quick-entry": validate_quickentry_config,
}
# The app's own record types, such as urn:sempkm:Edge; model classes have a longer path.
_INTERNAL_CLASS = re.compile(r"urn:sempkm:(vocab:)?[^:]+")
_cache: dict[str, tuple[tuple, list[dict[str, Any]]]] = {}


def _match_pattern(match: dict[str, Any], iri: str) -> str:
    for direction in ("in", "out"):
        path = match.get(direction)
        if path:
            joined = "/".join(safe_iri(p) for p in path)
            obj = safe_iri(iri)
            return f"{{ ?x {joined} {obj} }}" if direction == "in" else f"{{ {obj} {joined} ?x }}"
    raise ValueError("A match needs 'self', 'in' or 'out'")


def _during_iris(match: dict[str, Any]) -> tuple[str, str, str]:
    spec = match["during"]
    if not spec.get("date"):
        raise ValueError("A 'during' match needs a 'date' path")
    return "/".join(safe_iri(p) for p in spec["date"]), safe_iri(spec["start"]), safe_iri(spec["end"])


async def _during(client: Any, match: dict[str, Any], iri: str) -> set[str]:
    path, start_prop, end_prop = _during_iris(match)
    graph = safe_iri(CURRENT_GRAPH)
    bounds = _rows(await client.query(
        f"SELECT ?start ?end WHERE {{ GRAPH {graph} {{ "
        f"{safe_iri(iri)} {start_prop} ?start ; {end_prop} ?end }} }}"
    ))
    if not bounds:
        return set()
    start, end = (date.fromisoformat(bounds[0][k][:10]) for k in ("start", "end"))
    if match["during"].get("next"):
        start, end = end + timedelta(days=1), end + (end - start) + timedelta(days=1)
    # Dates may be stored as xsd:date or xsd:dateTime, so compare the first ten characters.
    day = "SUBSTR(STR(?d), 1, 10)"
    return {r["x"] for r in _rows(await client.query(
        f"SELECT DISTINCT ?x WHERE {{ GRAPH {graph} {{ ?x {path} ?d }} "
        f'FILTER({day} >= "{start}" && {day} <= "{end}") }}'
    ))}


async def _linked(client: Any, match: dict[str, Any], iri: str) -> set[str]:
    """Objects linked to *iri* in either direction, by a direct property or an edge record."""
    obj = safe_iri(iri)
    result = _rows(await client.query(
        f"SELECT DISTINCT ?x ?type WHERE {{ GRAPH {safe_iri(CURRENT_GRAPH)} {{ "
        f"{{ {obj} ?p ?x }} UNION {{ ?x ?p {obj} }} "
        f"UNION {{ ?e <urn:sempkm:source> {obj} ; <urn:sempkm:target> ?x }} "
        f"UNION {{ ?e <urn:sempkm:target> {obj} ; <urn:sempkm:source> ?x }} "
        f"?x a ?type . FILTER(isIRI(?x) && ?x != {obj}) }} }}"
    ))
    types: dict[str, set[str]] = {}
    for row in result:
        types.setdefault(row["x"], set()).add(row["type"])
    # Edges, comments and other bookkeeping records are not things the user linked.
    found = {x for x, ts in types.items() if not all(_INTERNAL_CLASS.fullmatch(t) for t in ts)}
    for key, keep in (("types", True), ("not_types", False)):
        if match.get(key):
            wanted = {c for t in match[key] for c in await class_hierarchy.subclasses(t)}
            found = {x for x in found if bool(types[x] & wanted) == keep}
    return found


def _as_list(match: Any) -> list[dict[str, Any]]:
    return match if isinstance(match, list) else [match]


async def related_iris(client: Any, match: Any, iri: str) -> set[str]:
    """IRIs selected by *match* for the object *iri*."""
    found: set[str] = set()
    patterns = []
    for m in _as_list(match):
        if m.get("self"):
            found.add(iri)
        elif m.get("during"):
            found |= await _during(client, m, iri)
        elif m.get("linked"):
            found |= await _linked(client, m, iri)
        else:
            patterns.append(_match_pattern(m, iri))
    if patterns:
        found |= {r["x"] for r in _rows(await client.query(
            f"SELECT DISTINCT ?x WHERE {{ GRAPH {safe_iri(CURRENT_GRAPH)} "
            f"{{ {' UNION '.join(patterns)} }} }}"
        ))}
    return found


def validate_object_dashboards(raw: Any) -> list[dict[str, Any]]:
    """Return the page list, or raise ``ValueError`` when it cannot be rendered."""
    pages = raw.get("object_dashboards") if isinstance(raw, dict) else None
    if not isinstance(pages, list):
        raise ValueError("Expected a top-level 'object_dashboards' list")
    for page in pages:
        safe_iri(page.get("target_class") or "")
        for block in page.get("blocks") or []:
            if block.get("type") not in VALIDATORS:
                raise ValueError(f"Block type '{block.get('type')}' is not supported on object pages")
            config = block.get("config", {})
            VALIDATORS[block["type"]](config)
            tabs = [t for s in config.get("sections", []) for t in s["tabs"]]
            for holder in tabs or [config]:
                for m in _as_list(holder.get("match") or []):
                    if m.get("during"):
                        _during_iris(m)
                    elif m.get("linked"):
                        for t in [*m.get("types", []), *m.get("not_types", [])]:
                            safe_iri(t)
                    elif not m.get("self"):
                        _match_pattern(m, page["target_class"])
    return pages


def load_model_pages(model_dir: Path) -> list[dict[str, Any]]:
    """Read a model's object dashboards; cached until its files change."""
    manifest_path = model_dir / "manifest.yaml"
    stamp: tuple = (manifest_path.stat().st_mtime_ns,)
    cached = _cache.get(str(model_dir))
    if cached and cached[0][0] == stamp[0] and all(
        Path(p).exists() and Path(p).stat().st_mtime_ns == t for p, t in cached[0][1:]
    ):
        return cached[1]
    entry = parse_manifest(model_dir).entrypoints.object_dashboards
    pages: list[dict[str, Any]] = []
    if entry:
        path = (model_dir / entry).resolve()
        if not path.is_relative_to(model_dir.resolve()):
            raise ValueError("object_dashboards must be inside the model folder")
        pages = validate_object_dashboards(json.loads(path.read_text(encoding="utf-8")))
        stamp += ((str(path), path.stat().st_mtime_ns),)
    _cache[str(model_dir)] = (stamp, pages)
    return pages


async def find_object_page(model_service: Any, type_iris: list[str]) -> dict[str, Any] | None:
    """The first installed model's page for any of *type_iris*. Never raises."""
    try:
        models = await model_service.list_models()
    except Exception:
        logger.warning("Could not list models for object dashboards", exc_info=True)
        return None
    for model in models:
        model_dir = model_service._resolve_model_dir(model.model_id)
        if model_dir is None:
            continue
        try:
            pages = load_model_pages(Path(model_dir))
        except Exception:
            logger.warning("Bad object dashboards in model '%s'", model.model_id, exc_info=True)
            continue
        for index, page in enumerate(pages):
            if page["target_class"] in type_iris:
                return {**page, "url": f"/browser/object-dashboard/{model.model_id}/{index}"}
    return None


async def _block(request: Request, model_id: str, page: int, block: int, kind: str) -> dict:
    service = request.app.state.model_service
    if model_id not in {m.model_id for m in await service.list_models()}:
        raise HTTPException(status_code=404, detail="Model not installed")
    model_dir = service._resolve_model_dir(model_id)
    try:
        found = load_model_pages(Path(model_dir))[page]["blocks"][block] if model_dir else None
    except (IndexError, ValueError, OSError):
        found = None
    if page < 0 or block < 0 or not found or found["type"] != kind:
        raise HTTPException(status_code=404, detail="Block not found")
    return found["config"]


async def _subjects(request: Request, match: Any, iri: str) -> set[str] | None:
    try:
        safe_iri(iri)
        URIRef(iri).n3()
        client = request.app.state.triplestore_client
        return await related_iris(client, match, iri) if match else None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/{model_id}/{page}/{block}/tasks")
async def object_tasks(
    request: Request, model_id: str, page: int, block: int,
    iri: str = Query(), day: date = Query(alias="date"),
    user: User = Depends(get_current_user),
):
    """Render a task list limited to the open object."""
    config = await _block(request, model_id, page, block, "task-list")
    subjects = await _subjects(request, config.get("match"), iri)
    tabs = await load_tasks(request.app.state.triplestore_client, config, day, subjects)
    return request.app.state.templates.TemplateResponse(
        request, "browser/partials/task_list.html",
        {"tabs": tabs, "config": config, "can_edit": user.role in ("owner", "member"),
         "block_id": f"otasks-{model_id}-{page}-{block}-{abs(hash(iri))}"},
    )


@router.get("/{model_id}/{page}/{block}/fields")
async def object_fields(
    request: Request, model_id: str, page: int, block: int,
    iri: str = Query(), user: User = Depends(get_current_user),
):
    """Render a fields block with the open object's stored values."""
    config = await _block(request, model_id, page, block, "fields")
    try:
        stored = await load_fields(request.app.state.triplestore_client, config, iri)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return request.app.state.templates.TemplateResponse(
        request, "browser/partials/object_fields.html",
        {"config": config, "can_edit": user.role in ("owner", "member"),
         "block_id": f"ofields-{page}-{block}-{abs(hash(iri))}", **stored},
    )


@router.get("/{model_id}/{page}/{block}/section/{section}/{tab}")
async def object_section(
    request: Request, model_id: str, page: int, block: int, section: int, tab: int,
    iri: str = Query(), user: User = Depends(get_current_user),
):
    """Render one tab of a sections block limited to the open object."""
    config = await _block(request, model_id, page, block, "sections")
    if section < 0 or tab < 0:
        raise HTTPException(status_code=404, detail="Section not found")
    try:
        spec = config["sections"][section]["tabs"][tab]
        subjects = await _subjects(request, spec.get("match"), iri)
        data = await load_tab(
            request.app.state.view_spec_service, config, spec, user_id=user.id, subjects=subjects
        )
    except (IndexError, KeyError, LookupError):
        raise HTTPException(status_code=404, detail="Section not found")
    return request.app.state.templates.TemplateResponse(
        request, "browser/partials/sections_tab.html",
        {"tab": spec, "tones": config.get("tones", {}), "labels": config.get("labels", {}), **data},
    )
