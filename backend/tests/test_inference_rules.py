"""Shipped rules produce stored results, and stored results follow the data."""

from pathlib import Path

import pytest
import pytest_asyncio
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import XSD
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.base import Base
from app.inference.compute import run_infer
from app.inference.models import InferenceTripleState
from app.inference.service import InferenceService, _object_term, _object_text
from app.rdf.namespaces import INFERRED_GRAPH

MODELS = Path(__file__).resolve().parents[2] / "models"
PREFIXES = """
@prefix crm: <urn:sempkm:model:crm:> . @prefix ppv: <urn:sempkm:model:ppv:> .
@prefix bpkm: <urn:sempkm:model:basic-pkm:> . @prefix schema: <https://schema.org/> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> . @prefix : <urn:t:> .
"""


def _docs(*models: str):
    ontology, rules = Graph(), []
    for model in models:
        ontology.parse(str(MODELS / f"{model}/ontology/{model}.jsonld"), format="json-ld")
        rules.append((MODELS / f"{model}/rules/{model}.ttl").read_text())
    return [ontology.serialize(format="turtle")], rules


def _derived(data: str, *models: str) -> set[tuple[str, str, str]]:
    ontology, rules = _docs(*models)
    found = run_infer([PREFIXES + data], ontology, rules, {"sh:rule"})
    return {(str(s).removeprefix("urn:t:"), str(p).rsplit(":", 1)[-1].rsplit("/", 1)[-1],
             str(o).removeprefix("urn:t:")) for (s, p, o), _ in found}


# One case per shipped sh:rule: model, data, expected result.
CASES = {
    "ProjectRelatedNoteRule": (("basic-pkm",), ":n a bpkm:Note ; bpkm:relatedProject :p .", {("p", "hasRelatedNote", "n")}),
    "TaskProjectDenormRule": (
        ("basic-pkm",), ":t a bpkm:Task ; bpkm:milestone :m . :m bpkm:milestoneProject :p .", {("t", "taskProject", "p")}),
    "LastContactedDeriveShape": (
        ("crm",),
        ':amy a crm:Contact . :bob a crm:Contact .'
        ':i a crm:Interaction ; crm:withContact :amy ; crm:interactionDate "2026-01-05"^^xsd:date .'
        ':j a crm:Interaction ; crm:withContact :amy ; crm:interactionDate "2026-03-09"^^xsd:date .'
        ':k a crm:Interaction ; crm:withContact :bob ; crm:interactionDate "2026-02-02"^^xsd:date .',
        {("amy", "lastContactedDate", "2026-03-09"), ("bob", "lastContactedDate", "2026-02-02")}),
    "ProjectPillarDenormRule": (
        ("ppv", "basic-pkm"),
        ":p a ppv:Project ; ppv:goalOutcome :g . :g ppv:valueGoal :v . :v ppv:pillar :health .",
        {("p", "pillar", "health")}),
    "ActionItemPillarDenormRule": (
        ("ppv", "basic-pkm"),
        ":a a ppv:ActionItem ; bpkm:taskProject :p . :p a ppv:Project ; ppv:goalOutcome :g ."
        ":g ppv:valueGoal :v . :v ppv:pillar :health .",
        {("p", "pillar", "health"), ("a", "pillar", "health")}),
    "PillarScoreDateDenormRule": (
        ("ppv",), ':s a ppv:PillarScore ; ppv:weeklyReview :w . :w schema:startDate "2026-03-02"^^xsd:date .',
        {("s", "startDate", "2026-03-02")}),
}


@pytest.mark.parametrize("name", CASES)
def test_shipped_rule_produces_its_result(name):
    models, data, expected = CASES[name]
    assert expected <= _derived(data, *models)


def test_every_shipped_rule_has_a_case():
    sh_rule = URIRef("http://www.w3.org/ns/shacl#rule")
    shipped = {
        str(shape).rsplit(":", 1)[-1]
        for path in MODELS.glob("*/rules/*.ttl")
        for shape in Graph().parse(str(path)).subjects(sh_rule)
    }
    assert shipped == set(CASES)


