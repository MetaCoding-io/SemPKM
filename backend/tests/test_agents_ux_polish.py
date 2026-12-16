"""Unit tests for Agents Studio & Workspace UX Polish wave.

Covers:
1. Global camelCase / snake_case table header formatting (`format_column_label`).
2. Agent Studio human-readable formatting helpers (`_short_id`, `_humanize_local_name`,
   `_format_short_timestamp`, `_summarize_commands`, `_summarize_shadow_proposal`,
   `_summarize_undoable_effect`).
3. Gardening suppression of `agents:*` infrastructure types & IRIs.
4. Template structure checks (layout centering, card order, sidebar nav, PROV-O
   delegation badges, and boolean `No` pill without bare `x` icon).
"""

from __future__ import annotations

from pathlib import Path

from app.agents.router import (
    _format_short_timestamp,
    _humanize_local_name,
    _short_id,
    _summarize_commands,
    _summarize_shadow_proposal,
    _summarize_undoable_effect,
)
from app.rag.gardening import is_infrastructure_entity
from app.views.router import format_column_label

TEMPLATES_DIR = Path(__file__).resolve().parents[1] / "app" / "templates"


# ---------------------------------------------------------------------------
# 1. CamelCase Table Header Formatting
# ---------------------------------------------------------------------------


def test_format_column_label_splits_camel_case():
    assert format_column_label("agentStatus") == "Agent Status"
    assert format_column_label("autonomyLevel") == "Autonomy Level"
    assert format_column_label("shadowVerified") == "Shadow Verified"
    assert format_column_label("taskStatus") == "Task Status"


def test_format_column_label_handles_snake_kebab_and_acronyms():
    assert format_column_label("task_status") == "Task Status"
    assert format_column_label("due-date") == "Due Date"
    assert format_column_label("irHash") == "IR Hash"
    assert format_column_label("subjectIri") == "Subject IRI"
    assert format_column_label("HTTPResponseCode") == "HTTP Response Code"
    assert format_column_label("title") == "Title"


# ---------------------------------------------------------------------------
# 2. Agent Studio Formatting Helpers
# ---------------------------------------------------------------------------


def test_short_id_and_timestamp():
    assert _short_id("urn:sempkm:event:12345678-aaaa-bbbb-cccc-1234567890ab") == "12345678"
    assert _short_id("abcdef12-3456-7890-abcd-ef1234567890") == "abcdef12"
    assert _short_id(None) == ""
    assert _format_short_timestamp("2026-12-16T06:44:26.123456+00:00") == "2026-12-16 06:44 UTC"
    assert _format_short_timestamp(None) == ""


def test_humanize_local_name_strips_urn_and_splits_camel():
    assert _humanize_local_name("urn:sempkm:model:basic-pkm:taskStatus") == "task Status"
    assert _humanize_local_name("urn:sempkm:agent:task-triage-assistant") == "task triage assistant"
    assert _humanize_local_name("http://purl.org/dc/terms/title") == "title"


def test_summarize_commands_resolves_labels_and_predicates():
    task_iri = "urn:sempkm:object:task-1"
    prio_iri = "urn:sempkm:model:basic-pkm:priority"
    tags_iri = "urn:sempkm:model:basic-pkm:tags"
    cmds = [
        {
            "command": "object.patch",
            "params": {
                "iri": task_iri,
                "properties": {
                    prio_iri: "high",
                    tags_iri: ["triaged"],
                },
            },
        }
    ]
    labels = {task_iri: "Urgent Q4 Triage"}
    pred_labels = {prio_iri: "Priority", tags_iri: "Tags"}

    summaries = _summarize_commands(cmds, labels, pred_labels)
    assert len(summaries) == 1
    s = summaries[0]
    assert s["verb"] == "Update object"
    assert s["target_label"] == "Urgent Q4 Triage"
    assert "Urgent Q4 Triage" in s["summary"]
    assert "Priority → high" in s["summary"]
    assert "Tags → triaged" in s["summary"]


