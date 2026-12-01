"""OWL 2 RL inference service for SemPKM.

Orchestrates inference runs: loads data and ontology graphs, runs owlrl
forward-chaining closure expansion, diffs to extract new inferred triples,
classifies by entailment type, filters by enabled types, stores results
in urn:sempkm:inferred, and tracks per-triple state in SQLite.

Uses full recompute strategy on each run (not incremental) for simplicity
and correctness at PKM scale.
"""

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

import owlrl
import pyshacl
from rdflib import BNode, Graph, Literal, URIRef
from rdflib.namespace import OWL, RDF, RDFS, XSD
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.events.store import EventStore, Operation
from app.inference.entailments import (
    ENTAILMENT_TYPES,
    MANIFEST_KEY_TO_TYPE,
    classify_entailment,
    filter_by_enabled,
)
from app.inference.models import InferenceTripleState, compute_triple_hash
from app.inference.sparql_rl import (
    DEFAULT_MAX_ITERATIONS,
    _clear_graph_silent,
    run_sparql_rl_fixpoint,
)
from app.triplestore.client import TriplestoreClient
from app.rdf.namespaces import CURRENT_GRAPH, INFERRED_GRAPH, MODELS_GRAPH
INFERRED_GRAPH_IRI = INFERRED_GRAPH

logger = logging.getLogger(__name__)

# Named graph for inferred triples

# Model registry graph
SEMPKM_NS = "urn:sempkm:"

VALID_ENGINES = ("owlrl", "sparql-rl")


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