@pytest.mark.parametrize("term", [
    URIRef("urn:t:a"), Literal("2026-03-09", datatype=XSD.date), Literal('say "hi"\nthere\\', lang="en"), Literal(""),
])
def test_objects_survive_the_state_table(term):
    assert _object_term(_object_text(term)) == term


class Store:
    """A triplestore client over in-memory graphs that records its updates."""

    def __init__(self, data: str, *models: str):
        self.ontology, self.rules = _docs(*models)
        self.data, self.inferred, self.updates = data, Graph(identifier=INFERRED_GRAPH), []

    async def query(self, sparql):
        return {"results": {"bindings": [{"modelId": {"value": "m"}}]}}

    async def construct(self, sparql):
        if ":ontology>" in sparql:
            return self.ontology[0]
        if ":rules>" in sparql:
            return "\n".join(self.rules)
        if INFERRED_GRAPH in sparql:
            return self.inferred.serialize(format="turtle")
        data = Graph().parse(data=PREFIXES + self.data)
        if "VALUES" in sparql:
            for triple in [t for t in data if f"<{t[0]}>" not in sparql]:
                data.remove(triple)
        return data.serialize(format="turtle")

    async def update(self, sparql):
        self.updates.append(sparql)
        self.inferred.update(sparql.replace(f"GRAPH <{INFERRED_GRAPH}> {{", "").replace("\n} }", "\n}"))


@pytest_asyncio.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("background", [False, True])
async def test_results_follow_the_data_and_keep_decisions(db, background):
    goals = ":g ppv:valueGoal :v . :v ppv:pillar :health . :g2 ppv:valueGoal :v2 . :v2 ppv:pillar :wealth ."
    store = Store(goals + ":p a ppv:Project ; ppv:goalOutcome :g . :a a ppv:ActionItem ; bpkm:taskProject :p .", "ppv", "basic-pkm")
    service = InferenceService(store, db, None)
    pillar = URIRef("urn:sempkm:model:ppv:pillar")

    async def run(*subjects):
        if background:
            result = await service.refresh({"sh:rule": True}, frozenset(f"urn:t:{s}" for s in subjects))
            assert result.engine == "incremental"
        else:
            result = await service.run_inference({"sh:rule": True}, log_event=False)
        await db.commit()
        return result

    def pillars():
        return {str(s)[6:]: str(o)[6:] for s, o in store.inferred.subject_objects(pillar)}

    first = await run()
    assert pillars() == {"p": "health", "a": "health"}
    assert first.added == first.new_count == 2

    # Nothing changed: nothing is written.
    store.updates.clear()
    again = await run()
    assert (again.added, again.removed, store.updates) == (0, 0, [])

    # Moving the project moves the action too, in one update, and forgets the old rows.
    store.data = store.data.replace("ppv:goalOutcome :g .", "ppv:goalOutcome :g2 .")
    moved = await run("p")
    assert pillars() == {"p": "wealth", "a": "wealth"}
    assert (moved.added, moved.removed, len(store.updates)) == (2, 2, 1)
    rows = (await db.execute(select(InferenceTripleState))).scalars().all()
    assert {r.object_iri for r in rows} == {"urn:t:wealth"}

    # A dismissed result stays out.
    row = next(r for r in rows if r.subject_iri == "urn:t:a")
    await service.dismiss_triple(row.triple_hash)
    result = await run()
    assert pillars() == {"p": "wealth"}
    assert background or result.preserved_dismissed == 1

    # A typed pillar wins over the derived one; deleting the project removes both.
    store.data += " :p ppv:pillar :mine ."
    await run("p")
    assert "p" not in pillars()
    store.data = goals
    await run("p", "a")
    assert len(store.inferred) == 0
