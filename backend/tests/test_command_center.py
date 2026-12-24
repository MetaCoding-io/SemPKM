"""Tests for the quick-entry block, named dashboard links and the PPV Command Center."""

import json
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.dashboard.quickentry import available_entries, validate_quickentry_config
from app.dashboard.registry import BLOCK_REGISTRY
from app.dashboard.router import _dashboard_ids_by_name

MODEL = Path(__file__).resolve().parents[2] / "models/ppv"
PPV = "urn:sempkm:model:ppv:"


@pytest.fixture(scope="module")
def dashboards():
    data = json.loads((MODEL / "dashboards/ppv.json").read_text())
    return data if isinstance(data, list) else data["dashboards"]


@pytest.fixture(scope="module")
def center(dashboards):
    return next(d for d in dashboards if d["name"] == "Command Center")


def test_command_center_blocks_are_valid(center):
    for block in center["blocks"]:
        BLOCK_REGISTRY.validate_block(block)
        BLOCK_REGISTRY.validate_position(block)


def test_links_point_at_dashboards_the_model_ships(center, dashboards):
    names = {d["name"] for d in dashboards}
    buttons = center["blocks"][0]["config"]["buttons"]
    assert {b["target"] for b in buttons} <= names
    assert {"Action Zone", "Alignment Zone"} <= {b["target"] for b in buttons}


def test_quick_task_uses_values_the_shape_allows(center):
    task = center["blocks"][1]["config"]["entries"][0]
    graph = json.loads((MODEL / "shapes/ppv.jsonld").read_text())["@graph"]
    shape = next(n for n in graph if n["@id"] == "ppv:ActionItemShape")
    fields = {p["sh:path"]["@id"].replace("ppv:", PPV): p for p in shape["sh:property"]}
    assert task["date_property"] in fields
    for iri, value in task["properties"].items():
        allowed = fields[iri].get("sh:in", {}).get("@list")
        assert allowed is None or value in allowed


def test_pillar_board_shows_active_pillars_by_group(center):
    tab = center["blocks"][2]["config"]["sections"][0]["tabs"][0]
    assert tab["group_by"] == "groupTitle"
    assert tab["only"] == {"status": ["Active"]}


@pytest.mark.parametrize("config", [
    {}, {"entries": []}, {"entries": [{"label": "Task"}]},
    {"entries": [{"label": "Task", "item_class": "urn:x> } DROP ALL"}]},
    {"entries": [{"label": "Task", "item_class": "urn:x", "properties": {"urn:p": [1]}}]},
])
def test_bad_config_is_rejected(config):
    with pytest.raises(ValueError):
        validate_quickentry_config(config)


@pytest.mark.asyncio
async def test_entries_whose_type_is_not_installed_are_marked():
    class Shapes:
        async def get_form_for_type(self, iri):
            return object() if iri == "urn:known" else None

    entries = [{"label": "A", "item_class": "urn:known"}, {"label": "B", "item_class": "urn:gone"}]
    found = await available_entries(Shapes(), {"entries": entries})
    assert [e["available"] for e in found] == [True, False]


@pytest.mark.asyncio
async def test_named_links_prefer_the_same_model():
    def dash(name, id_, model):
        return SimpleNamespace(name=name, id=id_, source_model=model)

    class Service:
        async def list_for_user(self, user_id):
            return [dash("Zone", "mine", "m"), dash("Zone", "other", None), dash("X", "x", None)]

    here = SimpleNamespace(user_id=str(uuid.uuid4()), source_model="m")
    buttons = [{"action": "open-dashboard", "target": "Zone"}]
    assert await _dashboard_ids_by_name(Service(), here, buttons) == {"Zone": "mine", "X": "x"}
    assert await _dashboard_ids_by_name(Service(), here, [{"action": "open-url"}]) == {}
