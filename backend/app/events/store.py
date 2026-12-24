"""Event store: immutable event graph creation and current state materialization.

Every write to SemPKM flows through EventStore.commit(), which atomically:
1. Creates an immutable event named graph with metadata + data triples
2. Materializes changes into the current state graph (inserts and deletes)

Both operations happen in a single RDF4J transaction -- if either fails,
the entire transaction rolls back (per research Pitfall 2).

All materialization SPARQL uses GRAPH <urn:sempkm:current> clauses to
scope changes to the current state graph (per research Pitfall 3).
"""

import asyncio
import logging
import threading
import weakref
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone

from rdflib import URIRef, Literal, BNode, Variable
from rdflib.namespace import RDF, XSD

from app.events.models import (
    EVENT_TYPE,
    EVENT_ACTIVITY_TYPE,
    EVENT_TIMESTAMP,
    EVENT_OPERATION,
    EVENT_AFFECTED,
    EVENT_DESCRIPTION,
    EVENT_PERFORMED_BY,
    EVENT_PERFORMED_BY_ROLE,
    EVENT_ACTED_ON_BEHALF_OF,
    EVENT_HAD_PLAN,
    EVENT_SEQUENCE,
    EVENT_IDEMPOTENCY_KEY,
    EVENT_PAYLOAD_HASH,
    EVENT_IDEMPOTENCY_PRINCIPAL,
    EVENT_COMMAND_RESULTS,
    BULK_EVENT_TYPE,
    EVENT_SUMMARY,
    EVENT_SOURCE,
    EVENT_OPERATION_COUNT,
    EVENT_AFFECTED_COUNT,
)
from app.rdf.iri import mint_event_iri
from app.rdf.namespaces import CURRENT_GRAPH_IRI, SEMPKM
from app.services import derived_values
from app.triplestore.client import TriplestoreClient

logger = logging.getLogger(__name__)

# Ground triples are batched into statements of at most this many triples so
# that a large migration produces a handful of round trips rather than one per
# triple, without building a single multi-megabyte SPARQL request.
MATERIALIZE_CHUNK_SIZE = 1000


ChangeCallback = Callable[[str, str, frozenset[str] | None], None]
_on_change: ChangeCallback | None = None


def on_change(callback: ChangeCallback | None) -> None:
    """Set what to call after a commit changed current data.

    It gets the event IRI, the timestamp and the subjects whose triples changed, or
    None for the subjects when a pattern was deleted that could match any.

    Process-wide, because stores are created all over the app. File sync commits
    from worker threads, so the callback must be thread-safe, and quick.
    """
    global _on_change
    _on_change = callback


def _notify_change(operations: list, event_iri: URIRef, timestamp: str) -> None:
    if _on_change is None or not any(
        op.materialize_inserts or op.materialize_deletes or op.materialize_delete_data
        for op in operations
    ):
        return
    subjects = {
        triple[0] for op in operations
        for triple in (*op.materialize_inserts, *op.materialize_deletes, *op.materialize_delete_data)
    }
    known = all(isinstance(s, URIRef) for s in subjects)
    try:
        _on_change(str(event_iri), timestamp, frozenset(map(str, subjects)) if known else None)
    except Exception:
        logger.warning("Change callback failed for %s", event_iri, exc_info=True)


class _SequenceCoordinator:
    """Process-local monotonic sequence counter guarded by asyncio.Lock.

    Shared across all EventStore instances targeting the same RDF4J
    repository, with per-event-loop asyncio.Lock + cross-thread Lock so
    concurrent coroutines on the main ASGI loop and worker-thread loops
    (such as WebDAV writes) never allocate duplicate sequence numbers.
    """

    def __init__(self) -> None:
        self.value: int = 0
        self.hydrated: bool = False
        self._loop_locks: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, asyncio.Lock
        ] = weakref.WeakKeyDictionary()
        self._thread_lock = threading.Lock()
        self._meta_lock = threading.Lock()

    def _get_loop_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        with self._meta_lock:
            lock = self._loop_locks.get(loop)
            if lock is None:
                lock = asyncio.Lock()
                self._loop_locks[loop] = lock
            return lock

    @asynccontextmanager
    async def acquire(self):
        loop_lock = self._get_loop_lock()
        await loop_lock.acquire()
        try:
            thread_acquired = self._thread_lock.acquire(blocking=False)
            if not thread_acquired:
                state_lock = threading.Lock()
                state = {"cancelled": False, "acquired": False}

                def _acquire_with_cancel() -> bool:
                    while True:
                        with state_lock:
                            if state["cancelled"]:
                                return False
                        if self._thread_lock.acquire(timeout=0.02):
                            with state_lock:
                                if state["cancelled"]:
                                    self._thread_lock.release()
                                    return False
                                state["acquired"] = True
                                return True

                try:
                    thread_acquired = await asyncio.to_thread(_acquire_with_cancel)
                except BaseException:
                    with state_lock:
                        state["cancelled"] = True
                        was_acquired = state["acquired"]
                    if was_acquired:
                        self._thread_lock.release()
                    raise
            try:
                yield
            finally:
                if thread_acquired:
                    self._thread_lock.release()
        finally:
            loop_lock.release()


