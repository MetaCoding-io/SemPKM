"""First-class ``sempkm:Canvas`` RDF backlink synchronization helper.

Upserts a compact ``urn:sempkm:canvas:{session_id}`` resource in
``urn:sempkm:current`` with:
- ``rdf:type urn:sempkm:Canvas``
- ``dcterms:title``
- ``dcterms:modified``
- ``urn:sempkm:referencesObject <node_iri>`` for every RDF node currently on the canvas

All sync calls are best-effort (never fail a ``user_settings`` canvas save or
session delete when the triplestore is unavailable or mocked).
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from app.rdf.namespaces import CURRENT_GRAPH

logger = logging.getLogger(__name__)

CANVAS_IRI_PREFIX = "urn:sempkm:canvas:"
SEMPKM_CANVAS_TYPE = "urn:sempkm:Canvas"
SEMPKM_REFERENCES_OBJECT = "urn:sempkm:referencesObject"

SEMPKM_TRAIL_TYPE = "urn:sempkm:vocab:Trail"
SEMPKM_TRAIL_STOP_TYPE = "urn:sempkm:vocab:TrailStop"
SEMPKM_HAS_TRAIL = "urn:sempkm:vocab:hasTrail"
SEMPKM_HAS_STOP = "urn:sempkm:vocab:hasStop"
SEMPKM_STOP_ORDER = "urn:sempkm:vocab:stopOrder"
SEMPKM_STOP_TARGET = "urn:sempkm:vocab:stopTarget"
SEMPKM_STOP_NARRATION = "urn:sempkm:vocab:narration"
SEMPKM_STOP_VIEWPORT = "urn:sempkm:vocab:viewport"
SEMPKM_BRANCH_TO_TRAIL = "urn:sempkm:vocab:branchToTrail"

RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
DCTERMS_TITLE = "http://purl.org/dc/terms/title"
DCTERMS_DESCRIPTION = "http://purl.org/dc/terms/description"
DCTERMS_MODIFIED = "http://purl.org/dc/terms/modified"
XSD_DATETIME = "http://www.w3.org/2001/XMLSchema#dateTime"
XSD_INTEGER = "http://www.w3.org/2001/XMLSchema#integer"

_SAFE_SESSION_ID_RE = re.compile(r"[^a-zA-Z0-9._:-]+")
_NON_RDF_NODE_TYPES = {
    "mindmap",
    "sticky",
    "ai-convo",
    "portal",
    "htmx-embed",
    "embed",
    "file",
    "link",
    "image",
}


def _is_valid_iri(value: str) -> bool:
    if not value:
        return False
    parsed = urlparse(value)
    if not parsed.scheme:
        return False
    if any(ch in value for ch in '<>"\n\r\t '):
        return False
    if parsed.scheme in ("http", "https"):
        return bool(parsed.netloc)
    if parsed.scheme == "urn":
        return bool(parsed.path)
    return False


def _escape_sparql_string(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )


def _sanitize_iri_segment(value: str | None, fallback: str = "default") -> str:
    safe = _SAFE_SESSION_ID_RE.sub("-", (value or fallback).strip()).strip("-")
    return safe or fallback


def legacy_canvas_resource_iri(session_id: str) -> str:
    """Return the legacy unscoped ``urn:sempkm:canvas:{session_id}`` IRI."""
    return f"{CANVAS_IRI_PREFIX}{_sanitize_iri_segment(session_id, 'default')}"


def canvas_resource_iri(session_id: str, user_id: Any = None) -> str:
    """Return the canonical ``urn:sempkm:canvas:{user_id}:{session_id}`` IRI.

    When *user_id* is omitted (legacy callers/tests), returns the unscoped
    ``urn:sempkm:canvas:{session_id}`` IRI.
    """
    safe_session = _sanitize_iri_segment(session_id, "default")
    if user_id is not None:
        raw_user = str(user_id).strip()
        if raw_user:
            safe_user = _sanitize_iri_segment(raw_user, "user")
            return f"{CANVAS_IRI_PREFIX}{safe_user}:{safe_session}"
    return f"{CANVAS_IRI_PREFIX}{safe_session}"


def candidate_canvas_iris(session_id: str, user_id: Any = None) -> list[str]:
    """Return ordered candidate canvas IRIs for backward-compatible reads.

    Checks the user-scoped ``urn:sempkm:canvas:{user_id}:{session_id}`` first,
    then falls back to legacy ``urn:sempkm:canvas:{session_id}`` (including
    ``urn:sempkm:canvas:default``).
    """
    scoped = canvas_resource_iri(session_id, user_id=user_id)
    legacy = legacy_canvas_resource_iri(session_id)
    if scoped == legacy:
        return [scoped]
    return [scoped, legacy]


def extract_rdf_node_iris(document: dict[str, Any] | None) -> list[str]:
    """Extract deduplicated valid RDF node IRIs placed on a canvas document."""
    if not isinstance(document, dict):
        return []
    raw_nodes = document.get("nodes")
    if not isinstance(raw_nodes, list):
        return []

    iris: list[str] = []
    seen: set[str] = set()
    for node in raw_nodes:
        if not isinstance(node, dict):
            continue
        storage = str(node.get("storage") or "").strip().lower()
        node_type = str(node.get("nodeType") or "").strip().lower()
        if storage == "ephemeral" or node_type in _NON_RDF_NODE_TYPES:
            continue

        candidate = str(node.get("uri") or "").strip() or str(node.get("id") or "").strip()
        if not _is_valid_iri(candidate):
            continue
        if candidate.startswith(CANVAS_IRI_PREFIX):
            continue
        if candidate not in seen:
            seen.add(candidate)
            iris.append(candidate)

    return iris


def build_sync_canvas_sparql(
    session_id: str,
    name: str,
    document: dict[str, Any] | None,
    *,
    modified_iso: str | None = None,
    user_id: Any = None,
) -> str:
    """Build an atomic SPARQL 1.1 UPDATE upserting the user-scoped canvas IRI."""
    c_iri = canvas_resource_iri(session_id, user_id=user_id)
    title = _escape_sparql_string((name or session_id or "Untitled Canvas").strip()[:200])
    ts = modified_iso or datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    rdf_iris = extract_rdf_node_iris(document)

    insert_lines = [
        f'      <{c_iri}> <{RDF_TYPE}> <{SEMPKM_CANVAS_TYPE}> .',
        f'      <{c_iri}> <{DCTERMS_TITLE}> "{title}" .',
        f'      <{c_iri}> <{DCTERMS_MODIFIED}> "{_escape_sparql_string(ts)}"^^<{XSD_DATETIME}> .',
    ]
    for node_iri in rdf_iris:
        insert_lines.append(
            f"      <{c_iri}> <{SEMPKM_REFERENCES_OBJECT}> <{node_iri}> ."
        )

    insert_block = "\n".join(insert_lines)
    return (
        f"DELETE {{\n"
        f"  GRAPH <{CURRENT_GRAPH}> {{\n"
        f"    <{c_iri}> ?p ?o .\n"
        f"  }}\n"
        f"}}\n"
        f"INSERT {{\n"
        f"  GRAPH <{CURRENT_GRAPH}> {{\n"
        f"{insert_block}\n"
        f"  }}\n"
        f"}}\n"
        f"WHERE {{\n"
        f"  OPTIONAL {{\n"
        f"    GRAPH <{CURRENT_GRAPH}> {{\n"
        f"      <{c_iri}> ?p ?o .\n"
        f"    }}\n"
        f"  }}\n"
        f"}}"
    )


def build_read_canvas_sparql(session_id: str, *, user_id: Any = None) -> str:
    """Build a SPARQL SELECT reading canvas triples with legacy fallback."""
    candidates = candidate_canvas_iris(session_id, user_id=user_id)
    values_clause = " ".join(f"<{iri}>" for iri in candidates)
    return (
        f"SELECT ?canvas ?p ?o WHERE {{\n"
        f"  VALUES ?canvas {{ {values_clause} }}\n"
        f"  GRAPH <{CURRENT_GRAPH}> {{\n"
        f"    ?canvas ?p ?o .\n"
        f"  }}\n"
        f"}}"
    )


def build_delete_canvas_sparql(session_id: str, *, user_id: Any = None) -> str:
    """Build a SPARQL 1.1 UPDATE removing the user-scoped canvas triples."""
    c_iri = canvas_resource_iri(session_id, user_id=user_id)
    legacy_iri = legacy_canvas_resource_iri(session_id)
    safe_session = _sanitize_iri_segment(session_id, "default")

    primary_delete = (
        f"DELETE {{\n"
        f"  GRAPH <{CURRENT_GRAPH}> {{\n"
        f"    <{c_iri}> ?p ?o .\n"
        f"  }}\n"
        f"}}\n"
        f"WHERE {{\n"
        f"  GRAPH <{CURRENT_GRAPH}> {{\n"
        f"    <{c_iri}> ?p ?o .\n"
        f"  }}\n"
        f"}}"
    )
    # For non-default named sessions, also clean up any legacy unscoped IRI
    # while leaving shared legacy urn:sempkm:canvas:default untouched on user delete.
    if user_id is not None and c_iri != legacy_iri and safe_session != "default":
        legacy_delete = (
            f"DELETE {{\n"
            f"  GRAPH <{CURRENT_GRAPH}> {{\n"
            f"    <{legacy_iri}> ?p ?o .\n"
            f"  }}\n"
            f"}}\n"
            f"WHERE {{\n"
            f"  GRAPH <{CURRENT_GRAPH}> {{\n"
            f"    <{legacy_iri}> ?p ?o .\n"
            f"  }}\n"
            f"}}"
        )
        return f"{primary_delete} ;\n{legacy_delete}"
    return primary_delete


def trail_resource_iri(
    session_id: str,
    trail_id: str,
    user_id: Any = None,
) -> str:
    """Return the canonical ``urn:sempkm:canvas:{user_id}:{session_id}:trail:{trail_id}`` IRI."""
    base = canvas_resource_iri(session_id, user_id=user_id)
    safe_trail = _sanitize_iri_segment(trail_id, "trail")
    return f"{base}:trail:{safe_trail}"


def build_sync_trails_sparql(
    session_id: str,
    document: dict[str, Any] | None,
    *,
    user_id: Any = None,
) -> str:
    """Build a SPARQL 1.1 UPDATE syncing ``urn:sempkm:vocab:Trail`` resources for a canvas."""
    import json as _json

    c_iri = canvas_resource_iri(session_id, user_id=user_id)
    trail_prefix = f"{c_iri}:trail:"
    raw_trails = (
        document.get("trails")
        if isinstance(document, dict) and isinstance(document.get("trails"), list)
        else []
    )

    insert_lines: list[str] = []
    for raw_trail in raw_trails:
        if not isinstance(raw_trail, dict):
            continue
        t_id = str(raw_trail.get("id") or "").strip()
        if not t_id:
            continue
        t_iri = trail_resource_iri(session_id, t_id, user_id=user_id)
        t_title = _escape_sparql_string(str(raw_trail.get("title") or "Untitled Trail").strip()[:200])
        t_desc = _escape_sparql_string(str(raw_trail.get("description") or "").strip()[:1000])
        insert_lines.append(f"      <{c_iri}> <{SEMPKM_HAS_TRAIL}> <{t_iri}> .")
        insert_lines.append(f"      <{t_iri}> <{RDF_TYPE}> <{SEMPKM_TRAIL_TYPE}> .")
        insert_lines.append(f'      <{t_iri}> <{DCTERMS_TITLE}> "{t_title}" .')
        if t_desc:
            insert_lines.append(f'      <{t_iri}> <{DCTERMS_DESCRIPTION}> "{t_desc}" .')

        raw_stops = raw_trail.get("stops") if isinstance(raw_trail.get("stops"), list) else []
        for idx, stop in enumerate(raw_stops):
            if not isinstance(stop, dict):
                continue
            s_id = _sanitize_iri_segment(str(stop.get("id") or f"stop_{idx + 1}"), f"stop_{idx + 1}")
            s_iri = f"{t_iri}:stop:{s_id}"
            target_id = _escape_sparql_string(str(stop.get("targetNodeOrFrameId") or ""))
            narration = _escape_sparql_string(str(stop.get("narration") or "")[:4000])
            vp_json = _escape_sparql_string(
                _json.dumps(stop.get("viewport") if isinstance(stop.get("viewport"), dict) else {"x": 0, "y": 0, "zoom": 1}, separators=(",", ":"))
            )
            insert_lines.append(f"      <{t_iri}> <{SEMPKM_HAS_STOP}> <{s_iri}> .")
            insert_lines.append(f"      <{s_iri}> <{RDF_TYPE}> <{SEMPKM_TRAIL_STOP_TYPE}> .")
            insert_lines.append(f'      <{s_iri}> <{SEMPKM_STOP_ORDER}> "{idx}"^^<{XSD_INTEGER}> .')
            insert_lines.append(f'      <{s_iri}> <{SEMPKM_STOP_TARGET}> "{target_id}" .')
            insert_lines.append(f'      <{s_iri}> <{SEMPKM_STOP_VIEWPORT}> "{vp_json}" .')
            if narration:
                insert_lines.append(f'      <{s_iri}> <{SEMPKM_STOP_NARRATION}> "{narration}" .')
            branch_id = str(stop.get("branchToTrailId") or "").strip()
            if branch_id:
                branch_iri = trail_resource_iri(session_id, branch_id, user_id=user_id)
                insert_lines.append(f"      <{s_iri}> <{SEMPKM_BRANCH_TO_TRAIL}> <{branch_iri}> .")

    insert_block = "\n".join(insert_lines)
    delete_stmt = (
        f"DELETE {{\n"
        f"  GRAPH <{CURRENT_GRAPH}> {{\n"
        f"    <{c_iri}> <{SEMPKM_HAS_TRAIL}> ?oldTrail .\n"
        f"    ?trailRes ?tp ?to .\n"
        f"  }}\n"
        f"}}\n"
        f"WHERE {{\n"
        f"  OPTIONAL {{\n"
        f"    GRAPH <{CURRENT_GRAPH}> {{\n"
        f"      <{c_iri}> <{SEMPKM_HAS_TRAIL}> ?oldTrail .\n"
        f"    }}\n"
        f"  }}\n"
        f"  OPTIONAL {{\n"
        f"    GRAPH <{CURRENT_GRAPH}> {{\n"
        f"      ?trailRes ?tp ?to .\n"
        f'      FILTER(STRSTARTS(STR(?trailRes), "{_escape_sparql_string(trail_prefix)}"))\n'
        f"    }}\n"
        f"  }}\n"
        f"}}"
    )
    if not insert_block:
        return delete_stmt
    return (
        f"{delete_stmt} ;\n"
        f"INSERT DATA {{\n"
        f"  GRAPH <{CURRENT_GRAPH}> {{\n"
        f"{insert_block}\n"
        f"  }}\n"
        f"}}"
    )


async def sync_trails_to_rdf(
    triplestore_client: Any,
    session_id: str,
    document: dict[str, Any] | None,
    *,
    user_id: Any = None,
) -> bool:
    """Best-effort sync of canvas Narrative Trails to ``urn:sempkm:current``."""
    if triplestore_client is None or not hasattr(triplestore_client, "update"):
        return False
    try:
        sparql = build_sync_trails_sparql(session_id, document, user_id=user_id)
        await triplestore_client.update(sparql)
        return True
    except Exception:
        logger.warning(
            "canvas.rdf_sync.trails_upsert_failed: session_id=%s",
            session_id,
            exc_info=True,
        )
        return False


async def sync_canvas_to_rdf(
    triplestore_client: Any,
    session_id: str,
    name: str,
    document: dict[str, Any] | None,
    *,
    user_id: Any = None,
) -> bool:
    """Best-effort sync of a canvas session and its RDF node backlinks to ``urn:sempkm:current``.

    Never raises: logs a warning on failure so canvas saves in ``user_settings``
    always succeed even if the triplestore is temporarily unreachable or mocked.
    """
    if triplestore_client is None or not hasattr(triplestore_client, "update"):
        return False

    try:
        sparql = build_sync_canvas_sparql(session_id, name, document, user_id=user_id)
        await triplestore_client.update(sparql)
        if isinstance(document, dict) and isinstance(document.get("trails"), list):
            await sync_trails_to_rdf(triplestore_client, session_id, document, user_id=user_id)
        return True
    except Exception:
        logger.warning(
            "canvas.rdf_sync.upsert_failed: session_id=%s",
            session_id,
            exc_info=True,
        )
        return False


async def delete_canvas_from_rdf(
    triplestore_client: Any,
    session_id: str,
    *,
    user_id: Any = None,
) -> bool:
    """Best-effort cleanup of canvas triples on session delete."""
    if triplestore_client is None or not hasattr(triplestore_client, "update"):
        return False

    try:
        sparql = build_delete_canvas_sparql(session_id, user_id=user_id)
        await triplestore_client.update(sparql)
        await sync_trails_to_rdf(triplestore_client, session_id, {"trails": []}, user_id=user_id)
        return True
    except Exception:
        logger.warning(
            "canvas.rdf_sync.delete_failed: session_id=%s",
            session_id,
            exc_info=True,
        )
        return False
