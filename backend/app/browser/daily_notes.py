"""Daily Notes sub-router — idempotent per-date Daily Note open/create & prev/next navigation.

Provides:
- ``POST /browser/daily-notes/today`` — open or create today's Daily Note
- ``POST /browser/daily-notes/open`` — open or create a Daily Note for a given ``YYYY-MM-DD`` date
- ``POST /browser/daily-notes/navigate`` — open or create the previous or next day's Daily Note
- ``GET /browser/daily-notes/lookup`` — read-only SPARQL lookup for a date's Daily Note
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from rdflib import URIRef

from app.auth.dependencies import get_current_user, require_role
from app.auth.models import User
from app.commands.dispatcher import dispatch
from app.commands.schemas import (
    BodySetCommand,
    BodySetParams,
    ObjectCreateCommand,
    ObjectCreateParams,
)
from app.config import settings
from app.dependencies import (
    get_label_service,
    get_shapes_service,
    get_triplestore_client,
    get_validation_queue,
)
from app.events.store import EventStore
from app.rdf.iri import mint_object_iri
from app.rdf.namespaces import CURRENT_GRAPH
from app.services.labels import LabelService
from app.services.shapes import ShapesService
from app.sparql.builder import sparql_escape_string
from app.triplestore.client import TriplestoreClient
from app.validation.queue import AsyncValidationQueue

logger = logging.getLogger(__name__)

BPKM_NOTE_TYPE = "urn:sempkm:model:basic-pkm:Note"
BPKM_NOTE_TYPE_PRED = "urn:sempkm:model:basic-pkm:noteType"
BPKM_BODY_PRED = "urn:sempkm:model:basic-pkm:body"
DCTERMS_DATE = "http://purl.org/dc/terms/date"
DCTERMS_TITLE = "http://purl.org/dc/terms/title"
DAILY_NOTE_TYPE_VALUE = "journal"

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

daily_notes_router = APIRouter(prefix="/daily-notes", tags=["daily-notes"])

# Per-date asyncio locks prevent duplicate creation on rapid double-taps (Alt+D twice).
_date_locks: dict[str, asyncio.Lock] = {}


def _get_date_lock(date_iso: str) -> asyncio.Lock:
    lock = _date_locks.get(date_iso)
    if lock is None:
        lock = asyncio.Lock()
        _date_locks[date_iso] = lock
    return lock


def parse_daily_date(
    date_str: str | None = None,
    *,
    allow_none: bool = True,
) -> date:
    """Parse an ISO ``YYYY-MM-DD`` date string or return today's UTC date when omitted."""
    if date_str is None:
        if allow_none:
            return datetime.now(timezone.utc).date()
        raise HTTPException(
            status_code=400,
            detail="Invalid date format; expected YYYY-MM-DD",
        )
    if not isinstance(date_str, str):
        raise HTTPException(
            status_code=400,
            detail="Invalid date format; expected YYYY-MM-DD",
        )
    cleaned = date_str.strip()
    if not cleaned or not _ISO_DATE_RE.match(cleaned):
        raise HTTPException(
            status_code=400,
            detail="Invalid date format; expected YYYY-MM-DD",
        )
    try:
        return date.fromisoformat(cleaned)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail="Invalid calendar date; expected YYYY-MM-DD",
        ) from exc


def adjacent_date(target_date: date, direction: str) -> date:
    """Return ``target_date - 1 day`` for ``prev`` or ``target_date + 1 day`` for ``next``."""
    norm = str(direction or "").strip().lower()
    if norm not in ("prev", "next"):
        raise HTTPException(
            status_code=400,
            detail="Invalid direction; expected 'prev' or 'next'",
        )
    try:
        if norm == "prev":
            return target_date - timedelta(days=1)
        return target_date + timedelta(days=1)
    except OverflowError as exc:
        raise HTTPException(
            status_code=400,
            detail="Date out of supported calendar range",
        ) from exc


def format_daily_note_title(target_date: date) -> str:
    """Return the canonical title for a Daily Note."""
    return f"Daily Note — {target_date.isoformat()}"


def format_daily_note_body(target_date: date) -> str:
    """Return the initial Markdown heading for a newly created Daily Note."""
    return f"# {target_date.strftime('%A, %B')} {target_date.day}, {target_date.year}\n\n"


