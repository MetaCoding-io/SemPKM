"""Tests for the task-list block, run against the shipped PPV config."""

import json
from datetime import date
from pathlib import Path

import pytest
from rdflib import Dataset, Literal, URIRef
from rdflib.namespace import DCTERMS, RDF, XSD

from app.dashboard.tasklist import load_tasks, validate_tasklist_config
from app.rdf.namespaces import CURRENT_GRAPH

PPV = "urn:sempkm:model:ppv:"
BPKM = "urn:sempkm:model:basic-pkm:"
ROOT = Path(__file__).resolve().parents[2]
DAY = date(2026, 3, 10)


@pytest.fixture
def config():
    dashboards = json.loads((ROOT / "models/ppv/dashboards/ppv.json").read_text())
    dashboards = dashboards if isinstance(dashboards, list) else dashboards["dashboards"]
    zone = next(d for d in dashboards if d["name"] == "Action Zone")
    return next(b for b in zone["blocks"] if b["type"] == "task-list")["config"]


class FakeClient:
    """Runs the real SPARQL against an in-memory dataset."""

    def __init__(self):
        self.ds = Dataset()
        self.g = self.ds.graph(URIRef(CURRENT_GRAPH))

    async def query(self, sparql):
        return json.loads(self.ds.query(sparql).serialize(format="json"))

    def task(self, name, do=None, status="Active", priority=None, done=None, completed=None):
        iri = URIRef(f"urn:t:{name}")
        self.g.add((iri, RDF.type, URIRef(PPV + "ActionItem")))
        self.g.add((iri, DCTERMS.title, Literal(name)))
        self.g.add((iri, URIRef(PPV + "status"), Literal(status)))
        for prop, value in (
            ("doDate", do and Literal(do, datatype=XSD.date)),
            (BPKM + "completedDate", completed and Literal(completed, datatype=XSD.date)),
            ("priority", priority and Literal(priority)),
            ("done", None if done is None else Literal(done)),
        ):
            if value is not None:
                self.g.add((iri, URIRef(prop if prop.startswith(BPKM) else PPV + prop), value))
        return iri


async def titles(client, config):
    return {t["key"]: [i["title"] for i in t["items"]] for t in await load_tasks(client, config, DAY)}


async def test_tabs_split_by_date_status_and_done(config):
    c = FakeClient()
    c.task("late", "2026-03-01", done=False)
    c.task("now", "2026-03-10")
    c.task("week-edge", "2026-03-17")
    c.task("far", "2026-03-18")
    c.task("undated")
    c.task("blocked", "2026-03-10", status="Waiting")
    c.task("finished", "2026-03-09", done=True, completed="2026-03-10")
    c.task("old", "2026-03-01", done=True, completed="2026-03-09")
    c.task("no-stamp", "2026-03-10", done=True)
    got = await titles(c, config)
    assert got["today"] == ["late", "now"]
    assert got["upcoming"] == ["week-edge"]
    assert got["waiting"] == ["blocked"]
    assert got["done"] == ["finished"]
    assert set(got["open"]) == {"late", "now", "week-edge", "far", "undated", "blocked"}


async def test_today_sorts_by_priority_then_date(config):
    c = FakeClient()
    c.task("none", "2026-03-01")
    c.task("second", "2026-03-01", priority="2nd Priority")
    c.task("urgent-new", "2026-03-10", priority="Immediate")
    c.task("urgent-old", "2026-03-02", priority="Immediate")
    assert (await titles(c, config))["today"] == ["urgent-old", "urgent-new", "second", "none"]


async def test_overdue_and_project(config):
    c = FakeClient()
    late = c.task("late", "2026-03-09")
    c.task("now", "2026-03-10")
    c.g.add((late, URIRef(BPKM + "taskProject"), URIRef("urn:p:1")))
    c.g.add((URIRef("urn:p:1"), DCTERMS.title, Literal("Move house")))
    items = {i["title"]: i for i in (await load_tasks(c, config, DAY))[0]["items"]}
    assert items["late"]["overdue"] and items["late"]["parent_title"] == "Move house"
    assert not items["now"]["overdue"]


async def test_works_without_optional_properties(config):
    c = FakeClient()
    c.task("now", "2026-03-10", status="Paused")
    c.task("done", "2026-03-10", done=True)
    minimal = {k: config[k] for k in ("item_class", "done_property", "date_property")}
    assert await titles(c, minimal) == {"today": ["now"], "upcoming": [], "open": ["now"]}


def test_config_rejects_missing_and_unsafe_iris(config):
    with pytest.raises(ValueError):
        validate_tasklist_config({**config, "item_class": ""})
    with pytest.raises(ValueError):
        validate_tasklist_config({**config, "parent_property": "urn:x> } DROP ALL #"})
