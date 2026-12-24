"""Tests for the sections block and the shipped PPV Alignment Zone."""

import json
from pathlib import Path

import pytest
from rdflib import Graph

from app.dashboard.sections import arrange_rows, group_rows, validate_sections_config

MODEL = Path(__file__).resolve().parents[2] / "models/ppv"


@pytest.fixture(scope="module")
def zone():
    data = json.loads((MODEL / "dashboards/ppv.json").read_text())
    dashboards = data if isinstance(data, list) else data["dashboards"]
    return next(d for d in dashboards if d["name"] == "Alignment Zone")["blocks"][0]["config"]


@pytest.fixture(scope="module")
def views():
    graph = json.loads((MODEL / "views/ppv.jsonld").read_text())["@graph"]
    return {n["@id"].replace("ppv:", "urn:sempkm:model:ppv:"): n for n in graph}


def test_alignment_zone_only_uses_columns_its_views_provide(zone, views):
    validate_sections_config(zone)
    for section in zone["sections"]:
        for tab in (t for t in section["tabs"] if t.get("spec_iri")):
            known = set(views[tab["spec_iri"]]["sempkm:columns"].split(","))
            used = {c["var"] for c in tab["columns"]} | set(tab.get("hide", {}))
            used |= {k.lstrip("-") for k in tab.get("sort", [])}
            used |= {tab["group_by"]} if tab.get("group_by") else set()
            assert used <= known, (section["title"], used - known)


def test_every_view_query_runs_and_returns_one_row_per_object(views):
    g = Graph()
    g.parse(MODEL / "seed/ppv.jsonld", format="json-ld")
    for iri, view in views.items():
        query = view["sempkm:sparqlQuery"]
        if view["sempkm:rendererType"] != "table" or not query.startswith("SELECT"):
            continue
        subjects = [r.s for r in g.query(query)]
        assert len(subjects) == len(set(subjects)), iri


def test_rows_are_filtered_and_sorted_with_blanks_last():
    rows = [
        {"title": "c", "status": "Next Up", "date": "2026-01-01"},
        {"title": "b", "status": "Active", "date": ""},
        {"title": "a", "status": "Active", "date": "2026-03-01"},
        {"title": "d", "status": "Active", "date": "2026-01-01"},
        {"title": "x", "status": "Completed", "date": "2026-01-01"},
    ]
    orders = {"status": ["Active", "Next Up"]}
    tab = {"hide": {"status": ["Completed"]}, "sort": ["status", "-date"]}
    assert [r["title"] for r in arrange_rows(rows, tab, orders)] == ["a", "d", "b", "c"]
    only = {"only": {"status": ["Active"]}, "sort": ["date"], "limit": 1}
    assert [r["title"] for r in arrange_rows(rows, only, orders)] == ["d"]


def test_board_groups_follow_the_configured_order():
    rows = [{"title": t, "g": g} for t, g in (("1", "Zed"), ("2", "B"), ("3", ""), ("4", "A"))]
    groups = group_rows(rows, {"group_by": "g"}, {"g": ["B", "A"]})
    assert [g["name"] for g in groups] == ["B", "A", "Zed", ""]


@pytest.mark.parametrize("tab", [
    {}, {"spec_iri": "urn:v", "layout": "nope"}, {"spec_iri": "urn:v", "layout": "board"},
    {"spec_iri": "urn:v", "columns": [{"var": "a", "as": "nope"}]},
])
def test_bad_config_is_rejected(tab):
    with pytest.raises(ValueError):
        validate_sections_config({"sections": [{"title": "T", "tabs": [tab]}]})
