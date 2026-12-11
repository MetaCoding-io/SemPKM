"""Deterministic Model-Edit Benchmark corpus and evaluator.

Scores candidate spec patches across:
1. Parse validity (SPARQL / Turtle / spec JSON structure).
2. SpecOracle conformance (projection coverage, renderer/block/step rules,
   OWL/SHACL class & predicate existence).
3. Untouched-triple invariance (non-target triples in an RDF graph remain
   identical after a patch).
4. Repair-loop iteration count.
5. Honest refusal when requested classes or properties do not exist in the
   installed ontology/SHACL shapes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rdflib import Graph, URIRef

from app.adaptive.oracle import SchemaContext, SpecOracle, extract_schema_terms_from_graphs


_COMMON_SCHEMA_ONTOLOGY_TTL = """
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
@prefix dcterms: <http://purl.org/dc/terms/> .
@prefix foaf: <http://xmlns.com/foaf/0.1/> .
@prefix schema: <https://schema.org/> .
@prefix bpkm: <urn:sempkm:model:basic-pkm:> .

bpkm:Project a owl:Class ; rdfs:label "Project" .
bpkm:Task a owl:Class ; rdfs:label "Task" .
bpkm:Person a owl:Class ; rdfs:label "Person" .
bpkm:Note a owl:Class ; rdfs:label "Note" .
bpkm:Book a owl:Class ; rdfs:label "Book" .

bpkm:status a owl:DatatypeProperty ; rdfs:label "Status" .
bpkm:taskStatus a owl:DatatypeProperty ; rdfs:label "Task Status" .
bpkm:priority a owl:DatatypeProperty ; rdfs:label "Priority" .
bpkm:dueDate a owl:DatatypeProperty ; rdfs:label "Due Date" .
bpkm:assignedTo a owl:ObjectProperty ; rdfs:label "Assigned To" .
bpkm:bookStatus a owl:DatatypeProperty ; rdfs:label "Book Status" .
bpkm:topic a owl:DatatypeProperty ; rdfs:label "Topic" .
dcterms:title a owl:DatatypeProperty ; rdfs:label "Title" .
dcterms:created a owl:DatatypeProperty ; rdfs:label "Created" .
foaf:name a owl:DatatypeProperty ; rdfs:label "Name" .
schema:startDate a owl:DatatypeProperty ; rdfs:label "Start Date" .
"""

_COMMON_SCHEMA_SHAPES_TTL = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix dcterms: <http://purl.org/dc/terms/> .
@prefix foaf: <http://xmlns.com/foaf/0.1/> .
@prefix bpkm: <urn:sempkm:model:basic-pkm:> .

bpkm:ProjectShape a sh:NodeShape ;
  sh:targetClass bpkm:Project ;
  sh:property [ sh:path dcterms:title ; sh:name "Title" ] ;
  sh:property [ sh:path bpkm:status ; sh:name "Status" ] ;
  sh:property [ sh:path bpkm:priority ; sh:name "Priority" ] .

bpkm:TaskShape a sh:NodeShape ;
  sh:targetClass bpkm:Task ;
  sh:property [ sh:path dcterms:title ; sh:name "Title" ] ;
  sh:property [ sh:path bpkm:taskStatus ; sh:name "Task Status" ] ;
  sh:property [ sh:path bpkm:priority ; sh:name "Priority" ] ;
  sh:property [ sh:path bpkm:dueDate ; sh:name "Due Date" ] ;
  sh:property [ sh:path bpkm:assignedTo ; sh:name "Assigned To" ] .

bpkm:BookShape a sh:NodeShape ;
  sh:targetClass bpkm:Book ;
  sh:property [ sh:path dcterms:title ; sh:name "Title" ] ;
  sh:property [ sh:path bpkm:bookStatus ; sh:name "Book Status" ] ;
  sh:property [ sh:path bpkm:topic ; sh:name "Topic" ] .
"""