_coordinators_lock = threading.Lock()
_sequence_coordinators: dict[tuple[str, str] | int, _SequenceCoordinator] = {}


def get_client_repo_key(client: object) -> tuple[str, str] | int:
    """Return a stable key identifying the target RDF4J repository."""
    base_url = getattr(client, "base_url", None)
    repo_id = getattr(client, "repository_id", None)
    if isinstance(base_url, str) and isinstance(repo_id, str):
        return (base_url, repo_id)
    return id(client)


def _get_sequence_coordinator(client: object) -> _SequenceCoordinator:
    key = get_client_repo_key(client)
    with _coordinators_lock:
        coord = _sequence_coordinators.get(key)
        if coord is None:
            coord = _SequenceCoordinator()
            _sequence_coordinators[key] = coord
        return coord


def reset_sequence_counters() -> None:
    """Reset process-local sequence coordinators (intended for unit tests)."""
    with _coordinators_lock:
        _sequence_coordinators.clear()


@dataclass
class Operation:
    """A single operation within an event commit.

    Represents one logical change (e.g., object.create, edge.create) with
    the triples to store in the event graph and the materialization actions
    to apply to the current state graph.

    There are two delete channels, and they exist for different shapes of
    change:

    ``materialize_deletes`` holds triple *patterns*, which may contain
    ``Variable`` terms (e.g. ``(subject, predicate, Variable("old_0"))`` to
    clear whatever value a property currently has). Each pattern becomes its
    own ``DELETE WHERE`` round trip, because RDF4J's transaction endpoint
    does not reliably accept semicolon-joined statements.

    ``materialize_delete_data`` holds fully-ground triples with no variables.
    Because they need no matching, they are batched into chunked
    ``DELETE DATA`` statements — a few round trips instead of one per triple.
    Bulk rewrites such as Mental Model migrations, which compute their exact
    delta up front, belong in this channel.
    """

    operation_type: str  # e.g. "object.create"
    affected_iris: list[str]  # IRIs changed by this operation
    description: str  # Human-readable description
    data_triples: list[tuple]  # (s, p, o) triples to add to event graph
    materialize_inserts: list[tuple] = field(
        default_factory=list
    )  # Triples to INSERT into current state
    materialize_deletes: list[tuple] = field(
        default_factory=list
    )  # Triple patterns to DELETE from current state
    materialize_delete_data: list[tuple] = field(
        default_factory=list
    )  # Fully-ground triples to DELETE, emitted as chunked DELETE DATA


@dataclass
class EventResult:
    """Result of a successful event commit."""

    event_iri: URIRef
    timestamp: str
    affected_iris: list[str]
    sequence: int | None = None


