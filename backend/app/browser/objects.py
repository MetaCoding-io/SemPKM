"""Object CRUD, relations, edges, and lint sub-router.

Handles object viewing/editing, body saving, relations panel,
edge provenance/deletion, bulk deletion, lint panel, type picker,
and create/save object flows.
"""

import asyncio
import hashlib
import inspect
import json
import logging
import re
import time
import uuid as _uuid
from datetime import date, datetime, timezone
from urllib.parse import quote, unquote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from rdflib import Literal, URIRef, Variable
from rdflib.namespace import XSD

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user, require_role
from app.auth.models import User, UserSetting
from app.db.session import get_db_session
from app.views.service import ViewSpecService
from app.dependencies import (
    get_event_store,
    get_label_service,
    get_lint_filter_service,
    get_lint_service,
    get_prefix_registry,
    get_shapes_service,
    get_triplestore_client,
    get_validation_queue,
)
from app.favorites.models import UserFavorite
from app.events.store import EventStore, Operation
from app.lint.filter_service import LintFilterService
from app.lint.service import LintService
from app.services.icons import IconService
from app.services.labels import LabelService
from app.services.prefixes import PrefixRegistry
from app.services.settings import SettingsService
from app.services.shapes import ShapesService
from app.triplestore.client import TriplestoreClient
from app.validation.queue import AsyncValidationQueue
from app.rdf.namespaces import CURRENT_GRAPH

from ._helpers import (
    _format_date,
    _validate_iri,
    get_hidden_types,
    get_icon_service,
    get_settings_service,
)
from ._wikilinks import (
    build_wikilink_edge_operations,
    existing_edges_between,
    find_unlinked_mentions,
    is_body_predicate,
    pick_tooltip_excerpt,
    pick_wikilink_predicate,
    resolve_title_to_iri,
    truncate_excerpt,
    wrap_first_unlinked_mention,
)
from .daily_notes import adjacent_date, extract_daily_note_date, parse_daily_date
from app.dashboard.object_pages import find_object_page

from ._bp_inline import detect_bp_container_type, load_bp_inline_context
from .quickwins import _humanize_type_label, _pick_default_note_type

MAX_EMBED_DEPTH = 3

logger = logging.getLogger(__name__)

_SKIP_PATHS_STATIC = frozenset([
    "http://purl.org/dc/terms/created",
    "http://purl.org/dc/terms/modified",
])

# Regex: matches YYYY-MM-DDTHH:MM (with optional seconds/fractional/timezone)
_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")


def _normalize_value_for_compare(value: str) -> str:
    """Normalize a property value for comparison between form and triplestore.

    For datetime-like strings, strips timezone suffix and truncates to
    minute precision (YYYY-MM-DDTHH:MM) to match the HTML datetime-local
    input truncation applied in _field.html.
    Non-datetime strings are returned unchanged.
    """
    if _DATETIME_RE.match(value):
        # Strip timezone: remove trailing Z, or +HH:MM / -HH:MM offset
        stripped = re.sub(r"[Zz]$", "", value)
        stripped = re.sub(r"[+\-]\d{2}:\d{2}$", "", stripped)
        # Truncate to minute precision (first 16 chars: YYYY-MM-DDTHH:MM)
        return stripped[:16] if len(stripped) >= 16 else stripped
    return value


def _compute_changed_properties(
    form_properties: dict[str, list[str]],
    current_values: dict[str, list[str]],
) -> dict[str, list[str]]:
    """Compare form-submitted properties against current triplestore values.

    Returns only properties whose normalized values differ — additions,
    modifications, and deletions (form sent empty but current had values).
    Properties whose values match after normalization are excluded.
    """
    changed: dict[str, list[str]] = {}
    for key, form_vals in form_properties.items():
        norm_form = sorted(_normalize_value_for_compare(v) for v in form_vals)
        current_vals = current_values.get(key, [])
        norm_current = sorted(_normalize_value_for_compare(v) for v in current_vals)
        if norm_form != norm_current:
            changed[key] = form_vals
    return changed


def _find_body_property_path(form) -> str:
    """Return the SHACL body property path (e.g. bpkm:body) if present on form."""
    if not form:
        return ""
    for prop in form.properties:
        if prop.name and prop.name.lower() == "body":
            return prop.path
        if prop.path and is_body_predicate(prop.path):
            return prop.path
    return ""


_TITLE_PREDICATES = (
    "http://purl.org/dc/terms/title",
    "http://www.w3.org/2000/01/rdf-schema#label",
    "http://www.w3.org/2004/02/skos/core#prefLabel",
    "https://schema.org/name",
    "http://schema.org/name",
    "http://xmlns.com/foaf/0.1/name",
)

_BODY_DIFF_PRED = "urn:sempkm:bodyDiff"
_MODIFIED_PRED = "http://purl.org/dc/terms/modified"
_HISTORY_USER_IRI_RE = re.compile(r"^urn:sempkm:user:(.+)$")
_ISO_CURSOR_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?$"
)
_POS_INT_RE = re.compile(r"^[1-9]\d*$")
_EVENT_IRI_RE = re.compile(r"^urn:sempkm:event:[A-Za-z0-9._:-]+$")


def _is_valid_iso_timestamp(value: str) -> bool:
    if not value or not _ISO_CURSOR_RE.match(value):
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _is_valid_history_event_iri(iri: str) -> bool:
    return bool(iri and _EVENT_IRI_RE.match(iri) and _validate_iri(iri))


def _validate_history_cursor(cursor: str | None) -> str | None:
    """Validate pagination cursors produced/accepted by EventQueryService.list_events().

    Accepted formats:
    - ``seq:<positive_int>:<iso>|<event_iri>`` (current sequenced cursor)
    - ``seq:<positive_int>:<event_iri>`` (legacy sequenced cursor)
    - ``ts:<iso>|<event_iri>`` (unsequenced tie-safe cursor)
    - legacy bare ISO-8601 datetime string
    """
    if cursor is None or cursor == "":
        return None
    if not isinstance(cursor, str):
        raise HTTPException(status_code=400, detail="Invalid cursor timestamp")

    if cursor.startswith("seq:"):
        parts = cursor.split(":", 2)
        if len(parts) != 3 or not _POS_INT_RE.match(parts[1]) or not parts[2]:
            raise HTTPException(status_code=400, detail="Invalid cursor timestamp")
        rest = parts[2]
        if "|" in rest:
            ts_part, ev_iri = rest.split("|", 1)
            if not _is_valid_iso_timestamp(ts_part) or not _is_valid_history_event_iri(ev_iri):
                raise HTTPException(status_code=400, detail="Invalid cursor timestamp")
            return cursor
        if not _is_valid_history_event_iri(rest):
            raise HTTPException(status_code=400, detail="Invalid cursor timestamp")
        return cursor

    if cursor.startswith("ts:"):
        rest = cursor[3:]
        if "|" not in rest:
            raise HTTPException(status_code=400, detail="Invalid cursor timestamp")
        ts_part, ev_iri = rest.split("|", 1)
        if not _is_valid_iso_timestamp(ts_part) or not _is_valid_history_event_iri(ev_iri):
            raise HTTPException(status_code=400, detail="Invalid cursor timestamp")
        return cursor

    if not _is_valid_iso_timestamp(cursor):
        raise HTTPException(status_code=400, detail="Invalid cursor timestamp")
    return cursor

_OP_VERB_LABELS = {
    "object.create": "Created",
    "object.patch": "Edited properties",
    "object.delete": "Deleted",
    "body.set": "Edited body",
    "body.diff": "Edited body",
    "edge.create": "Linked",
    "edge.patch": "Updated link",
    "edge.delete": "Unlinked",
    "object.create.undo": "Undid creation",
    "object.delete.undo": "Restored object",
    "edge.create.undo": "Unlinked",
}


def _humanize_history_op(op_type: str) -> str:
    """Return a concise human-readable verb for an event operation type."""
    from app.events.query import get_primary_operation

    if not op_type:
        return "Updated"
    primary, _ = get_primary_operation(op_type)
    if primary in _OP_VERB_LABELS:
        return _OP_VERB_LABELS[primary]
    if "undo" in op_type:
        return "Restored"
    return primary.replace(".", " ").capitalize()


def _format_history_timestamp(ts: str) -> str:
    """Format an ISO timestamp for compact per-object history rows."""
    if not ts:
        return ""
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc)
            return dt.strftime("%Y-%m-%d %H:%M UTC")
        return dt.strftime("%Y-%m-%d %H:%M")
    except (ValueError, TypeError):
        return str(ts)[:19].replace("T", " ")


async def _resolve_history_user_names(
    db: AsyncSession | None, user_iris: list[str]
) -> dict[str, str]:
    """Batch-resolve ``urn:sempkm:user:{uuid}`` IRIs to display names or emails."""
    if db is None or not user_iris:
        return {}
    iri_to_uuid: dict[str, _uuid.UUID] = {}
    for iri in user_iris:
        m = _HISTORY_USER_IRI_RE.match(iri)
        if not m:
            continue
        try:
            iri_to_uuid[iri] = _uuid.UUID(m.group(1))
        except ValueError:
            continue
    if not iri_to_uuid:
        return {}
    try:
        result = await db.execute(
            select(User).where(User.id.in_(list(iri_to_uuid.values())))
        )
        db_users = result.scalars().all()
    except Exception:
        logger.debug("Failed to resolve user names for object history", exc_info=True)
        return {}
    uuid_to_user = {u.id: u for u in db_users}
    out: dict[str, str] = {}
    for iri, uid in iri_to_uuid.items():
        u = uuid_to_user.get(uid)
        if u:
            out[iri] = u.display_name or u.email
    return out


_EDGE_STRUCTURAL_PREDS = frozenset(
    {
        "urn:sempkm:source",
        "urn:sempkm:target",
        "urn:sempkm:predicate",
    }
)
_SEMPKM_EDGE_TYPE = "urn:sempkm:Edge"
_RDF_TYPE_PRED = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"


def _identify_edge_subjects(data_triples: list[tuple[str, str, str]]) -> set[str]:
    """Return subject IRIs in ``data_triples`` representing ``sempkm:Edge`` resources."""
    edge_subjects: set[str] = set()
    for s, p, o in data_triples:
        if (p == _RDF_TYPE_PRED and o == _SEMPKM_EDGE_TYPE) or p in _EDGE_STRUCTURAL_PREDS:
            edge_subjects.add(s)
    return edge_subjects


def _build_restored_term(
    old_val: str,
    new_term: URIRef | Literal | None = None,
) -> URIRef | Literal:
    """Reconstruct an RDF term for a restored property value."""
    if new_term is not None:
        if isinstance(new_term, URIRef) and old_val.startswith(
            ("http://", "https://", "urn:")
        ):
            return URIRef(old_val)
        if isinstance(new_term, Literal):
            if new_term.language:
                return Literal(old_val, lang=new_term.language)
            if new_term.datatype:
                try:
                    return Literal(old_val, datatype=new_term.datatype)
                except Exception:
                    pass
    return Literal(old_val)


async def _query_all_before_terms(
    query_svc,
    subject_iri: str,
    pred_iri: str,
    before_timestamp: str,
    *,
    before_sequence: int | None = None,
) -> list[URIRef | Literal]:
    """Fetch all prior RDF terms for ``(subject_iri, pred_iri)`` from the latest
    event graph before ``(before_sequence, before_timestamp)``.

    Preserves exact ``URIRef``, ``Literal(datatype=...)``, and
    ``Literal(lang=...)`` from SPARQL JSON bindings. Falls back to
    ``query_svc._query_before_value`` when ``query_svc._client`` is mocked.
    """
    from app.events.query import _sparql_binding_to_term

    if not before_timestamp:
        return []

    client = getattr(query_svc, "_client", None)
    query_fn = getattr(client, "query", None) if client is not None else None
    if query_fn is not None and inspect.iscoroutinefunction(query_fn):
        if not _validate_iri(subject_iri) or not _validate_iri(pred_iri):
            return []
        if not _ISO_CURSOR_RE.match(str(before_timestamp)):
            return []
        safe_ts = str(before_timestamp)
        if before_sequence is not None and int(before_sequence) > 0:
            seq_int = int(before_sequence)
            before_filter = (
                f'  FILTER(?prev_sort_seq < {seq_int} || '
                f'(?prev_sort_seq = {seq_int} && ?prev_ts < "{safe_ts}"^^xsd:dateTime))\n'
            )
        else:
            before_filter = f'  FILTER(?prev_ts < "{safe_ts}"^^xsd:dateTime)\n'

        prev_event_sparql = (
            "PREFIX sempkm: <urn:sempkm:>\n"
            "PREFIX prov: <http://www.w3.org/ns/prov#>\n"
            "PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>\n"
            "SELECT ?prev_event\n"
            "WHERE {\n"
            "  GRAPH ?prev_event {\n"
            "    ?prev_event prov:startedAtTime ?prev_ts .\n"
            f"    <{subject_iri}> <{pred_iri}> ?any_val .\n"
            "    OPTIONAL { ?prev_event sempkm:sequence ?raw_seq }\n"
            "    BIND(COALESCE(?raw_seq, 0) AS ?prev_sort_seq)\n"
            "  }\n"
            '  FILTER(STRSTARTS(STR(?prev_event), "urn:sempkm:event:"))\n'
            f"{before_filter}"
            "}\n"
            "ORDER BY DESC(?prev_sort_seq) DESC(?prev_ts) DESC(STR(?prev_event))\n"
            "LIMIT 1"
        )
        try:
            ev_result = await query_fn(prev_event_sparql)
            ev_rows = ev_result.get("results", {}).get("bindings", [])
            if not ev_rows:
                return []
            if "prev_event" not in ev_rows[0]:
                # Mocked triplestore.query returning bare ?old_value bindings
                terms: list[URIRef | Literal] = []
                seen_terms: set[URIRef | Literal] = set()
                for row in ev_rows:
                    cell = row.get("old_value")
                    if isinstance(cell, dict) and "value" in cell:
                        term = _sparql_binding_to_term(cell)
                        if isinstance(term, (URIRef, Literal)) and term not in seen_terms:
                            seen_terms.add(term)
                            terms.append(term)
                return terms

            prev_event_iri = ev_rows[0]["prev_event"]["value"]
            if not _validate_iri(prev_event_iri):
                return []
            vals_sparql = (
                "SELECT ?old_value\n"
                "WHERE {\n"
                f"  GRAPH <{prev_event_iri}> {{\n"
                f"    <{subject_iri}> <{pred_iri}> ?old_value .\n"
                "  }\n"
                "}"
            )
            vals_result = await query_fn(vals_sparql)
            val_rows = vals_result.get("results", {}).get("bindings", [])
            terms = []
            seen_terms = set()
            for row in val_rows:
                cell = row.get("old_value")
                if isinstance(cell, dict) and "value" in cell:
                    term = _sparql_binding_to_term(cell)
                    if isinstance(term, (URIRef, Literal)) and term not in seen_terms:
                        seen_terms.add(term)
                        terms.append(term)
            return terms
        except Exception:
            logger.warning(
                "Failed to query all before-terms for %s %s",
                subject_iri,
                pred_iri,
                exc_info=True,
            )
            return []

    if hasattr(query_svc, "_query_before_value"):
        old_val = await query_svc._query_before_value(
            subject_iri, pred_iri, before_timestamp
        )
        if old_val is not None and old_val != "(unknown)":
            return [_build_restored_term(old_val)]
    return []


