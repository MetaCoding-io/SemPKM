"""Experimental SPARQL-RL inference compiler and iterative fixpoint engine.

Compiles OWL 2 RL ontology axioms from installed Mental Models
(owl:inverseOf, rdfs:subClassOf, rdfs:subPropertyOf, owl:TransitiveProperty,
owl:SymmetricProperty, rdfs:domain, rdfs:range) into concrete SPARQL 1.1
INSERT/WHERE update rules executed iteratively until fixpoint directly against
RDF4J (or an in-memory rdflib.Dataset runner for unit tests).
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Protocol

from rdflib import BNode, Dataset, Graph, Literal, URIRef
from rdflib.namespace import OWL, RDF, RDFS

from app.inference.entailments import classify_entailment
from app.rdf.namespaces import CURRENT_GRAPH, INFERRED_GRAPH

logger = logging.getLogger(__name__)

DEFAULT_MAX_ITERATIONS = 20
DEFAULT_BATCH_SIZE = 25

SPARQL_RL_SUPPORTED_TYPES: tuple[str, ...] = (
    "owl:inverseOf",
    "rdfs:subClassOf",
    "rdfs:subPropertyOf",
    "owl:TransitiveProperty",
    "owl:SymmetricProperty",
    "rdfs:domain/rdfs:range",
)

_RDF_TYPE_IRI = str(RDF.type)
_UNSAFE_IRI_RE = re.compile(r"[\s<>\"{}\\|^`]")


class SparqlDatasetRunner(Protocol):
    """Protocol satisfied by TriplestoreClient and RdflibDatasetRunner."""

    async def update(self, sparql: str) -> None: ...

    async def query(self, sparql: str) -> dict: ...

    async def construct(self, sparql: str) -> bytes: ...


class RdflibDatasetRunner:
    """In-memory rdflib.Dataset runner implementing SparqlDatasetRunner for unit tests."""

    def __init__(self, dataset: Dataset | None = None) -> None:
        self.dataset = dataset if dataset is not None else Dataset()

    async def update(self, sparql: str) -> None:
        self.dataset.update(sparql)

    async def query(self, sparql: str) -> dict:
        res = self.dataset.query(sparql)
        bindings: list[dict[str, dict[str, str]]] = []
        vars_list = list(res.vars or [])
        for row in res:
            entry: dict[str, dict[str, str]] = {}
            for var in vars_list:
                val = row[var]
                if val is None:
                    continue
                if isinstance(val, URIRef):
                    vtype = "uri"
                elif isinstance(val, BNode):
                    vtype = "bnode"
                else:
                    vtype = "literal"
                entry[str(var)] = {"type": vtype, "value": str(val)}
            bindings.append(entry)
        return {"results": {"bindings": bindings}}

    async def construct(self, sparql: str) -> bytes:
        res = self.dataset.query(sparql)
        if res.graph is None or len(res.graph) == 0:
            return b""
        ttl = res.graph.serialize(format="turtle")
        if isinstance(ttl, bytes):
            return ttl
        return ttl.encode("utf-8")


def build_rdflib_dataset(
    data_graph: Graph,
    source_graph: str = CURRENT_GRAPH,
) -> Dataset:
    """Create an rdflib.Dataset populated with data_graph in source_graph."""
    ds = Dataset()
    target = ds.graph(URIRef(source_graph))
    for triple in data_graph:
        target.add(triple)
    return ds


@dataclass(frozen=True)
class SparqlRlRule:
    """A compiled SPARQL 1.1 INSERT/WHERE rule derived from one OWL axiom."""

    rule_id: str
    entailment_type: str
    axiom: tuple[str, str, str]
    sparql_update: str


@dataclass
class StepTelemetry:
    """Per-iteration telemetry captured during fixpoint execution."""

    iteration: int
    duration_ms: float
    triples_added: int
    cumulative_triples: int
    rules_executed: int

    def to_dict(self) -> dict:
        return {
            "iteration": self.iteration,
            "duration_ms": self.duration_ms,
            "triples_added": self.triples_added,
            "cumulative_triples": self.cumulative_triples,
            "rules_executed": self.rules_executed,
        }


@dataclass
class SparqlRlResult:
    """Result of an iterative SPARQL-RL fixpoint run."""

    triples: list[tuple[tuple[URIRef, URIRef, URIRef], str]] = field(
        default_factory=list
    )
    iterations: int = 0
    converged: bool = True
    hit_max_iterations: bool = False
    duration_ms: float = 0.0
    rules_compiled: int = 0
    step_telemetry: list[StepTelemetry] = field(default_factory=list)
    by_entailment_type: dict[str, int] = field(default_factory=dict)


def _validate_iri(node: object) -> str | None:
    """Return IRI string if node is a safe URIRef (filtering BNodes/Literals)."""
    if not isinstance(node, URIRef):
        return None
    iri = str(node)
    if not iri or _UNSAFE_IRI_RE.search(iri):
        return None
    if any(ord(ch) < 32 for ch in iri):
        return None
    return iri


def _validate_graph_iri(graph_iri: str) -> str:
    """Validate a named graph IRI for safe SPARQL interpolation."""
    if not graph_iri or _UNSAFE_IRI_RE.search(graph_iri) or any(
        ord(ch) < 32 for ch in graph_iri
    ):
        raise ValueError(f"Invalid graph IRI: {graph_iri!r}")
    return graph_iri


def _is_iri_triple(s: object, p: object, o: object) -> bool:
    """Return True iff all three terms are URIRefs (no BNodes or Literals)."""
    return (
        isinstance(s, URIRef)
        and isinstance(p, URIRef)
        and isinstance(o, URIRef)
    )


def _rule_inverse_of(
    src_pred: str, dst_pred: str, source_graph: str, target_graph: str
) -> str:
    return (
        f"INSERT {{\n"
        f"  GRAPH <{target_graph}> {{ ?o <{dst_pred}> ?s }}\n"
        f"}}\n"
        f"WHERE {{\n"
        f"  {{ {{ GRAPH <{source_graph}> {{ ?s <{src_pred}> ?o }} }}\n"
        f"    UNION\n"
        f"    {{ GRAPH <{target_graph}> {{ ?s <{src_pred}> ?o }} }} }}\n"
        f"  FILTER(isIRI(?s) && isIRI(?o))\n"
        f"  FILTER NOT EXISTS {{ GRAPH <{source_graph}> {{ ?o <{dst_pred}> ?s }} }}\n"
        f"  FILTER NOT EXISTS {{ GRAPH <{target_graph}> {{ ?o <{dst_pred}> ?s }} }}\n"
        f"}}"
    )


def _rule_symmetric(
    pred: str, source_graph: str, target_graph: str
) -> str:
    return _rule_inverse_of(pred, pred, source_graph, target_graph)


def _rule_subclass_of(
    sub_cls: str, super_cls: str, source_graph: str, target_graph: str
) -> str:
    return (
        f"INSERT {{\n"
        f"  GRAPH <{target_graph}> {{ ?s <{_RDF_TYPE_IRI}> <{super_cls}> }}\n"
        f"}}\n"
        f"WHERE {{\n"
        f"  {{ {{ GRAPH <{source_graph}> {{ ?s <{_RDF_TYPE_IRI}> <{sub_cls}> }} }}\n"
        f"    UNION\n"
        f"    {{ GRAPH <{target_graph}> {{ ?s <{_RDF_TYPE_IRI}> <{sub_cls}> }} }} }}\n"
        f"  FILTER(isIRI(?s))\n"
        f"  FILTER NOT EXISTS {{ GRAPH <{source_graph}> {{ ?s <{_RDF_TYPE_IRI}> <{super_cls}> }} }}\n"
        f"  FILTER NOT EXISTS {{ GRAPH <{target_graph}> {{ ?s <{_RDF_TYPE_IRI}> <{super_cls}> }} }}\n"
        f"}}"
    )


def _rule_subproperty_of(
    sub_prop: str, super_prop: str, source_graph: str, target_graph: str
) -> str:
    return (
        f"INSERT {{\n"
        f"  GRAPH <{target_graph}> {{ ?s <{super_prop}> ?o }}\n"
        f"}}\n"
        f"WHERE {{\n"
        f"  {{ {{ GRAPH <{source_graph}> {{ ?s <{sub_prop}> ?o }} }}\n"
        f"    UNION\n"
        f"    {{ GRAPH <{target_graph}> {{ ?s <{sub_prop}> ?o }} }} }}\n"
        f"  FILTER(isIRI(?s) && isIRI(?o))\n"
        f"  FILTER NOT EXISTS {{ GRAPH <{source_graph}> {{ ?s <{super_prop}> ?o }} }}\n"
        f"  FILTER NOT EXISTS {{ GRAPH <{target_graph}> {{ ?s <{super_prop}> ?o }} }}\n"
        f"}}"
    )


def _rule_transitive(
    pred: str, source_graph: str, target_graph: str
) -> str:
    return (
        f"INSERT {{\n"
        f"  GRAPH <{target_graph}> {{ ?x <{pred}> ?z }}\n"
        f"}}\n"
        f"WHERE {{\n"
        f"  {{ {{ GRAPH <{source_graph}> {{ ?x <{pred}> ?y }} }}\n"
        f"    UNION\n"
        f"    {{ GRAPH <{target_graph}> {{ ?x <{pred}> ?y }} }} }}\n"
        f"  {{ {{ GRAPH <{source_graph}> {{ ?y <{pred}> ?z }} }}\n"
        f"    UNION\n"
        f"    {{ GRAPH <{target_graph}> {{ ?y <{pred}> ?z }} }} }}\n"
        f"  FILTER(isIRI(?x) && isIRI(?z))\n"
        f"  FILTER NOT EXISTS {{ GRAPH <{source_graph}> {{ ?x <{pred}> ?z }} }}\n"
        f"  FILTER NOT EXISTS {{ GRAPH <{target_graph}> {{ ?x <{pred}> ?z }} }}\n"
        f"}}"
    )


def _rule_domain(
    pred: str, domain_cls: str, source_graph: str, target_graph: str
) -> str:
    return (
        f"INSERT {{\n"
        f"  GRAPH <{target_graph}> {{ ?s <{_RDF_TYPE_IRI}> <{domain_cls}> }}\n"
        f"}}\n"
        f"WHERE {{\n"
        f"  {{ {{ GRAPH <{source_graph}> {{ ?s <{pred}> ?_o }} }}\n"
        f"    UNION\n"
        f"    {{ GRAPH <{target_graph}> {{ ?s <{pred}> ?_o }} }} }}\n"
        f"  FILTER(isIRI(?s))\n"
        f"  FILTER NOT EXISTS {{ GRAPH <{source_graph}> {{ ?s <{_RDF_TYPE_IRI}> <{domain_cls}> }} }}\n"
        f"  FILTER NOT EXISTS {{ GRAPH <{target_graph}> {{ ?s <{_RDF_TYPE_IRI}> <{domain_cls}> }} }}\n"
        f"}}"
    )


def _rule_range(
    pred: str, range_cls: str, source_graph: str, target_graph: str
) -> str:
    return (
        f"INSERT {{\n"
        f"  GRAPH <{target_graph}> {{ ?o <{_RDF_TYPE_IRI}> <{range_cls}> }}\n"
        f"}}\n"
        f"WHERE {{\n"
        f"  {{ {{ GRAPH <{source_graph}> {{ ?_s <{pred}> ?o }} }}\n"
        f"    UNION\n"
        f"    {{ GRAPH <{target_graph}> {{ ?_s <{pred}> ?o }} }} }}\n"
        f"  FILTER(isIRI(?o))\n"
        f"  FILTER NOT EXISTS {{ GRAPH <{source_graph}> {{ ?o <{_RDF_TYPE_IRI}> <{range_cls}> }} }}\n"
        f"  FILTER NOT EXISTS {{ GRAPH <{target_graph}> {{ ?o <{_RDF_TYPE_IRI}> <{range_cls}> }} }}\n"
        f"}}"
    )


def compile_sparql_rl_rules(
    ontology: Graph,
    enabled_types: set[str] | None = None,
    *,
    source_graph: str = CURRENT_GRAPH,
    target_graph: str = INFERRED_GRAPH,
) -> list[SparqlRlRule]:
    """Compile OWL 2 RL axioms from an ontology graph into SPARQL 1.1 rules.

    Blank-node axioms (such as owl:unionOf anonymous domains) are skipped so
    only concrete IRI axioms are compiled. Rules are emitted deterministically.

    Args:
        ontology: RDFLib Graph containing installed model ontology axioms.
        enabled_types: Optional set of enabled entailment type labels. When
            None, all supported OWL 2 RL rule families are compiled.
        source_graph: Named graph IRI holding asserted instance data.
        target_graph: Named graph IRI where inferred triples are materialized.

    Returns:
        Sorted, deduplicated list of SparqlRlRule objects.
    """
    src = _validate_graph_iri(source_graph)
    dst = _validate_graph_iri(target_graph)
    active = (
        set(SPARQL_RL_SUPPORTED_TYPES)
        if enabled_types is None
        else set(enabled_types)
    )

    rules: list[SparqlRlRule] = []

    # 1. owl:inverseOf (bidirectional)
    if "owl:inverseOf" in active:
        inv_pairs: set[tuple[str, str]] = set()
        for p_node, _, q_node in ontology.triples((None, OWL.inverseOf, None)):
            p_iri = _validate_iri(p_node)
            q_iri = _validate_iri(q_node)
            if p_iri and q_iri:
                inv_pairs.add((p_iri, q_iri))
                inv_pairs.add((q_iri, p_iri))
        for idx, (sp, dp) in enumerate(sorted(inv_pairs)):
            rules.append(
                SparqlRlRule(
                    rule_id=f"owl:inverseOf:{idx}",
                    entailment_type="owl:inverseOf",
                    axiom=(sp, str(OWL.inverseOf), dp),
                    sparql_update=_rule_inverse_of(sp, dp, src, dst),
                )
            )

    # 2. owl:SymmetricProperty
    if "owl:SymmetricProperty" in active:
        sym_preds: set[str] = set()
        for p_node, _, _ in ontology.triples(
            (None, RDF.type, OWL.SymmetricProperty)
        ):
            p_iri = _validate_iri(p_node)
            if p_iri:
                sym_preds.add(p_iri)
        for idx, pred in enumerate(sorted(sym_preds)):
            rules.append(
                SparqlRlRule(
                    rule_id=f"owl:SymmetricProperty:{idx}",
                    entailment_type="owl:SymmetricProperty",
                    axiom=(pred, _RDF_TYPE_IRI, str(OWL.SymmetricProperty)),
                    sparql_update=_rule_symmetric(pred, src, dst),
                )
            )

    # 3. rdfs:subClassOf
    if "rdfs:subClassOf" in active:
        sub_pairs: set[tuple[str, str]] = set()
        for sub_node, _, super_node in ontology.triples(
            (None, RDFS.subClassOf, None)
        ):
            sub_iri = _validate_iri(sub_node)
            super_iri = _validate_iri(super_node)
            if sub_iri and super_iri and sub_iri != super_iri:
                sub_pairs.add((sub_iri, super_iri))
        for idx, (sub_iri, super_iri) in enumerate(sorted(sub_pairs)):
            rules.append(
                SparqlRlRule(
                    rule_id=f"rdfs:subClassOf:{idx}",
                    entailment_type="rdfs:subClassOf",
                    axiom=(sub_iri, str(RDFS.subClassOf), super_iri),
                    sparql_update=_rule_subclass_of(sub_iri, super_iri, src, dst),
                )
            )

    # 4. rdfs:subPropertyOf
    if "rdfs:subPropertyOf" in active:
        subp_pairs: set[tuple[str, str]] = set()
        for sub_node, _, super_node in ontology.triples(
            (None, RDFS.subPropertyOf, None)
        ):
            sub_iri = _validate_iri(sub_node)
            super_iri = _validate_iri(super_node)
            if sub_iri and super_iri and sub_iri != super_iri:
                subp_pairs.add((sub_iri, super_iri))
        for idx, (sub_iri, super_iri) in enumerate(sorted(subp_pairs)):
            rules.append(
                SparqlRlRule(
                    rule_id=f"rdfs:subPropertyOf:{idx}",
                    entailment_type="rdfs:subPropertyOf",
                    axiom=(sub_iri, str(RDFS.subPropertyOf), super_iri),
                    sparql_update=_rule_subproperty_of(
                        sub_iri, super_iri, src, dst
                    ),
                )
            )

    # 5. owl:TransitiveProperty
    if "owl:TransitiveProperty" in active:
        trans_preds: set[str] = set()
        for p_node, _, _ in ontology.triples(
            (None, RDF.type, OWL.TransitiveProperty)
        ):
            p_iri = _validate_iri(p_node)
            if p_iri:
                trans_preds.add(p_iri)
        for idx, pred in enumerate(sorted(trans_preds)):
            rules.append(
                SparqlRlRule(
                    rule_id=f"owl:TransitiveProperty:{idx}",
                    entailment_type="owl:TransitiveProperty",
                    axiom=(pred, _RDF_TYPE_IRI, str(OWL.TransitiveProperty)),
                    sparql_update=_rule_transitive(pred, src, dst),
                )
            )

    # 6. rdfs:domain and rdfs:range
    if "rdfs:domain/rdfs:range" in active:
        domain_pairs: set[tuple[str, str]] = set()
        for p_node, _, dom_node in ontology.triples((None, RDFS.domain, None)):
            p_iri = _validate_iri(p_node)
            dom_iri = _validate_iri(dom_node)
            if p_iri and dom_iri:
                domain_pairs.add((p_iri, dom_iri))
        for idx, (p_iri, dom_iri) in enumerate(sorted(domain_pairs)):
            rules.append(
                SparqlRlRule(
                    rule_id=f"rdfs:domain:{idx}",
                    entailment_type="rdfs:domain/rdfs:range",
                    axiom=(p_iri, str(RDFS.domain), dom_iri),
                    sparql_update=_rule_domain(p_iri, dom_iri, src, dst),
                )
            )

        range_pairs: set[tuple[str, str]] = set()
        for p_node, _, rng_node in ontology.triples((None, RDFS.range, None)):
            p_iri = _validate_iri(p_node)
            rng_iri = _validate_iri(rng_node)
            if p_iri and rng_iri:
                range_pairs.add((p_iri, rng_iri))
        for idx, (p_iri, rng_iri) in enumerate(sorted(range_pairs)):
            rules.append(
                SparqlRlRule(
                    rule_id=f"rdfs:range:{idx}",
                    entailment_type="rdfs:domain/rdfs:range",
                    axiom=(p_iri, str(RDFS.range), rng_iri),
                    sparql_update=_rule_range(p_iri, rng_iri, src, dst),
                )
            )

    return rules


async def _count_graph_triples(
    runner: SparqlDatasetRunner, graph_iri: str
) -> int:
    """Count triples currently stored in graph_iri."""
    sparql = (
        f"SELECT (COUNT(*) AS ?c) WHERE {{ GRAPH <{graph_iri}> {{ ?s ?p ?o }} }}"
    )
    res = await runner.query(sparql)
    bindings = res.get("results", {}).get("bindings", [])
    if not bindings:
        return 0
    raw = bindings[0].get("c", {}).get("value", "0")
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 0


async def _clear_graph_silent(
    runner: SparqlDatasetRunner, graph_iri: str
) -> None:
    """Clear a named graph using CLEAR SILENT GRAPH (ignoring missing graph errors)."""
    try:
        await runner.update(f"CLEAR SILENT GRAPH <{graph_iri}>")
    except Exception as exc:
        logger.debug("CLEAR SILENT GRAPH <%s>: %s", graph_iri, exc)


async def run_sparql_rl_fixpoint(
    runner: SparqlDatasetRunner,
    ontology: Graph,
    enabled_types: set[str] | None = None,
    *,
    source_graph: str = CURRENT_GRAPH,
    target_graph: str = INFERRED_GRAPH,
    max_iterations: int = DEFAULT_MAX_ITERATIONS,
    clear_target: bool = True,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> SparqlRlResult:
    """Execute compiled SPARQL-RL rules iteratively until fixpoint or max_iterations.

    Args:
        runner: TriplestoreClient (RDF4J) or RdflibDatasetRunner (unit tests).
        ontology: Merged ontology graph from installed Mental Models.
        enabled_types: Optional set of enabled entailment types to compile.
        source_graph: Named graph containing asserted user data.
        target_graph: Named graph where inferred triples are written.
        max_iterations: Explicit upper bound on fixpoint iterations (>= 1).
        clear_target: Whether to clear target_graph before starting iteration 1.
        batch_size: Number of SPARQL INSERT operations joined per update call.

    Returns:
        SparqlRlResult with classified triples and per-step telemetry.
    """
    if max_iterations < 1:
        raise ValueError(f"max_iterations must be >= 1, got {max_iterations}")
    if batch_size < 1:
        raise ValueError(f"batch_size must be >= 1, got {batch_size}")

    src = _validate_graph_iri(source_graph)
    dst = _validate_graph_iri(target_graph)
    if src == dst:
        raise ValueError("source_graph and target_graph must be distinct")

    active_types = (
        set(SPARQL_RL_SUPPORTED_TYPES)
        if enabled_types is None
        else set(enabled_types)
    )
    rules = compile_sparql_rl_rules(
        ontology,
        enabled_types=active_types,
        source_graph=src,
        target_graph=dst,
    )

    t_total = time.perf_counter()

    if clear_target:
        await _clear_graph_silent(runner, dst)

    if not rules:
        return SparqlRlResult(
            triples=[],
            iterations=0,
            converged=True,
            hit_max_iterations=False,
            duration_ms=round((time.perf_counter() - t_total) * 1000.0, 2),
            rules_compiled=0,
            step_telemetry=[],
            by_entailment_type={},
        )

    batches = [
        ";\n".join(r.sparql_update for r in rules[i : i + batch_size])
        for i in range(0, len(rules), batch_size)
    ]

    step_telemetry: list[StepTelemetry] = []
    converged = False
    hit_max_iterations = False
    count_before = 0 if clear_target else await _count_graph_triples(runner, dst)
    iterations_run = 0

    for iteration in range(1, max_iterations + 1):
        iterations_run = iteration
        t_step = time.perf_counter()

        for batch_sparql in batches:
            await runner.update(batch_sparql)

        count_after = await _count_graph_triples(runner, dst)
        triples_added = max(0, count_after - count_before)
        step_ms = round((time.perf_counter() - t_step) * 1000.0, 2)

        step_telemetry.append(
            StepTelemetry(
                iteration=iteration,
                duration_ms=step_ms,
                triples_added=triples_added,
                cumulative_triples=count_after,
                rules_executed=len(rules),
            )
        )
        count_before = count_after

        if triples_added == 0:
            converged = True
            break
        if iteration == max_iterations:
            hit_max_iterations = True
            converged = False

    # Read materialized triples back from target_graph
    construct_sparql = (
        f"CONSTRUCT {{ ?s ?p ?o }} WHERE {{ GRAPH <{dst}> {{ ?s ?p ?o }} }}"
    )
    turtle_bytes = await runner.construct(construct_sparql)
    result_graph = Graph()
    if turtle_bytes.strip():
        result_graph.parse(data=turtle_bytes, format="turtle")

    classified: list[tuple[tuple[URIRef, URIRef, URIRef], str]] = []
    by_entailment_type: dict[str, int] = {}

    for s, p, o in sorted(result_graph, key=lambda t: (str(t[0]), str(t[1]), str(t[2]))):
        if not _is_iri_triple(s, p, o):
            continue
        assert isinstance(s, URIRef) and isinstance(p, URIRef) and isinstance(o, URIRef)
        etype = classify_entailment(s, p, o, ontology, enabled_types=active_types)
        if etype is not None and etype in active_types:
            classified.append(((s, p, o), etype))
            by_entailment_type[etype] = by_entailment_type.get(etype, 0) + 1

    total_ms = round((time.perf_counter() - t_total) * 1000.0, 2)
    return SparqlRlResult(
        triples=classified,
        iterations=iterations_run,
        converged=converged,
        hit_max_iterations=hit_max_iterations,
        duration_ms=total_ms,
        rules_compiled=len(rules),
        step_telemetry=step_telemetry,
        by_entailment_type=by_entailment_type,
    )