class EventStore:
    """Creates immutable event named graphs and materializes current state.

    Uses TriplestoreClient transaction methods to ensure atomicity between
    event graph creation and current state materialization.
    """

    def __init__(self, client: TriplestoreClient) -> None:
        self._client = client

    def get_current_sequence(self) -> int:
        """Return the current process-local sequence counter for this repository."""
        return _get_sequence_coordinator(self._client).value

    async def _hydrate_sequence_locked(self, coord: _SequenceCoordinator) -> int:
        sparql = """PREFIX sempkm: <urn:sempkm:>
SELECT (MAX(?seq) AS ?maxSeq)
WHERE {
  GRAPH ?event {
    ?event sempkm:sequence ?seq .
  }
  FILTER(STRSTARTS(STR(?event), "urn:sempkm:event:"))
}"""
        max_seq = 0
        try:
            result = await self._client.query(sparql)
            if isinstance(result, dict):
                bindings = result.get("results", {}).get("bindings", [])
                if bindings and isinstance(bindings[0], dict) and "maxSeq" in bindings[0]:
                    raw_val = bindings[0]["maxSeq"].get("value")
                    if raw_val is not None:
                        max_seq = int(raw_val)
        except Exception:
            logger.warning(
                "Failed to hydrate event sequence counter from RDF4J; keeping current=%d (hydrated=%s)",
                coord.value,
                coord.hydrated,
                exc_info=True,
            )
            return coord.value

        if max_seq > coord.value:
            coord.value = max_seq
        coord.hydrated = True
        logger.info("Hydrated event sequence counter at %d", coord.value)
        return coord.value

    async def hydrate_sequence(self) -> int:
        """Hydrate the process-local sequence counter from MAX(sempkm:sequence) in RDF4J.

        Safe to call on startup and idempotent across repeated invocations.
        """
        coord = _get_sequence_coordinator(self._client)
        async with coord.acquire():
            return await self._hydrate_sequence_locked(coord)

    async def commit(
        self,
        operations: list[Operation],
        performed_by: URIRef | None = None,
        performed_by_role: str | None = None,
        target_graph: str | None = None,
        sync_source: str | None = None,
        idempotency_key: str | None = None,
        payload_hash: str | None = None,
        idempotency_principal: str | None = None,
        command_results_json: str | None = None,
        acted_on_behalf_of: URIRef | str | None = None,
        had_plan: URIRef | str | None = None,
    ) -> EventResult:
        """Commit one or more operations as a single atomic event.

        Creates an immutable event named graph with metadata and data triples,
        then materializes all inserts/deletes into the current state graph
        (or a specified target graph for federation).
        Both happen in a single RDF4J transaction.

        Args:
            operations: List of Operation dataclasses to commit atomically.
            performed_by: Optional user IRI (e.g. urn:sempkm:user:{uuid}) to
                record as the actor in event metadata. System operations
                (model auto-install) omit this for graceful absence.
            performed_by_role: Optional role string (e.g. "owner", "member")
                to record alongside the actor for provenance queries.
            target_graph: Optional graph IRI to materialize into instead of
                CURRENT_GRAPH_IRI. Used for federation shared graphs
                (e.g. urn:sempkm:shared:{uuid}). Default None uses
                CURRENT_GRAPH_IRI for backward compatibility.
            sync_source: Optional remote instance URL to record as the
                origin of this event. Events with a syncSource are excluded
                from patch export to that source (loop prevention).
            idempotency_key: Optional client-supplied deduplication key.
            payload_hash: Optional canonical SHA-256 hex digest of the command payload.
            idempotency_principal: Optional principal IRI scoping the idempotency key.
            command_results_json: Optional serialized CommandResult list for cold-cache replay.

        Returns:
            EventResult with the event IRI, timestamp, affected IRIs, and sequence.

        Raises:
            Exception: On any failure, the transaction is rolled back.
        """
        event_iri = mint_event_iri()
        timestamp = datetime.now(timezone.utc).isoformat()

        # Collect all affected IRIs and operation types across operations
        all_affected_iris: list[str] = []
        all_operation_types: set[str] = set()
        for op in operations:
            all_affected_iris.extend(op.affected_iris)
            all_operation_types.add(op.operation_type)

        # Combined description
        descriptions = [op.description for op in operations]
        combined_description = "; ".join(descriptions)

        coord = _get_sequence_coordinator(self._client)
        async with coord.acquire():
            if not coord.hydrated:
                await self._hydrate_sequence_locked(coord)
            sequence = coord.value + 1
            txn_url = await self._client.begin_transaction()
            try:
                # Step 1: Build and write the event named graph
                event_triples: list[tuple] = []

                # Event metadata (dual-write sempkm:Event + prov:Activity)
                event_triples.append((event_iri, RDF.type, EVENT_TYPE))
                event_triples.append((event_iri, RDF.type, EVENT_ACTIVITY_TYPE))
                event_triples.append(
                    (event_iri, EVENT_TIMESTAMP, Literal(timestamp, datatype=XSD.dateTime))
                )
                event_triples.append(
                    (event_iri, EVENT_SEQUENCE, Literal(sequence, datatype=XSD.integer))
                )

                # Combined operation type string
                combined_ops = ",".join(sorted(all_operation_types))
                event_triples.append(
                    (event_iri, EVENT_OPERATION, Literal(combined_ops))
                )

                # All affected IRIs
                for iri in all_affected_iris:
                    event_triples.append(
                        (event_iri, EVENT_AFFECTED, URIRef(iri))
                    )

                # Description
                event_triples.append(
                    (event_iri, EVENT_DESCRIPTION, Literal(combined_description))
                )

                # User provenance (optional -- absent for system operations)
                if performed_by is not None:
                    event_triples.append(
                        (event_iri, EVENT_PERFORMED_BY, performed_by)
                    )

                # Role provenance (optional -- records actor's role at time of action)
                if performed_by_role is not None:
                    event_triples.append(
                        (event_iri, EVENT_PERFORMED_BY_ROLE, Literal(performed_by_role))
                    )

                # W3C PROV-O delegated-actor provenance (GH #115)
                if acted_on_behalf_of is not None:
                    delegator_term = (
                        acted_on_behalf_of
                        if isinstance(acted_on_behalf_of, URIRef)
                        else URIRef(str(acted_on_behalf_of))
                    )
                    agent_subj = performed_by if performed_by is not None else event_iri
                    event_triples.append(
                        (agent_subj, EVENT_ACTED_ON_BEHALF_OF, delegator_term)
                    )
                if had_plan is not None:
                    plan_term = (
                        had_plan
                        if isinstance(had_plan, URIRef)
                        else URIRef(str(had_plan))
                    )
                    event_triples.append(
                        (event_iri, EVENT_HAD_PLAN, plan_term)
                    )

                # Federation: sync source provenance (loop prevention)
                if sync_source is not None:
                    event_triples.append(
                        (event_iri, SEMPKM.syncSource, URIRef(sync_source))
                    )

                # Federation: record which graph this event targets
                if target_graph is not None:
                    event_triples.append(
                        (event_iri, SEMPKM.graphTarget, URIRef(target_graph))
                    )

                # Command idempotency metadata (GH #113)
                if idempotency_key is not None:
                    event_triples.append(
                        (event_iri, EVENT_IDEMPOTENCY_KEY, Literal(idempotency_key))
                    )
                if payload_hash is not None:
                    event_triples.append(
                        (event_iri, EVENT_PAYLOAD_HASH, Literal(payload_hash))
                    )
                if idempotency_principal is not None:
                    principal_term = (
                        URIRef(idempotency_principal)
                        if idempotency_principal.startswith(("urn:", "http://", "https://"))
                        else Literal(idempotency_principal)
                    )
                    event_triples.append(
                        (event_iri, EVENT_IDEMPOTENCY_PRINCIPAL, principal_term)
                    )
                if command_results_json is not None:
                    event_triples.append(
                        (event_iri, EVENT_COMMAND_RESULTS, Literal(command_results_json))
                    )

                # Data triples from all operations
                for op in operations:
                    event_triples.extend(op.data_triples)

                # Write event graph
                event_sparql = _build_insert_data_sparql(event_iri, event_triples)
                await self._client.transaction_update(txn_url, event_sparql)

                # Determine materialization graph (shared graph or default current)
                materialize_graph = (
                    URIRef(target_graph) if target_graph else CURRENT_GRAPH_IRI
                )

                # Step 2: Materialize deletes from state graph (before inserts)
                # Deletes must happen first so that Variable patterns like ?old_0
                # only match existing values, not values about to be inserted.
                # One transaction_update call per pattern — RDF4J transaction
                # endpoints don't reliably handle semicolon-joined multi-statements.
                for op in operations:
                    for triple_pattern in op.materialize_deletes:
                        delete_sparql = _build_delete_where_sparql(
                            materialize_graph, [triple_pattern]
                        )
                        await self._client.transaction_update(txn_url, delete_sparql)

                # Ground deletes need no matching, so they batch into chunked
                # DELETE DATA rather than one round trip apiece.
                all_delete_data: list[tuple] = []
                for op in operations:
                    all_delete_data.extend(op.materialize_delete_data)

                for chunk in _chunked(all_delete_data, MATERIALIZE_CHUNK_SIZE):
                    await self._client.transaction_update(
                        txn_url, _build_delete_data_sparql(materialize_graph, chunk)
                    )

                # Step 3: Materialize inserts into state graph
                all_inserts: list[tuple] = []
                for op in operations:
                    all_inserts.extend(op.materialize_inserts)

                for chunk in _chunked(all_inserts, MATERIALIZE_CHUNK_SIZE):
                    insert_sparql = _build_insert_data_sparql(materialize_graph, chunk)
                    await self._client.transaction_update(txn_url, insert_sparql)

                await self._update_derived(txn_url, materialize_graph, operations, event_iri)

                # Commit the transaction (event + materialization are atomic)
                await self._client.commit_transaction(txn_url)
                coord.value = sequence

            except Exception:
                # Rollback on any error
                try:
                    await self._client.rollback_transaction(txn_url)
                except Exception:
                    pass  # Best-effort rollback; original error propagates
                raise

        if target_graph in (None, str(CURRENT_GRAPH_IRI)):
            _notify_change(operations, event_iri, timestamp)
        return EventResult(
            event_iri=event_iri,
            timestamp=timestamp,
            affected_iris=all_affected_iris,
            sequence=sequence,
        )

    async def _update_derived(
        self, txn_url: str, graph: URIRef, operations: list[Operation],
        event_iri: URIRef | None = None,
    ) -> None:
        """Recompute model-declared derived properties inside the open transaction.

        New values are also written to the event graph when *event_iri* is given, so
        that undoing the event removes them.
        """
        specs = await derived_values.active()
        if not specs:
            return
        removed, added = await derived_values.changes(
            lambda q: self._client.transaction_query(txn_url, q), str(graph), specs,
            (t for op in operations for t in (
                *op.materialize_inserts, *op.materialize_deletes, *op.materialize_delete_data)),
        )
        for subject, predicate in removed:
            await self._client.transaction_update(txn_url, _build_delete_where_sparql(
                graph, [(subject, predicate, Variable("old"))]))
        for chunk in _chunked(added, MATERIALIZE_CHUNK_SIZE):
            await self._client.transaction_update(txn_url, _build_insert_data_sparql(graph, chunk))
            if event_iri is not None:
                await self._client.transaction_update(
                    txn_url, _build_insert_data_sparql(event_iri, chunk))

    async def commit_bulk(
        self,
        operations: list[Operation],
        performed_by: URIRef | None = None,
        summary: str = "",
        source: str = "",
        acted_on_behalf_of: URIRef | str | None = None,
        had_plan: URIRef | str | None = None,
    ) -> EventResult:
        """Commit a batch of operations with compact summary metadata.

        Unlike commit(), which records per-operation metadata (N*5 triples),
        commit_bulk() records ~10 summary-level triples: event type, timestamp,
        actor, summary text, source identifier, operation count, and affected
        count. Data triples still materialize identically to single commit.

        Args:
            operations: List of Operation dataclasses to commit atomically.
            performed_by: Optional user/app IRI for provenance.
            summary: Human-readable summary of the batch.
            source: Identifier of the source (e.g. app ID).

        Returns:
            EventResult with the event IRI, timestamp, affected IRIs, and sequence.

        Raises:
            ValueError: If len(operations) > 1000.
            Exception: On any failure, the transaction is rolled back.
        """
        if len(operations) > 1000:
            raise ValueError(
                f"Bulk batch size {len(operations)} exceeds limit of 1000"
            )

        bulk_logger = logging.getLogger("app.events.store")

        event_iri = mint_event_iri()
        timestamp = datetime.now(timezone.utc).isoformat()

        # Collect affected IRIs (deduplicated for count, full list for result)
        all_affected_iris: list[str] = []
        unique_affected: set[str] = set()
        for op in operations:
            all_affected_iris.extend(op.affected_iris)
            unique_affected.update(op.affected_iris)

        coord = _get_sequence_coordinator(self._client)
        async with coord.acquire():
            if not coord.hydrated:
                await self._hydrate_sequence_locked(coord)
            sequence = coord.value + 1
            txn_url = await self._client.begin_transaction()
            try:
                # -- Build summary-only event metadata --
                event_triples: list[tuple] = [
                    (event_iri, RDF.type, BULK_EVENT_TYPE),
                    (event_iri, RDF.type, EVENT_ACTIVITY_TYPE),
                    (event_iri, EVENT_TIMESTAMP, Literal(timestamp, datatype=XSD.dateTime)),
                    (event_iri, EVENT_SEQUENCE, Literal(sequence, datatype=XSD.integer)),
                    (event_iri, EVENT_SUMMARY, Literal(summary)),
                    (event_iri, EVENT_SOURCE, Literal(source)),
                    (event_iri, EVENT_OPERATION_COUNT, Literal(len(operations), datatype=XSD.integer)),
                    (event_iri, EVENT_AFFECTED_COUNT, Literal(len(unique_affected), datatype=XSD.integer)),
                ]
                if performed_by is not None:
                    event_triples.append((event_iri, EVENT_PERFORMED_BY, performed_by))
                if acted_on_behalf_of is not None:
                    delegator_term = (
                        acted_on_behalf_of
                        if isinstance(acted_on_behalf_of, URIRef)
                        else URIRef(str(acted_on_behalf_of))
                    )
                    agent_subj = performed_by if performed_by is not None else event_iri
                    event_triples.append((agent_subj, EVENT_ACTED_ON_BEHALF_OF, delegator_term))
                if had_plan is not None:
                    plan_term = (
                        had_plan
                        if isinstance(had_plan, URIRef)
                        else URIRef(str(had_plan))
                    )
                    event_triples.append((event_iri, EVENT_HAD_PLAN, plan_term))

                # Write event metadata graph (no per-operation data triples in metadata)
                event_sparql = _build_insert_data_sparql(event_iri, event_triples)
                await self._client.transaction_update(txn_url, event_sparql)

                # -- Materialize data identically to single commit --
                # Deletes first (same ordering rationale as commit())
                for op in operations:
                    for triple_pattern in op.materialize_deletes:
                        delete_sparql = _build_delete_where_sparql(
                            CURRENT_GRAPH_IRI, [triple_pattern]
                        )
                        await self._client.transaction_update(txn_url, delete_sparql)

                all_delete_data: list[tuple] = []
                for op in operations:
                    all_delete_data.extend(op.materialize_delete_data)

                for chunk in _chunked(all_delete_data, MATERIALIZE_CHUNK_SIZE):
                    await self._client.transaction_update(
                        txn_url, _build_delete_data_sparql(CURRENT_GRAPH_IRI, chunk)
                    )

                # Then inserts
                all_inserts: list[tuple] = []
                for op in operations:
                    all_inserts.extend(op.materialize_inserts)

                for chunk in _chunked(all_inserts, MATERIALIZE_CHUNK_SIZE):
                    insert_sparql = _build_insert_data_sparql(CURRENT_GRAPH_IRI, chunk)
                    await self._client.transaction_update(txn_url, insert_sparql)

                await self._update_derived(txn_url, CURRENT_GRAPH_IRI, operations)

                await self._client.commit_transaction(txn_url)
                coord.value = sequence

                bulk_logger.info(
                    "Bulk commit %s: seq=%d, %d operations, %d affected IRIs, source=%s",
                    event_iri, sequence, len(operations), len(unique_affected), source,
                )

            except Exception:
                try:
                    await self._client.rollback_transaction(txn_url)
                except Exception:
                    pass
                raise

        _notify_change(operations, event_iri, timestamp)
        return EventResult(
            event_iri=event_iri,
            timestamp=timestamp,
            affected_iris=all_affected_iris,
            sequence=sequence,
        )


