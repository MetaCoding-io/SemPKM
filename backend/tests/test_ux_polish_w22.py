"""Unit tests for Wave 22 UX polish fixes.

Covers:
1. _humanize_model_id formatting for grouped Spatial Canvas Embed Picker views.
2. SEED_WORKFLOWS ("Create & Review") valid default target_class & spec_iri.
3. ModelService.get_available_model_detail("agents") previewing uninstalled bundled models.
"""

from pathlib import Path
from unittest.mock import MagicMock

from app.dashboard.seed import SEED_WORKFLOWS
from app.services.models import ModelService
from app.views.router import _humanize_model_id


def test_humanize_model_id():
    assert _humanize_model_id("basic-pkm") == "Basic PKM"
    assert _humanize_model_id("crm") == "CRM"
    assert _humanize_model_id("ppv") == "PPV"
    assert _humanize_model_id("agents") == "Semantic Agents"
    assert _humanize_model_id("custom-model") == "Custom Model"
    assert _humanize_model_id("") == "Other"


def test_seed_create_and_review_has_valid_defaults():
    assert len(SEED_WORKFLOWS) == 1
    wf = SEED_WORKFLOWS[0]
    assert wf["name"] == "Create & Review"
    assert wf["steps"][0]["config"]["target_class"] == "urn:sempkm:model:basic-pkm:Note"
    assert wf["steps"][1]["config"]["spec_iri"] == "generic:table"


def test_get_available_model_detail_loads_bundled_agents(monkeypatch):
    repo_models_dir = Path(__file__).resolve().parents[2] / "models"
    agents_dir = repo_models_dir / "agents"
    assert agents_dir.is_dir()

    svc = ModelService(MagicMock(), MagicMock(), MagicMock())
    monkeypatch.setattr(svc, "_resolve_model_dir", lambda mid: agents_dir if mid == "agents" else None)

    detail = svc.get_available_model_detail("agents")
    assert detail is not None
    assert detail["is_installed"] is False
    assert detail["model_path"] == str(agents_dir)
    assert detail["info"].model_id == "agents"
    assert detail["info"].name == "Semantic Agents"
    assert len(detail["info"].description) > 100
    assert len(detail["types"]) >= 8
    assert len(detail["properties"]) >= 20
    assert len(detail["shapes"]) >= 8
    assert len(detail["views"]) >= 4
    assert svc.get_available_model_detail("does-not-exist") is None
