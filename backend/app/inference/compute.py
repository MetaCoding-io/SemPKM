"""Works out inferred triples. Executed in the RDF worker process, so imports stay light."""

import owlrl
import pyshacl
from rdflib import BNode, Graph, Literal

from app.inference.entailments import classify_entailment, filter_by_enabled
from app.rdf.worker import TurtleDocs, parse_turtle

Triple = tuple
Typed = list[tuple[Triple, str]]


def _run_rules(working: Graph, rules: Graph) -> set[Triple]:
    """Add the results of every sh:rule to *working* and return the new triples.

    Unlike OWL results, a rule's literals are kept: the model asked for them.
    """
    if len(rules) == 0:
        return set()
    before = set(working)
    expanded = pyshacl.shacl_rules(working, shacl_graph=rules, advanced=True, iterate_rules=True)
    new = set(expanded) - before
    for triple in new:
        working.add(triple)
    return {
        (s, p, o) for s, p, o in new
        if not isinstance(s, (BNode, Literal)) and not isinstance(o, BNode)
    }


def infer(data: Graph, ontology: Graph, rules: Graph, enabled_types: set[str]) -> Typed:
    """OWL 2 RL closure plus the models' own rules, as (triple, entailment type) pairs."""
    known = set(data) | set(ontology)
    working = Graph()
    for triple in known:
        working.add(triple)
    owlrl.DeductiveClosure(owlrl.OWLRL_Semantics).expand(working)

    # OWL reasoning says a lot about literals and blank nodes that nobody asked for.
    new = {
        (s, p, o) for s, p, o in set(working) - known
        if not isinstance(s, (BNode, Literal)) and not isinstance(o, (BNode, Literal))
    }
    from_rules = _run_rules(working, rules) - known if "sh:rule" in enabled_types else set()

    typed = [(triple, "sh:rule") for triple in from_rules]
    for triple in new - from_rules:
        etype = classify_entailment(*triple, ontology)
        if etype is not None:
            typed.append((triple, etype))
    return filter_by_enabled(typed, enabled_types)


def run_infer(
    data: TurtleDocs, ontology: TurtleDocs, rules: TurtleDocs, enabled_types: set[str]
) -> Typed:
    """:func:`infer` for Turtle input."""
    return infer(parse_turtle(data), parse_turtle(ontology), parse_turtle(rules), enabled_types)


def run_rules_after(
    data: TurtleDocs, ontology: TurtleDocs, rules: TurtleDocs, inferred: set[Triple]
) -> list[Triple]:
    """New triples from the models' rules, given what another engine already inferred."""
    working = parse_turtle([*data, *ontology])
    for triple in inferred:
        working.add(triple)
    known = set(working)
    return sorted(_run_rules(working, parse_turtle(rules)) - known)
