"""Review pages: period buttons, in-place fields, date-range matching and weekly numbers."""

import json
from datetime import date
from pathlib import Path

import pytest
from rdflib import Dataset, Graph, Literal, URIRef
from rdflib.namespace import DCTERMS, RDF, XSD

from app.dashboard.fields import load_fields, validate_fields_config
from app.dashboard.object_pages import load_model_pages, related_iris
from app.dashboard.periods import load_periods, period_bounds, validate_periods_config
from app.rdf.namespaces import CURRENT_GRAPH

MODEL = Path(__file__).resolve().parents[2] / "models/ppv"
PPV = "urn:sempkm:model:ppv:"
START, END = "https://schema.org/startDate", "https://schema.org/endDate"


class FakeClient:
    def __init__(self):
        self.ds = Dataset()
        self.g = self.ds.graph(URIRef(CURRENT_GRAPH))

    def add(self, name, kind, **props):
        s = URIRef("urn:t:" + name)
        self.g.add((s, RDF.type, URIRef(PPV + kind)))
        self.g.add((s, DCTERMS.title, Literal(name)))
        for prop, value in props.items():
            p = {"start": START, "end": END}.get(prop, PPV + prop)
            self.g.add((s, URIRef(p), value if isinstance(value, URIRef) else Literal(value)))
        return s

    async def query(self, sparql):
        return json.loads(self.ds.query(sparql).serialize(format="json"))


@pytest.fixture
def cycles():
    boards = json.loads((MODEL / "dashboards/ppv.json").read_text())["dashboards"]
    center = next(d for d in boards if d["name"] == "Command Center")
    return next(b for b in center["blocks"] if b["type"] == "periods")["config"]


@pytest.mark.parametrize("unit,day,start,end", [
    ("week", "2026-12-23", "2026-12-21", "2026-12-27"),
    ("week", "2027-01-03", "2026-12-28", "2027-01-03"),
    ("month", "2028-02-10", "2028-02-01", "2028-02-29"),
    ("quarter", "2026-12-23", "2026-10-01", "2026-12-31"),
    ("year", "2026-12-23", "2026-01-01", "2026-12-31"),
])
def test_period_bounds(unit, day, start, end):
    found = period_bounds(unit, date.fromisoformat(day))
    assert [d.isoformat() for d in found] == [start, end]


async def test_a_new_week_also_creates_the_missing_periods_above_it(cycles):
    c = FakeClient()
    year = c.add("2026", "YearlyReview", start=date(2026, 1, 1))
    rows = await load_periods(c, cycles, date(2026, 12, 23))
    assert [r["label"] for r in rows] == ["Week", "Month", "Quarter", "Year"]
    week = rows[0]["current"]
    assert week["iri"] == "" and week["parent"] == str(year)
    assert [s["type"].removeprefix(PPV) for s in week["create"]] == [
        "QuarterlyReview", "MonthlyReview", "WeeklyReview"]
    assert [s["properties"][str(DCTERMS.title)] for s in week["create"]] == [
        "Q4 2026", "December 2026", "Week of December 21, 2026"]
    assert rows[3]["current"] == {"iri": str(year), "title": "2026", "parent": "", "create": []}
    # The week that starts in January belongs to the new year, not to the old one.
    january = (await load_periods(c, cycles, date(2026, 12, 30)))[0]["next"]
    assert january["parent"] == "" and january["create"][0]["type"] == PPV + "YearlyReview"


async def test_created_reviews_have_every_required_property(cycles):
    graph = json.loads((MODEL / "shapes/ppv.jsonld").read_text())["@graph"]
    names = {"dcterms:": str(DCTERMS), "schema:": "https://schema.org/", "ppv:": PPV}
    for step in (await load_periods(FakeClient(), cycles, date(2026, 12, 23)))[0]["current"]["create"]:
        shape = next(n for n in graph if n["@id"] == f"ppv:{step['type'].removeprefix(PPV)}Shape")
        required = {p["sh:path"]["@id"] for p in shape["sh:property"] if p.get("sh:minCount")}
        required = {names[r.split(":")[0] + ":"] + r.split(":")[1] for r in required}
        assert required <= {*step["properties"], step["parent_property"]}


async def test_a_hand_made_week_starting_on_another_day_is_found(cycles):
    c = FakeClient()
    c.add("w", "WeeklyReview", start=date(2026, 12, 22))
    assert (await load_periods(c, cycles, date(2026, 12, 23)))[0]["current"]["iri"] == "urn:t:w"