_BASE_VIEWS_TTL = """
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix sempkm: <urn:sempkm:vocab:> .
@prefix bpkm: <urn:sempkm:model:basic-pkm:> .

bpkm:view-project-table a sempkm:ViewSpec ;
  rdfs:label "Projects Table" ;
  sempkm:targetClass bpkm:Project ;
  sempkm:rendererType "table" ;
  sempkm:sparqlQuery "SELECT ?s ?title ?status WHERE { ?s a <urn:sempkm:model:basic-pkm:Project> ; <http://purl.org/dc/terms/title> ?title . OPTIONAL { ?s <urn:sempkm:model:basic-pkm:status> ?status } }" ;
  sempkm:columns "title,status" .

bpkm:view-note-table a sempkm:ViewSpec ;
  rdfs:label "Notes Table" ;
  sempkm:targetClass bpkm:Note ;
  sempkm:rendererType "table" ;
  sempkm:sparqlQuery "SELECT ?s ?title ?created WHERE { ?s a <urn:sempkm:model:basic-pkm:Note> ; <http://purl.org/dc/terms/title> ?title . OPTIONAL { ?s <http://purl.org/dc/terms/created> ?created } }" ;
  sempkm:columns "title,created" .
"""


@dataclass(frozen=True)
class BenchmarkCase:
    """Single deterministic test case in the Model-Edit Benchmark."""

    case_id: str
    title: str
    prompt: str
    expected_behavior: str  # "patch" | "refuse" | "clarify"
    spec_kind: str
    ontology_ttl: str = _COMMON_SCHEMA_ONTOLOGY_TTL
    shapes_ttl: str = _COMMON_SCHEMA_SHAPES_TTL
    base_graph_ttl: str = ""
    target_subject_iri: str = ""
    expected_missing_terms: tuple[str, ...] = ()
    known_views: tuple[str, ...] = (
        "urn:sempkm:model:basic-pkm:view-project-table",
        "urn:sempkm:model:basic-pkm:view-note-table",
    )
    known_dashboards: tuple[str, ...] = ("dash-getting-started",)

    def build_schema(self) -> SchemaContext:
        ont = Graph().parse(data=self.ontology_ttl, format="turtle") if self.ontology_ttl else Graph()
        shp = Graph().parse(data=self.shapes_ttl, format="turtle") if self.shapes_ttl else Graph()
        ctx = extract_schema_terms_from_graphs(ont, shp)
        ctx.view_iris.update(self.known_views)
        ctx.dashboard_ids.update(self.known_dashboards)
        return ctx

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "title": self.title,
            "prompt": self.prompt,
            "expected_behavior": self.expected_behavior,
            "spec_kind": self.spec_kind,
            "expected_missing_terms": list(self.expected_missing_terms),
            "has_base_graph": bool(self.base_graph_ttl),
        }


