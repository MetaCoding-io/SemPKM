"""After any change, the incremental engine agrees with a full owlrl run on the new data."""

import random
from pathlib import Path

import pytest
from rdflib import Graph, URIRef
from rdflib.namespace import OWL, RDF

from app.inference.compute import infer
from app.inference.entailments import ENTAILMENT_TYPES
from app.inference.incremental import Engine, Unsupported, load, update

MODELS = Path(__file__).resolve().parents[2] / "models"
ALONE = [(p.parent.name,) for p in sorted(MODELS.glob("*/manifest.yaml"))]
DEFAULT = {"owl:inverseOf", "sh:rule"}


def read(names, folder):
    graph = Graph()
    for name in names:
        for path in sorted((MODELS / name / folder).glob("*")):
            fmt = {".jsonld": "json-ld", ".ttl": "turtle"}.get(path.suffix)
            if fmt and not path.name.startswith("james"):
                graph.parse(str(path), format=fmt)
    return graph


def as_graph(triples):
    graph = Graph()
    for triple in triples:
        graph.add(triple)
    return graph


def changes(data: set, derived: dict, rng: random.Random):
    """Edits a person could make: remove a link, retarget it, add one, delete an object."""
    links = sorted(t for t in data if isinstance(t[2], URIRef) and t[1] != RDF.type)
    things = sorted({s for s, p, _ in data if p == RDF.type and isinstance(s, URIRef)}) or [URIRef("urn:t:x")]
    if not links:
        links = [(rng.choice(things), URIRef("urn:t:related"), rng.choice(things))]
        yield set(), set(links)
    s, p, o = rng.choice(links)
    yield {(s, p, o)}, set()
    s, p, o = rng.choice(links)
    yield {(s, p, o)}, {(s, p, rng.choice([x[2] for x in links if x[1] == p]))}
    s, p, o = rng.choice(links)
    yield set(), {(rng.choice([x[0] for x in links if x[1] == p]), p, o)}
    gone = rng.choice(things)
    yield {t for t in data if gone in (t[0], t[2])}, set()
    # Type a value where a rule would derive one, then take it away again.
    by_rule = sorted(t for t, etype in derived.items() if etype == "sh:rule")
    if by_rule:
        s, p, o = rng.choice(by_rule)
        typed = (s, p, rng.choice([t[2] for t in by_rule if t[1] == p] + things))
        yield set(), {typed}
        yield {typed}, set()


@pytest.mark.parametrize("names,enabled", [
    *[(names, DEFAULT) for names in ALONE],
    (("ppv", "basic-pkm", "crm"), DEFAULT),
    (("ppv", "basic-pkm"), set(ENTAILMENT_TYPES)),
], ids=lambda v: "+".join(v) if isinstance(v, tuple) else str(len(v)))
def test_agrees_with_a_full_run(names, enabled):
    rng = random.Random("+".join(names))
    ontology, rules = read(names, "ontology"), read(names, "rules")
    data = set(read(names, "seed"))
    engine = Engine(as_graph(data), ontology, rules, enabled)
    assert engine.result == dict(infer(as_graph(data), ontology, rules, enabled))

    for removed, added in changes(data, engine.result, rng):
        before = dict(engine.result)
        new, gone = engine.change(removed, added)
        data = (data - removed) | added
        assert engine.result == dict(infer(as_graph(data), ontology, rules, enabled)), (removed, added)
        # What it reports is exactly the difference.
        for triple in gone:
            del before[triple]
        assert before | dict(new) == engine.result


P = """@prefix ppv: <urn:sempkm:model:ppv:> . @prefix bpkm: <urn:sempkm:model:basic-pkm:> . @prefix : <urn:t:> .
:g ppv:valueGoal :v . :v ppv:pillar :health . :g2 ppv:valueGoal :v2 . :v2 ppv:pillar :wealth .
:p a ppv:Project ; ppv:goalOutcome :g . :a a ppv:ActionItem ; bpkm:taskProject :p .
"""


def test_every_step_of_the_ppv_chain_moves_the_action():
    names = ("ppv", "basic-pkm")
    ontology, rules = read(names, "ontology"), read(names, "rules")
    base = set(Graph().parse(data=P))
    t = lambda s, p, o: (URIRef(f"urn:t:{s}"), URIRef(f"urn:sempkm:model:{p}"), URIRef(f"urn:t:{o}"))
    a, pillar = URIRef("urn:t:a"), URIRef("urn:sempkm:model:ppv:pillar")
    steps = {
        "goal of the project": (t("p", "ppv:goalOutcome", "g"), t("p", "ppv:goalOutcome", "g2"), "wealth"),
        "value of the goal": (t("g", "ppv:valueGoal", "v"), t("g", "ppv:valueGoal", "v2"), "wealth"),
        "pillar of the value": (t("v", "ppv:pillar", "health"), t("v", "ppv:pillar", "wealth"), "wealth"),
        "typed pillar on the project": (None, t("p", "ppv:pillar", "mine"), "mine"),
        "project removed": (t("a", "basic-pkm:taskProject", "p"), None, None),
        "typed pillar on the action": (None, t("a", "ppv:pillar", "mine"), None),
    }
    for name, (removed, added, expected) in steps.items():
        engine = Engine(as_graph(base), ontology, rules, DEFAULT)
        engine.change({removed} - {None}, {added} - {None})
        found = [str(o)[6:] for s, p, o in engine.result if (s, p) == (a, pillar)]
        assert found == ([expected] if expected else []), name


def test_hands_over_what_it_cannot_follow():
    data, ontology, rules = Graph().parse(data=P), read(("ppv",), "ontology"), read(("ppv",), "rules")
    ontology.add((URIRef("urn:t:q"), RDF.type, OWL.TransitiveProperty))
    with pytest.raises(Unsupported):
        Engine(data, ontology, rules, DEFAULT)


def test_worker_state_is_only_used_when_it_matches():
    names = ("ppv", "basic-pkm")
    model = [[read(names, f).serialize(format="turtle")] for f in ("ontology", "rules")]
    assert load("1", [P], *model, DEFAULT)
    changed = [P.split(":g ppv")[0] + ":p a ppv:Project ; ppv:goalOutcome :g2 ."]
    assert update("other", "2", {"urn:t:p"}, changed, DEFAULT) is None
    assert update("1", "2", {"urn:t:p"}, changed, {"sh:rule"}) is None
    new, gone = update("1", "2", {"urn:t:p"}, changed, DEFAULT)
    assert {str(o) for (s, p, o), _ in new if str(p).endswith("pillar")} == {"urn:t:wealth"}
    assert {str(o) for s, p, o in gone if str(p).endswith("pillar")} == {"urn:t:health"}
    assert update("1", "3", {"urn:t:p"}, changed, DEFAULT) is None
