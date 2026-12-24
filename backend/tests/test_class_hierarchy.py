"""Models that build on each other: subclass lookups, derived values, any-direction links."""

import json
from types import SimpleNamespace

import pyshacl
import pytest
from rdflib import Dataset, Graph, Literal, URIRef
from rdflib.namespace import RDF, RDFS

from app.browser._wikilinks import pick_wikilink_predicate
from app.dashboard.object_pages import related_iris
from app.dashboard.sections import _limit_to
from app.events.store import EventStore, Operation
from app.models.manifest import DerivedPropertyDef
from app.rdf.namespaces import CURRENT_GRAPH
from app.services import class_hierarchy, derived_values

A, B, C = "urn:t:Work", "urn:t:Errand", "urn:t:Call"


class Store:
    """Triplestore stand-in: rdflib with the client's transaction methods."""

    def __init__(self, *triples):
        self.ds = Dataset()
        for t in triples:
            self.current.add(t)

    @property
    def current(self):
        return self.ds.graph(URIRef(CURRENT_GRAPH))

    async def query(self, sparql):
        return json.loads(self.ds.query(sparql).serialize(format="json"))

    async def begin_transaction(self):
        return "txn"

    async def transaction_update(self, _txn, sparql):
        self.ds.update(sparql)

    async def transaction_query(self, _txn, sparql):
        return await self.query(sparql)

    async def commit_transaction(self, _txn):
        pass

    async def rollback_transaction(self, _txn):
        pass


@pytest.fixture(autouse=True)
def hierarchy():
    graph = Graph()
    graph.add((URIRef(B), RDFS.subClassOf, URIRef(A)))
    graph.add((URIRef(C), RDFS.subClassOf, URIRef(B)))

    async def load():
        return graph

    class_hierarchy.configure(load)
    yield
    class_hierarchy.configure(None)
    derived_values.configure(None)


async def test_classes_below_and_above():
    assert await class_hierarchy.subclasses(A) == [A, C, B]
    assert await class_hierarchy.with_superclasses({C}) == {A, B, C}
    class_hierarchy.configure(None)
    assert await class_hierarchy.subclasses(A) == [A]


@pytest.mark.parametrize("where", [
    "?s a <urn:t:Work> ; <urn:t:title> ?title .",
    "?s <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> <urn:t:Work> . ?s <urn:t:title> ?title",
    "?s <urn:t:title> ?title . ?s a <urn:t:Work>",
])
async def test_view_query_includes_subclasses_once(where):
    s, both = URIRef("urn:x:1"), URIRef("urn:x:2")
    store = Store(
        (s, RDF.type, URIRef(C)), (s, URIRef("urn:t:title"), Literal("Call")),
        (both, RDF.type, URIRef(A)), (both, RDF.type, URIRef(B)), (both, URIRef("urn:t:title"), Literal("Both")),
        (URIRef("urn:x:3"), RDF.type, URIRef("urn:t:Other")), (URIRef("urn:x:3"), URIRef("urn:t:title"), Literal("No")),
    )
    query = f"SELECT ?s ?title FROM <{CURRENT_GRAPH}> WHERE {{ {where} }}"
    rows = (await store.query(await class_hierarchy.include_subclasses(query, A)))["results"]["bindings"]
    assert sorted(r["title"]["value"] for r in rows) == ["Both", "Call"]


async def test_construct_template_and_leaf_classes_are_left_alone():
    q = "CONSTRUCT { ?s a <urn:t:Work> } WHERE { ?s a <urn:t:Work> }"
    out = await class_hierarchy.include_subclasses(q, A)
    assert out.startswith("CONSTRUCT { ?s a <urn:t:Work> } WHERE { { SELECT")
    assert await class_hierarchy.include_subclasses(q, C) == q


async def test_wikilink_uses_a_property_that_expects_the_parent_class():
    form = SimpleNamespace(properties=[SimpleNamespace(path="urn:t:about", target_class=A, max_count=None)])
    assert await pick_wikilink_predicate(None, None, "urn:x:n", {C}, source_form=form) == "urn:t:about"


