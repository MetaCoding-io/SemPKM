"""Event query service for browsing the immutable event log.

Provides cursor-paginated SPARQL queries over event named graphs
(urn:sempkm:event:*). Supports filtering by operation type, user,
affected object, and date range.
"""

from __future__ import annotations

import difflib
import logging
from collections import OrderedDict
from dataclasses import dataclass, field

from rdflib import BNode, URIRef, Literal, Variable

from app.sparql.builder import sparql_escape_string
from app.triplestore.client import TriplestoreClient

logger = logging.getLogger(__name__)

# Priority-ordered list for determining the primary operation in compound events
_OP_PRIORITY = [
    "object.create",
    "object.patch",
    "object.delete",
    "body.set",
    "body.diff",
    "edge.create",
    "edge.patch",
    "edge.create.undo",
    "object.create.undo",
    "object.delete.undo",
]


def get_primary_operation(op_type_str: str) -> tuple[str, list[str]]:
    """Extract the primary operation from a possibly compound operation type.

    Splits on commas and returns (primary_op, secondary_ops) where primary_op
    is the highest-priority operation found, and secondary_ops are the rest.
    If only one operation, returns (op, []).
    """
    parts = [p.strip() for p in op_type_str.split(",") if p.strip()]
    if len(parts) <= 1:
        return (parts[0] if parts else op_type_str, [])
    # Find highest-priority operation
    for candidate in _OP_PRIORITY:
        if candidate in parts:
            remaining = [p for p in parts if p != candidate]
            return (candidate, remaining)
    # Fallback: first part is primary
    return (parts[0], parts[1:])


@dataclass
class EventSummary:
    """Summary of one event for the timeline list view."""

    event_iri: str
    timestamp: str           # ISO datetime string from SPARQL
    operation_type: str
    affected_iris: list[str] = field(default_factory=list)  # CSV-split from GROUP_CONCAT result
    performed_by: str | None = None   # user or agent IRI (prov:wasAssociatedWith), None if absent
    description: str | None = None
    sequence: int | None = None
    acted_on_behalf_of: str | None = None  # delegating user IRI (prov:actedOnBehalfOf)
    had_plan: str | None = None            # behavior/grant IRI (prov:hadPlan)


def encode_event_cursor(event: EventSummary) -> str:
    """Encode a tie-safe pagination cursor for an EventSummary."""
    if event.sequence is not None and event.sequence > 0:
        return f"seq:{event.sequence}:{event.timestamp}|{event.event_iri}"
    return f"ts:{event.timestamp}|{event.event_iri}"


def _decode_event_cursor(
    cursor: str | None,
) -> tuple[int | None, str | None, str | None]:
    """Decode a cursor string into ``(sequence, timestamp, event_iri)``.

    Supports:
    - ``"seq:<int>:<iso>|<event_iri>"`` (sequence + timestamp + event IRI tie-breaker)
    - ``"seq:<int>:<event_iri>"`` (legacy sequence + event IRI tie-breaker)
    - ``"ts:<iso>|<event_iri>"`` (unsequenced timestamp + event IRI tie-breaker)
    - legacy raw ISO timestamp strings -> ``(None, cursor, None)``
    """
    if not cursor:
        return (None, None, None)
    if cursor.startswith("seq:"):
        parts = cursor.split(":", 2)
        if len(parts) >= 2:
            try:
                seq = int(parts[1])
                rest = parts[2] if len(parts) == 3 else ""
                if "|" in rest:
                    ts_part, ev_iri = rest.split("|", 1)
                    return (seq, ts_part or None, ev_iri or None)
                return (seq, None, rest or None)
            except ValueError:
                pass
    if cursor.startswith("ts:"):
        rest = cursor[3:]
        if "|" in rest:
            ts, ev_iri = rest.split("|", 1)
            return (None, ts or None, ev_iri or None)
        return (None, rest or None, None)
    return (None, cursor, None)


