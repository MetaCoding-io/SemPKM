"""Tests for the daily-checkin block, run against the shipped PPV config."""

import json
from datetime import date
from pathlib import Path

import pytest
from rdflib import Dataset, Literal, URIRef
from rdflib.namespace import DCTERMS, RDF, XSD

from app.dashboard.checkin import load_checkin, percent_done, validate_checkin_config
from app.rdf.namespaces import CURRENT_GRAPH

PPV = "urn:sempkm:model:ppv:"
BASE = "https://example.org/data/"
ROOT = Path(__file__).resolve().parents[2]
DAY = date(2026, 3, 10)


@pytest.fixture
def config():
    dashboards = json.loads((ROOT / "models/ppv/dashboards/ppv.json").read_text())
    dashboards = dashboards if isinstance(dashboards, list) else dashboards["dashboards"]
    zone = next(d for d in dashboards if d["name"] == "Action Zone")
    return zone["blocks"][0]["config"]


class FakeClient:
    """Runs the real SPARQL against an in-memory dataset."""

    def __init__(self):
        self.ds = Dataset()
        self.g = self.ds.graph(URIRef(CURRENT_GRAPH))

    async def query(self, sparql):
        return json.loads(self.ds.query(sparql).serialize(format="json"))

    def habit(self, name, order, tracked=True):
        iri = URIRef(f"urn:h:{name}")
        self.g.add((iri, RDF.type, URIRef(PPV + "Habit")))
        self.g.add((iri, DCTERMS.title, Literal(name)))
        self.g.add((iri, URIRef(PPV + "trackDaily"), Literal(tracked)))
        self.g.add((iri, URIRef(PPV + "sortOrder"), Literal(order)))
        return iri

    def entry(self, iri, day, habits=(), **values):
        iri = URIRef(iri)
        self.g.add((iri, RDF.type, URIRef(PPV + "DailyEntry")))
        self.g.add((iri, URIRef(PPV + "entryDate"), Literal(day, datatype=XSD.date)))
        for h in habits:
            self.g.add((iri, URIRef(PPV + "completedHabit"), h))
        for k, v in values.items():
            self.g.add((iri, URIRef(PPV + k), Literal(v)))


async def test_empty_day_mints_predictable_entry(config):
    state = await load_checkin(FakeClient(), config, DAY, BASE)
    assert state.entry_iri == "https://example.org/data/DailyEntry/2026-03-10"
    assert not state.exists and state.items == [] and state.percent == 0
    assert len(state.history) == 7


async def test_loads_ordered_habits_values_and_history(config):
    c = FakeClient()
    b, a = c.habit("b", 2), c.habit("a", 1)
    c.entry(f"{BASE}DailyEntry/2026-03-10", "2026-03-10", [a], sleepHours=7.5)
    c.entry(f"{BASE}DailyEntry/2026-03-09", "2026-03-09", [a, b])
    state = await load_checkin(c, config, DAY, BASE)
    assert [(i["title"], i["done"]) for i in state.items] == [("a", True), ("b", False)]
    assert state.percent == 50
    assert [h["percent"] for h in state.history] == [0, 0, 0, 0, 0, 100, 50]
    assert {f["property"]: f["value"] for f in state.fields}[PPV + "sleepHours"] == "7.5"


async def test_retired_habit_is_hidden_and_not_counted(config):
    c = FakeClient()
    a, old = c.habit("a", 1), c.habit("old", 2, tracked=False)
    c.entry("urn:e:1", "2026-03-10", [a, old])
    state = await load_checkin(c, config, DAY, BASE)
    assert [i["title"] for i in state.items] == ["a"]
    assert state.percent == 100


async def test_reuses_entry_created_by_hand(config):
    c = FakeClient()
    c.entry("urn:e:manual", "2026-03-10")
    state = await load_checkin(c, config, DAY, BASE)
    assert state.exists and state.entry_iri == "urn:e:manual"


def test_config_rejects_missing_and_unsafe_iris(config):
    with pytest.raises(ValueError):
        validate_checkin_config({**config, "item_class": ""})
    with pytest.raises(ValueError):
        validate_checkin_config({**config, "entry_class": "urn:x> } DROP ALL #"})


def test_percent_done():
    assert percent_done(set(), set()) == 0
    assert percent_done({"a", "x"}, {"a", "b", "c"}) == 33


def test_ppv_check_in_covers_what_reviews_average_and_list(config):
    fields = {f["property"].removeprefix(PPV): f.get("type", "number") for f in config["fields"]}
    assert fields["onSchedule"] == "number" and fields["improvements"] == "text"
    with pytest.raises(ValueError, match="type"):
        validate_checkin_config({**config, "fields": [{"property": PPV + "improvements", "type": "html"}]})