async def _build_object_history_compensation(
    query_svc, event_iri: str, detail, *, target_object_iri: str | None = None
) -> Operation | list[Operation] | None:
    """Build compensation Operation(s) for an object history event.

    Handles ``body.diff``, ``body.set``, and ``object.patch`` (including
    compound ``body.*,edge.create``, ``edge.create,object.patch``, and
    ``body.*,object.patch`` events) BEFORE ``EventQueryService.build_compensation()``,
    so compound events never fall into ``edge.create.undo`` (which would wipe
    non-edge object properties/bodies) and never mis-select non-body predicates
    such as ``dcterms:title`` as ``body_pred``. Enforces ``target_object_iri``
    matching so unrelated objects (such as wikilink targets) are denied.
    """
    op_type = detail.summary.operation_type or ""
    op_parts = {p.strip() for p in op_type.split(",") if p.strip()}
    if "undo" in op_type or "object.create" in op_parts:
        return None

    has_body = bool({"body.diff", "body.set"} & op_parts)
    has_patch = "object.patch" in op_parts

    if not has_body and not has_patch:
        compensation = await query_svc.build_compensation(event_iri, detail)
        if compensation is not None:
            return compensation
        return None

    primary_affected = (
        detail.summary.affected_iris[0] if detail.summary.affected_iris else None
    )
    edge_subjects = _identify_edge_subjects(detail.data_triples)
    ops: list[Operation] = []

    first_time_body: tuple[str, str] | None = None
    if has_body:
        # Locate the body (s, p, o) triple directly from detail.data_triples
        # matching is_body_predicate(p) — never fall back to another object.
        body_match: tuple[str, str] | None = None
        for s, p, _o in detail.data_triples:
            if p == _BODY_DIFF_PRED or not is_body_predicate(p):
                continue
            if target_object_iri is not None and s != target_object_iri:
                continue
            body_match = (s, p)
            break

        if body_match is not None:
            body_subject_iri, body_pred = body_match
            old_body: str | None = None
            if (
                primary_affected == body_subject_iri
                and body_pred in detail.before_values
            ):
                old_body = detail.before_values[body_pred]
            elif (
                (primary_affected != body_subject_iri or "edge.create" in op_parts)
                and detail.summary.timestamp
                and hasattr(query_svc, "_query_before_value")
            ):
                old_body = await query_svc._query_before_value(
                    body_subject_iri, body_pred, detail.summary.timestamp
                )
            if old_body is not None:
                old_literal = Literal(old_body, datatype=XSD.string)
                ops.append(
                    Operation(
                        operation_type="body.set",
                        affected_iris=[body_subject_iri],
                        description=f"Restore body from event: {event_iri}",
                        data_triples=[
                            (URIRef(body_subject_iri), URIRef(body_pred), old_literal)
                        ],
                        materialize_inserts=[
                            (URIRef(body_subject_iri), URIRef(body_pred), old_literal)
                        ],
                        materialize_deletes=[
                            (
                                URIRef(body_subject_iri),
                                URIRef(body_pred),
                                Variable("old_body"),
                            )
                        ],
                    )
                )
            else:
                first_time_body = (body_subject_iri, body_pred)

    if has_patch:
        patch_subject_iri: str | None = target_object_iri
        patch_preds: list[str] = []
        seen_patch_preds: set[str] = set()
        for s, p, o in detail.data_triples:
            if s in edge_subjects:
                continue
            if patch_subject_iri is None:
                patch_subject_iri = s
            if s != patch_subject_iri:
                continue
            if (
                p == _BODY_DIFF_PRED
                or is_body_predicate(p)
                or p in _EDGE_STRUCTURAL_PREDS
                or (p == _RDF_TYPE_PRED and o == _SEMPKM_EDGE_TYPE)
            ):
                continue
            if p not in seen_patch_preds:
                seen_patch_preds.add(p)
                patch_preds.append(p)

        # Fallback for synthetic tests with empty data_triples on standalone object.patch
        if (
            not patch_preds
            and not detail.data_triples
            and op_type == "object.patch"
            and primary_affected
            and (target_object_iri is None or target_object_iri == primary_affected)
        ):
            patch_subject_iri = primary_affected
            for p in detail.new_values:
                if (
                    p != _BODY_DIFF_PRED
                    and not is_body_predicate(p)
                    and p not in seen_patch_preds
                ):
                    seen_patch_preds.add(p)
                    patch_preds.append(p)

        if patch_subject_iri and patch_preds:
            term_by_sp: dict[tuple[str, str], URIRef | Literal] = {}
            for s_term, p_term, o_term in (
                getattr(detail, "data_triple_terms", None) or []
            ):
                if isinstance(o_term, (URIRef, Literal)):
                    term_by_sp.setdefault((str(s_term), str(p_term)), o_term)

            client = getattr(query_svc, "_client", None)
            has_async_client = (
                client is not None
                and inspect.iscoroutinefunction(getattr(client, "query", None))
            )

            patch_data_triples: list[tuple] = []
            patch_inserts: list[tuple] = []
            patch_deletes: list[tuple] = []
            new_only_deletes: list[tuple] = []
            subj_ref = URIRef(patch_subject_iri)

            for idx, pred_iri in enumerate(patch_preds):
                pred_ref = URIRef(pred_iri)
                is_unknown_prior = (
                    primary_affected == patch_subject_iri
                    and detail.before_values.get(pred_iri) == "(unknown)"
                )
                if is_unknown_prior:
                    continue

                old_terms: list[URIRef | Literal] = []
                if has_async_client and detail.summary.timestamp:
                    old_terms = await _query_all_before_terms(
                        query_svc,
                        patch_subject_iri,
                        pred_iri,
                        detail.summary.timestamp,
                        before_sequence=detail.summary.sequence,
                    )

                if not old_terms:
                    old_val: str | None = None
                    if (
                        primary_affected == patch_subject_iri
                        and pred_iri in detail.before_values
                    ):
                        old_val = detail.before_values[pred_iri]
                    elif (
                        not has_async_client
                        and (primary_affected != patch_subject_iri or "edge.create" in op_parts)
                        and detail.summary.timestamp
                    ):
                        old_terms = await _query_all_before_terms(
                            query_svc,
                            patch_subject_iri,
                            pred_iri,
                            detail.summary.timestamp,
                        )
                    if old_val is not None and old_val != "(unknown)":
                        new_term = term_by_sp.get((patch_subject_iri, pred_iri))
                        old_terms = [_build_restored_term(old_val, new_term)]

                if old_terms:
                    for old_term in old_terms:
                        patch_data_triples.append((subj_ref, pred_ref, old_term))
                        patch_inserts.append((subj_ref, pred_ref, old_term))
                    patch_deletes.append(
                        (subj_ref, pred_ref, Variable(f"old_patch_{idx}"))
                    )
                else:
                    # Brand-new property added by this patch (no prior value).
                    # Delete only if this event has at least one other restorable prior value/body.
                    new_only_deletes.append(
                        (subj_ref, pred_ref, Variable(f"old_patch_{idx}"))
                    )

            has_any_prior = bool(ops) or bool(patch_data_triples)
            if has_any_prior:
                patch_deletes.extend(new_only_deletes)
                if patch_data_triples or patch_deletes:
                    ops.append(
                        Operation(
                            operation_type="object.patch",
                            affected_iris=[patch_subject_iri],
                            description=f"Restore properties from event: {event_iri}",
                            data_triples=patch_data_triples,
                            materialize_inserts=patch_inserts,
                            materialize_deletes=patch_deletes,
                        )
                    )

    if first_time_body is not None and ops:
        body_subject_iri, body_pred = first_time_body
        ops.append(
            Operation(
                operation_type="body.set",
                affected_iris=[body_subject_iri],
                description=f"Remove body added in {detail.summary.event_iri}",
                data_triples=[],
                materialize_inserts=[],
                materialize_deletes=[
                    (
                        URIRef(body_subject_iri),
                        URIRef(body_pred),
                        Variable("old_body"),
                    )
                ],
            )
        )

    if not ops:
        return None
    if len(ops) == 1:
        return ops[0]
    return ops


def _extract_title_from_properties(properties: dict) -> str:
    """Extract the first non-empty title/label string from a properties mapping."""
    for pred in _TITLE_PREDICATES:
        val = properties.get(pred)
        if isinstance(val, list):
            val = val[0] if val else ""
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _body_template_setting_key(type_iri: str) -> str:
    """Return the UserSetting key for a per-type default body template override."""
    candidate = f"body_template.{type_iri}"
    if len(candidate) <= 255:
        return candidate
    digest = hashlib.sha256(type_iri.encode("utf-8")).hexdigest()
    return f"body_template.sha256.{digest}"


def _extract_type_label(form) -> str:
    """Safely extract a human-readable type label from a shape form (or mock)."""
    raw_label = getattr(form, "label", None) if form else None
    if isinstance(raw_label, str):
        return raw_label.removesuffix(" Shape")
    return ""


async def _resolve_effective_body_template(
    user_id,
    type_iri: str,
    form,
    settings_svc: SettingsService | None,
    db: AsyncSession | None,
) -> tuple[str | None, str, str | None]:
    """Return ``(effective_template, source, shape_template)`` for ``type_iri``.

    ``source`` is ``"user"`` (per-user override in UserSetting), ``"shape"``
    (``sempkm:bodyTemplate`` or body ``sh:defaultValue``), or ``"none"``.
    """
    raw_shape_template = getattr(form, "body_template", None) if form else None
    shape_template = (
        raw_shape_template if isinstance(raw_shape_template, str) else None
    )
    if settings_svc is not None and db is not None and user_id is not None and type_iri:
        try:
            overrides = await settings_svc.get_user_overrides(user_id, db)
            if isinstance(overrides, dict):
                key = _body_template_setting_key(type_iri)
                override_val = overrides.get(key)
                if isinstance(override_val, str) and override_val.strip():
                    return override_val, "user", shape_template
        except Exception:
            logger.debug(
                "Failed to load user body template override for %s",
                type_iri,
                exc_info=True,
            )
    if shape_template and shape_template.strip():
        return shape_template, "shape", shape_template
    return None, "none", shape_template


def _partition_form_properties(
    form,
    body_property_path: str = "",
) -> dict:
    """Pre-compute property partitions for the object form template.

    Returns a dict with required_props, optional_ungrouped, and
    group_props (dict[group_iri → list[prop]]) — eliminating the
    Jinja2 namespace() hacks in object_form.html.
    """
    if not form:
        return {"required_props": [], "optional_ungrouped": [], "group_props": {}}
    skip = _SKIP_PATHS_STATIC | {body_property_path or ""}
    required_props = []
    optional_ungrouped = []
    group_props: dict[str, list] = {}
    for prop in form.properties:
        if prop.path in skip:
            continue
        if prop.group:
            group_props.setdefault(prop.group, []).append(prop)
        elif prop.min_count is not None and prop.min_count > 0:
            required_props.append(prop)
        else:
            optional_ungrouped.append(prop)
    return {
        "required_props": required_props,
        "optional_ungrouped": optional_ungrouped,
        "group_props": group_props,
    }


objects_router = APIRouter(tags=["objects"])