@dataclass
class EventDetail:
    """Detailed view of a single event for the diff panel."""

    summary: EventSummary
    data_triples: list[tuple[str, str, str]]  # (s, p, o) as strings
    before_values: dict[str, str]             # predicate_iri -> old_value_string
    new_values: dict[str, str]                # predicate_iri -> new_value_string
    body_diff: list[dict] | None              # for body.set: [{type: add|remove|context, text: str}]
    data_triple_terms: list[tuple[URIRef, URIRef, URIRef | Literal | BNode]] = field(
        default_factory=list
    )
    acted_on_behalf_of: str | None = None
    had_plan: str | None = None

    def __post_init__(self) -> None:
        if self.acted_on_behalf_of is None:
            self.acted_on_behalf_of = self.summary.acted_on_behalf_of
        if self.had_plan is None:
            self.had_plan = self.summary.had_plan


def _sparql_binding_to_term(cell: dict) -> URIRef | Literal | BNode:
    """Convert a SPARQL JSON result binding cell into its exact rdflib term."""
    term_type = cell.get("type", "literal")
    val = cell.get("value", "")
    if term_type == "uri":
        return URIRef(val)
    if term_type == "bnode":
        return BNode(val)
    lang = cell.get("xml:lang")
    datatype = cell.get("datatype")
    if lang:
        return Literal(val, lang=lang)
    if datatype:
        return Literal(val, datatype=URIRef(datatype))
    return Literal(val)


def _build_delete_terms(detail: EventDetail) -> list[tuple]:
    """Reconstruct exact (s, p, o) rdflib triples to delete when compensating a create event.

    When exact SPARQL-typed ``data_triple_terms`` are present, delete those exact
    terms. Otherwise fall back to wildcard ``Variable`` objects per unique
    ``(subject, predicate)`` so typed literals (e.g. ``xsd:dateTime``) are still
    deleted cleanly even though ``data_triples`` only preserves lexical strings.
    """
    if detail.data_triple_terms:
        return list(detail.data_triple_terms)

    materialize_deletes: list[tuple] = []
    seen_sp: set[tuple[str, str]] = set()
    for idx, (s_str, p_str, _o_str) in enumerate(detail.data_triples):
        key = (s_str, p_str)
        if key in seen_sp:
            continue
        seen_sp.add(key)
        try:
            s = URIRef(s_str)
            p = URIRef(p_str)
            materialize_deletes.append((s, p, Variable(f"undo_{idx}")))
        except Exception:
            pass
    return materialize_deletes


def _build_restore_terms(detail: EventDetail) -> list[tuple]:
    """Reconstruct exact (s, p, o) rdflib triples to restore when compensating a delete event.

    Uses ``detail.data_triple_terms`` (which preserves exact datatypes, language
    tags, URIRefs, and BNodes from SPARQL bindings) when available, falling back
    to lexical reconstruction from ``detail.data_triples``.
    """
    if detail.data_triple_terms:
        return list(detail.data_triple_terms)

    restore_triples: list[tuple] = []
    for s_str, p_str, o_str in detail.data_triples:
        try:
            s = URIRef(s_str)
            p = URIRef(p_str)
            if o_str.startswith(("http://", "https://", "urn:")):
                o: URIRef | Literal = URIRef(o_str)
            else:
                o = Literal(o_str)
            restore_triples.append((s, p, o))
        except Exception:
            pass
    return restore_triples


