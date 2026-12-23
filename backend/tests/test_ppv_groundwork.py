"""PPV project progress, shared parents and quarter links, using the shipped view queries."""

import json
from pathlib import Path

import pytest
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import DCTERMS, RDF

PPV = "urn:sempkm:model:ppv:"
MODEL = Path(__file__).resolve().parents[2] / "models/ppv"


def query(view_id):
    graph = json.loads((MODEL / "views/ppv.jsonld").read_text())["@graph"]
    return next(n for n in graph if n["@id"] == f"ppv:{view_id}")["sempkm:sparqlQuery"]


INHERITED = {"project": "urn:sempkm:model:basic-pkm:taskProject"}


def add(g, kind, name, **props):
    iri = URIRef(f"urn:t:{name}")
    g.add((iri, RDF.type, URIRef(PPV + kind)))
    g.add((iri, DCTERMS.title, Literal(name)))
    for prop, values in props.items():
        for value in values if isinstance(values, list) else [values]:
            g.add((iri, URIRef(INHERITED.get(prop, PPV + prop)), value if isinstance(value, URIRef) else Literal(value)))
    return iri


def rows(g, view_id):
    return {str(r.title): r for r in g.query(query(view_id))}


@pytest.mark.parametrize("view_id", ["view-project-table", "view-project-kanban"])
def test_progress_is_calculated_from_actions(view_id):
    g = Graph()
    p = add(g, "Project", "p", progress=90)
    for name, extra in (("a", {"done": True}), ("b", {"done": False}), ("c", {})):
        add(g, "ActionItem", name, project=p, **extra)
    row = rows(g, view_id)["p"]
    assert int(row.progress) == 33
    if view_id == "view-project-table":
        assert int(row.remaining) == 2


def test_progress_is_blank_without_actions_and_ignores_old_typed_values():
    g = Graph()
    add(g, "Project", "typed", progress=40)
    row = rows(g, "view-project-table")["typed"]
    assert row.progress is None and int(row.remaining) == 0


def test_projects_have_no_typed_progress_field():
    graph = json.loads((MODEL / "shapes/ppv.jsonld").read_text())["@graph"]
    shape = next(n for n in graph if n["@id"] == "ppv:ProjectShape")
    assert "ppv:progress" not in {p["sh:path"]["@id"] for p in shape["sh:property"]}


def test_several_parents_stay_on_one_row_and_do_not_skew_progress():
    g = Graph()
    goals = [add(g, "GoalOutcome", n) for n in ("g1", "g2")]
    p = add(g, "Project", "p", goalOutcome=goals)
    add(g, "ActionItem", "a", project=p, done=True)
    add(g, "ActionItem", "b", project=p, done=False)
    result = list(g.query(query("view-project-table")))
    assert len(result) == 1
    assert set(str(result[0].goalTitles).split(", ")) == {"g1", "g2"}
    assert int(result[0].progress) == 50


def test_quarter_link_has_no_domain():
    """A domain would make the reasoner type goals and projects as something else."""
    graph = json.loads((MODEL / "ontology/ppv.jsonld").read_text())["@graph"]
    prop = next(n for n in graph if n["@id"] == "ppv:targetQuarter")
    assert "rdfs:domain" not in prop