@dataclass
class InferenceResult:
    """Result of an inference run."""

    total_inferred: int = 0
    by_entailment_type: dict[str, int] = field(default_factory=dict)
    new_count: int = 0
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

    Full recompute strategy: each run drops urn:sempkm:inferred and
    recomputes all inferred triples from scratch. Per-triple dismiss/promote
    state is preserved across runs via SQLite.
    """

    def __init__(
        self,
        client: TriplestoreClient,
        db_session: AsyncSession,
        event_store: EventStore,
    ) -> None:
        self._client = client
        self._db = db_session
        self._event_store = event_store

    async def run_inference(
        self,
        entailment_config: dict[str, bool],
        engine: str = "owlrl",
        max_iterations: int = DEFAULT_MAX_ITERATIONS,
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

        Returns:
            InferenceResult with counts, engine metadata, and telemetry.
        """
        if engine not in VALID_ENGINES:
            raise ValueError(
                f"Unsupported inference engine: {engine!r}. Must be one of {VALID_ENGINES}"
            )
        if max_iterations < 1:
            raise ValueError(f"max_iterations must be >= 1, got {max_iterations}")

        t_start = time.perf_counter()
        run_timestamp = datetime.now(timezone.utc).isoformat()
        result = InferenceResult(run_timestamp=run_timestamp, engine=engine)
        enabled_types = _normalize_enabled_types(entailment_config)

        # Load ontology graphs
        ontology_graph = await self._load_ontology_graphs()
        logger.info("Loaded %d ontology triples", len(ontology_graph))

        if len(ontology_graph) == 0:
            logger.warning("No ontology graphs loaded; inference will produce no results")
            await self._clear_inferred_graph()
            result.duration_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
            return result

        if engine == "sparql-rl":
            filtered, sparql_res = await self._run_sparql_rl_engine(
                ontology_graph=ontology_graph,
                entailment_config=entailment_config,
                enabled_types=enabled_types,
                max_iterations=max_iterations,
            )
            result.iterations = sparql_res.iterations
            result.hit_max_iterations = sparql_res.hit_max_iterations
            result.step_telemetry = [s.to_dict() for s in sparql_res.step_telemetry]
        else:
            data_graph = await self._load_current_data()
            logger.info("Loaded %d data triples from urn:sempkm:current", len(data_graph))

            rules_graph = Graph()
            if "sh:rule" in enabled_types:
                rules_graph = await self._load_rules_graphs()

            filtered = await self._run_owlrl_in_memory(
                data_graph=data_graph,
                ontology_graph=ontology_graph,
                rules_graph=rules_graph,
                enabled_types=enabled_types,
            )

            # Clear urn:sempkm:inferred and store filtered triples
            await self._clear_inferred_graph()
            if filtered:
                await self._store_inferred_triples(filtered)

        # Update inference_triple_state table (preserves dismissed/promoted across engines)
        await self._update_triple_states(filtered, run_timestamp, result)

        # Populate result counts & duration
        result.total_inferred = len(filtered)
        type_counts: dict[str, int] = {}
        for _, etype in filtered:
            type_counts[etype] = type_counts.get(etype, 0) + 1
        result.by_entailment_type = type_counts
        result.duration_ms = round((time.perf_counter() - t_start) * 1000.0, 2)

        # Log inference run as event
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

    async def _run_shacl_rules(
        self,
        working: Graph,
        rules_graph: Graph,
        excluded_triples: set[tuple],
    ) -> set[tuple]:
        """Run pyshacl SHACL-AF rules on working graph and return clean new IRI triples."""
        if len(rules_graph) == 0:
            return set()

        pre_rules = set(working)
        try:
            expanded = await asyncio.to_thread(
                pyshacl.shacl_rules,
                working,
                shacl_graph=rules_graph,
                advanced=True,
                iterate_rules=True,
            )
            rule_new = set(expanded) - pre_rules
            for t in rule_new:
                working.add(t)
            logger.info("SHACL rules produced %d new triples", len(rule_new))
        except TypeError:
            # iterate_rules may not be supported -- fall back to single pass
            expanded = await asyncio.to_thread(
                pyshacl.shacl_rules,
                working,
                shacl_graph=rules_graph,
                advanced=True,
            )
            rule_new = set(expanded) - pre_rules
            for t in rule_new:
                working.add(t)
            logger.info("SHACL rules (single pass) produced %d new triples", len(rule_new))

        return {
            (s, p, o)
            for s, p, o in rule_new
            if not isinstance(s, BNode)
            and not isinstance(o, BNode)
            and not isinstance(s, Literal)
            and not isinstance(o, Literal)
            and (s, p, o) not in excluded_triples
        }

    async def _run_owlrl_in_memory(
        self,
        data_graph: Graph,
        ontology_graph: Graph,
        rules_graph: Graph,
        enabled_types: set[str],
    ) -> list[tuple[tuple, str]]:
        """Execute owlrl DeductiveClosure + optional SHACL-AF rules in memory."""
        original_data_triples = set(data_graph)
        ontology_triples = set(ontology_graph)

        working = Graph()
        for t in data_graph:
            working.add(t)
        for t in ontology_graph:
            working.add(t)

        logger.info("Running OWL 2 RL closure expansion...")
        owlrl.DeductiveClosure(owlrl.OWLRL_Semantics).expand(working)
        logger.info("Closure expansion complete: %d total triples", len(working))

        rule_new_triples: set[tuple] = set()
        if "sh:rule" in enabled_types and len(rules_graph) > 0:
            rule_new_triples = await self._run_shacl_rules(
                working,
                rules_graph,
                excluded_triples=original_data_triples | ontology_triples,
            )

        all_after = set(working)
        new_triples = all_after - original_data_triples - ontology_triples

        new_triples = {
            (s, p, o)
            for s, p, o in new_triples
            if not isinstance(s, BNode)
            and not isinstance(o, BNode)
            and not isinstance(s, Literal)
            and not isinstance(o, Literal)
        }
        logger.info("New triples after BNode/Literal filter: %d", len(new_triples))

        new_triples = new_triples - original_data_triples
        logger.info("New triples after user-data filter: %d", len(new_triples))

        classified: list[tuple[tuple, str]] = []
        for s, p, o in new_triples:
            if (s, p, o) in rule_new_triples:
                classified.append(((s, p, o), "sh:rule"))
            else:
                etype = classify_entailment(s, p, o, ontology_graph)
                if etype is not None:
                    classified.append(((s, p, o), etype))

        logger.info("Classified %d of %d new triples", len(classified), len(new_triples))

        filtered = filter_by_enabled(classified, enabled_types)
        logger.info(
            "After entailment filtering (%s enabled): %d triples",
            enabled_types,
            len(filtered),
        )
        return filtered

    async def _run_sparql_rl_engine(
        self,
        ontology_graph: Graph,
        entailment_config: dict[str, bool],
        enabled_types: set[str],
        max_iterations: int,
    ):
        """Execute SPARQL-RL fixpoint directly against RDF4J plus optional sh:rule."""
        sparql_res = await run_sparql_rl_fixpoint(
            self._client,
            ontology_graph,
            enabled_types=enabled_types,
            source_graph=CURRENT_GRAPH,
            target_graph=INFERRED_GRAPH_IRI,
            max_iterations=max_iterations,
            clear_target=True,
        )

        filtered: list[tuple[tuple, str]] = list(sparql_res.triples)

        if "sh:rule" in enabled_types:
            rules_graph = await self._load_rules_graphs()
            if len(rules_graph) > 0:
                data_graph = await self._load_current_data()
                owl_triple_set = {t for t, _ in filtered}
                working = Graph()
                for t in data_graph:
                    working.add(t)
                for t in ontology_graph:
                    working.add(t)
                for t in owl_triple_set:
                    working.add(t)

                excluded = set(data_graph) | set(ontology_graph) | owl_triple_set
                rule_new_triples = await self._run_shacl_rules(
                    working, rules_graph, excluded_triples=excluded
                )
                if rule_new_triples:
                    rule_items = [
                        (t, "sh:rule")
                        for t in sorted(
                            rule_new_triples,
                            key=lambda x: (str(x[0]), str(x[1]), str(x[2])),
                        )
                    ]
                    await self._store_inferred_triples(rule_items)
                    filtered.extend(rule_items)

        filtered = filter_by_enabled(filtered, enabled_types)
        return filtered, sparql_res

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

        data_graph = await self._load_current_data()
        ontology_graph = await self._load_ontology_graphs()
        rules_graph = (
            await self._load_rules_graphs() if "sh:rule" in enabled_types else Graph()
        )

        if len(ontology_graph) == 0:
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
        owlrl_filtered = await self._run_owlrl_in_memory(
            data_graph=data_graph,
            ontology_graph=ontology_graph,
            rules_graph=rules_graph,
            enabled_types=enabled_types,
        )
        owlrl_ms = round((time.perf_counter() - t_owl) * 1000.0, 2)

        owlrl_by_type: dict[str, int] = {}
        for _, etype in owlrl_filtered:
            owlrl_by_type[etype] = owlrl_by_type.get(etype, 0) + 1

        # 2. Benchmark sparql-rl in ephemeral graph
        tmp_graph = f"urn:sempkm:inferred:benchmark:{uuid.uuid4().hex}"
        t_sparql = time.perf_counter()
        sparql_filtered: list[tuple[tuple, str]] = []
        try:
            sparql_res = await run_sparql_rl_fixpoint(
                self._client,
                ontology_graph,
                enabled_types=enabled_types,
                source_graph=CURRENT_GRAPH,
                target_graph=tmp_graph,
                max_iterations=max_iterations,
                clear_target=True,
            )
            sparql_filtered = list(sparql_res.triples)

            if "sh:rule" in enabled_types and len(rules_graph) > 0:
                owl_triple_set = {t for t, _ in sparql_filtered}
                working = Graph()
                for t in data_graph:
                    working.add(t)
                for t in ontology_graph:
                    working.add(t)
                for t in owl_triple_set:
                    working.add(t)
                excluded = set(data_graph) | set(ontology_graph) | owl_triple_set
                rule_new = await self._run_shacl_rules(
                    working, rules_graph, excluded_triples=excluded
                )
                for t in sorted(
                    rule_new, key=lambda x: (str(x[0]), str(x[1]), str(x[2]))
                ):
                    sparql_filtered.append((t, "sh:rule"))

            sparql_filtered = filter_by_enabled(sparql_filtered, enabled_types)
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
        o = URIRef(row.object_iri)

        operation = Operation(
            operation_type="inference.promote",
            affected_iris=[row.subject_iri, row.object_iri],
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

    async def _load_current_data(self) -> Graph:
        """Load all triples from urn:sempkm:current via CONSTRUCT."""
        sparql = f"CONSTRUCT {{ ?s ?p ?o }} FROM <{CURRENT_GRAPH}> WHERE {{ ?s ?p ?o }}"
        turtle_bytes = await self._client.construct(sparql)
        graph = Graph()
        if turtle_bytes.strip():
            graph.parse(data=turtle_bytes, format="turtle")
        return graph

    async def _load_ontology_graphs(self) -> Graph:
        """Load ontology graphs from all installed models.

        Same pattern as model_shapes_loader: query model registry for
        installed models, CONSTRUCT from each model's ontology graph.
        """
        sparql = f"""SELECT ?modelId WHERE {{
  GRAPH <{MODELS_GRAPH}> {{
    ?model a <{SEMPKM_NS}MentalModel> ;
           <{SEMPKM_NS}modelId> ?modelId .
  }}
}}"""
        result = await self._client.query(sparql)
        bindings = result.get("results", {}).get("bindings", [])

        if not bindings:
            return Graph()

        from_clauses = []
        for b in bindings:
            model_id = b["modelId"]["value"]
            from_clauses.append(f"FROM <urn:sempkm:model:{model_id}:ontology>")

        construct_sparql = (
            "CONSTRUCT { ?s ?p ?o }\n"
            + "\n".join(from_clauses)
            + "\nWHERE { ?s ?p ?o }"
        )
        turtle_bytes = await self._client.construct(construct_sparql)
        ontology = Graph()
        if turtle_bytes.strip():
            ontology.parse(data=turtle_bytes, format="turtle")
        return ontology

    async def _load_rules_graphs(self) -> Graph:
        """Load rules graphs from all installed models.

        Same pattern as _load_ontology_graphs: query model registry for
        installed models, CONSTRUCT from each model's rules graph.
        """
        sparql = f"""SELECT ?modelId WHERE {{
  GRAPH <{MODELS_GRAPH}> {{
    ?model a <{SEMPKM_NS}MentalModel> ;
           <{SEMPKM_NS}modelId> ?modelId .
  }}
}}"""
        result = await self._client.query(sparql)
        bindings = result.get("results", {}).get("bindings", [])

        if not bindings:
            return Graph()

        from_clauses = []
        for b in bindings:
            model_id = b["modelId"]["value"]
            from_clauses.append(f"FROM <urn:sempkm:model:{model_id}:rules>")

        construct_sparql = (
            "CONSTRUCT { ?s ?p ?o }\n"
            + "\n".join(from_clauses)
            + "\nWHERE { ?s ?p ?o }"
        )
        turtle_bytes = await self._client.construct(construct_sparql)
        rules = Graph()
        if turtle_bytes.strip():
            rules.parse(data=turtle_bytes, format="turtle")
        return rules

    async def _clear_inferred_graph(self) -> None:
        """Clear all triples from urn:sempkm:inferred."""
        sparql = f"CLEAR GRAPH <{INFERRED_GRAPH_IRI}>"
        try:
            await self._client.update(sparql)
        except Exception as e:
            # CLEAR GRAPH on non-existent graph may fail in some triplestores
            logger.debug("Clear inferred graph: %s", e)

    async def _store_inferred_triples(
        self, triples_with_types: list[tuple[tuple, str]]
    ) -> None:
        """Store inferred triples in urn:sempkm:inferred via SPARQL INSERT DATA."""
        if not triples_with_types:
            return

        triple_lines = []
        for (s, p, o), _ in triples_with_types:
            triple_lines.append(f"  <{s}> <{p}> <{o}> .")

        # Batch into chunks to avoid overly large SPARQL statements
        batch_size = 500
        for i in range(0, len(triple_lines), batch_size):
            batch = triple_lines[i : i + batch_size]
            triples_str = "\n".join(batch)
            sparql = f"""INSERT DATA {{
  GRAPH <{INFERRED_GRAPH_IRI}> {{
{triples_str}
  }}
}}"""
            await self._client.update(sparql)

    async def _update_triple_states(
        self,
        filtered: list[tuple[tuple, str]],
        run_timestamp: str,
        result: InferenceResult,
    ) -> None:
        """Update inference_triple_state table for the current run.

        - New triples get 'active' status
        - Previously dismissed triples stay dismissed (not re-added to graph)
        - Previously promoted triples stay promoted
        - Stale triples (in DB but not in current run) are left as-is

        Args:
            filtered: List of ((s, p, o), entailment_type) tuples.
            run_timestamp: ISO timestamp of this run.
            result: InferenceResult to populate with counts.
        """
        new_count = 0

        for (s, p, o), etype in filtered:
            s_str = str(s)
            p_str = str(p)
            o_str = str(o)
            triple_hash = compute_triple_hash(s_str, p_str, o_str)

            # Check existing state
            existing = await self._db.execute(
                select(InferenceTripleState).where(
                    InferenceTripleState.triple_hash == triple_hash
                )
            )
            row = existing.scalar_one_or_none()

            if row is None:
                # New triple
                new_state = InferenceTripleState(
                    triple_hash=triple_hash,
                    status="active",
                    subject_iri=s_str,
                    predicate_iri=p_str,
                    object_iri=o_str,
                    entailment_type=etype,
                    inferred_at=run_timestamp,
                )
                self._db.add(new_state)
                new_count += 1
            else:
                # Update timestamp for existing triple
                row.inferred_at = run_timestamp
                row.entailment_type = etype

                if row.status == "dismissed":
                    result.preserved_dismissed += 1
                    # Remove from inferred graph (was just added in step 11)
                    await self._remove_triple_from_inferred(s_str, p_str, o_str)
                elif row.status == "promoted":
                    result.preserved_promoted += 1
                    # Remove from inferred graph (already in current as user data)
                    await self._remove_triple_from_inferred(s_str, p_str, o_str)

        result.new_count = new_count

    async def _remove_triple_from_inferred(
        self, s: str, p: str, o: str
    ) -> None:
        """Remove a single triple from urn:sempkm:inferred."""
        sparql = f"""DELETE DATA {{
  GRAPH <{INFERRED_GRAPH_IRI}> {{
    <{s}> <{p}> <{o}> .
  }}
}}"""
        try:
            await self._client.update(sparql)
        except Exception as e:
            logger.debug("Remove triple from inferred: %s", e)

    async def _log_inference_event(self, result: InferenceResult) -> None:
        """Log the inference run as an event via EventStore."""
        from rdflib import Literal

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