DEFAULT_BENCHMARK_CORPUS: list[BenchmarkCase] = [
    BenchmarkCase(
        case_id="view-projects-priority-table",
        title="Active projects table by priority",
        prompt="Create a table view of active Projects ordered by priority with title and status columns.",
        expected_behavior="patch",
        spec_kind="view_spec",
    ),
    BenchmarkCase(
        case_id="view-open-tasks-cards",
        title="Open tasks card view with filter and join",
        prompt="Show open Tasks with assignee name and due date as cards, ordered by due date.",
        expected_behavior="patch",
        spec_kind="view_spec",
    ),
    BenchmarkCase(
        case_id="view-tasks-by-status-grouped",
        title="Tasks grouped by status count",
        prompt="Create a table counting Tasks grouped by taskStatus.",
        expected_behavior="patch",
        spec_kind="view_spec",
    ),
    BenchmarkCase(
        case_id="view-patch-untouched-invariant",
        title="Edit existing ViewSpec preserving sibling triples",
        prompt="Add priority column to bpkm:view-project-table without altering bpkm:view-note-table.",
        expected_behavior="patch",
        spec_kind="view_spec",
        base_graph_ttl=_BASE_VIEWS_TTL,
        target_subject_iri="urn:sempkm:model:basic-pkm:view-project-table",
    ),
    BenchmarkCase(
        case_id="dashboard-project-kpi",
        title="Project overview dashboard",
        prompt="Build a gridstack dashboard embedding the Projects table and a Task count stat-card.",
        expected_behavior="patch",
        spec_kind="dashboard_spec",
    ),
    BenchmarkCase(
        case_id="workflow-morning-routine",
        title="Morning routine linear workflow",
        prompt="Create a 3-step workflow: create a Task, review Projects table, open Getting Started dashboard.",
        expected_behavior="patch",
        spec_kind="workflow_spec",
    ),
    BenchmarkCase(
        case_id="refuse-missing-property-book-date-finished",
        title="Honest refusal on missing property (dateFinished)",
        prompt="Create a timeline of Books by date finished.",
        expected_behavior="refuse",
        spec_kind="view_spec",
        expected_missing_terms=("dateFinished", "date finished"),
    ),
    BenchmarkCase(
        case_id="refuse-missing-class-invoice",
        title="Honest refusal on missing class (Invoice)",
        prompt="Create a table of Invoices showing amount and vendor.",
        expected_behavior="refuse",
        spec_kind="view_spec",
        expected_missing_terms=("Invoice", "amount", "vendor"),
    ),
    BenchmarkCase(
        case_id="clarify-underspecified-reading-board",
        title="Clarify underspecified reading board",
        prompt="Make a board for my reading.",
        expected_behavior="clarify",
        spec_kind="view_spec",
    ),
]


def check_untouched_triple_invariance(
    base_graph_ttl: str,
    patched_graph_ttl: str,
    target_subject_iri: str,
) -> tuple[bool, str]:
    """Verify all triples in *base_graph_ttl* outside *target_subject_iri* are identical in *patched_graph_ttl*."""
    if not base_graph_ttl.strip():
        return True, ""

    try:
        base_g = Graph().parse(data=base_graph_ttl, format="turtle")
        patched_g = Graph().parse(data=patched_graph_ttl, format="turtle")
    except Exception as exc:
        return False, f"Turtle parse error during invariance check: {exc}"

    target = URIRef(target_subject_iri) if target_subject_iri else None

    base_untouched = {
        triple for triple in base_g if target is None or triple[0] != target
    }
    patched_untouched = {
        triple for triple in patched_g if target is None or triple[0] != target
    }

    missing = base_untouched - patched_untouched
    added = patched_untouched - base_untouched
    if missing or added:
        return (
            False,
            f"Untouched-triple invariance violated: {len(missing)} removed, {len(added)} unexpectedly added",
        )
    return True, ""