def _serialize_rdf_term(term) -> str:
    """Serialize an rdflib term to its SPARQL representation.

    Handles URIRef (wrapped in <>), Literal (with datatype/language),
    BNode, and Variable (SPARQL ?var).

    Args:
        term: An rdflib URIRef, Literal, BNode, or Variable.

    Returns:
        SPARQL-safe string representation.
    """
    if isinstance(term, Variable):
        return f"?{term}"
    elif isinstance(term, URIRef):
        return f"<{term}>"
    elif isinstance(term, Literal):
        # Escape special characters in the literal value
        escaped = (
            str(term)
            .replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\n", "\\n")
            .replace("\r", "\\r")
            .replace("\t", "\\t")
        )
        if term.language:
            return f'"{escaped}"@{term.language}'
        elif term.datatype:
            return f'"{escaped}"^^<{term.datatype}>'
        else:
            return f'"{escaped}"'
    elif isinstance(term, BNode):
        return f"_:{term}"
    else:
        raise ValueError(f"Unsupported RDF term type: {type(term)}")


def _build_insert_data_sparql(
    graph_iri: URIRef, triples: list[tuple]
) -> str:
    """Build SPARQL INSERT DATA with GRAPH clause.

    Args:
        graph_iri: The named graph to insert into.
        triples: List of (s, p, o) tuples to insert.

    Returns:
        SPARQL INSERT DATA string.
    """
    triple_lines = []
    for s, p, o in triples:
        triple_lines.append(
            f"    {_serialize_rdf_term(s)} {_serialize_rdf_term(p)} {_serialize_rdf_term(o)} ."
        )
    triples_str = "\n".join(triple_lines)

    return f"""INSERT DATA {{
  GRAPH <{graph_iri}> {{
{triples_str}
  }}
}}"""