class EventQueryService:
    """Query service for browsing and analysing event named graphs.

    All queries are read-only; the event store remains immutable.
    """

    PAGE_SIZE = 50

    def __init__(self, client: TriplestoreClient) -> None:
        self._client = client

    async def list_events(
        self,
        cursor_timestamp: str | None = None,
        op_type: str | None = None,
        user_iri: str | None = None,
        object_iri: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        predicate_iri: str | None = None,
        cursor_sequence: int | None = None,
        cursor_event_iri: str | None = None,
        limit: int | None = None,
        delegator_iri: str | None = None,
        plan_iri: str | None = None,
    ) -> tuple[list[EventSummary], str | None]:
        """Return a cursor-paginated page of events in reverse chronological order.

        Orders by ``(sequence DESC, timestamp DESC, event_iri DESC)`` so events
        sharing an identical timestamp never tie-drop during cursor pagination.
        Supports both explicit ``(cursor_sequence, cursor_event_iri)`` and
        opaque/legacy ``cursor_timestamp`` cursors while keeping the call
        signature 100% backward-compatible.

        Returns (events, next_cursor).
        next_cursor is None when there are no more events.
        Uses GROUP_CONCAT to collapse multiple sempkm:affectedIRI rows per event.
        Falls back to Python-side grouping if GROUP_CONCAT is not supported.
        """
        page_size = limit if limit and limit > 0 else self.PAGE_SIZE
        filters: list[str] = []

        eff_seq = cursor_sequence
        eff_ev_iri = cursor_event_iri
        eff_ts: str | None = None
        if eff_seq is None and cursor_timestamp:
            dec_seq, dec_ts, dec_ev = _decode_event_cursor(cursor_timestamp)
            if dec_seq is not None:
                eff_seq = dec_seq
                eff_ts = dec_ts
                eff_ev_iri = eff_ev_iri or dec_ev
            else:
                eff_ts = dec_ts
                if dec_ev is not None:
                    eff_ev_iri = eff_ev_iri or dec_ev

        if eff_seq is not None:
            seq_int = int(eff_seq)
            if eff_ts and eff_ev_iri:
                esc_ts = sparql_escape_string(eff_ts)
                esc_ev = sparql_escape_string(eff_ev_iri)
                filters.append(
                    f'FILTER(?sortSeq < {seq_int} || (?sortSeq = {seq_int} && (?timestamp < "{esc_ts}"^^xsd:dateTime || (?timestamp = "{esc_ts}"^^xsd:dateTime && STR(?event) < "{esc_ev}"))))'
                )
            elif eff_ts:
                esc_ts = sparql_escape_string(eff_ts)
                filters.append(
                    f'FILTER(?sortSeq < {seq_int} || (?sortSeq = {seq_int} && ?timestamp < "{esc_ts}"^^xsd:dateTime))'
                )
            elif eff_ev_iri:
                esc_ev = sparql_escape_string(eff_ev_iri)
                filters.append(
                    f'FILTER(?sortSeq < {seq_int} || (?sortSeq = {seq_int} && STR(?event) < "{esc_ev}"))'
                )
            else:
                filters.append(f"FILTER(?sortSeq < {seq_int})")
        elif eff_ts:
            esc_ts = sparql_escape_string(eff_ts)
            if eff_ev_iri:
                esc_ev = sparql_escape_string(eff_ev_iri)
                filters.append(
                    f'FILTER(?sortSeq = 0 && (?timestamp < "{esc_ts}"^^xsd:dateTime || (?timestamp = "{esc_ts}"^^xsd:dateTime && STR(?event) < "{esc_ev}")))'
                )
            else:
                filters.append(f'FILTER(?timestamp < "{esc_ts}"^^xsd:dateTime)')

        if op_type:
            filters.append(f'FILTER(STR(?opType) = "{sparql_escape_string(op_type)}")')
        if user_iri:
            filters.append(f'FILTER(?performedBy = <{user_iri}>)')
        if delegator_iri:
            filters.append(f'FILTER(?actedOnBehalfOf = <{delegator_iri}>)')
        if plan_iri:
            filters.append(f'FILTER(?hadPlan = <{plan_iri}>)')
        if object_iri:
            filters.append(f'FILTER(?affectedIRI = <{object_iri}>)')
        if date_from:
            filters.append(f'FILTER(?timestamp >= "{sparql_escape_string(date_from)}"^^xsd:dateTime)')
        if date_to:
            filters.append(f'FILTER(?timestamp <= "{sparql_escape_string(date_to)}"^^xsd:dateTime)')
        if predicate_iri:
            filters.append(
                f'FILTER EXISTS {{ GRAPH ?event {{ ?s <{predicate_iri}> ?o . FILTER(?s != ?event) }} }}'
            )

        filter_block = "\n  ".join(filters)

        # Primary query: GROUP_CONCAT collapses multiple affectedIRI rows
        group_concat_sparql = f"""PREFIX sempkm: <urn:sempkm:>
PREFIX prov: <http://www.w3.org/ns/prov#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>

SELECT ?event ?sortSeq ?timestamp ?opType (GROUP_CONCAT(STR(?affectedIRI); separator=",") AS ?affected) ?performedBy ?description ?actedOnBehalfOf ?hadPlan
WHERE {{
  GRAPH ?event {{
    ?event a sempkm:Event ;
           prov:startedAtTime ?timestamp ;
           sempkm:operationType ?opType ;
           sempkm:affectedIRI ?affectedIRI .
    OPTIONAL {{ ?event sempkm:sequence ?rawSeq }}
    BIND(COALESCE(?rawSeq, 0) AS ?sortSeq)
    OPTIONAL {{ ?event prov:wasAssociatedWith ?performedBy }}
    OPTIONAL {{ ?performedBy prov:actedOnBehalfOf ?actedOnBehalfOf }}
    OPTIONAL {{ ?event prov:hadPlan ?hadPlan }}
    OPTIONAL {{ ?event rdfs:label ?description }}
  }}
  FILTER(STRSTARTS(STR(?event), "urn:sempkm:event:"))
  {filter_block}
}}
GROUP BY ?event ?sortSeq ?timestamp ?opType ?performedBy ?description ?actedOnBehalfOf ?hadPlan
ORDER BY DESC(?sortSeq) DESC(?timestamp) DESC(STR(?event))
LIMIT {page_size + 1}
"""

        try:
            result = await self._client.query(group_concat_sparql)
            rows = result.get("results", {}).get("bindings", [])
            events = self._parse_group_concat_rows(rows)
        except Exception:
            # Fallback: plain SELECT + Python-side grouping
            events = await self._list_events_fallback(
                filter_block=filter_block,
                limit=page_size + 1,
            )

        # Cursor: if we got page_size + 1 rows, there is a next page
        next_cursor: str | None = None
        if len(events) > page_size:
            last = events[page_size - 1]
            next_cursor = encode_event_cursor(last)
            events = events[:page_size]

        return events, next_cursor

    async def get_event_detail(self, event_iri: str) -> EventDetail | None:
        """Return detailed diff information for a single event.

        Queries the event named graph for data triples and metadata,
        reconstructs before/after values, and computes body diffs for body.set events.
        Returns None if the event does not exist.
        """
        # Query event metadata
        meta_sparql = f"""PREFIX sempkm: <urn:sempkm:>
PREFIX prov: <http://www.w3.org/ns/prov#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT ?timestamp ?opType ?affectedIRI ?performedBy ?description ?seq ?actedOnBehalfOf ?hadPlan
WHERE {{
  GRAPH <{event_iri}> {{
    <{event_iri}> prov:startedAtTime ?timestamp ;
                  sempkm:operationType ?opType .
    OPTIONAL {{ <{event_iri}> sempkm:affectedIRI ?affectedIRI }}
    OPTIONAL {{ <{event_iri}> prov:wasAssociatedWith ?performedBy }}
    OPTIONAL {{ ?performedBy prov:actedOnBehalfOf ?actedOnBehalfOf }}
    OPTIONAL {{ <{event_iri}> prov:hadPlan ?hadPlan }}
    OPTIONAL {{ <{event_iri}> rdfs:label ?description }}
    OPTIONAL {{ <{event_iri}> sempkm:sequence ?seq }}
  }}
}}"""

        try:
            meta_result = await self._client.query(meta_sparql)
            meta_rows = meta_result.get("results", {}).get("bindings", [])
        except Exception:
            logger.warning("Failed to query metadata for event %s", event_iri, exc_info=True)
            return None

        if not meta_rows:
            return None

        # Build EventSummary from metadata rows
        first_row = meta_rows[0]
        timestamp = first_row["timestamp"]["value"]
        op_type = first_row["opType"]["value"]
        affected_iris: list[str] = []
        for row in meta_rows:
            iri = row.get("affectedIRI", {}).get("value", "")
            if iri and iri not in affected_iris:
                affected_iris.append(iri)
        performed_by = first_row.get("performedBy", {}).get("value") if "performedBy" in first_row else None
        description = first_row.get("description", {}).get("value") if "description" in first_row else None
        raw_seq = first_row.get("seq", {}).get("value") if "seq" in first_row else None
        sequence = int(raw_seq) if raw_seq is not None and int(raw_seq) > 0 else None
        acted_on_behalf_of = (
            first_row.get("actedOnBehalfOf", {}).get("value")
            if "actedOnBehalfOf" in first_row
            else None
        )
        had_plan = (
            first_row.get("hadPlan", {}).get("value")
            if "hadPlan" in first_row
            else None
        )

        summary = EventSummary(
            event_iri=event_iri,
            timestamp=timestamp,
            operation_type=op_type,
            affected_iris=affected_iris,
            performed_by=performed_by,
            description=description,
            sequence=sequence,
            acted_on_behalf_of=acted_on_behalf_of,
            had_plan=had_plan,
        )

        # Query data triples (exclude event metadata & PROV-O delegation triples)
        data_sparql = f"""PREFIX sempkm: <urn:sempkm:>
PREFIX prov: <http://www.w3.org/ns/prov#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT ?s ?p ?o
WHERE {{
  GRAPH <{event_iri}> {{
    ?s ?p ?o .
    FILTER(
      (?s != <{event_iri}> && ?p != prov:actedOnBehalfOf) ||
      (
        ?s = <{event_iri}> &&
        ?p NOT IN (
          prov:startedAtTime, sempkm:operationType, sempkm:affectedIRI,
          prov:wasAssociatedWith, sempkm:performedByRole, rdfs:label,
          sempkm:sequence, sempkm:idempotencyKey, sempkm:payloadHash,
          sempkm:idempotencyPrincipal, sempkm:commandResultsJson,
          sempkm:syncSource, sempkm:graphTarget,
          prov:actedOnBehalfOf, prov:hadPlan,
          <http://www.w3.org/1999/02/22-rdf-syntax-ns#type>
        )
      )
    )
  }}
}}"""

        try:
            data_result = await self._client.query(data_sparql)
            data_rows = data_result.get("results", {}).get("bindings", [])
        except Exception:
            logger.warning("Failed to query data triples for event %s", event_iri, exc_info=True)
            data_rows = []

        data_triples: list[tuple[str, str, str]] = []
        data_triple_terms: list[tuple[URIRef, URIRef, URIRef | Literal | BNode]] = []
        for row in data_rows:
            s = row["s"]["value"]
            p = row["p"]["value"]
            o = row["o"]["value"]
            data_triples.append((s, p, o))
            try:
                data_triple_terms.append(
                    (URIRef(s), URIRef(p), _sparql_binding_to_term(row["o"]))
                )
            except Exception:
                pass

        # Build new_values / before_values for the primary affected IRI
        subject_iri = affected_iris[0] if affected_iris else None
        new_values: dict[str, str] = {}
        before_values: dict[str, str] = {}

        if "object.delete" in op_type and "undo" not in op_type:
            # For object.delete, data_triples holds the deleted before-state snapshot
            if subject_iri:
                for s, p, o in data_triples:
                    if s == subject_iri:
                        before_values[p] = o
        else:
            if subject_iri:
                for s, p, o in data_triples:
                    if s == subject_iri:
                        new_values[p] = o

            # For create/undo operations, skip backward query — no before state needed
            if (
                "object.create" not in op_type
                and "edge.create" not in op_type
                and "undo" not in op_type
                and subject_iri
                and new_values
            ):
                for pred_iri in new_values:
                    old_val = await self._query_before_value(subject_iri, pred_iri, timestamp)
                    if old_val is not None:
                        before_values[pred_iri] = old_val

        # Compute body_diff for body.set and body.diff events
        body_diff: list[dict] | None = None
        if "body.diff" in op_type:
            # Stored diff — read directly from data_triples
            diff_text = None
            for s, p, o in data_triples:
                if p == "urn:sempkm:bodyDiff":
                    diff_text = o
                    break
            if diff_text:
                body_diff = self._parse_stored_diff(diff_text)
        elif "body.set" in op_type and new_values and before_values:
            # Legacy computed diff — compute on the fly
            body_pred = next(iter(new_values), None)
            if body_pred:
                old_body = before_values.get(body_pred, "")
                new_body = new_values.get(body_pred, "")
                body_diff = self._compute_body_diff(old_body, new_body)

        return EventDetail(
            summary=summary,
            data_triples=data_triples,
            before_values=before_values,
            new_values=new_values,
            body_diff=body_diff,
            data_triple_terms=data_triple_terms,
        )

    async def _query_before_value(
        self, subject_iri: str, predicate_iri: str, this_event_timestamp: str
    ) -> str | None:
        """Find the most recent value for subject+predicate before a given timestamp.

        Searches all event named graphs for the last time this predicate was set
        on this subject before the given event's timestamp.
        Returns the value string, or None if not found.
        """
        sparql = f"""PREFIX sempkm: <urn:sempkm:>
PREFIX prov: <http://www.w3.org/ns/prov#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
SELECT ?old_value
WHERE {{
  GRAPH ?prev_event {{
    ?prev_event prov:startedAtTime ?prev_ts .
    <{subject_iri}> <{predicate_iri}> ?old_value .
  }}
  FILTER(STRSTARTS(STR(?prev_event), "urn:sempkm:event:"))
  FILTER(?prev_ts < "{this_event_timestamp}"^^xsd:dateTime)
}}
ORDER BY DESC(?prev_ts)
LIMIT 1"""

        try:
            result = await self._client.query(sparql)
            rows = result.get("results", {}).get("bindings", [])
            if rows:
                return rows[0]["old_value"]["value"]
        except Exception:
            logger.warning(
                "Failed to query before-value for %s %s", subject_iri, predicate_iri, exc_info=True
            )
        return None

    def _compute_body_diff(self, old_body: str, new_body: str) -> list[dict]:
        """Compute a unified diff between two body strings.

        Returns a list of {type: 'add'|'remove'|'context', text: str} dicts
        suitable for rendering in the diff template.
        """
        old_lines = (old_body or "").splitlines(keepends=True)
        new_lines = (new_body or "").splitlines(keepends=True)
        diff_lines: list[dict] = []
        for line in difflib.unified_diff(old_lines, new_lines, lineterm=""):
            if line.startswith("+++") or line.startswith("---") or line.startswith("@@"):
                continue
            elif line.startswith("+"):
                diff_lines.append({"type": "add", "text": line[1:]})
            elif line.startswith("-"):
                diff_lines.append({"type": "remove", "text": line[1:]})
            else:
                diff_lines.append({"type": "context", "text": line[1:] if line.startswith(" ") else line})
        return diff_lines if diff_lines else [{"type": "context", "text": "(no changes)"}]

    def _parse_stored_diff(self, diff_text: str) -> list[dict]:
        """Parse a stored unified diff string into display format.

        Same output shape as _compute_body_diff() but reads from a
        pre-computed diff string stored in the event graph.
        """
        diff_lines: list[dict] = []
        for line in diff_text.splitlines():
            if line.startswith("+++") or line.startswith("---") or line.startswith("@@"):
                continue
            elif line.startswith("+"):
                diff_lines.append({"type": "add", "text": line[1:]})
            elif line.startswith("-"):
                diff_lines.append({"type": "remove", "text": line[1:]})
            else:
                diff_lines.append({"type": "context", "text": line[1:] if line.startswith(" ") else line})
        return diff_lines if diff_lines else [{"type": "context", "text": "(no changes)"}]

    async def build_compensation(
        self, event_iri: str, detail: "EventDetail"
    ) -> "Operation | None":
        """Build a compensation Operation that reverses the given event.

        Returns None if the event type is not reversible or if required
        before-values are missing.
        """
        from app.events.store import Operation

        op_type = detail.summary.operation_type
        subject_iri = detail.summary.affected_iris[0] if detail.summary.affected_iris else None

        if op_type == "object.patch":
            if not detail.before_values or not subject_iri:
                return None
            data_triples: list[tuple] = []
            materialize_inserts: list[tuple] = []
            materialize_deletes: list[tuple] = []
            for pred_iri, old_val in detail.before_values.items():
                if old_val == "(unknown)":
                    continue
                new_val = detail.new_values.get(pred_iri)
                if new_val is not None:
                    materialize_deletes.append(
                        (URIRef(subject_iri), URIRef(pred_iri), Literal(new_val))
                    )
                old_literal = Literal(old_val)
                data_triples.append((URIRef(subject_iri), URIRef(pred_iri), old_literal))
                materialize_inserts.append((URIRef(subject_iri), URIRef(pred_iri), old_literal))
            if not data_triples:
                return None
            return Operation(
                operation_type="object.patch",
                affected_iris=[subject_iri],
                description=f"Undo object.patch: {event_iri}",
                data_triples=data_triples,
                materialize_inserts=materialize_inserts,
                materialize_deletes=materialize_deletes,
            )

        elif op_type == "body.set":
            if not detail.new_values or not subject_iri:
                return None
            body_pred = next(iter(detail.new_values), None)
            if not body_pred:
                return None
            old_body = detail.before_values.get(body_pred)
            new_body = detail.new_values.get(body_pred, "")
            if old_body is None:
                return None
            old_literal = Literal(old_body)
            new_literal = Literal(new_body)
            return Operation(
                operation_type="body.set",
                affected_iris=[subject_iri],
                description=f"Undo body.set: {event_iri}",
                data_triples=[(URIRef(subject_iri), URIRef(body_pred), old_literal)],
                materialize_inserts=[(URIRef(subject_iri), URIRef(body_pred), old_literal)],
                materialize_deletes=[(URIRef(subject_iri), URIRef(body_pred), new_literal)],
            )

        elif op_type == "edge.create" or ("edge.create" in op_type and "object.create" not in op_type and "undo" not in op_type):
            if not detail.data_triples and not detail.data_triple_terms:
                return None
            materialize_deletes = _build_delete_terms(detail)
            if not materialize_deletes:
                return None
            affected = list(detail.summary.affected_iris) or list(
                dict.fromkeys(str(s) for s, _, _ in materialize_deletes)
            )
            return Operation(
                operation_type="edge.create.undo",
                affected_iris=affected,
                description=f"Undo edge.create: {event_iri}",
                data_triples=[],
                materialize_inserts=[],
                materialize_deletes=materialize_deletes,
            )

        elif op_type == "edge.patch":
            if not detail.before_values or not subject_iri:
                return None
            data_triples = []
            materialize_inserts = []
            materialize_deletes = []
            for pred_iri, old_val in detail.before_values.items():
                if old_val == "(unknown)":
                    continue
                old_literal = Literal(old_val)
                data_triples.append((URIRef(subject_iri), URIRef(pred_iri), old_literal))
                materialize_inserts.append((URIRef(subject_iri), URIRef(pred_iri), old_literal))
            for pred_iri, new_val in detail.new_values.items():
                materialize_deletes.append(
                    (URIRef(subject_iri), URIRef(pred_iri), Literal(new_val))
                )
            if not data_triples:
                return None
            return Operation(
                operation_type="edge.patch",
                affected_iris=detail.summary.affected_iris,
                description=f"Undo edge.patch: {event_iri}",
                data_triples=data_triples,
                materialize_inserts=materialize_inserts,
                materialize_deletes=materialize_deletes,
            )

        elif "object.delete" in op_type and "undo" not in op_type and "object.create" not in op_type:
            # Undo object deletion by restoring all deleted triples into materialized state
            if not detail.data_triple_terms and not detail.data_triples:
                return None
            restore_triples = _build_restore_terms(detail)
            if not restore_triples:
                return None
            affected = list(detail.summary.affected_iris) or list(
                dict.fromkeys(str(s) for s, _, _ in restore_triples)
            )
            return Operation(
                operation_type="object.delete.undo",
                affected_iris=affected,
                description=f"Undo object.delete: {event_iri}",
                data_triples=restore_triples,
                materialize_inserts=restore_triples,
                materialize_deletes=[],
            )

        elif "object.create" in op_type and "undo" not in op_type:
            # Undo object creation (including compound batches like object.create + edge.create)
            # by removing all triples from materialized state
            if not detail.data_triples and not detail.data_triple_terms:
                return None
            materialize_deletes = _build_delete_terms(detail)
            if not materialize_deletes:
                return None
            affected = list(detail.summary.affected_iris) or list(
                dict.fromkeys(str(s) for s, _, _ in materialize_deletes)
            )
            return Operation(
                operation_type="object.create.undo",
                affected_iris=affected,
                description=f"Undo object.create: {event_iri}",
                data_triples=[],
                materialize_inserts=[],
                materialize_deletes=materialize_deletes,
            )

        return None  # Not reversible

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _parse_group_concat_rows(self, rows: list[dict]) -> list[EventSummary]:
        """Parse SPARQL bindings from the GROUP_CONCAT query."""
        events: list[EventSummary] = []
        for row in rows:
            event_iri = row["event"]["value"]
            timestamp = row["timestamp"]["value"]
            op_type = row["opType"]["value"]
            affected_raw = row.get("affected", {}).get("value", "")
            affected_iris = [iri for iri in affected_raw.split(",") if iri.strip()]
            performed_by = row.get("performedBy", {}).get("value") if "performedBy" in row else None
            description = row.get("description", {}).get("value") if "description" in row else None
            raw_seq = row.get("sortSeq", {}).get("value") if "sortSeq" in row else None
            sequence = int(raw_seq) if raw_seq is not None and int(raw_seq) > 0 else None
            acted_on_behalf_of = (
                row.get("actedOnBehalfOf", {}).get("value")
                if "actedOnBehalfOf" in row
                else None
            )
            had_plan = row.get("hadPlan", {}).get("value") if "hadPlan" in row else None

            events.append(EventSummary(
                event_iri=event_iri,
                timestamp=timestamp,
                operation_type=op_type,
                affected_iris=affected_iris,
                performed_by=performed_by,
                description=description,
                sequence=sequence,
                acted_on_behalf_of=acted_on_behalf_of,
                had_plan=had_plan,
            ))
        return events

    async def _list_events_fallback(
        self,
        filter_block: str,
        limit: int = 51,
    ) -> list[EventSummary]:
        """Fallback: SELECT DISTINCT events (no GROUP_CONCAT) + batched affectedIRI lookup.

        Used when GROUP_CONCAT is not supported by the triplestore.
        Selects distinct events first so events with many affectedIRI triples
        never consume the page LIMIT and truncate subsequent events.
        """
        distinct_sparql = f"""PREFIX sempkm: <urn:sempkm:>
PREFIX prov: <http://www.w3.org/ns/prov#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>

SELECT DISTINCT ?event ?sortSeq ?timestamp ?opType ?performedBy ?description ?actedOnBehalfOf ?hadPlan
WHERE {{
  GRAPH ?event {{
    ?event a sempkm:Event ;
           prov:startedAtTime ?timestamp ;
           sempkm:operationType ?opType ;
           sempkm:affectedIRI ?affectedIRI .
    OPTIONAL {{ ?event sempkm:sequence ?rawSeq }}
    BIND(COALESCE(?rawSeq, 0) AS ?sortSeq)
    OPTIONAL {{ ?event prov:wasAssociatedWith ?performedBy }}
    OPTIONAL {{ ?performedBy prov:actedOnBehalfOf ?actedOnBehalfOf }}
    OPTIONAL {{ ?event prov:hadPlan ?hadPlan }}
    OPTIONAL {{ ?event rdfs:label ?description }}
  }}
  FILTER(STRSTARTS(STR(?event), "urn:sempkm:event:"))
  {filter_block}
}}
ORDER BY DESC(?sortSeq) DESC(?timestamp) DESC(STR(?event))
LIMIT {limit}
"""
        result = await self._client.query(distinct_sparql)
        rows = result.get("results", {}).get("bindings", [])

        # Group by event IRI, preserving DESC(?sortSeq), DESC(?timestamp), DESC(?event) order
        grouped: OrderedDict[str, EventSummary] = OrderedDict()
        for row in rows:
            event_iri = row["event"]["value"]
            if event_iri not in grouped:
                raw_seq = row.get("sortSeq", {}).get("value") if "sortSeq" in row else None
                sequence = int(raw_seq) if raw_seq is not None and int(raw_seq) > 0 else None
                grouped[event_iri] = EventSummary(
                    event_iri=event_iri,
                    timestamp=row["timestamp"]["value"],
                    operation_type=row["opType"]["value"],
                    affected_iris=[],
                    performed_by=row.get("performedBy", {}).get("value") if "performedBy" in row else None,
                    description=row.get("description", {}).get("value") if "description" in row else None,
                    sequence=sequence,
                    acted_on_behalf_of=row.get("actedOnBehalfOf", {}).get("value") if "actedOnBehalfOf" in row else None,
                    had_plan=row.get("hadPlan", {}).get("value") if "hadPlan" in row else None,
                )

        if grouped:
            event_values = " ".join(f"<{iri}>" for iri in grouped)
            affected_sparql = f"""PREFIX sempkm: <urn:sempkm:>
SELECT ?event ?affectedIRI
WHERE {{
  VALUES ?event {{ {event_values} }}
  GRAPH ?event {{
    ?event sempkm:affectedIRI ?affectedIRI .
  }}
}}"""
            affected_res = await self._client.query(affected_sparql)
            for row in affected_res.get("results", {}).get("bindings", []):
                ev_iri = row.get("event", {}).get("value", "")
                iri = row.get("affectedIRI", {}).get("value", "")
                if ev_iri in grouped and iri and iri not in grouped[ev_iri].affected_iris:
                    grouped[ev_iri].affected_iris.append(iri)

        return list(grouped.values())
