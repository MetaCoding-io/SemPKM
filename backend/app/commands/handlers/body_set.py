"""Handler for the body.set command.

Sets an object's Markdown body content using the sempkm:body predicate.
Replaces any existing body with the new content, and optionally enforces
optimistic concurrency via ``expected_hash`` / ``if_match`` (SHA-256 hex).
"""

from __future__ import annotations

import hashlib
from typing import Any

from rdflib import URIRef, Literal, Variable
from rdflib.namespace import XSD

from app.commands.exceptions import ConflictError, InvalidCommandError
from app.commands.schemas import BodySetParams
from app.events.store import Operation
from app.rdf.namespaces import CURRENT_GRAPH, SEMPKM
from app.sparql.builder import safe_iri


def compute_body_hash(body: str) -> str:
    """Return the lowercase SHA-256 hex digest of a UTF-8 Markdown body."""
    return hashlib.sha256((body or "").encode("utf-8")).hexdigest()


EMPTY_BODY_HASH = compute_body_hash("")


def normalize_body_hash(value: str) -> str:
    """Normalize a hash or HTTP ETag header value to a lowercase hex string."""
    s = value.strip()
    if s.startswith("W/"):
        s = s[2:].strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        s = s[1:-1]
    return s.strip().lower()


async def query_current_body(
    client: Any,
    iri: str,
    predicate: str | None = None,
    *,
    target_graph: str | None = None,
) -> str | None:
    """Fetch the current stored Markdown body for ``iri`` from the triplestore."""
    try:
        subject_ref = safe_iri(iri)
    except ValueError as exc:
        raise InvalidCommandError(f"Invalid IRI for body lookup: {exc}") from exc

    pred_str = predicate or str(SEMPKM.body)
    try:
        pred_ref = safe_iri(pred_str)
    except ValueError as exc:
        raise InvalidCommandError(f"Invalid predicate IRI for body lookup: {exc}") from exc

    try:
        graph_ref = safe_iri(target_graph or CURRENT_GRAPH)
    except ValueError as exc:
        raise InvalidCommandError(f"Invalid target_graph for body lookup: {exc}") from exc

    sparql = (
        f"SELECT ?body WHERE {{ GRAPH {graph_ref} {{ "
        f"{subject_ref} {pred_ref} ?body . }} }} LIMIT 1"
    )
    result = await client.query(sparql)
    bindings = (
        result.get("results", {}).get("bindings", [])
        if isinstance(result, dict)
        else []
    )
    if bindings and isinstance(bindings[0], dict) and "body" in bindings[0]:
        return str(bindings[0]["body"].get("value", ""))

    # Fallback: if a custom predicate wasn't populated yet, check canonical sempkm:body
    if pred_str != str(SEMPKM.body):
        canonical_ref = safe_iri(str(SEMPKM.body))
        fallback_sparql = (
            f"SELECT ?body WHERE {{ GRAPH {graph_ref} {{ "
            f"{subject_ref} {canonical_ref} ?body . }} }} LIMIT 1"
        )
        fb_result = await client.query(fallback_sparql)
        fb_bindings = (
            fb_result.get("results", {}).get("bindings", [])
            if isinstance(fb_result, dict)
            else []
        )
        if fb_bindings and isinstance(fb_bindings[0], dict) and "body" in fb_bindings[0]:
            return str(fb_bindings[0]["body"].get("value", ""))

    return None


def _resolve_pending_body(
    iri: str,
    predicate_uri: URIRef,
    pending_operations: list[Operation] | None,
) -> tuple[bool, str | None]:
    """Check whether earlier operations in the same batch already defined/deleted the body.

    Returns ``(has_override, body_value_or_none)``.
    """
    if not pending_operations:
        return False, None

    subject = URIRef(iri)
    canonical = SEMPKM.body
    has_override = False
    pending_body: str | None = None

    for op in pending_operations:
        if op.operation_type == "object.delete" and iri in op.affected_iris:
            has_override = True
            pending_body = None
            continue
        if op.operation_type == "object.create" and iri in op.affected_iris:
            has_override = True
            pending_body = None
        if op.operation_type in ("body.set", "body.diff") and iri in op.affected_iris:
            for s, p, o in op.materialize_inserts:
                if s == subject and (p == predicate_uri or p == canonical):
                    has_override = True
                    pending_body = str(o)

    return has_override, pending_body