def _build_delete_data_sparql(
    graph_iri: URIRef, triples: list[tuple]
) -> str:
    """Build SPARQL DELETE DATA for removing fully-ground triples.

    Unlike :func:`_build_delete_where_sparql`, this emits a single statement
    covering every triple, which is only valid because ``DELETE DATA``
    requires ground terms — no variables and no blank nodes.

    Args:
        graph_iri: The named graph to delete from.
        triples: List of ground (s, p, o) tuples.

    Returns:
        SPARQL DELETE DATA string.

    Raises:
        ValueError: If any term is a Variable or BNode.
    """
    triple_lines = []
    for s, p, o in triples:
        for term in (s, p, o):
            if isinstance(term, (Variable, BNode)):
                raise ValueError(
                    "materialize_delete_data requires ground triples; "
                    f"got {type(term).__name__} in ({s}, {p}, {o}). "
                    "Use materialize_deletes for patterns with variables."
                )
        triple_lines.append(
            f"    {_serialize_rdf_term(s)} {_serialize_rdf_term(p)} {_serialize_rdf_term(o)} ."
        )
    triples_str = "\n".join(triple_lines)

    return f"""DELETE DATA {{
  GRAPH <{graph_iri}> {{
{triples_str}
  }}
}}"""


def _chunked(items: list, size: int):
    """Yield successive size-length chunks of items."""
    for start in range(0, len(items), size):
        yield items[start : start + size]