def test_summarize_shadow_proposal_and_undoable_effect():
    task_iri = "urn:sempkm:object:task-2"
    tags_iri = "urn:sempkm:model:basic-pkm:tags"
    beh_iri = "urn:sempkm:behavior:task-triage-1"
    labels = {task_iri: "Prepare Release Notes"}
    pred_labels = {tags_iri: "Tags"}
    beh_names = {beh_iri: "Task Triage (v1.0.0)"}

    hyp_prop = {
        "kind": "WriteHypothesis",
        "run_id": "11112222-3333-4444-5555-666677778888",
        "behavior_iri": beh_iri,
        "title": "High-priority triage candidate",
        "confidence": 0.87,
        "subject_iri": task_iri,
        "predicate_iri": tags_iri,
        "proposed_value": "triaged",
    }
    hyp_vm = _summarize_shadow_proposal(hyp_prop, labels, pred_labels, beh_names)
    assert hyp_vm["kind_label"] == "Quarantined Hypothesis"
    assert "87% confidence" in hyp_vm["headline"]
    assert "Prepare Release Notes" in hyp_vm["details_line"]
    assert hyp_vm["behavior_label"] == "Task Triage (v1.0.0)"
    assert hyp_vm["short_run_id"] == "11112222"
    assert '"WriteHypothesis"' in hyp_vm["raw_json"]

    eff = {
        "run_id": "99998888-7777-6666-5555-444433332222",
        "behavior_iri": beh_iri,
        "event_iri": "urn:sempkm:event:aaaabbbb-cccc-dddd-eeee-ffffffffffff",
        "reversible": True,
        "undone": False,
        "affected_iris": [task_iri],
        "commands": [
            {
                "command": "object.patch",
                "params": {"iri": task_iri, "properties": {tags_iri: "triaged"}},
            }
        ],
    }
    eff_vm = _summarize_undoable_effect(eff, labels, pred_labels, beh_names)
    assert eff_vm["behavior_label"] == "Task Triage (v1.0.0)"
    assert "Prepare Release Notes" in eff_vm["headline"]
    assert "Tags → triaged" in eff_vm["headline"]
    assert eff_vm["short_event_id"] == "aaaabbbb"


# ---------------------------------------------------------------------------
# 3. Gardening Infrastructure Entity Suppression
# ---------------------------------------------------------------------------


def test_gardening_excludes_agents_infrastructure_entities():
    assert is_infrastructure_entity(
        "urn:sempkm:object:123", "urn:sempkm:model:agents:Agent"
    )
    assert is_infrastructure_entity(
        "urn:sempkm:object:456", "urn:sempkm:model:agents:BehaviorSpec"
    )
    assert is_infrastructure_entity("urn:sempkm:agent:task-triage-assistant", "")
    assert is_infrastructure_entity("urn:sempkm:behavior:triage-v1", "")
    assert is_infrastructure_entity("urn:sempkm:grant:abc", "")
    assert is_infrastructure_entity("urn:sempkm:approval:xyz", "")
    assert is_infrastructure_entity("urn:sempkm:run:r1", "")

    # Personal PKM / CRM entities must NOT be excluded
    assert not is_infrastructure_entity(
        "urn:sempkm:object:carol-singh", "urn:sempkm:model:crm:Contact"
    )
    assert not is_infrastructure_entity(
        "urn:sempkm:object:note-1", "urn:sempkm:model:basic-pkm:Note"
    )


# ---------------------------------------------------------------------------
# 4. Template Structure Guards
# ---------------------------------------------------------------------------


def test_agent_studio_template_layout_order_and_no_raw_dumps():
    html = (TEMPLATES_DIR / "browser" / "agent_studio.html").read_text(encoding="utf-8")
    assert "margin: 0 auto;" in html
    assert "{{ prop }}" not in html
    assert "{{ app.commands }}" not in html
    assert "Inspect raw payload &amp; hash" in html

    # Top row cards (Needs Your Decision, Deployed Behaviors) precede bottom row cards
    pos_needs = html.index('data-testid="studio-section-needs"')
    pos_next = html.index('data-testid="studio-section-next"')
    pos_recent = html.index('data-testid="studio-section-recent"')
    pos_waiting = html.index('data-testid="studio-section-waiting"')
    assert pos_needs < pos_recent
    assert pos_next < pos_recent
    assert pos_next < pos_waiting


def test_sidebar_includes_agent_studio_link():
    html = (TEMPLATES_DIR / "components" / "_sidebar.html").read_text(encoding="utf-8")
    assert 'href="/browser/agents"' in html
    assert "Agent Studio" in html


def test_event_log_and_detail_surface_prov_o_delegation():
    log_html = (TEMPLATES_DIR / "browser" / "event_log.html").read_text(encoding="utf-8")
    detail_html = (TEMPLATES_DIR / "browser" / "event_detail.html").read_text(encoding="utf-8")
    assert "event.acted_on_behalf_of" in log_html
    assert "on behalf of" in log_html
    assert "detail.acted_on_behalf_of" in detail_html
    assert "detail.had_plan" in detail_html


def test_object_read_boolean_false_uses_no_pill_not_x_icon():
    html = (TEMPLATES_DIR / "browser" / "object_read.html").read_text(encoding="utf-8")
    assert 'class="bool-icon bool-false" title="False" aria-label="False">No</span>' in html
    assert 'class="bool-icon bool-false" title="False" aria-label="False"><i data-lucide="x">' not in html