def test_validation_accepts_a_subclass_where_the_parent_is_expected():
    shapes = Graph().parse(format="turtle", data="""
        @prefix sh: <http://www.w3.org/ns/shacl#> .
        <urn:t:S> a sh:NodeShape ; sh:targetClass <urn:t:Note> ;
            sh:property [ sh:path <urn:t:about> ; sh:class <urn:t:Work> ] .""")
    data = Graph().parse(format="turtle", data="<urn:x:n> a <urn:t:Note> ; <urn:t:about> <urn:x:c> . <urn:x:c> a <urn:t:Call> .")
    ontology = Graph().parse(format="turtle", data="""
        @prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
        <urn:t:Call> rdfs:subClassOf <urn:t:Errand> . <urn:t:Errand> rdfs:subClassOf <urn:t:Work> .""")
    assert pyshacl.validate(data, shacl_graph=shapes, ont_graph=ontology, advanced=True)[0]
    assert not pyshacl.validate(data, shacl_graph=shapes, advanced=True)[0]


async def test_linked_match_reads_properties_and_edges_both_ways():
    u = URIRef
    store = Store(
        (u("urn:x:o"), u("urn:t:p"), u("urn:x:out")), (u("urn:x:in"), u("urn:t:p"), u("urn:x:o")),
        (u("urn:x:e"), u("urn:sempkm:source"), u("urn:x:note")), (u("urn:x:e"), u("urn:sempkm:target"), u("urn:x:o")),
        (u("urn:x:e"), RDF.type, u("urn:sempkm:Edge")),
        (u("urn:x:comment"), u("urn:sempkm:commentOn"), u("urn:x:o")), (u("urn:x:comment"), RDF.type, u("urn:sempkm:Comment")),
        (u("urn:x:out"), RDF.type, u("urn:t:Other")), (u("urn:x:in"), RDF.type, u(C)), (u("urn:x:note"), RDF.type, u("urn:t:Note")),
    )
    assert await related_iris(store, {"linked": True}, "urn:x:o") == {"urn:x:out", "urn:x:in", "urn:x:note"}
    assert await related_iris(store, {"linked": True, "types": [A]}, "urn:x:o") == {"urn:x:in"}
    assert await related_iris(store, {"linked": True, "not_types": [A]}, "urn:x:o") == {"urn:x:out", "urn:x:note"}


def test_short_subject_lists_go_into_the_query():
    assert _limit_to("SELECT ?s WHERE { ?s ?p ?o }", {"urn:x:1"}) == "SELECT ?s WHERE { VALUES ?s { <urn:x:1> } ?s ?p ?o }"
    many = {f"urn:x:{i}" for i in range(300)}
    assert _limit_to("SELECT ?s WHERE { ?s ?p ?o }", many) == "SELECT ?s WHERE { ?s ?p ?o }"


def _derive():
    manifest = SimpleNamespace(prefixes={"t": "urn:t:"}, derived_properties=[DerivedPropertyDef(
        target_class="t:Errand", property="t:state", default="todo",
        rules=[{"when": {"t:finished": "true"}, "value": "done"}, {"when": {"t:phase": "Waiting"}, "value": "blocked"}])])

    async def load():
        return derived_values.from_manifest(manifest)

    derived_values.configure(load)


def _op(inserts=(), deletes=()):
    return Operation("test", ["urn:x:1"], "test", list(inserts), list(inserts), [], list(deletes))


async def test_derived_value_follows_every_change():
    _derive()
    s, state, phase, finished = (URIRef(i) for i in ("urn:x:1", "urn:t:state", "urn:t:phase", "urn:t:finished"))
    store = Store()
    events = EventStore(store)

    def value():
        return [str(o) for o in store.current.objects(s, state)]

    result = await events.commit([_op([(s, RDF.type, URIRef(B))])])
    assert value() == ["todo"]
    assert (s, state, Literal("todo")) in store.ds.graph(result.event_iri)
    await events.commit([_op([(s, phase, Literal("Waiting"))])])
    assert value() == ["blocked"]
    await events.commit_bulk([_op([(s, finished, Literal(True))])])
    assert value() == ["done"]
    await events.commit([_op([(s, state, Literal("in-progress"))])])
    assert value() == ["done"], "a direct edit is overwritten"
    await events.commit([_op(deletes=list(store.current))])
    assert value() == []


async def test_other_classes_are_not_touched():
    _derive()
    store = Store()
    await EventStore(store).commit([_op([(URIRef("urn:x:1"), RDF.type, URIRef(A)), (URIRef("urn:x:1"), URIRef("urn:t:finished"), Literal(True))])])
    assert not list(store.current.objects(URIRef("urn:x:1"), URIRef("urn:t:state")))