def _build_delete_where_sparql(
    graph_iri: URIRef, triple_patterns: list[tuple]
) -> str:
    """Build SPARQL DELETE WHERE for removing triples from a named graph.

    Generates one DELETE WHERE statement per pattern, joined by ';'.
    Each pattern is matched and deleted independently — this avoids the
    SPARQL JOIN behaviour where all patterns must simultaneously bind
    (which would silently skip deletes when any predicate is missing).

    Args:
        graph_iri: The named graph to delete from.
        triple_patterns: List of (s, p, o) triple patterns.

    Returns:
        SPARQL UPDATE string (semicolon-separated DELETE WHERE statements).
    """
    statements = []
    for s, p, o in triple_patterns:
        triple = f"    {_serialize_rdf_term(s)} {_serialize_rdf_term(p)} {_serialize_rdf_term(o)} ."
        statements.append(f"DELETE WHERE {{\n  GRAPH <{graph_iri}> {{\n{triple}\n  }}\n}}")
    return " ;\n".join(statements)


def _build_delete_insert_sparql(
    graph_iri: URIRef,
    deletes: list[tuple],
    inserts: list[tuple],
) -> str:
    """Build SPARQL DELETE/INSERT/WHERE for patch operations.

    Constructs a SPARQL UPDATE that deletes specified patterns and inserts
    new triples within the same operation, scoped to the given named graph.

    Args:
        graph_iri: The named graph to operate on.
        deletes: Triple patterns to delete (may include variables as strings).
        inserts: Triples to insert.

    Returns:
        SPARQL DELETE/INSERT/WHERE string.
    """
    delete_lines = []
    for s, p, o in deletes:
        delete_lines.append(
            f"    {_serialize_rdf_term(s)} {_serialize_rdf_term(p)} {_serialize_rdf_term(o)} ."
        )

    insert_lines = []
    for s, p, o in inserts:
        insert_lines.append(
            f"    {_serialize_rdf_term(s)} {_serialize_rdf_term(p)} {_serialize_rdf_term(o)} ."
        )

    delete_str = "\n".join(delete_lines)
    insert_str = "\n".join(insert_lines)

    return f"""DELETE {{
  GRAPH <{graph_iri}> {{
{delete_str}
  }}
}}
INSERT {{
  GRAPH <{graph_iri}> {{
{insert_str}
  }}
}}
WHERE {{
  GRAPH <{graph_iri}> {{
{delete_str}
  }}
}}"""
