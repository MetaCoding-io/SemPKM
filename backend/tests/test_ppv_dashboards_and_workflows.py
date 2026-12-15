"""Regression tests for PPV dashboards, SPARQL prefix auto-injection, and multi-tab workflows."""

from __future__ import annotations

import json
from pathlib import Path

from app.services.prefixes import PrefixRegistry
from app.sparql.client import inject_prefixes

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_prefix_registry_query_prefixes_and_inject_prefixes() -> None:
    registry = PrefixRegistry()
    registry.register_model_prefixes({"ppv": "urn:sempkm:model:ppv:"})
    registry.register_user_prefix("custom", "https://example.org/custom#")
    registry._lov_prefixes["noisy"] = "https://lov.example.org/noisy#"

    qp = registry.get_query_prefixes()
    assert qp["ppv"] == "urn:sempkm:model:ppv:"
    assert qp["custom"] == "https://example.org/custom#"
    assert "noisy" not in qp

    raw_query = 'SELECT (COUNT(?s) AS ?count) WHERE { ?s a ppv:ActionItem ; ppv:status "Active" }'
    injected = inject_prefixes(raw_query, extra_prefixes=qp)
    assert "PREFIX ppv: <urn:sempkm:model:ppv:>" in injected
    assert injected.endswith(raw_query)

    # Does not duplicate an already-declared PREFIX
    declared = 'PREFIX ppv: <urn:sempkm:model:ppv:>\n' + raw_query
    injected_declared = inject_prefixes(declared, extra_prefixes=qp)
    assert injected_declared.count("PREFIX ppv:") == 1


def test_ppv_dashboard_sparql_queries_declare_ppv_prefix() -> None:
    ppv_dash_path = REPO_ROOT / "models" / "ppv" / "dashboards" / "ppv.json"
    data = json.loads(ppv_dash_path.read_text(encoding="utf-8"))
    checked = 0
    for dash in data["dashboards"]:
        for block in dash["blocks"]:
            cfg = block.get("config", {})
            q = cfg.get("query")
            if q and "ppv:" in q:
                checked += 1
                assert "PREFIX ppv: <urn:sempkm:model:ppv:>" in q, (
                    f"Missing PREFIX ppv: in dashboard '{dash['name']}' query: {q}"
                )
    assert checked == 10


def test_workflow_runner_and_dashboard_templates_are_multi_tab_safe() -> None:
    wf_tpl = (REPO_ROOT / "backend" / "app" / "templates" / "browser" / "workflow_runner.html").read_text(
        encoding="utf-8"
    )
    assert "_workflowRunnerBound" in wf_tpl
    assert "data-current-step=\"0\"" in wf_tpl
    assert "workflow-goto-step" in wf_tpl

    wf_router = (REPO_ROOT / "backend" / "app" / "workflow" / "router.py").read_text(encoding="utf-8")
    assert "/browser/objects/new?type=" in wf_router
    assert "/browser/objects/create-form" not in wf_router

    dash_router = (REPO_ROOT / "backend" / "app" / "dashboard" / "router.py").read_text(encoding="utf-8")
    assert "/browser/objects/new?type=" in dash_router
    assert "/browser/objects/create-form" not in dash_router
    assert "/browser/object/" in dash_router
