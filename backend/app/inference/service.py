"""OWL 2 RL inference service for SemPKM.

Orchestrates inference runs: loads data and ontology graphs, runs owlrl
forward-chaining closure expansion, diffs to extract new inferred triples,
classifies by entailment type, filters by enabled types, stores results
in urn:sempkm:inferred, and tracks per-triple state in SQLite.

Each run recomputes everything, so results are never left over from old data,
and stores only the difference. The computing happens in the RDF worker process.
Runs start in the background after every change and on demand from the panel.
Background runs rework only what the change touches (app.inference.incremental).
"""

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from rdflib import Literal, URIRef
from rdflib.util import from_n3
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.events.store import EventStore, Operation
from app.inference import incremental
from app.inference.compute import run_infer, run_rules_after
from app.inference.entailments import (
    ENTAILMENT_TYPES,
    MANIFEST_KEY_TO_TYPE,
    filter_by_enabled,
)
from app.inference.models import InferenceTripleState, compute_triple_hash
from app.inference.sparql_rl import (
    DEFAULT_MAX_ITERATIONS,
    _clear_graph_silent,
    run_sparql_rl_fixpoint,
)
from app.rdf.worker import RdfWorker, TurtleDocs, parse_turtle, run_in
from app.triplestore.client import TriplestoreClient
from app.rdf.namespaces import CURRENT_GRAPH, INFERRED_GRAPH, MODELS_GRAPH
INFERRED_GRAPH_IRI = INFERRED_GRAPH

logger = logging.getLogger(__name__)

# Named graph for inferred triples

# Model registry graph
SEMPKM_NS = "urn:sempkm:"

VALID_ENGINES = ("owlrl", "sparql-rl")

UPDATE_CHUNK_SIZE = 500

# A manual run and a background run must not store their results at the same time.
_run_lock = asyncio.Lock()

# Names the state the incremental engine and urn:sempkm:inferred share. None when they
# may differ, which makes the next background run start from all data.
_engine_token: str | None = None
MAX_CHANGED_SUBJECTS = 500


def _object_text(term) -> str:
    """How an object is kept in the state table: an IRI as is, a literal in N3."""
    return term.n3() if isinstance(term, Literal) else str(term)


def _object_term(text: str) -> URIRef | Literal:
    """The reverse of :func:`_object_text`. No IRI starts with a quote."""
    return from_n3(text) if text.startswith('"') else URIRef(text)


def _hash(triple: tuple) -> str:
    s, p, o = triple
    return compute_triple_hash(str(s), str(p), _object_text(o))


def _normalize_enabled_types(entailment_config: dict[str, bool]) -> set[str]:
    """Build normalized enabled entailment type set from config dict."""
    enabled = {etype for etype, is_on in entailment_config.items() if is_on}
    if "shacl_rules" in enabled:
        enabled.discard("shacl_rules")
        enabled.add("sh:rule")
    for manifest_key, label in MANIFEST_KEY_TO_TYPE.items():
        if manifest_key in enabled:
            enabled.discard(manifest_key)
            enabled.add(label)
    return enabled


def _new_row(triple: tuple, etype: str, now: str) -> InferenceTripleState:
    s, p, o = triple
    return InferenceTripleState(
        triple_hash=_hash(triple), status="active", subject_iri=str(s), predicate_iri=str(p),
        object_iri=_object_text(o), entailment_type=etype, inferred_at=now,
    )


def _data_updates(verb: str, triples: set[tuple]) -> list[str]:
    """``INSERT DATA`` or ``DELETE DATA`` operations on urn:sempkm:inferred."""
    lines = sorted(f"<{s}> <{p}> {o.n3()} ." for s, p, o in triples)
    return [
        f"{verb} DATA {{ GRAPH <{INFERRED_GRAPH_IRI}> {{\n"
        + "\n".join(lines[i:i + UPDATE_CHUNK_SIZE]) + "\n} }"
        for i in range(0, len(lines), UPDATE_CHUNK_SIZE)
    ]


@dataclass
class InferenceResult:
    """Result of an inference run."""

    total_inferred: int = 0
    by_entailment_type: dict[str, int] = field(default_factory=dict)
    new_count: int = 0
    added: int = 0
    removed: int = 0
    preserved_dismissed: int = 0
    preserved_promoted: int = 0
    run_timestamp: str = ""
    engine: str = "owlrl"
    duration_ms: float = 0.0
    iterations: int = 0
    hit_max_iterations: bool = False
    step_telemetry: list[dict] = field(default_factory=list)