async def verify_expected_body_hash(
    iri: str,
    predicate: str | None,
    expected_hash: str | None,
    if_match: str | None,
    *,
    client: Any = None,
    target_graph: str | None = None,
    pending_operations: list[Operation] | None = None,
) -> None:
    """Enforce optimistic concurrency if ``expected_hash`` or ``if_match`` is supplied.

    Raises:
        InvalidCommandError: If both ``expected_hash`` and ``if_match`` are
            provided with different values, or if ``client`` is missing when needed.
        ConflictError: (HTTP 409) If the current stored body hash differs.
    """
    if expected_hash is None and if_match is None:
        return

    norm_expected = normalize_body_hash(expected_hash) if expected_hash is not None else None
    norm_if_match = normalize_body_hash(if_match) if if_match is not None else None

    if norm_expected is not None and norm_if_match is not None and norm_expected != norm_if_match:
        raise InvalidCommandError(
            "Conflicting expected_hash and if_match values"
        )

    expected = norm_expected if norm_expected is not None else norm_if_match
    assert expected is not None

    pred_uri = URIRef(predicate) if predicate else SEMPKM.body
    has_pending, current_body = _resolve_pending_body(iri, pred_uri, pending_operations)
    if not has_pending:
        if client is None:
            raise InvalidCommandError(
                "Triplestore client is required for conditional body update"
            )
        current_body = await query_current_body(
            client, iri, predicate, target_graph=target_graph
        )

    actual_hash = compute_body_hash(current_body) if current_body is not None else None

    if current_body is None:
        if expected not in ("", EMPTY_BODY_HASH):
            raise ConflictError(
                f"Body hash conflict for {iri}: no existing body (expected {expected})",
                current_hash=None,
                expected_hash=expected,
            )
        return

    if expected != actual_hash:
        raise ConflictError(
            f"Body hash conflict for {iri}: expected {expected}, current {actual_hash}",
            current_hash=actual_hash,
            expected_hash=expected,
        )


async def handle_body_set(
    params: BodySetParams,
    base_namespace: str,
    *,
    client: Any = None,
    target_graph: str | None = None,
    pending_operations: list[Operation] | None = None,
) -> Operation:
    """Handle body.set: replace the Markdown body of an object.

    Uses sempkm:body as the predicate. Deletes any existing body value
    and inserts the new one. When ``params.expected_hash`` or ``params.if_match``
    is provided, verifies the current stored body SHA-256 hash first and raises
    ``ConflictError`` (409) on mismatch.
    """
    await verify_expected_body_hash(
        params.iri,
        params.predicate,
        params.expected_hash,
        params.if_match,
        client=client,
        target_graph=target_graph,
        pending_operations=pending_operations,
    )

    subject = URIRef(params.iri)
    predicate = URIRef(params.predicate) if params.predicate else SEMPKM.body
    canonical = SEMPKM.body
    body_literal = Literal(params.body, datatype=XSD.string)

    # Event graph records the new body
    data_triples = [(subject, predicate, body_literal)]

    # Materialization: delete old body under target predicate, insert new
    materialize_deletes = [(subject, predicate, Variable("old_body"))]
    materialize_inserts = [(subject, predicate, body_literal)]

    # If saving to a model-specific predicate, also clean up any leftover
    # canonical urn:sempkm:body value to avoid duplication
    if predicate != canonical:
        materialize_deletes.append((subject, canonical, Variable("old_canonical_body")))

    return Operation(
        operation_type="body.set",
        affected_iris=[params.iri],
        description=f"Set body on: {params.iri}",
        data_triples=data_triples,
        materialize_inserts=materialize_inserts,
        materialize_deletes=materialize_deletes,
    )