async def test_during_selects_the_period_and_the_next_one():
    c = FakeClient()
    c.add("w", "WeeklyReview", start=date(2026, 3, 2), end=date(2026, 3, 8))
    for name, day in (("before", 1), ("first", 2), ("last", 8), ("after", 9), ("later", 16)):
        c.add(name, "ActionItem", doDate=date(2026, 3, day))
    match = {"during": {"date": [PPV + "doDate"], "start": START, "end": END}}
    assert await related_iris(c, match, "urn:t:w") == {"urn:t:first", "urn:t:last"}
    match["during"]["next"] = True
    assert await related_iris(c, match, "urn:t:w") == {"urn:t:after"}
    assert await related_iris(c, match, "urn:t:first") == set()


async def test_fields_load_values_and_answers():
    c = FakeClient()
    y = c.add("y", "YearlyReview", reviewStep="One", yearTheme="Calm")
    c.g.add((y, URIRef(PPV + "reviewStep"), Literal("Two")))
    c.add("What did I learn about myself?", "ReviewAnswer", yearlyReview=y, answer="Plenty")
    page = next(p for p in load_model_pages(MODEL) if p["target_class"] == PPV + "YearlyReview")
    merged = {"groups": [g for b in page["blocks"] if b["type"] == "fields" for g in b["config"]["groups"]],
              "answers": next(b["config"]["answers"] for b in page["blocks"] if b["config"].get("answers"))}
    stored = await load_fields(c, merged, str(y))
    assert sorted(stored["values"][PPV + "reviewStep"]) == ["One", "Two"]
    assert stored["values"][PPV + "yearTheme"] == ["Calm"]
    assert stored["answers"]["What did I learn about myself?"]["text"] == "Plenty"


def test_review_pages_only_edit_properties_their_shape_has():
    graph = json.loads((MODEL / "shapes/ppv.jsonld").read_text())["@graph"]
    for page in load_model_pages(MODEL):
        shape = next(n for n in graph if n["@id"] == f"ppv:{page['target_class'].removeprefix(PPV)}Shape")
        known = {p["sh:path"]["@id"].replace("ppv:", PPV) for p in shape["sh:property"]}
        checklists = 0
        for block in (b for b in page["blocks"] if b["type"] == "fields"):
            used = [f for g in block["config"]["groups"] for f in g["fields"] if f.get("property")]
            assert {f["property"] for f in used} <= known
            checklists += any(f.get("kind") == "checks" for f in used)
        # Ticks are saved together, so one property must not be split over two blocks.
        assert checklists <= 1


def test_weekly_numbers_come_from_that_weeks_days():
    g = Graph()
    c = FakeClient()
    c.g = g
    c.add("w", "WeeklyReview", start=date(2026, 3, 2), end=date(2026, 3, 8))
    c.add("empty", "WeeklyReview", start=date(2026, 4, 6), end=date(2026, 4, 12))
    for name, day, sleep in (("a", 2, 7.0), ("b", 8, 8.0), ("out", 9, 1.0)):
        c.add(name, "DailyEntry", entryDate=date(2026, 3, day), sleepHours=Literal(sleep, datatype=XSD.decimal))
    views = json.loads((MODEL / "views/ppv.jsonld").read_text())["@graph"]
    query = next(v for v in views if v["@id"] == "ppv:view-weekly-table")["sempkm:sparqlQuery"]
    rows = {str(r.title): r for r in g.query(query)}
    assert int(rows["w"].daysTracked) == 2 and float(rows["w"].sleepAvg) == 7.5
    assert rows["empty"].sleepAvg is None


@pytest.mark.parametrize("check,config", [
    (validate_periods_config, {"cycles": []}),
    (validate_periods_config, {"cycles": [{"label": "A", "title": "A", "unit": "day"}]}),
    (validate_fields_config, {"groups": [{"fields": [{"label": "A"}]}]}),
    (validate_fields_config, {"groups": [{"fields": [{"question": "Why?"}]}]}),
    (validate_fields_config, {"groups": [{"fields": [{"property": "urn:p", "label": "A", "kind": "checks"}]}]}),
])
def test_bad_config_is_rejected(check, config):
    with pytest.raises(ValueError):
        check(config)
