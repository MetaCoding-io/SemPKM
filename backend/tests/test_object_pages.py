"""Object dashboards: loading, matching related items, and the shipped PPV pages."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from rdflib import Dataset, URIRef

from app.dashboard import object_pages
from app.dashboard.object_pages import (
    find_object_page, load_model_pages, related_iris, validate_object_dashboards,
)
from app.rdf.namespaces import CURRENT_GRAPH

MODELS = Path(__file__).resolve().parents[2] / "models"
PPV = "urn:sempkm:model:ppv:"


class FakeClient:
    def __init__(self, *triples):
        self.ds = Dataset()
        graph = self.ds.graph(URIRef(CURRENT_GRAPH))
        for s, p, o in triples:
            graph.add((URIRef("urn:" + s), URIRef("urn:" + p), URIRef("urn:" + o)))

    async def query(self, sparql):
        return json.loads(self.ds.query(sparql).serialize(format="json"))


async def test_related_items_follow_paths_in_both_directions():
    c = FakeClient(("task", "project", "p"), ("p", "goal", "g"), ("other", "project", "q"))
    assert await related_iris(c, {"in": ["urn:project"]}, "urn:p") == {"urn:task"}
    assert await related_iris(c, {"in": ["urn:project", "urn:goal"]}, "urn:g") == {"urn:task"}
    assert await related_iris(c, {"out": ["urn:goal"]}, "urn:p") == {"urn:g"}
    both = [{"self": True}, {"in": ["urn:project"]}]
    assert await related_iris(c, both, "urn:q") == {"urn:q", "urn:other"}


async def test_unsafe_iri_is_rejected():
    with pytest.raises(ValueError):
        await related_iris(FakeClient(), {"in": ["urn:p"]}, "urn:x> } DROP ALL #")


def test_ppv_pages_only_use_columns_their_views_provide():
    graph = json.loads((MODELS / "ppv/views/ppv.jsonld").read_text())["@graph"]
    views = {n["@id"].replace("ppv:", PPV): n["sempkm:columns"].split(",")
             for n in graph if n.get("sempkm:columns")}
    pages = load_model_pages(MODELS / "ppv")
    assert {p["target_class"] for p in pages} == {
        PPV + t for t in (
            "Project", "GoalOutcome", "ValueGoal", "Pillar",
            "WeeklyReview", "MonthlyReview", "QuarterlyReview", "YearlyReview")}
    for page in pages:
        for block in page["blocks"]:
            for section in block["config"].get("sections", []):
                for tab in section["tabs"]:
                    used = {c["var"] for c in tab["columns"]} | set(tab.get("hide", {})) | set(tab.get("only", {}))
                    used |= {k.lstrip("-") for k in tab.get("sort", [])}
                    assert used <= set(views[tab["spec_iri"]]), section["title"]


async def test_page_is_found_by_type_and_a_broken_model_is_skipped(tmp_path):
    (tmp_path / "manifest.yaml").write_text("not: a manifest")
    dirs = {"broken": tmp_path, "ppv": MODELS / "ppv"}

    class Service:
        async def list_models(self):
            return [SimpleNamespace(model_id=m) for m in dirs]

        def _resolve_model_dir(self, model_id):
            return dirs[model_id]

    page = await find_object_page(Service(), [PPV + "Project"])
    assert page["url"] == "/browser/object-dashboard/ppv/0"
    assert await find_object_page(Service(), ["urn:other:Type"]) is None


def test_core_names_no_model():
    assert "urn:sempkm:model:" not in Path(object_pages.__file__).read_text()


@pytest.mark.parametrize("block", [
    {"type": "chart", "config": {}},
    {"type": "sections", "config": {"sections": [
        {"title": "T", "tabs": [{"spec_iri": "urn:v", "match": {"near": []}}]}]}},
])
def test_bad_pages_are_rejected(block):
    with pytest.raises(ValueError):
        validate_object_dashboards(
            {"object_dashboards": [{"target_class": "urn:t", "blocks": [block]}]})