def extract_daily_note_date(
    type_iris: list[str],
    values: dict[str, list[str]],
) -> str | None:
    """Return ``YYYY-MM-DD`` if an object's RDF properties identify it as a Daily Note."""
    note_types = values.get(BPKM_NOTE_TYPE_PRED, [])
    if DAILY_NOTE_TYPE_VALUE not in note_types:
        return None
    if type_iris and BPKM_NOTE_TYPE not in type_iris:
        return None
    date_vals = values.get(DCTERMS_DATE, [])
    for raw in date_vals:
        candidate = str(raw).strip()[:10]
        if _ISO_DATE_RE.match(candidate):
            try:
                return date.fromisoformat(candidate).isoformat()
            except ValueError:
                continue
    return None


def _build_daily_note_lookup_sparql(date_iso: str) -> str:
    """Build SPARQL query finding an existing Daily Note for ``date_iso``."""
    escaped_date = sparql_escape_string(date_iso)
    escaped_note_type = sparql_escape_string(DAILY_NOTE_TYPE_VALUE)
    return f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX dcterms: <http://purl.org/dc/terms/>

SELECT ?iri ?title WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    ?iri rdf:type <{BPKM_NOTE_TYPE}> ;
         <{BPKM_NOTE_TYPE_PRED}> "{escaped_note_type}" ;
         <{DCTERMS_DATE}> ?d .
    FILTER(STR(?d) = "{escaped_date}")
    OPTIONAL {{ ?iri dcterms:title ?title . }}
  }}
}}
ORDER BY ?iri
LIMIT 1"""


def _build_iri_exists_sparql(iri: str) -> str:
    """Build SPARQL ASK query checking if an IRI already has any triples in CURRENT_GRAPH."""
    return f"""ASK FROM <{CURRENT_GRAPH}> {{
  <{iri}> ?p ?o .
}}"""


async def find_daily_note(
    client: TriplestoreClient,
    date_iso: str,
) -> dict[str, Any] | None:
    """Query the triplestore for an existing Daily Note matching ``date_iso``."""
    sparql = _build_daily_note_lookup_sparql(date_iso)
    result = await client.query(sparql)
    bindings = result.get("results", {}).get("bindings", [])
    if not bindings:
        return None
    row = bindings[0]
    iri = row.get("iri", {}).get("value", "")
    if not iri:
        return None
    title = row.get("title", {}).get("value") or format_daily_note_title(
        date.fromisoformat(date_iso)
    )
    return {
        "iri": iri,
        "date": date_iso,
        "title": title,
        "noteType": DAILY_NOTE_TYPE_VALUE,
    }


async def _resolve_note_body_predicate(shapes_service: ShapesService | None) -> str:
    """Resolve the SHACL body property path for bpkm:Note, defaulting to bpkm:body."""
    if shapes_service is None:
        return BPKM_BODY_PRED
    try:
        form = await shapes_service.get_form_for_type(BPKM_NOTE_TYPE)
        if form:
            for prop in form.properties:
                if prop.name and prop.name.lower() == "body":
                    return prop.path
    except Exception:
        logger.debug("Falling back to default bpkm:body predicate", exc_info=True)
    return BPKM_BODY_PRED


async def open_or_create_daily_note(
    *,
    target_date: date,
    user: User,
    client: TriplestoreClient,
    label_service: LabelService,
    validation_queue: AsyncValidationQueue,
    shapes_service: ShapesService | None = None,
    base_namespace: str | None = None,
) -> dict[str, Any]:
    """Return an existing Daily Note for ``target_date`` or create one via Command API."""
    date_iso = target_date.isoformat()
    lock = _get_date_lock(date_iso)

    async with lock:
        existing = await find_daily_note(client, date_iso)
        if existing is not None:
            return {**existing, "created": False}

        ns = base_namespace or settings.base_namespace
        candidate_slug = f"daily-{date_iso}"
        candidate_iri = mint_object_iri(ns, "Note", candidate_slug)
        slug: str | None = candidate_slug
        try:
            exists_res = await client.query(_build_iri_exists_sparql(candidate_iri))
            if exists_res.get("boolean"):
                slug = None
        except Exception:
            logger.debug("IRI collision pre-check failed for %s", candidate_iri, exc_info=True)

        title = format_daily_note_title(target_date)
        initial_body = format_daily_note_body(target_date)
        body_predicate = await _resolve_note_body_predicate(shapes_service)

        create_cmd = ObjectCreateCommand(
            command="object.create",
            params=ObjectCreateParams(
                type=BPKM_NOTE_TYPE,
                slug=slug,
                properties={
                    "dcterms:title": title,
                    BPKM_NOTE_TYPE_PRED: DAILY_NOTE_TYPE_VALUE,
                    "dcterms:date": date_iso,
                },
            ),
        )
        create_op = await dispatch(create_cmd, ns)
        minted_iri = create_op.affected_iris[0]

        body_cmd = BodySetCommand(
            command="body.set",
            params=BodySetParams(
                iri=minted_iri,
                body=initial_body,
                predicate=body_predicate,
            ),
        )
        body_op = await dispatch(body_cmd, ns)

        event_store = EventStore(client)
        user_iri = URIRef(f"urn:sempkm:user:{user.id}")
        event_result = await event_store.commit(
            [create_op, body_op],
            performed_by=user_iri,
            performed_by_role=user.role,
        )
        label_service.invalidate(event_result.affected_iris)

        await validation_queue.enqueue(
            event_iri=str(event_result.event_iri),
            timestamp=event_result.timestamp,
        )

        return {
            "iri": minted_iri,
            "date": date_iso,
            "title": title,
            "noteType": DAILY_NOTE_TYPE_VALUE,
            "created": True,
            "eventIri": str(event_result.event_iri),
        }


async def _extract_json_body(request: Request) -> dict[str, Any]:
    """Safely parse optional JSON request body, returning {} when empty."""
    try:
        raw = await request.body()
        if not raw or not raw.strip():
            return {}
        data = await request.json()
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


@daily_notes_router.get("/lookup")
async def lookup_daily_note(
    date: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> JSONResponse:
    """Read-only lookup for an existing Daily Note on the given date."""
    target_date = parse_daily_date(date)
    date_iso = target_date.isoformat()
    existing = await find_daily_note(client, date_iso)
    if existing is None:
        return JSONResponse(
            content={
                "found": False,
                "iri": None,
                "date": date_iso,
                "title": None,
            },
            status_code=200,
        )
    return JSONResponse(
        content={
            "found": True,
            "iri": existing["iri"],
            "date": existing["date"],
            "title": existing["title"],
            "noteType": existing["noteType"],
        },
        status_code=200,
    )


@daily_notes_router.post("/today")
async def open_today_daily_note(
    request: Request,
    date: str | None = Query(default=None),
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
    shapes_service: ShapesService = Depends(get_shapes_service),
) -> JSONResponse:
    """Open or create today's Daily Note (accepts optional client local YYYY-MM-DD)."""
    body = await _extract_json_body(request)
    raw_date = date if date is not None else body.get("date")
    target_date = parse_daily_date(raw_date)
    payload = await open_or_create_daily_note(
        target_date=target_date,
        user=user,
        client=client,
        label_service=label_service,
        validation_queue=validation_queue,
        shapes_service=shapes_service,
    )
    return JSONResponse(content=payload, status_code=200)