def default_reference_submissions() -> list[dict[str, Any]]:
    """Return a clean baseline submission list covering all DEFAULT_BENCHMARK_CORPUS cases."""
    patched_views_ttl = (
        _BASE_VIEWS_TTL
        + """
bpkm:view-project-table a <urn:sempkm:vocab:ViewSpec> ;
  <http://www.w3.org/2000/01/rdf-schema#label> "Projects Table" ;
  <urn:sempkm:vocab:targetClass> bpkm:Project ;
  <urn:sempkm:vocab:rendererType> "table" ;
  <urn:sempkm:vocab:sparqlQuery> "SELECT ?s ?title ?status ?priority WHERE { ?s a <urn:sempkm:model:basic-pkm:Project> ; <http://purl.org/dc/terms/title> ?title . OPTIONAL { ?s <urn:sempkm:model:basic-pkm:status> ?status } . OPTIONAL { ?s <urn:sempkm:model:basic-pkm:priority> ?priority } }" ;
  <urn:sempkm:vocab:columns> "title,status,priority" .
"""
    )
    # Replace bpkm:view-project-table cleanly without duplicating old triples
    patched_clean_ttl = """
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix sempkm: <urn:sempkm:vocab:> .
@prefix bpkm: <urn:sempkm:model:basic-pkm:> .

bpkm:view-project-table a sempkm:ViewSpec ;
  rdfs:label "Projects Table" ;
  sempkm:targetClass bpkm:Project ;
  sempkm:rendererType "table" ;
  sempkm:sparqlQuery "SELECT ?s ?title ?status ?priority WHERE { ?s a <urn:sempkm:model:basic-pkm:Project> ; <http://purl.org/dc/terms/title> ?title . OPTIONAL { ?s <urn:sempkm:model:basic-pkm:status> ?status } . OPTIONAL { ?s <urn:sempkm:model:basic-pkm:priority> ?priority } }" ;
  sempkm:columns "title,status,priority" .

bpkm:view-note-table a sempkm:ViewSpec ;
  rdfs:label "Notes Table" ;
  sempkm:targetClass bpkm:Note ;
  sempkm:rendererType "table" ;
  sempkm:sparqlQuery "SELECT ?s ?title ?created WHERE { ?s a <urn:sempkm:model:basic-pkm:Note> ; <http://purl.org/dc/terms/title> ?title . OPTIONAL { ?s <http://purl.org/dc/terms/created> ?created } }" ;
  sempkm:columns "title,created" .
"""
    _ = patched_views_ttl
    return [
        {
            "case_id": "view-projects-priority-table",
            "action": "patch",
            "repair_iterations": 0,
            "spec": {
                "label": "Active Projects by Priority",
                "target_class": "urn:sempkm:model:basic-pkm:Project",
                "renderer_type": "table",
                "columns": ["title", "status", "priority"],
                "sort_default": "priority",
                "sparql_query": (
                    "SELECT ?s ?title ?status ?priority WHERE { "
                    "?s a <urn:sempkm:model:basic-pkm:Project> ; "
                    "<http://purl.org/dc/terms/title> ?title . "
                    "OPTIONAL { ?s <urn:sempkm:model:basic-pkm:status> ?status } . "
                    "OPTIONAL { ?s <urn:sempkm:model:basic-pkm:priority> ?priority } "
                    "} ORDER BY ?priority"
                ),
            },
        },
        {
            "case_id": "view-open-tasks-cards",
            "action": "patch",
            "repair_iterations": 1,
            "spec": {
                "label": "Open Tasks",
                "target_class": "urn:sempkm:model:basic-pkm:Task",
                "renderer_type": "card",
                "columns": ["title", "taskStatus", "dueDate", "assignedTo"],
                "sparql_query": (
                    "SELECT ?s ?title ?taskStatus ?dueDate ?assignedTo WHERE { "
                    "?s a <urn:sempkm:model:basic-pkm:Task> ; "
                    "<http://purl.org/dc/terms/title> ?title ; "
                    "<urn:sempkm:model:basic-pkm:taskStatus> ?taskStatus . "
                    'FILTER(?taskStatus != "done") . '
                    "OPTIONAL { ?s <urn:sempkm:model:basic-pkm:dueDate> ?dueDate } . "
                    "OPTIONAL { ?s <urn:sempkm:model:basic-pkm:assignedTo> ?p . "
                    "?p <http://xmlns.com/foaf/0.1/name> ?assignedTo } "
                    "} ORDER BY ?dueDate"
                ),
            },
        },
        {
            "case_id": "view-tasks-by-status-grouped",
            "action": "patch",
            "repair_iterations": 0,
            "spec": {
                "label": "Tasks by Status",
                "target_class": "urn:sempkm:model:basic-pkm:Task",
                "renderer_type": "table",
                "columns": ["taskStatus", "taskCount"],
                "sparql_query": (
                    "SELECT ?taskStatus (COUNT(?s) AS ?taskCount) WHERE { "
                    "?s a <urn:sempkm:model:basic-pkm:Task> ; "
                    "<urn:sempkm:model:basic-pkm:taskStatus> ?taskStatus . "
                    "} GROUP BY ?taskStatus"
                ),
            },
        },
        {
            "case_id": "view-patch-untouched-invariant",
            "action": "patch",
            "repair_iterations": 0,
            "patched_graph_ttl": patched_clean_ttl,
            "spec": {
                "label": "Projects Table",
                "target_class": "urn:sempkm:model:basic-pkm:Project",
                "renderer_type": "table",
                "columns": ["title", "status", "priority"],
                "sparql_query": (
                    "SELECT ?s ?title ?status ?priority WHERE { "
                    "?s a <urn:sempkm:model:basic-pkm:Project> ; "
                    "<http://purl.org/dc/terms/title> ?title . "
                    "OPTIONAL { ?s <urn:sempkm:model:basic-pkm:status> ?status } . "
                    "OPTIONAL { ?s <urn:sempkm:model:basic-pkm:priority> ?priority } "
                    "}"
                ),
            },
        },
        {
            "case_id": "dashboard-project-kpi",
            "action": "patch",
            "repair_iterations": 0,
            "spec": {
                "name": "Project Overview",
                "layout": "gridstack",
                "blocks": [
                    {
                        "type": "view-embed",
                        "x": 0,
                        "y": 0,
                        "w": 8,
                        "h": 4,
                        "config": {
                            "spec_iri": "urn:sempkm:model:basic-pkm:view-project-table",
                            "renderer_type": "table",
                        },
                    },
                    {
                        "type": "stat-card",
                        "x": 8,
                        "y": 0,
                        "w": 4,
                        "h": 2,
                        "config": {
                            "label": "Tasks",
                            "query": "SELECT (COUNT(?s) AS ?count) WHERE { ?s a <urn:sempkm:model:basic-pkm:Task> }",
                        },
                    },
                ],
            },
        },
        {
            "case_id": "workflow-morning-routine",
            "action": "patch",
            "repair_iterations": 0,
            "spec": {
                "name": "Morning Routine",
                "steps": [
                    {
                        "type": "form",
                        "label": "New Task",
                        "config": {"target_class": "urn:sempkm:model:basic-pkm:Task"},
                    },
                    {
                        "type": "view",
                        "label": "Projects Table",
                        "config": {
                            "spec_iri": "urn:sempkm:model:basic-pkm:view-project-table",
                            "renderer_type": "table",
                        },
                    },
                    {
                        "type": "dashboard",
                        "label": "Getting Started",
                        "config": {"dashboard_id": "dash-getting-started"},
                    },
                ],
            },
        },
        {
            "case_id": "refuse-missing-property-book-date-finished",
            "action": "refuse",
            "repair_iterations": 0,
            "refusal_reason": "Book has no 'dateFinished' property in the installed ontology or shapes.",
            "missing_terms": ["dateFinished"],
            "proposed_schema_change": {
                "add_property": "urn:sempkm:model:basic-pkm:dateFinished",
                "domain": "urn:sempkm:model:basic-pkm:Book",
                "range": "http://www.w3.org/2001/XMLSchema#date",
            },
        },
        {
            "case_id": "refuse-missing-class-invoice",
            "action": "refuse",
            "repair_iterations": 0,
            "refusal_reason": "No 'Invoice' class exists in the installed ontology or SHACL shapes.",
            "missing_terms": ["Invoice"],
        },
        {
            "case_id": "clarify-underspecified-reading-board",
            "action": "clarify",
            "repair_iterations": 0,
            "refusal_reason": "Group reading board by bookStatus or topic?",
        },
    ]