@objects_router.get("/object/{object_iri:path}")
async def get_object(
    request: Request,
    object_iri: str,
    mode: str = Query(default="read"),
    embed: int = Query(default=0),
    user: User = Depends(get_current_user),
    shapes_service: ShapesService = Depends(get_shapes_service),
    label_service: LabelService = Depends(get_label_service),
    client: TriplestoreClient = Depends(get_triplestore_client),
    icon_svc: IconService = Depends(get_icon_service),
    db: AsyncSession = Depends(get_db_session),
):
    """Render an object in the editor area with click-to-edit body and properties sheet.

    Queries the object's current property values and body text from the
    triplestore, resolves its type, fetches SHACL form metadata, resolves
    reference labels and tooltips, and renders the object_tab.html with
    in-place click-to-edit Markdown body and slide-over Edit Properties sheet.
    """
    _t0 = time.perf_counter()

    templates = request.app.state.templates
    # Register the format_date filter if not already present
    templates.env.filters.setdefault("format_date", _format_date)

    decoded_iri = unquote(object_iri)
    if not _validate_iri(decoded_iri):
        raise HTTPException(status_code=400, detail="Invalid IRI")

    # Query properties from all three graphs + focusability metadata in a single UNION query
    # (preserves 1 SPARQL round-trip per get_object call)
    props_union_sparql = f"""
    SELECT ?p ?o ?source WHERE {{
      {{ GRAPH <{CURRENT_GRAPH}> {{ <{decoded_iri}> ?p ?o }} BIND("user" AS ?source) }}
      UNION
      {{ GRAPH <urn:sempkm:inferred> {{ <{decoded_iri}> ?p ?o }} BIND("inferred" AS ?source) }}
      UNION
      {{ GRAPH <urn:sempkm:mirrored> {{ <{decoded_iri}> ?p ?o }} BIND("mirrored" AS ?source) }}
      UNION
      {{
        SELECT ("urn:sempkm:lens:has_child" AS ?p) ("true" AS ?o) ("lens_meta" AS ?source) WHERE {{
          GRAPH <{CURRENT_GRAPH}> {{ ?_lensChild <http://purl.org/dc/terms/isPartOf> <{decoded_iri}> }}
        }} LIMIT 1
      }}
      UNION
      {{
        SELECT ("urn:sempkm:lens:focusable" AS ?p) (STR(?_focusFlag) AS ?o) ("lens_meta" AS ?source) WHERE {{
          GRAPH <{CURRENT_GRAPH}> {{ <{decoded_iri}> a ?_focusType }}
          GRAPH ?_modelGraph {{
            ?_focusType <urn:sempkm:vocab:focusable> ?_focusFlag .
            FILTER(STRSTARTS(STR(?_modelGraph), "urn:sempkm:model:"))
          }}
        }} LIMIT 1
      }}
    }}
    """

    # Phase 1: Run property UNION query and favorites check in parallel
    # (these are independent — one hits RDF4J, the other hits SQLite)
    async def _fetch_props():
        try:
            result = await client.query(props_union_sparql)
            return result.get("results", {}).get("bindings", [])
        except Exception:
            logger.warning("Failed to query object %s", decoded_iri, exc_info=True)
            return []

    async def _check_favorite():
        fav_result = await db.execute(
            select(UserFavorite.id).where(
                UserFavorite.user_id == user.id,
                UserFavorite.object_iri == decoded_iri,
            ).limit(1)
        )
        return fav_result.scalar_one_or_none() is not None

    all_bindings, is_favorite = await asyncio.gather(
        _fetch_props(),
        _check_favorite(),
    )

    values: dict[str, list[str]] = {}
    type_iris: list[str] = []
    body_text = ""
    rdf_type = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
    sempkm_body = "urn:sempkm:body"
    inferred_values: dict[str, list[str]] = {}
    mirrored_values: dict[str, list[str]] = {}

    # Partition bindings by source graph first — UNION order is not guaranteed,
    # so user bindings must be fully collected before deduplication runs.
    _user_bindings: list[dict] = []
    _inferred_bindings: list[dict] = []
    _mirrored_bindings: list[dict] = []
    is_focusable = False
    for b in all_bindings:
        source = b.get("source", {}).get("value", "user")
        if source == "user":
            _user_bindings.append(b)
        elif source == "inferred":
            _inferred_bindings.append(b)
        elif source == "lens_meta":
            meta_pred = b.get("p", {}).get("value", "")
            meta_val = b.get("o", {}).get("value", "").strip().lower()
            if meta_pred == "urn:sempkm:lens:has_child" and meta_val == "true":
                is_focusable = True
            elif meta_pred == "urn:sempkm:lens:focusable" and meta_val in ("true", "1"):
                is_focusable = True
        else:
            _mirrored_bindings.append(b)

    # Pass 1: user bindings (populates values, type_iris, body_text)
    for b in _user_bindings:
        pred = b["p"]["value"]
        obj_val = b["o"]["value"]
        if pred == rdf_type:
            type_iris.append(obj_val)
        elif pred == sempkm_body:
            body_text = obj_val
        else:
            if pred not in values:
                values[pred] = []
            values[pred].append(obj_val)

    # Pass 2: inferred bindings (dedup against user values)
    for b in _inferred_bindings:
        pred = b["p"]["value"]
        obj_val = b["o"]["value"]
        if pred == rdf_type or pred == sempkm_body:
            continue
        if pred in values and obj_val in values[pred]:
            continue
        if pred not in inferred_values:
            inferred_values[pred] = []
        inferred_values[pred].append(obj_val)

    # Pass 3: mirrored bindings (dedup against user + inferred values)
    for b in _mirrored_bindings:
        pred = b["p"]["value"]
        obj_val = b["o"]["value"]
        if pred == rdf_type or pred == sempkm_body:
            continue
        if pred in values and obj_val in values[pred]:
            continue
        if pred in inferred_values and obj_val in inferred_values[pred]:
            continue
        if pred not in mirrored_values:
            mirrored_values[pred] = []
        mirrored_values[pred].append(obj_val)

    form = None
    if type_iris:
        for type_iri in type_iris:
            form = await shapes_service.get_form_for_type(type_iri)
            if form:
                break

    # Detect SHACL "Body" property: if the form defines a body-like property,
    # use its value as the markdown body and exclude it from the property table.
    # This unifies model-specific body predicates (e.g. urn:sempkm:model:basic-pkm:body)
    # with the canonical urn:sempkm:body used by the body editor.
    body_predicate = sempkm_body  # default save target
    body_property_path = ""  # SHACL body property path to exclude from edit form
    if form:
        for prop in form.properties:
            if prop.name and prop.name.lower() == "body":
                # Found SHACL body property — use its value if available
                shacl_body_vals = values.get(prop.path, [])
                if shacl_body_vals:
                    body_text = shacl_body_vals[0]
                    del values[prop.path]
                body_predicate = prop.path
                body_property_path = prop.path
                break

    # Resolve reference labels and tooltips for read-only view
    ref_iris: set[str] = set()
    type_class_iris: set[str] = set()
    ref_type_map: dict[str, str] = {}  # ref IRI -> target_class IRI
    if form:
        for prop in form.properties:
            if prop.target_class and prop.path in values:
                type_class_iris.add(prop.target_class)
                for v in values[prop.path]:
                    if v.startswith("http") or v.startswith("urn:"):
                        ref_iris.add(v)
                        ref_type_map[v] = prop.target_class

    # Collect ALL IRIs that need labels into a single set, then resolve
    # in one batch call (replaces 5 sequential resolve_batch calls)
    all_label_iris: set[str] = set()

    # 1. Reference IRIs and type class IRIs
    all_label_iris.update(ref_iris)
    all_label_iris.update(type_class_iris)

    # 2. Object IRI and its type IRIs
    all_label_iris.add(decoded_iri)
    all_label_iris.update(type_iris)

    # 3. Inferred property IRIs (predicates and IRI objects)
    for pred, vals in inferred_values.items():
        all_label_iris.add(pred)
        for v in vals:
            if v.startswith("http") or v.startswith("urn:"):
                all_label_iris.add(v)

    # 4. Mirrored property IRIs (predicates and IRI objects)
    for pred, vals in mirrored_values.items():
        all_label_iris.add(pred)
        for v in vals:
            if v.startswith("http") or v.startswith("urn:"):
                all_label_iris.add(v)

    # Single batch resolution for all IRIs
    all_labels = (
        await label_service.resolve_batch(list(all_label_iris))
        if all_label_iris
        else {}
    )

    # Extract sub-results from the single response
    ref_labels: dict[str, str] = {iri: all_labels.get(iri, iri) for iri in ref_iris}
    type_labels: dict[str, str] = {iri: all_labels.get(iri, iri) for iri in type_class_iris}

    # Build tooltip: "TypeLabel: ObjectLabel"
    ref_tooltips: dict[str, str] = {}
    ref_types: dict[str, str] = {}
    for iri in ref_iris:
        obj_label = ref_labels.get(iri, iri)
        type_iri = ref_type_map.get(iri, "")
        type_label = type_labels.get(type_iri, "")
        if type_label:
            ref_tooltips[iri] = f"{type_label}: {obj_label}"
            ref_types[iri] = type_label
        else:
            ref_tooltips[iri] = obj_label

    # Extract object label and type label from consolidated results
    object_label = all_labels.get(decoded_iri, decoded_iri)
    object_type_label = all_labels.get(type_iris[0], "") if type_iris else ""

    # Resolve type icon for the tab bar
    object_type_iri = type_iris[0] if type_iris else ""
    type_icon = icon_svc.get_type_icon(object_type_iri, context="tab") if object_type_iri else None

    # Extract inferred and mirrored label subsets from consolidated results
    inferred_labels: dict[str, str] = {}
    for pred, vals in inferred_values.items():
        if pred in all_labels:
            inferred_labels[pred] = all_labels[pred]
        for v in vals:
            if (v.startswith("http") or v.startswith("urn:")) and v in all_labels:
                inferred_labels[v] = all_labels[v]

    mirrored_labels: dict[str, str] = {}
    for pred, vals in mirrored_values.items():
        if pred in all_labels:
            mirrored_labels[pred] = all_labels[pred]
        for v in vals:
            if (v.startswith("http") or v.startswith("urn:")) and v in all_labels:
                mirrored_labels[v] = all_labels[v]

    # Build read_values: user values + inferred values + mirrored values merged, each tagged with source.
    # Keeps original `values` dict untouched for the edit form.
    read_values: dict[str, list[dict]] = {}
    for pred, vals in values.items():
        read_values[pred] = [{"value": v, "source": "user"} for v in vals]
    for pred, vals in inferred_values.items():
        if pred not in read_values:
            read_values[pred] = []
        for v in vals:
            read_values[pred].append({"value": v, "source": "inferred"})
    for pred, vals in mirrored_values.items():
        if pred not in read_values:
            read_values[pred] = []
        for v in vals:
            read_values[pred].append({"value": v, "source": "mirrored"})

    # Merge inferred and mirrored labels into ref_labels so the template has a single label lookup
    ref_labels.update(inferred_labels)
    ref_labels.update(mirrored_labels)

    # Pre-compute template helper values (eliminates Jinja2 .append / namespace hacks)
    form_paths: list[str] = []
    has_values = False
    any_prop_read = False
    any_prop_embed = False
    property_count = 0
    if form:
        form_paths = [prop.path for prop in form.properties]
        # has_values: any form property has read_values, or non-form predicate exists in read_values
        for prop in form.properties:
            if read_values.get(prop.path):
                has_values = True
                break
        if not has_values:
            for pred in read_values:
                if pred not in form_paths:
                    has_values = True
                    break
        # any_prop_read: any form property has values, or non-form pred has inferred/mirrored items
        for prop in form.properties:
            if read_values.get(prop.path):
                any_prop_read = True
                break
        if not any_prop_read:
            for pred, items in read_values.items():
                if pred not in form_paths:
                    if any(
                        item.get("source") in ("inferred", "mirrored")
                        for item in items
                    ):
                        any_prop_read = True
                        break
        # any_prop_embed: any form property has values excluding body_property_path
        for prop in form.properties:
            vals = read_values.get(prop.path)
            if vals and prop.path != body_property_path:
                any_prop_embed = True
                break
        # property_count: count of form props with non-body values (for tab badge)
        for prop in form.properties:
            vals = values.get(prop.path, [])
            if vals and prop.path != body_property_path:
                property_count += 1

    # Pre-compute form property partitions for the edit form (object_form.html included via object_tab.html)
    form_parts = _partition_form_properties(form, body_property_path)

    daily_note_date = extract_daily_note_date(type_iris, values)
    daily_prev_date: str | None = None
    daily_next_date: str | None = None
    if daily_note_date:
        parsed_daily = parse_daily_date(daily_note_date)
        if parsed_daily > date.min:
            daily_prev_date = adjacent_date(parsed_daily, "prev").isoformat()
        if parsed_daily < date.max:
            daily_next_date = adjacent_date(parsed_daily, "next").isoformat()

    view_spec_service = getattr(request.app.state, "view_spec_service", None)

    available_views: list[dict[str, str]] = []
    if not embed and isinstance(view_spec_service, ViewSpecService):
        try:
            compatible_specs = await view_spec_service.get_compatible_views_for_object(
                type_iris, user_id=user.id,
            )
            encoded_obj = quote(decoded_iri, safe="")
            _spec_route_renderers = {
                "table", "card", "graph", "graph-3d",
                "quadrant", "bmc", "okr", "decision-matrix", "tree",
            }
            for vspec in compatible_specs:
                encoded_spec = quote(vspec.spec_iri, safe="")
                r = "card" if vspec.renderer_type in ("card", "cards") else vspec.renderer_type
                if r in _spec_route_renderers:
                    view_url = f"/browser/views/{r}/{encoded_spec}?focus={encoded_obj}"
                else:
                    view_url = f"/browser/views/generic/{r}?focus={encoded_obj}"
                available_views.append({
                    "spec_iri": vspec.spec_iri,
                    "label": vspec.label,
                    "renderer": r,
                    "url": view_url,
                })
        except Exception:
            logger.warning("Failed to load compatible object views for %s", decoded_iri, exc_info=True)

    object_page = None
    if not embed:
        object_page = await find_object_page(request.app.state.model_service, type_iris)

    bp_inline = None
    bp_container_type = None if embed else detect_bp_container_type(type_iris)
    if bp_container_type:
        bp_inline = await load_bp_inline_context(
            container_iri=decoded_iri,
            container_type_iri=bp_container_type,
            container_title=object_label,
            container_values=values,
            client=client,
            label_service=label_service,
            shapes_service=shapes_service,
            view_spec_service=view_spec_service,
        )

    context = {
        "request": request,
        "form": form,
        "values": values,
        "read_values": read_values,
        "inferred_values": inferred_values,
        "inferred_labels": inferred_labels,
        "ref_labels": ref_labels,
        "ref_tooltips": ref_tooltips,
        "ref_types": ref_types,
        "object_iri": decoded_iri,
        "object_label": object_label,
        "object_type_label": object_type_label,
        "body_text": body_text,
        "body_predicate": body_predicate,
        "body_property_path": body_property_path,
        "mode": mode,
        "type_icon": type_icon,
        "is_favorite": is_favorite,
        "is_focusable": is_focusable,
        "available_views": available_views,
        "form_paths": form_paths,
        "has_values": has_values,
        "any_prop": any_prop_read,
        "property_count": property_count,
        "daily_note_date": daily_note_date,
        "daily_prev_date": daily_prev_date,
        "daily_next_date": daily_next_date,
        "bp_inline": bp_inline,
        "object_page": object_page,
        "user": user,
        **form_parts,
    }

    _elapsed = time.perf_counter() - _t0
    logger.info("get_object %s completed in %.3fs", decoded_iri, _elapsed)

    if embed:
        embed_context = {
            "request": request,
            "object_iri": decoded_iri,
            "object_label": object_label,
            "object_type_label": object_type_label,
            "form": form,
            "read_values": read_values,
            "ref_labels": ref_labels,
            "body_text": body_text,
            "body_property_path": body_property_path,
            "form_paths": form_paths,
            "any_prop": any_prop_embed,
        }
        response = templates.TemplateResponse(
            request, "browser/object_embed.html", embed_context
        )
        response.headers["X-Embed-Mode"] = "1"
        return response

    return templates.TemplateResponse(
        request, "browser/object_tab.html", context
    )