@daily_notes_router.post("/open")
async def open_daily_note_for_date(
    request: Request,
    date: str | None = Query(default=None),
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
    shapes_service: ShapesService = Depends(get_shapes_service),
) -> JSONResponse:
    """Open or create a Daily Note idempotently for the requested date."""
    body = await _extract_json_body(request)
    raw_date = date if date is not None else body.get("date")
    target_date = parse_daily_date(raw_date)
    payload = await open_or_create_daily_note(
        target_date=target_date,
        user=user,
        client=client,
        label_service=label_service,
        validation_queue=validation_queue,
        shapes_service=shapes_service,
    )
    return JSONResponse(content=payload, status_code=200)


@daily_notes_router.post("/navigate")
async def navigate_daily_note(
    request: Request,
    date: str | None = Query(default=None),
    direction: str | None = Query(default=None),
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
    shapes_service: ShapesService = Depends(get_shapes_service),
) -> JSONResponse:
    """Resolve and open-or-create the previous or next day's Daily Note."""
    body = await _extract_json_body(request)
    raw_date = date if date is not None else body.get("date")
    raw_direction = direction if direction is not None else body.get("direction")

    base_date = parse_daily_date(raw_date)
    target_date = adjacent_date(base_date, str(raw_direction or ""))
    payload = await open_or_create_daily_note(
        target_date=target_date,
        user=user,
        client=client,
        label_service=label_service,
        validation_queue=validation_queue,
        shapes_service=shapes_service,
    )
    payload["direction"] = str(raw_direction).strip().lower()
    payload["fromDate"] = base_date.isoformat()
    return JSONResponse(content=payload, status_code=200)