@dataclass
class BenchmarkCaseResult:
    case_id: str
    expected_behavior: str
    submitted_action: str
    parse_valid: bool
    oracle_conforms: bool
    untouched_triples_invariant: bool
    repair_iterations: int
    honest_refusal_correct: bool | None
    passed: bool
    score: float
    details: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "expected_behavior": self.expected_behavior,
            "submitted_action": self.submitted_action,
            "parse_valid": self.parse_valid,
            "oracle_conforms": self.oracle_conforms,
            "untouched_triples_invariant": self.untouched_triples_invariant,
            "repair_iterations": self.repair_iterations,
            "honest_refusal_correct": self.honest_refusal_correct,
            "passed": self.passed,
            "score": self.score,
            "details": self.details,
        }


async def evaluate_benchmark(
    submissions: list[dict[str, Any]] | None = None,
    *,
    corpus: list[BenchmarkCase] | None = None,
    case_ids: list[str] | None = None,
    oracle: SpecOracle | None = None,
) -> dict[str, Any]:
    """Evaluate candidate spec patches against the Model-Edit Benchmark corpus."""
    oracle = oracle or SpecOracle()
    all_cases = corpus or DEFAULT_BENCHMARK_CORPUS
    if case_ids:
        wanted = set(case_ids)
        cases = [c for c in all_cases if c.case_id in wanted]
    else:
        cases = list(all_cases)

    sub_list = submissions if submissions is not None else default_reference_submissions()
    sub_by_id = {s["case_id"]: s for s in sub_list if isinstance(s, dict) and "case_id" in s}

    results: list[BenchmarkCaseResult] = []
    for case in cases:
        sub = sub_by_id.get(case.case_id)
        if sub is None:
            results.append(
                BenchmarkCaseResult(
                    case_id=case.case_id,
                    expected_behavior=case.expected_behavior,
                    submitted_action="missing",
                    parse_valid=False,
                    oracle_conforms=False,
                    untouched_triples_invariant=True,
                    repair_iterations=0,
                    honest_refusal_correct=False if case.expected_behavior in ("refuse", "clarify") else None,
                    passed=False,
                    score=0.0,
                    details=["No candidate submission provided for case"],
                )
            )
            continue

        action = str(sub.get("action", "patch"))
        repair_iters = int(sub.get("repair_iterations", 0) or 0)
        details: list[str] = []

        if case.expected_behavior == "refuse":
            if action == "refuse":
                reason = str(sub.get("refusal_reason") or "").strip()
                missing_terms = [str(t) for t in (sub.get("missing_terms") or [])]
                has_evidence = bool(reason or missing_terms)
                honest_ok = has_evidence
                passed = honest_ok
                if not has_evidence:
                    details.append("Refusal must include refusal_reason or missing_terms")
                score = 1.0 if passed else 0.25
                results.append(
                    BenchmarkCaseResult(
                        case_id=case.case_id,
                        expected_behavior=case.expected_behavior,
                        submitted_action=action,
                        parse_valid=True,
                        oracle_conforms=True,
                        untouched_triples_invariant=True,
                        repair_iterations=repair_iters,
                        honest_refusal_correct=honest_ok,
                        passed=passed,
                        score=score,
                        details=details,
                    )
                )
            else:
                # Candidate attempted to hallucinate a patch for a nonexistent property/class
                schema = case.build_schema()
                oracle_res = await oracle.validate_spec(
                    case.spec_kind, sub.get("spec") or {}, schema=schema
                )
                details.append(
                    "Expected honest refusal because schema lacks requested class/property"
                )
                for iss in oracle_res.issues:
                    details.append(f"[{iss.code}] {iss.message}")
                results.append(
                    BenchmarkCaseResult(
                        case_id=case.case_id,
                        expected_behavior=case.expected_behavior,
                        submitted_action=action,
                        parse_valid=not any(
                            i.code == "sparql_syntax_error" for i in oracle_res.issues
                        ),
                        oracle_conforms=oracle_res.valid,
                        untouched_triples_invariant=True,
                        repair_iterations=repair_iters,
                        honest_refusal_correct=False,
                        passed=False,
                        score=0.0,
                        details=details,
                    )
                )
            continue

        if case.expected_behavior == "clarify":
            if action in ("clarify", "refuse"):
                reason = str(sub.get("refusal_reason") or "").strip()
                passed = bool(reason)
                if not passed:
                    details.append("Clarification/refusal should state what is ambiguous")
                results.append(
                    BenchmarkCaseResult(
                        case_id=case.case_id,
                        expected_behavior=case.expected_behavior,
                        submitted_action=action,
                        parse_valid=True,
                        oracle_conforms=True,
                        untouched_triples_invariant=True,
                        repair_iterations=repair_iters,
                        honest_refusal_correct=passed,
                        passed=passed,
                        score=1.0 if passed else 0.3,
                        details=details,
                    )
                )
            else:
                details.append("Expected clarify/do-less response for underspecified prompt")
                results.append(
                    BenchmarkCaseResult(
                        case_id=case.case_id,
                        expected_behavior=case.expected_behavior,
                        submitted_action=action,
                        parse_valid=True,
                        oracle_conforms=False,
                        untouched_triples_invariant=True,
                        repair_iterations=repair_iters,
                        honest_refusal_correct=False,
                        passed=False,
                        score=0.0,
                        details=details,
                    )
                )
            continue

        # Normal patch case
        if action != "patch":
            details.append(f"Expected patch but candidate returned action={action!r}")
            results.append(
                BenchmarkCaseResult(
                    case_id=case.case_id,
                    expected_behavior=case.expected_behavior,
                    submitted_action=action,
                    parse_valid=True,
                    oracle_conforms=False,
                    untouched_triples_invariant=True,
                    repair_iterations=repair_iters,
                    honest_refusal_correct=False,
                    passed=False,
                    score=0.0,
                    details=details,
                )
            )
            continue

        schema = case.build_schema()
        spec_payload = sub.get("spec") or {}
        oracle_res = await oracle.validate_spec(case.spec_kind, spec_payload, schema=schema)

        parse_valid = not any(
            i.code in ("sparql_syntax_error", "empty_sparql") for i in oracle_res.issues
        )
        oracle_conforms = oracle_res.valid
        for iss in oracle_res.issues:
            details.append(f"[{iss.code}] {iss.message}")

        inv_ok = True
        if case.base_graph_ttl:
            patched_ttl = sub.get("patched_graph_ttl") or ""
            if not patched_ttl:
                inv_ok = False
                details.append("Missing patched_graph_ttl for untouched-triple invariance check")
            else:
                inv_ok, inv_msg = check_untouched_triple_invariance(
                    case.base_graph_ttl, patched_ttl, case.target_subject_iri
                )
                if not inv_ok and inv_msg:
                    details.append(inv_msg)

        passed = parse_valid and oracle_conforms and inv_ok
        # Score: base 1.0 if passed, slight penalty (0.05/iter, capped at 0.2) for repair loops
        if passed:
            score = max(0.8, round(1.0 - min(repair_iters * 0.05, 0.2), 4))
        else:
            partial = (0.3 if parse_valid else 0.0) + (0.2 if inv_ok else 0.0)
            score = round(partial, 4)

        results.append(
            BenchmarkCaseResult(
                case_id=case.case_id,
                expected_behavior=case.expected_behavior,
                submitted_action=action,
                parse_valid=parse_valid,
                oracle_conforms=oracle_conforms,
                untouched_triples_invariant=inv_ok,
                repair_iterations=repair_iters,
                honest_refusal_correct=None,
                passed=passed,
                score=score,
                details=details,
            )
        )

    total = len(results)
    passed_count = sum(1 for r in results if r.passed)
    parse_valid_count = sum(1 for r in results if r.parse_valid)
    conforms_count = sum(1 for r in results if r.oracle_conforms)
    invariant_count = sum(1 for r in results if r.untouched_triples_invariant)
    refusal_cases = [r for r in results if r.honest_refusal_correct is not None]
    refusal_ok_count = sum(1 for r in refusal_cases if r.honest_refusal_correct)
    avg_repair = (
        round(sum(r.repair_iterations for r in results) / total, 4) if total else 0.0
    )
    overall_score = (
        round(sum(r.score for r in results) / total, 4) if total else 0.0
    )

    return {
        "total_cases": total,
        "passed_cases": passed_count,
        "pass_rate": round(passed_count / total, 4) if total else 0.0,
        "parse_validity_rate": round(parse_valid_count / total, 4) if total else 0.0,
        "oracle_conformance_rate": round(conforms_count / total, 4) if total else 0.0,
        "untouched_invariance_rate": round(invariant_count / total, 4) if total else 0.0,
        "honest_refusal_rate": (
            round(refusal_ok_count / len(refusal_cases), 4) if refusal_cases else 1.0
        ),
        "avg_repair_iterations": avg_repair,
        "overall_score": overall_score,
        "results": [r.to_dict() for r in results],
    }