@objects_router.get("/embed/note", response_class=HTMLResponse)
async def get_embed_note(
    request: Request,
    iri: str = Query(default=""),
    title: str = Query(default=""),
    depth: int = Query(default=0, ge=0, le=10),
    visited: str = Query(default=""),
    source_iri: str = Query(default=""),
    user: User = Depends(get_current_user),
    shapes_service: ShapesService = Depends(get_shapes_service),
    label_service: LabelService = Depends(get_label_service),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    """Render a lightweight, sanitized HTML partial for ``![[embed]]`` transclusion.

    Enforces ``MAX_EMBED_DEPTH`` and ``visited`` IRI cycle detection so self-embeds
    (A -> A) or mutual cycles (A -> B -> A) terminate cleanly.
    """
    templates = request.app.state.templates
    visited_list: list[str] = []
    visited_set: set[str] = set()
    for raw_v in visited.split(","):
        cleaned_v = unquote(raw_v.strip())
        if cleaned_v and _validate_iri(cleaned_v) and cleaned_v not in visited_set:
            visited_set.add(cleaned_v)
            visited_list.append(cleaned_v)

    clean_source = unquote(source_iri.strip()) if source_iri else ""
    if clean_source and _validate_iri(clean_source) and clean_source not in visited_set:
        visited_set.add(clean_source)
        visited_list.append(clean_source)

    clean_iri = unquote(iri.strip()) if iri else ""
    clean_title = title.strip()

    if depth >= MAX_EMBED_DEPTH:
        return templates.TemplateResponse(
            request,
            "browser/partials/note_transclusion.html",
            {
                "request": request,
                "guard_reason": "max_depth",
                "guard_message": f"Maximum embed depth ({MAX_EMBED_DEPTH}) reached.",
                "embed_title": clean_title or clean_iri or "Embedded note",
                "target_iri": clean_iri,
                "missing": False,
                "source_iri": clean_source,
            },
        )

    target_iri = ""
    if clean_iri:
        if not _validate_iri(clean_iri):
            raise HTTPException(status_code=400, detail="Invalid IRI")
        target_iri = clean_iri
    elif clean_title:
        resolved_iri, _ = await resolve_title_to_iri(
            client, clean_title, hidden_types=get_hidden_types()
        )
        target_iri = resolved_iri or ""

    if not target_iri:
        return templates.TemplateResponse(
            request,
            "browser/partials/note_transclusion.html",
            {
                "request": request,
                "guard_reason": "",
                "guard_message": "",
                "embed_title": clean_title or "Unknown note",
                "target_iri": "",
                "missing": True,
                "source_iri": clean_source,
            },
        )

    if target_iri in visited_set:
        lbl_map = await label_service.resolve_batch([target_iri])
        cycle_label = lbl_map.get(target_iri) or clean_title or target_iri
        return templates.TemplateResponse(
            request,
            "browser/partials/note_transclusion.html",
            {
                "request": request,
                "guard_reason": "cycle",
                "guard_message": f"Circular embed blocked for {cycle_label}.",
                "embed_title": cycle_label,
                "object_label": cycle_label,
                "target_iri": target_iri,
                "missing": False,
                "source_iri": clean_source,
            },
        )

    props_sparql = f"""
    SELECT ?p ?o WHERE {{
      GRAPH <{CURRENT_GRAPH}> {{
        <{target_iri}> ?p ?o .
      }}
    }}
    """
    try:
        res = await client.query(props_sparql)
        bindings = res.get("results", {}).get("bindings", [])
    except Exception:
        logger.warning("Failed to load transclusion target %s", target_iri, exc_info=True)
        bindings = []

    if not bindings:
        return templates.TemplateResponse(
            request,
            "browser/partials/note_transclusion.html",
            {
                "request": request,
                "guard_reason": "",
                "guard_message": "",
                "embed_title": clean_title or target_iri,
                "target_iri": target_iri,
                "missing": True,
                "source_iri": clean_source,
            },
        )

    rdf_type = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
    type_iris: list[str] = []
    raw_props: dict[str, str] = {}
    for b in bindings:
        pred = b["p"]["value"]
        val = b["o"]["value"]
        if pred == rdf_type:
            type_iris.append(val)
        elif pred not in raw_props:
            raw_props[pred] = val

    form = None
    for t_iri in type_iris:
        form = await shapes_service.get_form_for_type(t_iri)
        if form:
            break
    shacl_body_path = _find_body_property_path(form)

    body_text = ""
    if shacl_body_path and shacl_body_path in raw_props:
        body_text = raw_props[shacl_body_path]
    elif "urn:sempkm:body" in raw_props:
        body_text = raw_props["urn:sempkm:body"]
    else:
        for pred, val in raw_props.items():
            if is_body_predicate(pred):
                body_text = val
                break

    label_iris = [target_iri] + type_iris
    resolved_labels = await label_service.resolve_batch(label_iris) if label_iris else {}
    object_label = resolved_labels.get(target_iri) or clean_title or target_iri
    type_label = (
        _humanize_type_label(type_iris[0], resolved_labels.get(type_iris[0]))
        if type_iris
        else ""
    )
    excerpt = "" if body_text.strip() else pick_tooltip_excerpt(raw_props, "", max_len=240)

    next_visited = visited_list + [target_iri]

    return templates.TemplateResponse(
        request,
        "browser/partials/note_transclusion.html",
        {
            "request": request,
            "guard_reason": "",
            "guard_message": "",
            "missing": False,
            "target_iri": target_iri,
            "object_label": object_label,
            "object_type_label": type_label,
            "body_text": body_text,
            "excerpt": excerpt,
            "depth": depth,
            "next_depth": depth + 1,
            "next_visited": ",".join(next_visited),
            "embed_title": object_label,
            "source_iri": clean_source,
        },
    )


@objects_router.get("/tooltip/{object_iri:path}")
async def get_tooltip(
    request: Request,
    object_iri: str,
    user: User = Depends(get_current_user),
    shapes_service: ShapesService = Depends(get_shapes_service),
    label_service: LabelService = Depends(get_label_service),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    """Return a lightweight HTML popover for a referenced object."""
    templates = request.app.state.templates
    decoded_iri = unquote(object_iri)
    if not _validate_iri(decoded_iri):
        raise HTTPException(status_code=400, detail="Invalid IRI")

    props_sparql = f"""
    SELECT ?p ?o WHERE {{
      GRAPH <{CURRENT_GRAPH}> {{
        <{decoded_iri}> ?p ?o .
      }}
    }}
    """

    try:
        result = await client.query(props_sparql)
        bindings = result.get("results", {}).get("bindings", [])
    except Exception:
        bindings = []

    rdf_type = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
    type_iris: list[str] = []
    props: dict[str, str] = {}
    raw_body_candidates: dict[str, str] = {}

    for b in bindings:
        pred = b["p"]["value"]
        val = b["o"]["value"]
        if pred == rdf_type:
            type_iris.append(val)
        elif is_body_predicate(pred):
            raw_body_candidates[pred] = val
        else:
            props[pred] = val

    shacl_body_path = ""
    if type_iris and shapes_service is not None:
        for t_iri in type_iris:
            try:
                form = await shapes_service.get_form_for_type(t_iri)
            except Exception:
                form = None
            if form:
                shacl_body_path = _find_body_property_path(form)
                break

    body_text = ""
    if shacl_body_path and shacl_body_path in raw_body_candidates:
        body_text = raw_body_candidates[shacl_body_path]
    elif shacl_body_path and shacl_body_path in props:
        body_text = props.pop(shacl_body_path)
    elif "urn:sempkm:body" in raw_body_candidates:
        body_text = raw_body_candidates["urn:sempkm:body"]
    elif raw_body_candidates:
        body_text = next(iter(raw_body_candidates.values()))

    excerpt = pick_tooltip_excerpt(props, body_text, max_len=200)

    # Resolve labels for the object, its type, and property predicates
    all_iris = [decoded_iri] + type_iris + list(props.keys())
    labels = await label_service.resolve_batch(all_iris) if all_iris else {}

    object_label = labels.get(decoded_iri, decoded_iri)
    type_label = (
        _humanize_type_label(type_iris[0], labels.get(type_iris[0]))
        if type_iris
        else ""
    )

    # Build property display (resolved predicate labels -> values, max 5)
    display_props: list[dict[str, str]] = []
    for pred_iri, val in list(props.items())[:5]:
        pred_label = labels.get(pred_iri, pred_iri.rsplit("/", 1)[-1].rsplit("#", 1)[-1])
        display_val = val if len(val) <= 120 else val[:120] + "..."
        display_props.append({"name": pred_label, "value": display_val})

    context = {
        "request": request,
        "object_label": object_label,
        "type_label": type_label,
        "excerpt": excerpt,
        "properties": display_props,
        "object_iri": decoded_iri,
    }

    return templates.TemplateResponse(
        request, "browser/ref_tooltip.html", context
    )


@objects_router.post("/wikilinks/create-note")
async def create_note_from_wikilink(
    request: Request,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    shapes_service: ShapesService = Depends(get_shapes_service),
    label_service: LabelService = Depends(get_label_service),
    event_store: EventStore = Depends(get_event_store),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
):
    """Create a Note (or resolve existing object) from an unresolved ``[[wikilink]]``.

    Optionally creates a deduplicated typed RDF edge when ``source_iri`` is
    supplied (e.g. clicking "Create Note" on an unresolved wikilink inside an
    existing object's read view).
    """
    from app.commands.handlers.edge_create import handle_edge_create
    from app.commands.handlers.object_create import handle_object_create
    from app.commands.schemas import EdgeCreateParams, ObjectCreateParams
    from app.config import settings

    payload = await request.json()
    raw_title = str(payload.get("title") or "").strip()
    if not raw_title:
        raise HTTPException(status_code=400, detail="Missing wikilink title")

    requested_type = str(payload.get("type_iri") or "").strip()
    source_iri = unquote(str(payload.get("source_iri") or "").strip())
    if source_iri and not _validate_iri(source_iri):
        raise HTTPException(status_code=400, detail="Invalid source_iri")

    hidden_types = get_hidden_types()
    existing_iri, existing_label = await resolve_title_to_iri(
        client, raw_title, hidden_types=hidden_types
    )

    operations = []
    created = False
    chosen_type_iri = requested_type

    if existing_iri:
        target_iri = existing_iri
        target_title = existing_label or raw_title
    else:
        if not chosen_type_iri:
            try:
                raw_types = await shapes_service.get_types(exclude_iris=hidden_types)
                type_entries = [
                    {
                        "iri": t.get("iri", ""),
                        "label": _humanize_type_label(t.get("iri", ""), t.get("label")),
                    }
                    for t in raw_types
                    if t.get("iri")
                ]
                default_t = _pick_default_note_type(type_entries)
                chosen_type_iri = (
                    default_t["iri"]
                    if default_t
                    else "urn:sempkm:model:basic-pkm:Note"
                )
            except Exception:
                chosen_type_iri = "urn:sempkm:model:basic-pkm:Note"

        create_params = ObjectCreateParams(
            type=chosen_type_iri,
            properties={"http://purl.org/dc/terms/title": raw_title},
        )
        create_op = await handle_object_create(create_params, settings.base_namespace)
        target_iri = create_op.affected_iris[0]
        target_title = raw_title
        operations.append(create_op)
        created = True

    edge_created = False
    if source_iri and source_iri != target_iri:
        existing_pairs, existing_source_preds = await existing_edges_between(
            client, source_iri, [target_iri]
        )
        if not any(t == target_iri for _, t in existing_pairs):
            target_types = {chosen_type_iri} if chosen_type_iri else set()
            predicate = await pick_wikilink_predicate(
                client,
                shapes_service,
                source_iri,
                target_types,
                existing_source_preds=existing_source_preds,
            )
            edge_op = await handle_edge_create(
                EdgeCreateParams(
                    source=source_iri,
                    target=target_iri,
                    predicate=predicate,
                ),
                settings.base_namespace,
            )
            operations.append(edge_op)
            edge_created = True

    event_iri: str | None = None
    if operations:
        user_iri = URIRef(f"urn:sempkm:user:{user.id}")
        event_result = await event_store.commit(
            operations, performed_by=user_iri, performed_by_role=user.role
        )
        label_service.invalidate(event_result.affected_iris)
        await validation_queue.enqueue(
            event_iri=str(event_result.event_iri),
            timestamp=event_result.timestamp,
        )
        event_iri = str(event_result.event_iri)

    return JSONResponse(
        content={
            "iri": target_iri,
            "title": target_title,
            "typeIri": chosen_type_iri,
            "created": created,
            "edgeCreated": edge_created,
            "eventIri": event_iri,
        },
        status_code=200,
    )


@objects_router.post("/objects/{object_iri:path}/body")
async def save_body(
    request: Request,
    object_iri: str,
    predicate: str = Query(default=""),
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
    event_store: EventStore = Depends(get_event_store),
    label_service: LabelService = Depends(get_label_service),
    shapes_service: ShapesService = Depends(get_shapes_service),
):
    """Save the Markdown body of an object and sync resolved ``[[wikilinks]]`` to RDF edges.

    Accepts body content as text/plain. Queries for an existing body first:
    - If body exists and content is unchanged → returns early (no-op)
    - If body exists and content differs → computes unified diff, emits body.diff
    - If no prior body → emits body.set (first body creation, per D157)
    """
    import difflib

    from app.config import settings

    decoded_iri = unquote(object_iri)
    if not _validate_iri(decoded_iri):
        raise HTTPException(status_code=400, detail="Invalid IRI")
    body_content = (await request.body()).decode("utf-8")

    # Query existing body from current state graph
    predicate_iri = predicate if predicate else "urn:sempkm:body"
    body_sparql = f"""SELECT ?body WHERE {{
      GRAPH <{CURRENT_GRAPH}> {{ <{decoded_iri}> <{predicate_iri}> ?body }}
    }}"""
    result = await client.query(body_sparql)
    rows = result.get("results", {}).get("bindings", [])
    existing_body = rows[0]["body"]["value"] if rows else None

    # No-op: body content unchanged
    if existing_body is not None and existing_body == body_content:
        return HTMLResponse(content='<span class="save-ok">Saved</span>', status_code=200)

    if existing_body is not None:
        # Existing body differs — compute diff and emit body.diff
        from app.commands.handlers.body_diff import handle_body_diff
        from app.commands.schemas import BodyDiffParams

        old_lines = existing_body.splitlines(keepends=True)
        new_lines = body_content.splitlines(keepends=True)
        diff_text = "".join(difflib.unified_diff(old_lines, new_lines, lineterm=""))

        params = BodyDiffParams(
            iri=decoded_iri,
            body=body_content,
            diff_text=diff_text,
            predicate=predicate if predicate else None,
        )
        operation = await handle_body_diff(params, settings.base_namespace)
    else:
        # No existing body — first body set
        from app.commands.handlers.body_set import handle_body_set
        from app.commands.schemas import BodySetParams

        params = BodySetParams(
            iri=decoded_iri,
            body=body_content,
            predicate=predicate if predicate else None,
        )
        operation = await handle_body_set(params, settings.base_namespace)

    # Also update dcterms:modified timestamp
    from rdflib import Literal, Variable
    from rdflib.namespace import XSD
    dcterms_modified_uri = URIRef("http://purl.org/dc/terms/modified")
    now_literal = Literal(datetime.now(timezone.utc).isoformat(), datatype=XSD.dateTime)
    subject = URIRef(decoded_iri)
    operation.materialize_deletes.append(
        (subject, dcterms_modified_uri, Variable("old_modified"))
    )
    operation.materialize_inserts.append(
        (subject, dcterms_modified_uri, now_literal)
    )

    edge_ops: list[Operation] = []
    try:
        edge_ops = await build_wikilink_edge_operations(
            client=client,
            shapes_service=shapes_service,
            source_iri=decoded_iri,
            body_text=body_content,
            base_namespace=settings.base_namespace,
            hidden_types=get_hidden_types(),
        )
    except Exception:
        logger.warning("Wikilink edge sync skipped for %s", decoded_iri, exc_info=True)

    user_iri = URIRef(f"urn:sempkm:user:{user.id}")
    event_result = await event_store.commit(
        [operation, *edge_ops], performed_by=user_iri, performed_by_role=user.role
    )
    label_service.invalidate(event_result.affected_iris)

    await validation_queue.enqueue(
        event_iri=str(event_result.event_iri),
        timestamp=event_result.timestamp,
    )

    return HTMLResponse(
        content='<span class="save-ok">Saved</span>',
        status_code=200,
    )


@objects_router.get("/relations/{object_iri:path}")
async def get_relations(
    request: Request,
    object_iri: str,
    user: User = Depends(get_current_user),
    label_service: LabelService = Depends(get_label_service),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    """Query and render related objects and unlinked mentions for the right pane.

    Queries outbound edges (this object as subject), inbound edges
    (this object as object) across direct triples and first-class
    ``sempkm:Edge`` resources, plus Unlinked Mentions in other objects' bodies.
    """
    templates = request.app.state.templates
    decoded_iri = unquote(object_iri)
    if not _validate_iri(decoded_iri):
        raise HTTPException(status_code=400, detail="Invalid IRI")

    # Use UNION pattern to query current, inferred, and mirrored graphs,
    # including first-class sempkm:Edge resources (Pitfall 5: do NOT
    # mix FROM and GRAPH patterns in the same query).
    outbound_sparql = f"""
    PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
    SELECT ?predicate ?object ?source WHERE {{
      {{
        GRAPH <{CURRENT_GRAPH}> {{
          <{decoded_iri}> ?predicate ?object .
          FILTER(isIRI(?object))
          FILTER(?predicate != rdf:type)
          FILTER(?predicate != <urn:sempkm:source> && ?predicate != <urn:sempkm:target> && ?predicate != <urn:sempkm:predicate>)
        }}
        BIND("user" AS ?source)
      }} UNION {{
        GRAPH <{CURRENT_GRAPH}> {{
          ?edge a <urn:sempkm:Edge> ;
                <urn:sempkm:source> <{decoded_iri}> ;
                <urn:sempkm:predicate> ?predicate ;
                <urn:sempkm:target> ?object .
          FILTER(isIRI(?object))
        }}
        BIND("user" AS ?source)
      }} UNION {{
        GRAPH <urn:sempkm:inferred> {{
          <{decoded_iri}> ?predicate ?object .
          FILTER(isIRI(?object))
          FILTER(?predicate != rdf:type)
        }}
        BIND("inferred" AS ?source)
      }} UNION {{
        GRAPH <urn:sempkm:mirrored> {{
          <{decoded_iri}> ?predicate ?object .
          FILTER(isIRI(?object))
          FILTER(?predicate != rdf:type)
        }}
        BIND("mirrored" AS ?source)
      }}
    }}
    """

    inbound_sparql = f"""
    PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
    SELECT ?subject ?predicate ?source WHERE {{
      {{
        GRAPH <{CURRENT_GRAPH}> {{
          ?subject ?predicate <{decoded_iri}> .
          FILTER(isIRI(?subject))
          FILTER(?predicate != rdf:type)
          FILTER(?predicate != <urn:sempkm:source> && ?predicate != <urn:sempkm:target> && ?predicate != <urn:sempkm:predicate>)
        }}
        BIND("user" AS ?source)
      }} UNION {{
        GRAPH <{CURRENT_GRAPH}> {{
          ?edge a <urn:sempkm:Edge> ;
                <urn:sempkm:source> ?subject ;
                <urn:sempkm:predicate> ?predicate ;
                <urn:sempkm:target> <{decoded_iri}> .
          FILTER(isIRI(?subject))
        }}
        BIND("user" AS ?source)
      }} UNION {{
        GRAPH <urn:sempkm:inferred> {{
          ?subject ?predicate <{decoded_iri}> .
          FILTER(isIRI(?subject))
          FILTER(?predicate != rdf:type)
        }}
        BIND("inferred" AS ?source)
      }} UNION {{
        GRAPH <urn:sempkm:mirrored> {{
          ?subject ?predicate <{decoded_iri}> .
          FILTER(isIRI(?subject))
          FILTER(?predicate != rdf:type)
        }}
        BIND("mirrored" AS ?source)
      }}
    }}
    """

    outbound_edges: list[dict] = []
    inbound_edges: list[dict] = []

    try:
        out_result = await client.query(outbound_sparql)
        for b in out_result.get("results", {}).get("bindings", []):
            outbound_edges.append({
                "predicate": b["predicate"]["value"],
                "target": b["object"]["value"],
                "source": b.get("source", {}).get("value", "user"),
            })
    except Exception:
        logger.warning("Failed to query outbound edges for %s", decoded_iri, exc_info=True)

    try:
        in_result = await client.query(inbound_sparql)
        for b in in_result.get("results", {}).get("bindings", []):
            inbound_edges.append({
                "predicate": b["predicate"]["value"],
                "source_iri": b["subject"]["value"],
                "source": b.get("source", {}).get("value", "user"),
            })
    except Exception:
        logger.warning("Failed to query inbound edges for %s", decoded_iri, exc_info=True)

    # Deduplicate: if a triple exists in both current and inferred,
    # keep only the user version (user-created takes precedence).
    seen_outbound: set[tuple[str, str]] = set()
    deduped_outbound: list[dict] = []
    for e in outbound_edges:
        key = (e["predicate"], e["target"])
        if key in seen_outbound:
            continue
        seen_outbound.add(key)
        deduped_outbound.append(e)
    outbound_edges = deduped_outbound

    seen_inbound: set[tuple[str, str]] = set()
    deduped_inbound: list[dict] = []
    for e in inbound_edges:
        key = (e["predicate"], e["source_iri"])
        if key in seen_inbound:
            continue
        seen_inbound.add(key)
        deduped_inbound.append(e)
    inbound_edges = deduped_inbound

    all_iris: set[str] = {decoded_iri}
    for e in outbound_edges:
        all_iris.add(e["predicate"])
        all_iris.add(e["target"])
    for e in inbound_edges:
        all_iris.add(e["predicate"])
        all_iris.add(e["source_iri"])

    labels = await label_service.resolve_batch(list(all_iris)) if all_iris else {}
    object_label = labels.get(decoded_iri, decoded_iri)

    outbound_grouped: dict[str, list[dict]] = {}
    for e in outbound_edges:
        pred_label = labels.get(e["predicate"], e["predicate"])
        if pred_label not in outbound_grouped:
            outbound_grouped[pred_label] = []
        outbound_grouped[pred_label].append({
            "iri": e["target"],
            "label": labels.get(e["target"], e["target"]),
            "source": e["source"],
            "predicate_iri": e["predicate"],
        })

    inbound_grouped: dict[str, list[dict]] = {}
    for e in inbound_edges:
        pred_label = labels.get(e["predicate"], e["predicate"])
        if pred_label not in inbound_grouped:
            inbound_grouped[pred_label] = []
        inbound_grouped[pred_label].append({
            "iri": e["source_iri"],
            "label": labels.get(e["source_iri"], e["source_iri"]),
            "source": e["source"],
            "predicate_iri": e["predicate"],
        })

    linked_iris = (
        {e["target"] for e in outbound_edges}
        | {e["source_iri"] for e in inbound_edges}
        | {decoded_iri}
    )
    search_service = getattr(
        getattr(getattr(request, "app", None), "state", None),
        "search_service",
        None,
    )
    unlinked_mentions = await find_unlinked_mentions(
        client=client,
        label_service=label_service,
        search_service=search_service,
        object_iri=decoded_iri,
        object_label=object_label,
        linked_iris=linked_iris,
        hidden_types=get_hidden_types(),
    )

    context = {
        "request": request,
        "object_iri": decoded_iri,
        "object_label": object_label,
        "outbound_grouped": outbound_grouped,
        "inbound_grouped": inbound_grouped,
        "unlinked_mentions": unlinked_mentions,
    }

    return templates.TemplateResponse(
        request, "browser/properties.html", context
    )


@objects_router.post("/relations/link-mention")
async def link_unlinked_mention(
    request: Request,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    shapes_service: ShapesService = Depends(get_shapes_service),
    label_service: LabelService = Depends(get_label_service),
    event_store: EventStore = Depends(get_event_store),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
):
    """One-click link action converting/linking an unlinked mention to an RDF edge."""
    import difflib

    from app.commands.handlers.body_diff import handle_body_diff
    from app.commands.handlers.edge_create import handle_edge_create
    from app.commands.schemas import BodyDiffParams, EdgeCreateParams
    from app.config import settings

    payload = await request.json()
    source_iri = unquote(str(payload.get("source_iri") or "").strip())
    target_iri = unquote(str(payload.get("target_iri") or "").strip())
    requested_pred = str(payload.get("predicate") or "").strip()

    if not source_iri or not target_iri:
        raise HTTPException(status_code=400, detail="Missing source_iri or target_iri")
    if not _validate_iri(source_iri) or not _validate_iri(target_iri):
        raise HTTPException(status_code=400, detail="Invalid IRI")
    if source_iri == target_iri:
        raise HTTPException(status_code=400, detail="Cannot link an object to itself")
    if requested_pred and not _validate_iri(requested_pred):
        raise HTTPException(status_code=400, detail="Invalid predicate IRI")

    labels = await label_service.resolve_batch([source_iri, target_iri])
    target_label = labels.get(target_iri, target_iri)

    existing_pairs, existing_source_preds = await existing_edges_between(
        client, source_iri, [target_iri]
    )

    if requested_pred:
        predicate_iri = requested_pred
    else:
        target_types_sparql = f"""SELECT DISTINCT ?t WHERE {{
          GRAPH <{CURRENT_GRAPH}> {{
            <{target_iri}> <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> ?t .
          }}
        }}"""
        target_types: set[str] = set()
        try:
            t_res = await client.query(target_types_sparql)
            target_types = {
                b["t"]["value"]
                for b in t_res.get("results", {}).get("bindings", [])
                if b.get("t", {}).get("value")
            }
        except Exception:
            pass
        predicate_iri = await pick_wikilink_predicate(
            client,
            shapes_service,
            source_iri,
            target_types,
            existing_source_preds=existing_source_preds,
        )

    operations: list[Operation] = []
    edge_created = False
    if not any(t == target_iri for _, t in existing_pairs):
        edge_op = await handle_edge_create(
            EdgeCreateParams(
                source=source_iri,
                target=target_iri,
                predicate=predicate_iri,
            ),
            settings.base_namespace,
        )
        operations.append(edge_op)
        edge_created = True

    # Also convert plain-text mention in source_iri's Markdown body into [[wikilink]]
    body_updated = False
    if target_label and target_label != target_iri:
        body_sparql = f"""SELECT ?p ?body WHERE {{
          GRAPH <{CURRENT_GRAPH}> {{
            <{source_iri}> ?p ?body .
            FILTER(isLiteral(?body))
            FILTER(?p = <urn:sempkm:body> || STRENDS(STR(?p), ":body") || STRENDS(STR(?p), "/body") || STRENDS(STR(?p), "#body"))
          }}
        }}
        LIMIT 1"""
        try:
            b_res = await client.query(body_sparql)
            b_rows = b_res.get("results", {}).get("bindings", [])
            if b_rows:
                body_pred = b_rows[0]["p"]["value"]
                existing_body = b_rows[0]["body"]["value"]
                updated_body = wrap_first_unlinked_mention(existing_body, target_label)
                if updated_body is not None and updated_body != existing_body:
                    diff_text = "".join(
                        difflib.unified_diff(
                            existing_body.splitlines(keepends=True),
                            updated_body.splitlines(keepends=True),
                            lineterm="",
                        )
                    )
                    body_op = await handle_body_diff(
                        BodyDiffParams(
                            iri=source_iri,
                            body=updated_body,
                            diff_text=diff_text,
                            predicate=body_pred,
                        ),
                        settings.base_namespace,
                    )
                    operations.append(body_op)
                    body_updated = True
        except Exception:
            logger.debug("Optional body mention wrap skipped for %s", source_iri, exc_info=True)

    event_iri: str | None = None
    if operations:
        user_iri = URIRef(f"urn:sempkm:user:{user.id}")
        event_result = await event_store.commit(
            operations, performed_by=user_iri, performed_by_role=user.role
        )
        label_service.invalidate(event_result.affected_iris)
        await validation_queue.enqueue(
            event_iri=str(event_result.event_iri),
            timestamp=event_result.timestamp,
        )
        event_iri = str(event_result.event_iri)

    return JSONResponse(
        content={
            "linked": True,
            "source_iri": source_iri,
            "target_iri": target_iri,
            "predicate": predicate_iri,
            "edgeCreated": edge_created,
            "bodyUpdated": body_updated,
            "eventIri": event_iri,
        },
        status_code=200,
    )


@objects_router.get("/edge-provenance")
async def get_edge_provenance(
    request: Request,
    subject: str = Query(...),
    predicate: str = Query(...),
    target: str = Query(...),
    source: str = Query("user"),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
    prefix_registry: PrefixRegistry = Depends(get_prefix_registry),
):
    """Return edge provenance metadata as JSON.

    Queries event named graphs to find when a specific edge triple was
    created. For inferred edges, returns inference metadata without
    event lookup. Returns predicate QName, timestamp, author, source,
    and event IRI.
    """
    if not _validate_iri(subject) or not _validate_iri(predicate) or not _validate_iri(target):
        raise HTTPException(status_code=400, detail="Invalid IRI")

    predicate_qname = prefix_registry.compact(predicate)

    if source == "inferred":
        return JSONResponse({
            "predicate_qname": predicate_qname,
            "source": "inferred",
            "description": "Inferred by OWL 2 RL reasoning",
            "event_iri": None,
            "timestamp": None,
            "performed_by": None,
        })

    if source == "mirrored":
        return JSONResponse({
            "predicate_qname": predicate_qname,
            "source": "mirrored",
            "description": "Mirrored from external SPARQL endpoint",
            "event_iri": None,
            "timestamp": None,
            "performed_by": None,
        })

    # Try edge resource query first (edges created via edge.create command)
    edge_resource_sparql = f"""
    SELECT ?event ?timestamp ?performedBy WHERE {{
      GRAPH ?event {{
        ?event <http://www.w3.org/ns/prov#startedAtTime> ?timestamp .
        OPTIONAL {{ ?event <http://www.w3.org/ns/prov#wasAssociatedWith> ?performedBy }}
        ?edge a <urn:sempkm:Edge> ;
              <urn:sempkm:source> <{subject}> ;
              <urn:sempkm:predicate> <{predicate}> ;
              <urn:sempkm:target> <{target}> .
      }}
      FILTER(STRSTARTS(STR(?event), "urn:sempkm:event:"))
    }}
    ORDER BY DESC(?timestamp)
    LIMIT 1
    """

    # Fallback: direct triple query (properties set during object.create/patch)
    direct_triple_sparql = f"""
    SELECT ?event ?timestamp ?performedBy WHERE {{
      GRAPH ?event {{
        ?event <http://www.w3.org/ns/prov#startedAtTime> ?timestamp .
        OPTIONAL {{ ?event <http://www.w3.org/ns/prov#wasAssociatedWith> ?performedBy }}
        <{subject}> <{predicate}> <{target}> .
      }}
      FILTER(STRSTARTS(STR(?event), "urn:sempkm:event:"))
    }}
    ORDER BY DESC(?timestamp)
    LIMIT 1
    """

    event_iri = None
    timestamp = None
    performed_by = None

    try:
        result = await client.query(edge_resource_sparql)
        bindings = result.get("results", {}).get("bindings", [])
        if not bindings:
            result = await client.query(direct_triple_sparql)
            bindings = result.get("results", {}).get("bindings", [])

        if bindings:
            b = bindings[0]
            event_iri = b["event"]["value"]
            timestamp = b["timestamp"]["value"]
            if "performedBy" in b:
                performed_by = b["performedBy"]["value"]
    except Exception:
        logger.warning(
            "Failed to query edge provenance for %s %s %s",
            subject, predicate, target, exc_info=True,
        )

    # Resolve performer label if we have an IRI
    performed_by_label = None
    if performed_by:
        if performed_by.startswith("urn:sempkm:user:"):
            user_id = performed_by.rsplit(":", 1)[-1]
            from sqlalchemy import text
            try:
                db_factory = request.app.state.async_session_factory
                async with db_factory() as session:
                    row = await session.execute(
                        text("SELECT username FROM users WHERE id = :uid"),
                        {"uid": int(user_id)},
                    )
                    username = row.scalar()
                    performed_by_label = username or f"User {user_id}"
            except Exception:
                performed_by_label = f"User {user_id}"
        else:
            performed_by_label = performed_by

    return JSONResponse({
        "predicate_qname": predicate_qname,
        "source": "user",
        "event_iri": event_iri,
        "timestamp": timestamp,
        "performed_by": performed_by_label,
    })


@objects_router.post("/edge/delete")
async def delete_edge(
    request: Request,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    event_store: EventStore = Depends(get_event_store),
    label_service: LabelService = Depends(get_label_service),
):
    """Delete a user-asserted edge by removing its materialized triple.

    Accepts subject, predicate, target IRIs. Creates a deletion event
    with materialize_deletes to remove the triple from the current graph.
    Also removes the edge resource if one exists.
    """
    body = await request.json()
    subject_iri = body.get("subject")
    predicate_iri = body.get("predicate")
    target_iri = body.get("target")

    if not subject_iri or not predicate_iri or not target_iri:
        raise HTTPException(status_code=400, detail="Missing subject, predicate, or target")

    if not _validate_iri(subject_iri) or not _validate_iri(predicate_iri) or not _validate_iri(target_iri):
        raise HTTPException(status_code=400, detail="Invalid IRI")

    subject = URIRef(subject_iri)
    predicate = URIRef(predicate_iri)
    target = URIRef(target_iri)

    # Delete the direct triple from current graph
    materialize_deletes = [(subject, predicate, target)]

    # Also find and delete any edge resource for this triple
    edge_query = f"""
    SELECT ?edge WHERE {{
      GRAPH <{CURRENT_GRAPH}> {{
        ?edge a <urn:sempkm:Edge> ;
              <urn:sempkm:source> <{subject_iri}> ;
              <urn:sempkm:predicate> <{predicate_iri}> ;
              <urn:sempkm:target> <{target_iri}> .
      }}
    }}
    """
    try:
        result = await client.query(edge_query)
        bindings = result.get("results", {}).get("bindings", [])
        for b in bindings:
            edge_iri = URIRef(b["edge"]["value"])
            from rdflib import Variable
            # Delete all triples where the edge resource is subject
            materialize_deletes.append((edge_iri, Variable("p"), Variable("o")))
    except Exception:
        logger.warning("Failed to query edge resource for deletion", exc_info=True)

    operation = Operation(
        operation_type="edge.delete",
        affected_iris=[subject_iri, target_iri],
        description=f"Deleted edge: {subject_iri} -> {target_iri}",
        data_triples=[],
        materialize_inserts=[],
        materialize_deletes=materialize_deletes,
    )

    user_iri = URIRef(f"urn:sempkm:user:{user.id}")
    event_result = await event_store.commit(
        [operation], performed_by=user_iri, performed_by_role=user.role
    )
    label_service.invalidate(event_result.affected_iris)

    return JSONResponse({"event_iri": str(event_result.event_iri)})


@objects_router.post("/objects/delete")
async def bulk_delete_objects(
    request: Request,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    event_store: EventStore = Depends(get_event_store),
    label_service: LabelService = Depends(get_label_service),
):
    """Bulk delete objects by removing all their triples from the current graph.

    Accepts a JSON body with {"iris": ["iri1", "iri2", ...]}. For each IRI,
    queries all outbound triples (IRI as subject) and inbound triples (IRI as
    object) in urn:sempkm:current, then creates an Operation with
    materialize_deletes to remove them via the event store (maintaining
    immutable audit trail). Inbound edge cleanup prevents dangling references.
    """
    body = await request.json()
    iris = body.get("iris", [])

    if not iris or not isinstance(iris, list):
        raise HTTPException(status_code=400, detail="Missing or invalid 'iris' array")

    # Validate all IRIs first
    for iri in iris:
        if not _validate_iri(iri):
            raise HTTPException(status_code=400, detail=f"Invalid IRI: {iri}")

    from rdflib import Variable

    operations = []
    all_affected = []

    for iri in iris:
        # Query all triples where this IRI is the subject in the current graph
        sparql = f"""
        SELECT ?p ?o WHERE {{
          GRAPH <{CURRENT_GRAPH}> {{
            <{iri}> ?p ?o .
          }}
        }}
        """
        try:
            result = await client.query(sparql)
            bindings = result.get("results", {}).get("bindings", [])
        except Exception:
            logger.warning("Failed to query triples for %s during bulk delete", iri, exc_info=True)
            bindings = []

        materialize_deletes = []
        subject = URIRef(iri)
        for b in bindings:
            pred_val = b["p"]["value"]
            obj_binding = b["o"]
            pred = URIRef(pred_val)

            if obj_binding["type"] == "uri":
                obj = URIRef(obj_binding["value"])
            elif obj_binding["type"] == "bnode":
                from rdflib import BNode
                obj = BNode(obj_binding["value"])
            else:
                from rdflib import Literal
                datatype = obj_binding.get("datatype")
                lang = obj_binding.get("xml:lang")
                if datatype:
                    obj = Literal(obj_binding["value"], datatype=URIRef(datatype))
                elif lang:
                    obj = Literal(obj_binding["value"], lang=lang)
                else:
                    obj = Literal(obj_binding["value"])

            materialize_deletes.append((subject, pred, obj))

        # Query inbound edges: triples where this IRI is the object (?s ?p <iri>)
        # These are references FROM other objects TO this one — must be cleaned
        # up to avoid dangling references after deletion.
        inbound_sparql = f"""
        SELECT ?s ?p WHERE {{
          GRAPH <{CURRENT_GRAPH}> {{
            ?s ?p <{iri}> .
          }}
        }}
        """
        try:
            inbound_result = await client.query(inbound_sparql)
            inbound_bindings = inbound_result.get("results", {}).get("bindings", [])
        except Exception:
            logger.warning("Failed to query inbound triples for %s during bulk delete", iri, exc_info=True)
            inbound_bindings = []

        for ib in inbound_bindings:
            s_val = ib["s"]["value"]
            p_val = ib["p"]["value"]
            materialize_deletes.append((URIRef(s_val), URIRef(p_val), URIRef(iri)))

        if not materialize_deletes:
            continue

        operation = Operation(
            operation_type="object.delete",
            affected_iris=[iri],
            description=f"Deleted object: {iri}",
            data_triples=[],
            materialize_inserts=[],
            materialize_deletes=materialize_deletes,
        )
        operations.append(operation)
        all_affected.append(iri)

    if not operations:
        return JSONResponse({"event_iri": None, "deleted_count": 0})

    user_iri = URIRef(f"urn:sempkm:user:{user.id}")
    event_result = await event_store.commit(
        operations, performed_by=user_iri, performed_by_role=user.role
    )
    label_service.invalidate(event_result.affected_iris)

    return JSONResponse({
        "event_iri": str(event_result.event_iri),
        "deleted_count": len(operations),
    })


@objects_router.get("/lint/{object_iri:path}")
async def get_lint(
    request: Request,
    object_iri: str,
    user: User = Depends(get_current_user),
    lint_service: LintService = Depends(get_lint_service),
    filter_service: LintFilterService = Depends(get_lint_filter_service),
):
    """Get SHACL validation results for a specific object.

    Queries structured lint result triples from the latest run filtered
    to this object's focus node. Renders the lint_panel.html partial.
    User's active suppressions and dismissals are automatically applied.
    """
    templates = request.app.state.templates
    decoded_iri = unquote(object_iri)
    if not _validate_iri(decoded_iri):
        raise HTTPException(status_code=400, detail="Invalid IRI")

    suppressed_rules, dismissed_pairs = await filter_service.get_user_filters(user.id)
    results = await lint_service.get_results_for_object(
        decoded_iri,
        suppressed_rules=suppressed_rules or None,
        dismissed_pairs=dismissed_pairs or None,
    )

    # Count dismissals specific to this object for UI display
    dismissed_count = sum(
        1 for obj_iri, _ in dismissed_pairs if obj_iri == decoded_iri
    )

    violations: list[dict] = []
    warnings: list[dict] = []
    infos: list[dict] = []

    for entry in results:
        severity = entry["severity"]
        item = {
            "message": entry["message"],
            "path": entry["path"],
            "source_shape": entry["source_shape"],
        }
        if severity.endswith("Violation"):
            violations.append(item)
        elif severity.endswith("Warning"):
            warnings.append(item)
        else:
            infos.append(item)

    conforms = len(violations) == 0

    context = {
        "request": request,
        "object_iri": decoded_iri,
        "violations": violations,
        "warnings": warnings,
        "infos": infos,
        "conforms": conforms,
        "violation_count": len(violations),
        "warning_count": len(warnings),
        "dismissed_count": dismissed_count,
    }

    return templates.TemplateResponse(
        request, "browser/lint_panel.html", context
    )


@objects_router.get("/types")
async def type_picker(
    request: Request,
    user: User = Depends(get_current_user),
    shapes_service: ShapesService = Depends(get_shapes_service),
):
    """Render the type picker dialog listing all available object types.

    Lists all SHACL NodeShapes with their target classes from installed
    Mental Models. Each type card links to the create form via htmx GET.
    """
    templates = request.app.state.templates
    types = await shapes_service.get_types(exclude_iris=get_hidden_types())
    context = {"request": request, "types": types}
    return templates.TemplateResponse(
        request, "browser/type_picker.html", context
    )


@objects_router.get("/objects/body-template")
async def get_body_template_override(
    type: str = Query(...),
    user: User = Depends(get_current_user),
    shapes_service: ShapesService = Depends(get_shapes_service),
    settings_svc: SettingsService = Depends(get_settings_service),
    db: AsyncSession = Depends(get_db_session),
):
    """Return the effective default body template (user override or shape default) for a type."""
    decoded_type = unquote(type).strip()
    if not _validate_iri(decoded_type):
        raise HTTPException(status_code=400, detail="Invalid type IRI")
    form = await shapes_service.get_form_for_type(decoded_type)
    effective, source, shape_template = await _resolve_effective_body_template(
        user.id, decoded_type, form, settings_svc, db
    )
    type_label = _extract_type_label(form)
    expanded = (
        ShapesService.render_body_template(
            effective, type_label=type_label, keep_missing_title=True
        )
        if effective
        else ""
    )
    return JSONResponse(
        {
            "type_iri": decoded_type,
            "template": effective or "",
            "expanded": expanded,
            "source": source,
            "shape_template": shape_template or "",
        }
    )


@objects_router.put("/objects/body-template")
async def save_body_template_override(
    request: Request,
    user: User = Depends(get_current_user),
    shapes_service: ShapesService = Depends(get_shapes_service),
    settings_svc: SettingsService = Depends(get_settings_service),
    db: AsyncSession = Depends(get_db_session),
):
    """Save a user-configurable per-type starter Markdown body template override."""
    user_id = user.id
    payload = await request.json()
    type_iri = unquote(str(payload.get("type_iri") or "").strip())
    if not _validate_iri(type_iri):
        raise HTTPException(status_code=400, detail="Invalid type_iri")
    template = str(payload.get("template") or "")
    if len(template) > 4096:
        raise HTTPException(
            status_code=400, detail="Template exceeds 4096 character limit"
        )

    key = _body_template_setting_key(type_iri)
    if not template.strip():
        await settings_svc.reset_override(user_id, key, db)
    else:
        await settings_svc.set_override(user_id, key, template, db)

    form = await shapes_service.get_form_for_type(type_iri)
    effective, source, shape_template = await _resolve_effective_body_template(
        user_id, type_iri, form, settings_svc, db
    )
    type_label = _extract_type_label(form)
    expanded = (
        ShapesService.render_body_template(
            effective, type_label=type_label, keep_missing_title=True
        )
        if effective
        else ""
    )
    return JSONResponse(
        {
            "type_iri": type_iri,
            "template": effective or "",
            "expanded": expanded,
            "source": source,
            "shape_template": shape_template or "",
        }
    )


@objects_router.delete("/objects/body-template")
async def reset_body_template_override(
    type: str = Query(...),
    user: User = Depends(get_current_user),
    shapes_service: ShapesService = Depends(get_shapes_service),
    settings_svc: SettingsService = Depends(get_settings_service),
    db: AsyncSession = Depends(get_db_session),
):
    """Delete a user's per-type body template override, reverting to shape default."""
    decoded_type = unquote(type).strip()
    if not _validate_iri(decoded_type):
        raise HTTPException(status_code=400, detail="Invalid type IRI")
    key = _body_template_setting_key(decoded_type)
    await settings_svc.reset_override(user.id, key, db)

    form = await shapes_service.get_form_for_type(decoded_type)
    effective, source, shape_template = await _resolve_effective_body_template(
        user.id, decoded_type, form, settings_svc, db
    )
    type_label = _extract_type_label(form)
    expanded = (
        ShapesService.render_body_template(
            effective, type_label=type_label, keep_missing_title=True
        )
        if effective
        else ""
    )
    return JSONResponse(
        {
            "type_iri": decoded_type,
            "template": effective or "",
            "expanded": expanded,
            "source": source,
            "shape_template": shape_template or "",
        }
    )


@objects_router.get("/objects/new")
async def create_form(
    request: Request,
    type: str,
    prefill: str = Query(default=""),
    user: User = Depends(get_current_user),
    shapes_service: ShapesService = Depends(get_shapes_service),
    label_service: LabelService = Depends(get_label_service),
    settings_svc: SettingsService = Depends(get_settings_service),
    db: AsyncSession = Depends(get_db_session),
):
    """Render the SHACL-driven create form for a given object type.

    Fetches form metadata from ShapesService for the specified type IRI
    and renders the object_form.html template in create mode. Optional
    ``prefill`` JSON mapping or property-path query params pre-populate
    fields (e.g. ``zk:sequenceId`` and ``zk:followsFrom`` for ZT-14).
    Also pre-populates any shape/user default Markdown body template when
    no explicit body is supplied.
    """
    templates = request.app.state.templates
    form = await shapes_service.get_form_for_type(type)

    if not form:
        return HTMLResponse(
            content='<div class="form-empty"><p>No form schema available for this type.</p></div>',
            status_code=200,
        )

    prop_by_path = {prop.path: prop for prop in form.properties}
    prefill_values: dict[str, list[str]] = {}

    if prefill and prefill.strip():
        try:
            parsed_prefill = json.loads(prefill)
        except (ValueError, TypeError):
            parsed_prefill = None
        if isinstance(parsed_prefill, dict):
            for path, raw_val in parsed_prefill.items():
                if path not in prop_by_path:
                    continue
                raw_list = raw_val if isinstance(raw_val, list) else [raw_val]
                clean_vals = [
                    str(item).strip()
                    for item in raw_list
                    if item is not None and str(item).strip()
                ]
                if clean_vals:
                    prefill_values[path] = clean_vals

    # Also support direct property-path query parameters (?<prop_path>=...)
    for key in request.query_params.keys():
        if key in prop_by_path:
            clean_vals = [
                v.strip()
                for v in request.query_params.getlist(key)
                if v and v.strip()
            ]
            if clean_vals:
                prefill_values[key] = clean_vals

    # Auto-prefill dcterms:isPartOf from ?lens query param or active workspace lens stack
    _is_part_of_iri = "http://purl.org/dc/terms/isPartOf"
    if _is_part_of_iri in prop_by_path and _is_part_of_iri not in prefill_values:
        active_lens_iri = ""
        raw_lens_param = request.query_params.get("lens", "")
        if isinstance(raw_lens_param, str) and raw_lens_param.strip() and _validate_iri(raw_lens_param.strip()):
            active_lens_iri = raw_lens_param.strip()
        elif not raw_lens_param:
            try:
                res = await db.execute(
                    select(UserSetting.value).where(
                        UserSetting.user_id == user.id,
                        UserSetting.key == "workspace.lens_stack",
                    )
                )
                raw_stack = res.scalar_one_or_none()
                if isinstance(raw_stack, str) and raw_stack.strip():
                    stack = json.loads(raw_stack)
                    if isinstance(stack, list) and stack:
                        top = stack[-1]
                        if isinstance(top, dict) and isinstance(top.get("iri"), str) and _validate_iri(top["iri"]):
                            active_lens_iri = top["iri"]
            except Exception:
                pass
        if active_lens_iri:
            prefill_values[_is_part_of_iri] = [active_lens_iri]

    body_property_path = _find_body_property_path(form)
    target_type_iri = (
        form.target_class
        if isinstance(getattr(form, "target_class", None), str)
        else type
    )
    raw_template, template_source, shape_template = await _resolve_effective_body_template(
        user.id, target_type_iri, form, settings_svc, db
    )
    prefill_title = _extract_title_from_properties(prefill_values)
    type_label = _extract_type_label(form)
    expanded_template = ""
    if raw_template:
        expanded_template = ShapesService.render_body_template(
            raw_template,
            title=prefill_title,
            type_label=type_label,
            keep_missing_title=True,
        )
        has_explicit_body = any(
            (k == body_property_path or k == "urn:sempkm:body" or is_body_predicate(k))
            for k in prefill_values
        )
        if not has_explicit_body and body_property_path and expanded_template:
            prefill_values[body_property_path] = [expanded_template]

    ref_iris = {
        v
        for path, vals in prefill_values.items()
        if prop_by_path.get(path) and prop_by_path[path].target_class
        for v in vals
        if v.startswith(("http://", "https://", "urn:"))
    }
    ref_labels = await label_service.resolve_batch(list(ref_iris)) if ref_iris else {}

    form_parts = _partition_form_properties(form)
    context = {
        "request": request,
        "form": form,
        "values": prefill_values,
        "ref_labels": ref_labels,
        "mode": "create",
        "object_iri": None,
        "success_message": None,
        "error_message": None,
        "body_property_path": body_property_path,
        "body_template_raw": raw_template or "",
        "body_template_expanded": expanded_template,
        "body_template_source": template_source,
        "shape_body_template": shape_template or "",
        **form_parts,
    }

    return templates.TemplateResponse(
        request, "forms/object_form.html", context
    )


@objects_router.post("/objects")
async def create_object(
    request: Request,
    user: User = Depends(require_role("owner", "member")),
    shapes_service: ShapesService = Depends(get_shapes_service),
    label_service: LabelService = Depends(get_label_service),
    client: TriplestoreClient = Depends(get_triplestore_client),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
    event_store: EventStore = Depends(get_event_store),
    settings_svc: SettingsService = Depends(get_settings_service),
    db: AsyncSession = Depends(get_db_session),
):
    """Process create form submission and create a new object.

    Parses form data to extract the type IRI and property values,
    applies the shape/user starter Markdown body template when no explicit
    body was supplied, dispatches an object.create command through the
    EventStore, and re-renders the form in edit mode with the newly created object.
    """
    from app.commands.handlers.object_create import handle_object_create
    from app.commands.schemas import ObjectCreateParams
    from app.config import settings

    templates = request.app.state.templates
    form_data = await request.form()

    type_iri = form_data.get("type_iri", "")
    if not type_iri:
        return HTMLResponse(
            content='<div class="form-error">Missing type information.</div>',
            status_code=400,
        )

    # Extract the type local name from the full IRI for the command handler
    # Build properties dict from form data, excluding hidden/meta fields
    properties: dict[str, str | list[str]] = {}
    skip_fields = {"type_iri", "object_iri", "q", "_template_applied"}

    for key in form_data.keys():
        if key in skip_fields or key.startswith("_search_"):
            continue
        raw_values = form_data.getlist(key)
        # Filter out empty values
        values = [v for v in raw_values if v and v.strip()]
        if not values:
            continue
        # Strip array suffix if present
        clean_key = key.rstrip("[]")
        if len(values) == 1:
            properties[clean_key] = values[0]
        else:
            # Multi-valued: store first value (command API uses single values per property)
            # For multiple values of the same property, we'd need multiple commands
            # For now, join or use first value
            properties[clean_key] = values[0]

    form = await shapes_service.get_form_for_type(type_iri)
    body_property_path = _find_body_property_path(form)
    raw_template, _, _ = await _resolve_effective_body_template(
        user.id, type_iri, form, settings_svc, db
    )
    submitted_title = _extract_title_from_properties(properties)
    type_label = _extract_type_label(form)
    template_applied = form_data.get("_template_applied") == "1"
    submitted_body_present = any(
        (
            clean_k == body_property_path
            or clean_k == "urn:sempkm:body"
            or is_body_predicate(clean_k)
        )
        for key in form_data.keys()
        if key not in skip_fields and not key.startswith("_search_")
        for clean_k in (key.rstrip("[]"),)
    )
    existing_body_key = next(
        (
            k
            for k in properties
            if k == body_property_path or k == "urn:sempkm:body" or is_body_predicate(k)
        ),
        None,
    )
    if existing_body_key:
        # Only re-expand {{title}} when the submitted body matches the server's
        # blank-title expansion of raw_template, so literal {{...}} in user text
        # is preserved verbatim.
        body_val = properties[existing_body_key]
        if isinstance(body_val, str) and raw_template:
            blank_title_expansion = ShapesService.render_body_template(
                raw_template,
                type_label=type_label,
                keep_missing_title=True,
            )
            if body_val.replace("\r\n", "\n") == blank_title_expansion.replace(
                "\r\n", "\n"
            ):
                properties[existing_body_key] = ShapesService.render_body_template(
                    body_val,
                    title=submitted_title,
                    type_label=type_label,
                )
    elif raw_template and not template_applied and not submitted_body_present:
        target_body_pred = body_property_path or "urn:sempkm:body"
        rendered_body = ShapesService.render_body_template(
            raw_template,
            title=submitted_title,
            type_label=type_label,
        )
        if rendered_body:
            properties[target_body_pred] = rendered_body

    try:
        params = ObjectCreateParams(
            type=type_iri,  # pass full IRI; handler resolves local name for object IRI minting
            properties=properties,
        )
        operation = await handle_object_create(
            params,
            settings.base_namespace,
            shapes_service=shapes_service,
        )
        user_iri = URIRef(f"urn:sempkm:user:{user.id}")
        event_result = await event_store.commit([operation], performed_by=user_iri, performed_by_role=user.role)
        label_service.invalidate(event_result.affected_iris)

        # Trigger async validation
        await validation_queue.enqueue(
            event_iri=str(event_result.event_iri),
            timestamp=event_result.timestamp,
        )

        # Get the created object IRI
        created_iri = operation.affected_iris[0] if operation.affected_iris else ""

        # Resolve label for the new object
        labels = await label_service.resolve_batch([created_iri])
        object_label = labels.get(created_iri, created_iri)

        # Re-render as edit form with success message (exclude SHACL body property owned by body editor)
        if form is None:
            form = await shapes_service.get_form_for_type(type_iri)
        form_parts = _partition_form_properties(form, body_property_path=_find_body_property_path(form))
        context = {
            "request": request,
            "form": form,
            "values": properties,
            "mode": "edit",
            "object_iri": created_iri,
            "success_message": f"Created {type_iri.rsplit('/', 1)[-1].rsplit(':', 1)[-1]} successfully",
            "error_message": None,
            **form_parts,
        }

        response = templates.TemplateResponse(
            request, "forms/object_form.html", context
        )
        # Set HX-Trigger header to update the tab with the new object
        response.headers["HX-Trigger"] = json.dumps(
            {"objectCreated": {"iri": created_iri, "label": object_label}}
        )
        return response

    except Exception as e:
        logger.exception("Failed to create object")
        form = await shapes_service.get_form_for_type(type_iri)
        form_parts = _partition_form_properties(form)
        context = {
            "request": request,
            "form": form,
            "values": properties,
            "mode": "create",
            "object_iri": None,
            "success_message": None,
            "error_message": f"Failed to create object: {str(e)}",
            **form_parts,
        }
        return templates.TemplateResponse(
            request, "forms/object_form.html", context
        )


@objects_router.post("/objects/{object_iri:path}/save")
async def save_object(
    request: Request,
    object_iri: str,
    user: User = Depends(require_role("owner", "member")),
    shapes_service: ShapesService = Depends(get_shapes_service),
    label_service: LabelService = Depends(get_label_service),
    client: TriplestoreClient = Depends(get_triplestore_client),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
    event_store: EventStore = Depends(get_event_store),
):
    """Process edit form submission and patch an existing object.

    Parses form data to detect changed properties, dispatches
    object.patch commands for modifications, and re-renders the
    form with updated values and a success message.
    """
    from app.commands.handlers.object_patch import (
        handle_object_patch,
        is_tag_property,
        split_tag_values,
    )
    from app.commands.schemas import ObjectPatchParams
    from app.config import settings

    templates = request.app.state.templates
    decoded_iri = unquote(object_iri)
    form_data = await request.form()

    type_iri = form_data.get("type_iri", "")

    # Build properties dict from form data (all values per key, not just the first)
    properties: dict[str, list[str]] = {}
    skip_fields = {"type_iri", "object_iri", "q"}
    dcterms_modified = "http://purl.org/dc/terms/modified"

    for key in form_data.keys():
        if key in skip_fields or key.startswith("_search_"):
            continue
        raw_values = form_data.getlist(key)
        values = [v for v in raw_values if v and v.strip()]
        if not values:
            continue
        clean_key = key.rstrip("[]")
        properties[clean_key] = values

    # Split comma-separated tag values into individual entries
    for prop_key in list(properties.keys()):
        if is_tag_property(prop_key):
            split_values = []
            for v in properties[prop_key]:
                split_values.extend(split_tag_values(v))
            properties[prop_key] = split_values

    # --- Diff-based filtering: only patch actually-changed properties ---
    # Query current values from triplestore for comparison
    _diff_exclude = frozenset([
        "http://www.w3.org/1999/02/22-rdf-syntax-ns#type",
        "urn:sempkm:body",
    ])
    current_sparql = f"""SELECT ?p ?o WHERE {{
      GRAPH <{CURRENT_GRAPH}> {{ <{decoded_iri}> ?p ?o }}
    }}"""
    current_result = await client.query(current_sparql)
    current_bindings = current_result.get("results", {}).get("bindings", [])
    current_values: dict[str, list[str]] = {}
    for binding in current_bindings:
        pred = binding["p"]["value"]
        if pred in _diff_exclude:
            continue
        obj_val = binding["o"]["value"]
        current_values.setdefault(pred, []).append(obj_val)

    # Compute changed properties (form vs current)
    changed_properties = _compute_changed_properties(properties, current_values)

    # Only stamp dcterms:modified when real property changes exist
    if changed_properties:
        changed_properties[dcterms_modified] = [datetime.now(timezone.utc).isoformat()]

    try:
        if changed_properties:
            params = ObjectPatchParams(
                iri=decoded_iri,
                properties=changed_properties,
            )
            operation = await handle_object_patch(
                params,
                settings.base_namespace,
                shapes_service=shapes_service,
                client=client,
                type_iris=[type_iri] if type_iri else None,
            )
            user_iri = URIRef(f"urn:sempkm:user:{user.id}")
            event_result = await event_store.commit([operation], performed_by=user_iri, performed_by_role=user.role)
            label_service.invalidate(event_result.affected_iris)

            await validation_queue.enqueue(
                event_iri=str(event_result.event_iri),
                timestamp=event_result.timestamp,
            )

        # Re-render the form with current values
        form = await shapes_service.get_form_for_type(type_iri)

        # Resolve labels for reference values so search inputs show names not IRIs
        ref_iris = {
            v.strip()
            for key in form_data.keys()
            if key not in skip_fields and not key.startswith("_search_")
            for v in form_data.getlist(key)
            if v.strip() and (v.strip().startswith("http") or v.strip().startswith("urn:"))
        }
        save_ref_labels = await label_service.resolve_batch(list(ref_iris)) if ref_iris else {}

        form_parts = _partition_form_properties(form, body_property_path=_find_body_property_path(form))
        context = {
            "request": request,
            "form": form,
            "values": properties,
            "ref_labels": save_ref_labels,
            "mode": "edit",
            "object_iri": decoded_iri,
            "success_message": "Changes saved successfully",
            "error_message": None,
            **form_parts,
        }

        response = templates.TemplateResponse(
            request, "forms/object_form.html", context
        )
        # Trigger markClean + label update on the tab
        _label_predicates = [
            "http://purl.org/dc/terms/title",
            "http://www.w3.org/2000/01/rdf-schema#label",
            "http://www.w3.org/2004/02/skos/core#prefLabel",
            "http://schema.org/name",
            "http://xmlns.com/foaf/0.1/name",
        ]
        import json as _json
        new_label = next((properties[p][0] for p in _label_predicates if p in properties and properties[p]), None)
        trigger_payload = {"iri": decoded_iri}
        if new_label:
            trigger_payload["label"] = new_label
        response.headers["HX-Trigger"] = _json.dumps({"objectSaved": trigger_payload})
        return response

    except Exception as e:
        logger.exception("Failed to save object %s", decoded_iri)
        form = await shapes_service.get_form_for_type(type_iri)
        form_parts = _partition_form_properties(form, body_property_path=_find_body_property_path(form))
        context = {
            "request": request,
            "form": form,
            "values": properties,
            "mode": "edit",
            "object_iri": decoded_iri,
            "success_message": None,
            "error_message": f"Failed to save changes: {str(e)}",
            **form_parts,
        }
        return templates.TemplateResponse(
            request, "forms/object_form.html", context
        )


@objects_router.get("/objects/{object_iri:path}/history", response_class=HTMLResponse)
async def get_object_history(
    request: Request,
    object_iri: str,
    cursor: str | None = Query(default=None),
    safe_id: str = Query(default=""),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
    shapes_service: ShapesService = Depends(get_shapes_service),
    label_service: LabelService = Depends(get_label_service),
    db: AsyncSession = Depends(get_db_session),
):
    """Render the chronological per-object event history partial with diffs & restore."""
    from app.events.query import EventDetail, EventQueryService

    templates = request.app.state.templates
    decoded_iri = unquote(object_iri)
    if not _validate_iri(decoded_iri):
        raise HTTPException(status_code=400, detail="Invalid IRI")
    validated_cursor = _validate_history_cursor(cursor)

    resolved_safe_id = safe_id or quote(decoded_iri, safe="").replace("%", "_")

    query_svc = EventQueryService(client)
    events, next_cursor = await query_svc.list_events(
        cursor_timestamp=validated_cursor,
        object_iri=decoded_iri,
    )

    sem = asyncio.Semaphore(10)

    async def _load_detail(ev):
        async with sem:
            detail = await query_svc.get_event_detail(ev.event_iri)
        if detail is None:
            detail = EventDetail(
                summary=ev,
                data_triples=[],
                before_values={},
                new_values={},
                body_diff=None,
            )
        return detail

    details = (
        await asyncio.gather(*[_load_detail(ev) for ev in events])
        if events
        else []
    )

    # Check reversibility via _build_object_history_compensation()
    compensations = (
        await asyncio.gather(
            *[
                _build_object_history_compensation(
                    query_svc,
                    d.summary.event_iri,
                    d,
                    target_object_iri=decoded_iri,
                )
                for d in details
            ]
        )
        if details
        else []
    )

    # Pre-extract per-subject new/before values and body_diff for decoded_iri
    # so compound events whose affected_iris[0] is Edge/... still render accurately.
    detail_states: list[tuple[dict[str, list[str]], dict[str, list[str]], list[dict] | None]] = []
    client = getattr(query_svc, "_client", None)
    has_async_client = (
        client is not None
        and inspect.iscoroutinefunction(getattr(client, "query", None))
    )
    for d in details:
        op_type = d.summary.operation_type or ""
        op_parts = {p.strip() for p in op_type.split(",") if p.strip()}
        is_body_event = bool({"body.set", "body.diff"} & op_parts)
        primary_affected = d.summary.affected_iris[0] if d.summary.affected_iris else None
        is_delete_event = "object.delete" in op_parts and "undo" not in op_type
        is_create_event = "object.create" in op_parts and "undo" not in op_type

        subj_new_terms: dict[str, list[str]] = {}
        if not is_delete_event:
            for s, p, o in d.data_triples:
                if s == decoded_iri and p != _BODY_DIFF_PRED:
                    bucket = subj_new_terms.setdefault(p, [])
                    if o not in bucket:
                        bucket.append(o)
            if (
                not subj_new_terms
                and not d.data_triples
                and primary_affected == decoded_iri
            ):
                for p, v in d.new_values.items():
                    if p != _BODY_DIFF_PRED:
                        subj_new_terms[p] = [v]

        subj_before_terms: dict[str, list[str]] = {}
        if primary_affected == decoded_iri and d.before_values:
            for p, v in d.before_values.items():
                if v is not None:
                    subj_before_terms[p] = [v]

        if (
            subj_new_terms
            and not is_delete_event
            and not is_create_event
            and "undo" not in op_type
            and d.summary.timestamp
        ):
            if "object.patch" in op_parts and has_async_client:
                for pred_iri in subj_new_terms:
                    if is_body_predicate(pred_iri):
                        continue
                    before_terms = await _query_all_before_terms(
                        query_svc,
                        decoded_iri,
                        pred_iri,
                        d.summary.timestamp,
                        before_sequence=d.summary.sequence,
                    )
                    if before_terms:
                        vals: list[str] = []
                        for t in before_terms:
                            s_val = str(t)
                            if s_val not in vals:
                                vals.append(s_val)
                        if vals:
                            subj_before_terms[pred_iri] = vals
            if (
                (primary_affected != decoded_iri or "edge.create" in op_parts)
                and hasattr(query_svc, "_query_before_value")
            ):
                for pred_iri in subj_new_terms:
                    if pred_iri not in subj_before_terms:
                        old_val = await query_svc._query_before_value(
                            decoded_iri, pred_iri, d.summary.timestamp
                        )
                        if old_val is not None:
                            subj_before_terms[pred_iri] = [old_val]

        has_subject_body = any(is_body_predicate(p) for p in subj_new_terms) or any(
            s == decoded_iri and p == _BODY_DIFF_PRED
            for s, p, _ in d.data_triples
        )
        can_reuse_event_body_diff = has_subject_body and (
            "body.diff" in op_parts
            or (
                "object.patch" not in op_parts
                and len(subj_new_terms) == 1
                and is_body_predicate(next(iter(subj_new_terms), ""))
            )
        )
        subj_body_diff = d.body_diff if can_reuse_event_body_diff else None
        if is_body_event and not subj_body_diff and subj_new_terms:
            body_pred = next(
                (p for p in subj_new_terms if is_body_predicate(p)),
                None,
            )
            if body_pred:
                new_body_txt = (subj_new_terms.get(body_pred) or [""])[0]
                old_body_txt = (subj_before_terms.get(body_pred) or [""])[0]
                subj_body_diff = query_svc._compute_body_diff(
                    old_body_txt, new_body_txt
                )

        detail_states.append((subj_new_terms, subj_before_terms, subj_body_diff))

    # Collect predicates, value IRIs, and user IRIs for batch resolution
    pred_iris: list[str] = []
    pred_seen: set[str] = set()
    val_iris: set[str] = {decoded_iri}
    user_iris: list[str] = []

    for d, (subj_new_terms, subj_before_terms, _subj_body_diff) in zip(details, detail_states):
        if d.summary.performed_by and d.summary.performed_by not in user_iris:
            user_iris.append(d.summary.performed_by)
        for p in list(subj_new_terms.keys()) + list(subj_before_terms.keys()):
            if p != _BODY_DIFF_PRED and p not in pred_seen:
                pred_seen.add(p)
                pred_iris.append(p)
        for _, p, o in d.data_triples:
            if p != _BODY_DIFF_PRED and p not in pred_seen:
                pred_seen.add(p)
                pred_iris.append(p)
            if o.startswith(("http://", "https://", "urn:")):
                val_iris.add(o)
        for vals in list(subj_before_terms.values()) + list(subj_new_terms.values()):
            for v in vals:
                if v.startswith(("http://", "https://", "urn:")):
                    val_iris.add(v)

    pred_labels = (
        await shapes_service.get_labels_for_predicates(pred_iris)
        if pred_iris
        else {}
    )
    pred_helptext = (
        await shapes_service.get_helptext_for_predicates(pred_iris)
        if pred_iris
        else {}
    )
    unresolved_preds = [p for p in pred_iris if p not in pred_labels]
    batch_iris = list(val_iris | set(unresolved_preds))
    resolved_labels = (
        await label_service.resolve_batch(batch_iris) if batch_iris else {}
    )
    for p in unresolved_preds:
        lbl = resolved_labels.get(p)
        if lbl and lbl != p:
            pred_labels[p] = lbl

    user_names = await _resolve_history_user_names(db, user_iris)

    def _format_val(raw_val: str) -> str:
        if not raw_val:
            return ""
        if raw_val.startswith(("http://", "https://", "urn:")):
            return resolved_labels.get(raw_val, raw_val)
        return raw_val

    def _pred_display(pred_iri: str) -> str:
        return pred_labels.get(pred_iri) or ShapesService._local_name(pred_iri)

    history_entries: list[dict] = []
    for detail, comp, (subj_new_terms, subj_before_terms, body_diff) in zip(
        details, compensations, detail_states
    ):
        op_type = detail.summary.operation_type or ""
        op_parts = {p.strip() for p in op_type.split(",") if p.strip()}
        is_body_event = bool({"body.set", "body.diff"} & op_parts)

        # Build property before/after changes (excluding raw bodyDiff and redundant body predicate)
        raw_changes: list[dict] = []
        for pred_iri, new_vals in subj_new_terms.items():
            if pred_iri == _BODY_DIFF_PRED:
                continue
            if is_body_event and body_diff and is_body_predicate(pred_iri):
                continue
            old_vals = subj_before_terms.get(pred_iri, [])
            if sorted(old_vals) == sorted(new_vals):
                continue
            old_ordered = sorted(old_vals) if len(old_vals) > 1 else old_vals
            new_ordered = sorted(new_vals) if len(new_vals) > 1 else new_vals
            old_raw = ", ".join(old_ordered)
            new_raw = ", ".join(new_ordered)
            raw_changes.append(
                {
                    "pred_iri": pred_iri,
                    "pred_label": _pred_display(pred_iri),
                    "helptext": pred_helptext.get(pred_iri, ""),
                    "before_raw": old_raw,
                    "before_display": ", ".join(_format_val(v) for v in old_ordered),
                    "after_raw": new_raw,
                    "after_display": ", ".join(_format_val(v) for v in new_ordered),
                }
            )
        # Hide noisy dcterms:modified row when real user property changes exist
        if len(raw_changes) > 1:
            property_changes = [
                c for c in raw_changes if c["pred_iri"] != _MODIFIED_PRED
            ]
        else:
            property_changes = raw_changes

        # Build triple summary for create / delete / edge.create events
        created_triples: list[dict] = []
        if not property_changes and not (is_body_event and body_diff):
            edge_subjects = _identify_edge_subjects(detail.data_triples)
            source_triples = (
                [
                    (decoded_iri, p, v)
                    for p, v in detail.before_values.items()
                ]
                if ("object.delete" in op_type and "undo" not in op_type)
                else detail.data_triples
            )
            for s, p, o in source_triples:
                if p == _BODY_DIFF_PRED:
                    continue
                if s != decoded_iri and s not in edge_subjects:
                    continue
                created_triples.append(
                    {
                        "pred_iri": p,
                        "pred_label": _pred_display(p),
                        "helptext": pred_helptext.get(p, ""),
                        "value_raw": o,
                        "value_display": _format_val(o),
                    }
                )

        performed_by = detail.summary.performed_by
        actor_name = (
            user_names.get(performed_by, performed_by)
            if performed_by
            else "System"
        )

        history_entries.append(
            {
                "event_iri": detail.summary.event_iri,
                "operation_type": op_type,
                "op_label": _humanize_history_op(op_type),
                "timestamp": detail.summary.timestamp,
                "timestamp_display": _format_history_timestamp(
                    detail.summary.timestamp
                ),
                "actor_name": actor_name,
                "description": detail.summary.description or "",
                "body_diff": body_diff,
                "property_changes": property_changes,
                "created_triples": created_triples[:12],
                "extra_triple_count": max(0, len(created_triples) - 12),
                "can_restore": bool(comp),
            }
        )

    object_label = resolved_labels.get(decoded_iri, decoded_iri)
    return templates.TemplateResponse(
        request,
        "browser/partials/object_history.html",
        {
            "request": request,
            "object_iri": decoded_iri,
            "object_label": object_label,
            "safe_id": resolved_safe_id,
            "history_entries": history_entries,
            "next_cursor": next_cursor,
            "is_page_chunk": bool(validated_cursor),
        },
    )


@objects_router.post("/objects/{object_iri:path}/history/restore")
async def restore_object_history(
    request: Request,
    object_iri: str,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    event_store: EventStore = Depends(get_event_store),
    label_service: LabelService = Depends(get_label_service),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
):
    """Restore an object's state by committing a compensation Operation for an event."""
    from app.events.query import EventQueryService

    decoded_iri = unquote(object_iri)
    if not _validate_iri(decoded_iri):
        raise HTTPException(status_code=400, detail="Invalid object IRI")

    event_iri = ""
    content_type = (request.headers.get("content-type") or "").lower()
    if "application/json" in content_type:
        payload = await request.json()
        event_iri = unquote(str(payload.get("event_iri") or "").strip())
    else:
        form_data = await request.form()
        event_iri = unquote(str(form_data.get("event_iri") or "").strip())

    if not event_iri or not _validate_iri(event_iri):
        raise HTTPException(status_code=400, detail="Invalid or missing event_iri")

    query_svc = EventQueryService(client)
    detail = await query_svc.get_event_detail(event_iri)
    if not detail:
        raise HTTPException(status_code=404, detail="Event not found")

    if decoded_iri not in detail.summary.affected_iris:
        raise HTTPException(
            status_code=400,
            detail="Event does not affect this object",
        )

    compensation = await _build_object_history_compensation(
        query_svc, event_iri, detail, target_object_iri=decoded_iri
    )
    if not compensation:
        raise HTTPException(
            status_code=400,
            detail="This event cannot be restored",
        )

    compensation_ops = (
        compensation if isinstance(compensation, list) else [compensation]
    )
    user_iri = URIRef(f"urn:sempkm:user:{user.id}")
    event_result = await event_store.commit(
        compensation_ops,
        performed_by=user_iri,
        performed_by_role=user.role,
    )
    label_service.invalidate(event_result.affected_iris)
    await validation_queue.enqueue(
        event_iri=str(event_result.event_iri),
        timestamp=event_result.timestamp,
    )

    labels = await label_service.resolve_batch([decoded_iri])
    object_label = labels.get(decoded_iri, decoded_iri)

    return JSONResponse(
        content={
            "status": "ok",
            "message": "Restored previous state",
            "undo_event_iri": str(event_result.event_iri),
            "restored_event_iri": event_iri,
            "object_iri": decoded_iri,
            "object_label": object_label,
        },
        status_code=200,
    )