class InferenceService:
    """Orchestrates OWL 2 RL inference runs and triple management.

    Each run recomputes all inferred triples and applies the difference to
    urn:sempkm:inferred in one update. Per-triple dismiss/promote
    state is preserved across runs via SQLite.
    """

    def __init__(
        self,
        client: TriplestoreClient,
        db_session: AsyncSession,
        event_store: EventStore,
        worker: RdfWorker | None = None,
    ) -> None:
        self._client = client
        self._db = db_session
        self._event_store = event_store
        self._worker = worker

    async def run_inference(
        self,
        entailment_config: dict[str, bool],
        engine: str = "owlrl",
        max_iterations: int = DEFAULT_MAX_ITERATIONS,
        log_event: bool = True,
    ) -> InferenceResult:
        """Run a full inference cycle using the selected engine.

        Supports:
        - ``"owlrl"`` (default): loads current data + ontologies into rdflib and
          runs owlrl forward-chaining DeductiveClosure expansion.
        - ``"sparql-rl"`` (experimental): compiles OWL 2 RL ontology axioms into
          iterative fixpoint SPARQL 1.1 rules executed directly against RDF4J.

        Both engines support SHACL-AF ``sh:rule`` execution and preserve SQLite
        ``InferenceTripleState`` dismiss/promote status across runs.

        Args:
            entailment_config: Dict mapping entailment type labels to
                enabled/disabled booleans.
            engine: Inference engine identifier (``"owlrl"`` or ``"sparql-rl"``).
            max_iterations: Maximum fixpoint iterations when ``engine="sparql-rl"``.
            log_event: Record the run in the event log. Background runs do not,
                or every save would add an entry.

        Returns:
            InferenceResult with counts, engine metadata, and telemetry.
        """
        if engine not in VALID_ENGINES:
            raise ValueError(
                f"Unsupported inference engine: {engine!r}. Must be one of {VALID_ENGINES}"
            )
        if max_iterations < 1:
            raise ValueError(f"max_iterations must be >= 1, got {max_iterations}")

        global _engine_token
        async with _run_lock:
            _engine_token = None
            return await self._run(entailment_config, engine, max_iterations, log_event)

    async def refresh(
        self, entailment_config: dict[str, bool], subjects: frozenset[str] | None
    ) -> InferenceResult:
        """Bring stored results in line after a change to the triples of *subjects*.

        With None, or when the engine cannot follow the change, starts from all data.
        The outcome is the same as a full run. Commits the database session.
        """
        global _engine_token
        async with _run_lock:
            token, _engine_token = _engine_token, None
            new_token = uuid.uuid4().hex
            now = datetime.now(timezone.utc).isoformat()
            enabled = _normalize_enabled_types(entailment_config)
            result = InferenceResult(run_timestamp=now, engine="incremental")

            changed = None
            if token and subjects is not None and len(subjects) <= MAX_CHANGED_SUBJECTS:
                values = " ".join(f"<{s}>" for s in subjects)
                data = [await self._client.construct(
                    f"CONSTRUCT {{ ?s ?p ?o }} FROM <{CURRENT_GRAPH}> "
                    f"WHERE {{ VALUES ?s {{ {values} }} ?s ?p ?o }}"
                )]
                changed = await run_in(
                    self._worker, incremental.update, token, new_token, subjects, data, enabled)
            if changed is not None:
                await self._store_changes(*changed, now, result)
            else:
                found = await run_in(
                    self._worker, incremental.load, new_token, await self._load_current_data(),
                    await self._load_ontology_graphs(), await self._load_rules_graphs(), enabled)
                if found is None:
                    result = await self._run(entailment_config, "owlrl", DEFAULT_MAX_ITERATIONS, False)
                    new_token = None
                else:
                    await self._store(found, now, result)
            await self._db.commit()
            _engine_token = new_token
            return result

    async def _store_changes(
        self, new: list[tuple[tuple, str]], gone: list[tuple], now: str, result: InferenceResult
    ) -> None:
        """Store only the given differences, keeping dismissed and promoted triples out."""
        hashes = {_hash(t): t for t in [*(t for t, _ in new), *gone]}
        rows: dict[str, InferenceTripleState] = {}
        keys = list(hashes)
        for i in range(0, len(keys), UPDATE_CHUNK_SIZE):
            found = await self._db.execute(select(InferenceTripleState).where(
                InferenceTripleState.triple_hash.in_(keys[i:i + UPDATE_CHUNK_SIZE])))
            rows |= {row.triple_hash: row for row in found.scalars()}
        added = set()
        for triple, etype in new:
            row = rows.get(_hash(triple))
            if row is None:
                self._db.add(_new_row(triple, etype, now))
                result.new_count += 1
            elif row.status != "active":
                continue
            else:
                row.entailment_type = etype
            added.add(triple)
        for triple in gone:
            row = rows.get(_hash(triple))
            if row is not None and row.status == "active":
                await self._db.delete(row)
        updates = _data_updates("DELETE", set(gone)) + _data_updates("INSERT", added)
        if updates:
            await self._client.update(" ;\n".join(updates))
        result.added, result.removed = len(added), len(gone)

    async def _run(
        self, entailment_config: dict[str, bool], engine: str, max_iterations: int, log_event: bool
    ) -> InferenceResult:
        t_start = time.perf_counter()
        run_timestamp = datetime.now(timezone.utc).isoformat()
        result = InferenceResult(run_timestamp=run_timestamp, engine=engine)
        enabled_types = _normalize_enabled_types(entailment_config)

        ontology = await self._load_ontology_graphs()
        if not any(doc.strip() for doc in ontology):
            logger.warning("No ontology graphs loaded; inference will produce no results")
            filtered = []
        elif engine == "sparql-rl":
            filtered, sparql_res = await self._run_sparql_rl_engine(
                ontology=ontology,
                enabled_types=enabled_types,
                max_iterations=max_iterations,
                target_graph=INFERRED_GRAPH_IRI,
            )
            result.iterations = sparql_res.iterations
            result.hit_max_iterations = sparql_res.hit_max_iterations
            result.step_telemetry = [s.to_dict() for s in sparql_res.step_telemetry]
        else:
            filtered = await self._run_owlrl(ontology, enabled_types)

        await self._store(filtered, run_timestamp, result)

        # Populate result counts & duration
        result.total_inferred = len(filtered)
        type_counts: dict[str, int] = {}
        for _, etype in filtered:
            type_counts[etype] = type_counts.get(etype, 0) + 1
        result.by_entailment_type = type_counts
        result.duration_ms = round((time.perf_counter() - t_start) * 1000.0, 2)

        if log_event:
            await self._log_inference_event(result)

        logger.info(
            "Inference run complete (%s, %.2fms): %d total inferred, %d new, %d dismissed preserved, %d promoted preserved",
            engine,
            result.duration_ms,
            result.total_inferred,
            result.new_count,
            result.preserved_dismissed,
            result.preserved_promoted,
        )

        return result

    async def _run_owlrl(self, ontology: TurtleDocs, enabled_types: set[str]):
        """OWL closure plus the models' rules, computed in the worker process."""
        data = await self._load_current_data()
        rules = await self._load_rules_graphs() if "sh:rule" in enabled_types else []
        return await run_in(self._worker, run_infer, data, ontology, rules, enabled_types)

    async def _run_sparql_rl_engine(
        self,
        ontology: TurtleDocs,
        enabled_types: set[str],
        max_iterations: int,
        target_graph: str,
    ):
        """Execute SPARQL-RL fixpoint directly against RDF4J plus optional sh:rule."""
        sparql_res = await run_sparql_rl_fixpoint(
            self._client,
            parse_turtle(ontology),
            enabled_types=enabled_types,
            source_graph=CURRENT_GRAPH,
            target_graph=target_graph,
            max_iterations=max_iterations,
            clear_target=True,
        )
        found: list[tuple[tuple, str]] = list(sparql_res.triples)

        if "sh:rule" in enabled_types:
            rules = await self._load_rules_graphs()
            data = await self._load_current_data()
            from_rules = await run_in(
                self._worker, run_rules_after, data, ontology, rules, {t for t, _ in found}
            )
            found.extend((t, "sh:rule") for t in from_rules)

        return filter_by_enabled(found, enabled_types), sparql_res

    async def benchmark_engines(
        self,
        entailment_config: dict[str, bool],
        max_iterations: int = DEFAULT_MAX_ITERATIONS,
    ) -> dict:
        """Dry-run comparison of owlrl vs sparql-rl parity and latency.

        Executes both engines without modifying urn:sempkm:inferred,
        inference_triple_state, or the EventStore. For SPARQL-RL, uses an
        ephemeral named graph in RDF4J that is always cleared in a finally block.
        """
        if max_iterations < 1:
            raise ValueError(f"max_iterations must be >= 1, got {max_iterations}")

        enabled_types = _normalize_enabled_types(entailment_config)
        timestamp = datetime.now(timezone.utc).isoformat()

        ontology = await self._load_ontology_graphs()

        if not any(doc.strip() for doc in ontology):
            return {
                "dry_run": True,
                "timestamp": timestamp,
                "entailment_config": dict(entailment_config),
                "owlrl": {
                    "duration_ms": 0.0,
                    "total_triples": 0,
                    "by_entailment_type": {},
                },
                "sparql_rl": {
                    "duration_ms": 0.0,
                    "total_triples": 0,
                    "by_entailment_type": {},
                    "iterations": 0,
                    "converged": True,
                    "hit_max_iterations": False,
                    "rules_compiled": 0,
                    "step_telemetry": [],
                },
                "parity": {
                    "exact_match": True,
                    "overlap_count": 0,
                    "owlrl_only_count": 0,
                    "sparql_rl_only_count": 0,
                    "jaccard_similarity": 1.0,
                    "owlrl_only_sample": [],
                    "sparql_rl_only_sample": [],
                },
            }

        # 1. Benchmark owlrl
        t_owl = time.perf_counter()
        owlrl_filtered = await self._run_owlrl(ontology, enabled_types)
        owlrl_ms = round((time.perf_counter() - t_owl) * 1000.0, 2)

        owlrl_by_type: dict[str, int] = {}
        for _, etype in owlrl_filtered:
            owlrl_by_type[etype] = owlrl_by_type.get(etype, 0) + 1

        # 2. Benchmark sparql-rl in ephemeral graph
        tmp_graph = f"urn:sempkm:inferred:benchmark:{uuid.uuid4().hex}"
        t_sparql = time.perf_counter()
        sparql_filtered: list[tuple[tuple, str]] = []
        try:
            sparql_filtered, sparql_res = await self._run_sparql_rl_engine(
                ontology=ontology,
                enabled_types=enabled_types,
                max_iterations=max_iterations,
                target_graph=tmp_graph,
            )
        finally:
            await _clear_graph_silent(self._client, tmp_graph)

        sparql_ms = round((time.perf_counter() - t_sparql) * 1000.0, 2)
        sparql_by_type: dict[str, int] = {}
        for _, etype in sparql_filtered:
            sparql_by_type[etype] = sparql_by_type.get(etype, 0) + 1

        # 3. Compute parity
        owlrl_map = {t: et for t, et in owlrl_filtered}
        sparql_map = {t: et for t, et in sparql_filtered}
        owlrl_set = set(owlrl_map.keys())
        sparql_set = set(sparql_map.keys())

        overlap = owlrl_set & sparql_set
        owlrl_only = sorted(
            owlrl_set - sparql_set, key=lambda x: (str(x[0]), str(x[1]), str(x[2]))
        )
        sparql_only = sorted(
            sparql_set - owlrl_set, key=lambda x: (str(x[0]), str(x[1]), str(x[2]))
        )
        union_count = len(owlrl_set | sparql_set)
        jaccard = round(len(overlap) / union_count, 4) if union_count > 0 else 1.0

        def _fmt_sample(items: list[tuple], mapping: dict[tuple, str]) -> list[dict]:
            return [
                {
                    "subject": str(t[0]),
                    "predicate": str(t[1]),
                    "object": str(t[2]),
                    "entailment_type": mapping.get(t, ""),
                }
                for t in items[:10]
            ]

        return {
            "dry_run": True,
            "timestamp": timestamp,
            "entailment_config": dict(entailment_config),
            "owlrl": {
                "duration_ms": owlrl_ms,
                "total_triples": len(owlrl_set),
                "by_entailment_type": owlrl_by_type,
            },
            "sparql_rl": {
                "duration_ms": sparql_ms,
                "total_triples": len(sparql_set),
                "by_entailment_type": sparql_by_type,
                "iterations": sparql_res.iterations,
                "converged": sparql_res.converged,
                "hit_max_iterations": sparql_res.hit_max_iterations,
                "rules_compiled": sparql_res.rules_compiled,
                "step_telemetry": [s.to_dict() for s in sparql_res.step_telemetry],
            },
            "parity": {
                "exact_match": len(owlrl_only) == 0 and len(sparql_only) == 0,
                "overlap_count": len(overlap),
                "owlrl_only_count": len(owlrl_only),
                "sparql_rl_only_count": len(sparql_only),
                "jaccard_similarity": jaccard,
                "owlrl_only_sample": _fmt_sample(owlrl_only, owlrl_map),
                "sparql_rl_only_sample": _fmt_sample(sparql_only, sparql_map),
            },
        }

    async def get_inferred_triples(
        self, filters: dict | None = None
    ) -> list[dict]:
        """Query urn:sempkm:inferred and join with inference_triple_state.

        Args:
            filters: Optional dict with keys: entailment_type, status,
                object_type, date_from, date_to.

        Returns:
            List of dicts with subject, predicate, object, entailment_type,
            status, inferred_at, triple_hash.
        """
        stmt = select(InferenceTripleState).where(
            InferenceTripleState.status != "promoted"
        )

        if filters:
            if "entailment_type" in filters and filters["entailment_type"]:
                stmt = stmt.where(
                    InferenceTripleState.entailment_type == filters["entailment_type"]
                )
            if "status" in filters and filters["status"]:
                stmt = stmt.where(
                    InferenceTripleState.status == filters["status"]
                )
            if "object_type" in filters and filters["object_type"]:
                type_slug = filters["object_type"]
                stmt = stmt.where(
                    (InferenceTripleState.subject_iri.contains(type_slug))
                    | (InferenceTripleState.object_iri.contains(type_slug))
                )
            if "date_from" in filters and filters["date_from"]:
                stmt = stmt.where(
                    InferenceTripleState.inferred_at >= filters["date_from"]
                )
            if "date_to" in filters and filters["date_to"]:
                # Include the full end day
                stmt = stmt.where(
                    InferenceTripleState.inferred_at <= filters["date_to"] + "T23:59:59"
                )

        stmt = stmt.order_by(InferenceTripleState.inferred_at.desc())

        db_result = await self._db.execute(stmt)
        rows = db_result.scalars().all()

        return [
            {
                "triple_hash": row.triple_hash,
                "subject": row.subject_iri,
                "predicate": row.predicate_iri,
                "object": row.object_iri,
                "entailment_type": row.entailment_type,
                "status": row.status,
                "inferred_at": row.inferred_at,
                "source_model_id": row.source_model_id,
            }
            for row in rows
        ]

    async def dismiss_triple(self, triple_hash: str) -> dict | None:
        """Dismiss an inferred triple.

        Sets status='dismissed' in inference_triple_state and removes
        the triple from urn:sempkm:inferred graph.

        Args:
            triple_hash: The SHA-256 hash identifying the triple.

        Returns:
            Updated triple dict, or None if not found.
        """
        result = await self._db.execute(
            select(InferenceTripleState).where(
                InferenceTripleState.triple_hash == triple_hash
            )
        )
        row = result.scalar_one_or_none()
        if row is None:
            return None

        now = datetime.now(timezone.utc).isoformat()
        row.status = "dismissed"
        row.dismissed_at = now

        # Remove from inferred graph
        await self._remove_triple_from_inferred(
            row.subject_iri, row.predicate_iri, row.object_iri
        )

        return {
            "triple_hash": row.triple_hash,
            "subject": row.subject_iri,
            "predicate": row.predicate_iri,
            "object": row.object_iri,
            "entailment_type": row.entailment_type,
            "status": row.status,
            "inferred_at": row.inferred_at,
        }

    async def promote_triple(self, triple_hash: str) -> dict | None:
        """Promote an inferred triple to user data.

        Copies the triple to urn:sempkm:current via EventStore.commit(),
        sets status='promoted' in inference_triple_state, and removes
        from urn:sempkm:inferred.

        Args:
            triple_hash: The SHA-256 hash identifying the triple.

        Returns:
            Updated triple dict, or None if not found.
        """
        result = await self._db.execute(
            select(InferenceTripleState).where(
                InferenceTripleState.triple_hash == triple_hash
            )
        )
        row = result.scalar_one_or_none()
        if row is None:
            return None

        now = datetime.now(timezone.utc).isoformat()

        # Copy to urn:sempkm:current via EventStore
        s = URIRef(row.subject_iri)
        p = URIRef(row.predicate_iri)
        o = _object_term(row.object_iri)

        operation = Operation(
            operation_type="inference.promote",
            affected_iris=[str(t) for t in (s, o) if isinstance(t, URIRef)],
            description=f"Promoted inferred triple: {row.subject_iri} {row.predicate_iri} {row.object_iri}",
            data_triples=[(s, p, o)],
            materialize_inserts=[(s, p, o)],
            materialize_deletes=[],
        )
        await self._event_store.commit([operation])

        # Update state
        row.status = "promoted"
        row.promoted_at = now

        # Remove from inferred graph
        await self._remove_triple_from_inferred(
            row.subject_iri, row.predicate_iri, row.object_iri
        )

        return {
            "triple_hash": row.triple_hash,
            "subject": row.subject_iri,
            "predicate": row.predicate_iri,
            "object": row.object_iri,
            "entailment_type": row.entailment_type,
            "status": row.status,
            "inferred_at": row.inferred_at,
        }

    async def _load_current_data(self) -> TurtleDocs:
        """Fetch urn:sempkm:current as Turtle."""
        return [
            await self._client.construct(
                f"CONSTRUCT {{ ?s ?p ?o }} FROM <{CURRENT_GRAPH}> WHERE {{ ?s ?p ?o }}"
            )
        ]

    async def _load_ontology_graphs(self) -> TurtleDocs:
        """Fetch the ontologies of all installed models as Turtle."""
        return await self._load_model_graphs("ontology")

    async def _load_rules_graphs(self) -> TurtleDocs:
        """Fetch the rules of all installed models as Turtle."""
        return await self._load_model_graphs("rules")

    async def _load_model_graphs(self, kind: str) -> TurtleDocs:
        result = await self._client.query(f"""SELECT ?modelId WHERE {{
  GRAPH <{MODELS_GRAPH}> {{
    ?model a <{SEMPKM_NS}MentalModel> ;
           <{SEMPKM_NS}modelId> ?modelId .
  }}
}}""")
        model_ids = [b["modelId"]["value"] for b in result.get("results", {}).get("bindings", [])]
        if not model_ids:
            return []
        from_clauses = "\n".join(f"FROM <urn:sempkm:model:{m}:{kind}>" for m in model_ids)
        return [
            await self._client.construct(
                f"CONSTRUCT {{ ?s ?p ?o }}\n{from_clauses}\nWHERE {{ ?s ?p ?o }}"
            )
        ]

    async def _store(
        self, filtered: list[tuple[tuple, str]], run_timestamp: str, result: InferenceResult
    ) -> None:
        """Bring urn:sempkm:inferred and the state table in line with this run.

        Only the difference is written, in one update, so readers never see an empty
        graph. Dismissed and promoted triples keep their state and stay out of the
        graph. Active ones that no longer follow from the data are forgotten.
        """
        rows = {
            row.triple_hash: row
            for row in (await self._db.execute(select(InferenceTripleState))).scalars()
        }
        wanted: set[tuple] = set()
        current: set[str] = set()
        for triple, etype in filtered:
            triple_hash = _hash(triple)
            current.add(triple_hash)
            row = rows.get(triple_hash)
            if row is None:
                self._db.add(_new_row(triple, etype, run_timestamp))
                result.new_count += 1
            elif row.entailment_type != etype:
                row.entailment_type = etype

            if row is not None and row.status == "dismissed":
                result.preserved_dismissed += 1
            elif row is not None and row.status == "promoted":
                result.preserved_promoted += 1
            else:
                wanted.add(triple)
        for triple_hash, row in rows.items():
            if row.status == "active" and triple_hash not in current:
                await self._db.delete(row)

        stored = set(parse_turtle([
            await self._client.construct(
                f"CONSTRUCT {{ ?s ?p ?o }} FROM <{INFERRED_GRAPH_IRI}> WHERE {{ ?s ?p ?o }}"
            )
        ]))
        result.added, result.removed = len(wanted - stored), len(stored - wanted)
        updates = _data_updates("DELETE", stored - wanted) + _data_updates("INSERT", wanted - stored)
        if updates:
            await self._client.update(" ;\n".join(updates))

    async def _remove_triple_from_inferred(self, s: str, p: str, o: str) -> None:
        """Remove a single triple from urn:sempkm:inferred. *o* is as in the state table."""
        try:
            await self._client.update(
                _data_updates("DELETE", {(URIRef(s), URIRef(p), _object_term(o))})[0]
            )
        except Exception as e:
            logger.debug("Remove triple from inferred: %s", e)

    async def _log_inference_event(self, result: InferenceResult) -> None:
        """Log the inference run as an event via EventStore."""
        description = (
            f"Inference run ({result.engine}): {result.total_inferred} triples inferred "
            f"({result.new_count} new, {result.preserved_dismissed} dismissed, "
            f"{result.preserved_promoted} promoted)"
        )

        operation = Operation(
            operation_type="inference.run",
            affected_iris=[INFERRED_GRAPH_IRI],
            description=description,
            data_triples=[],
            materialize_inserts=[],
            materialize_deletes=[],
        )

        try:
            await self._event_store.commit([operation])
        except Exception as e:
            logger.warning("Failed to log inference event: %s", e)

    async def get_entailment_config(self, user_id=None) -> dict[str, bool]:
        """Get entailment configuration with manifest defaults and user overrides.

        Queries installed models for manifest entailment_defaults, then applies
        any user-specific overrides from SettingsService. If a type is enabled
        for ANY installed model, it is enabled in the merged config.

        Args:
            user_id: Optional user UUID. When provided, SettingsService user
                overrides are applied on top of manifest defaults.

        Returns:
            Dict mapping entailment type labels to enabled booleans.
            Falls back to hardcoded defaults (only owl:inverseOf) if no
            models are installed or user_id is not provided.
        """
        from app.models.manifest import parse_manifest
        from app.models.paths import resolve_model_dir
        from app.services.settings import SettingsService

        # Default config: only inverseOf enabled (fallback)
        config = {etype: False for etype in ENTAILMENT_TYPES}
        config["owl:inverseOf"] = True

        # Query installed models from the triplestore
        sparql = f"""SELECT ?modelId WHERE {{
  GRAPH <{MODELS_GRAPH}> {{
    ?model a <{SEMPKM_NS}MentalModel> ;
           <{SEMPKM_NS}modelId> ?modelId .
  }}
}}"""
        try:
            result = await self._client.query(sparql)
            bindings = result.get("results", {}).get("bindings", [])
        except Exception:
            bindings = []

        if not bindings:
            return config

        # Load manifest defaults for each model and merge
        model_ids = [b["modelId"]["value"] for b in bindings]
        merged_config = {etype: False for etype in ENTAILMENT_TYPES}

        for model_id in model_ids:
            model_defaults = {key: False for key in MANIFEST_KEY_TO_TYPE}

            model_dir = resolve_model_dir(model_id)
            if model_dir is not None:
                try:
                    manifest = parse_manifest(model_dir)
                    for key, val in manifest.entailment_defaults.items():
                        if key in MANIFEST_KEY_TO_TYPE:
                            model_defaults[key] = val
                except Exception:
                    logger.warning(
                        "Failed to parse manifest for model '%s' when loading entailment defaults",
                        model_id,
                        exc_info=True,
                    )

            # Apply user overrides if user_id provided
            if user_id is not None:
                try:
                    settings_svc = SettingsService()
                    overrides = await settings_svc.get_user_overrides(user_id, self._db)
                    for manifest_key in MANIFEST_KEY_TO_TYPE:
                        settings_key = f"inference.{model_id}.{manifest_key}"
                        if settings_key in overrides:
                            model_defaults[manifest_key] = overrides[settings_key] == "true"
                except Exception:
                    logger.warning("Failed to load user overrides for model %s", model_id)

            # Merge: if enabled for ANY model, enable in merged config
            for manifest_key, etype in MANIFEST_KEY_TO_TYPE.items():
                if model_defaults.get(manifest_key, False):
                    merged_config[etype] = True

        return merged_config
