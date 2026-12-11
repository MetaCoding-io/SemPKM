"""Tests for GH #137 (ui-tightening-pass): Workspace UI Tightening Pass."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from jinja2 import Environment, FileSystemLoader
from rdflib import Dataset, Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF, RDFS, SH, SKOS

from app.browser.workspace import _get_types_with_counts, _is_federation_configured
from app.services.shapes import NodeShapeForm, PropertyShape, ShapesService
from app.views.service import _humanize_local_name, _local_name

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"
STATIC_DIR = REPO_ROOT / "frontend" / "static"


def _jinja_env() -> Environment:
    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)))
    env.filters.setdefault("dict_without", lambda d, k: {kk: vv for kk, vv in d.items() if kk != k})
    env.filters.setdefault("compact_iri", lambda v: v)
    return env


# ── A.1: Humanized Target Class Labels ────────────────────────────────────


class TestA1TargetClassLabels:
    @pytest.mark.asyncio
    async def test_resolve_target_class_label_from_ontology_and_fallback(self):
        bpkm = Namespace("urn:sempkm:model:basic-pkm:")
        shapes_ttl = """
        @prefix sh: <http://www.w3.org/ns/shacl#> .
        @prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
        @prefix bpkm: <urn:sempkm:model:basic-pkm:> .

        bpkm:NoteShape a sh:NodeShape ;
            sh:targetClass bpkm:Note ;
            sh:name "Note Shape" .

        bpkm:IdeaShape a sh:NodeShape ;
            sh:targetClass bpkm:Idea ;
            sh:name "Research Idea Shape" .
        """

        async def mock_query(sparql: str):
            if "MentalModel" in sparql:
                return {"results": {"bindings": [{"modelId": {"value": "basic-pkm"}}]}}
            if "VALUES (?cls)" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {
                                "cls": {"value": str(bpkm.Note)},
                                "label": {"value": "Knowledge Note"},
                            }
                        ]
                    }
                }
            return {"results": {"bindings": []}}

        client = SimpleNamespace(
            query=AsyncMock(side_effect=mock_query),
            construct=AsyncMock(return_value=shapes_ttl.encode("utf-8")),
        )
        svc = ShapesService(client)
        forms = await svc.get_node_shapes()
        by_cls = {f.target_class: f for f in forms}

        # Preserve shape label invariant while resolving target_class_label
        assert by_cls[str(bpkm.Note)].label == "Note Shape"
        assert by_cls[str(bpkm.Note)].target_class_label == "Knowledge Note"
        # Clean stripped shape label fallback when ontology has no label
        assert by_cls[str(bpkm.Idea)].target_class_label == "Research Idea"

        types = await svc.get_types()
        type_map = {t["iri"]: t["label"] for t in types}
        assert type_map[str(bpkm.Note)] == "Knowledge Note"
        assert type_map[str(bpkm.Idea)] == "Research Idea"

    @pytest.mark.asyncio
    async def test_resolve_target_class_label_via_label_service(self):
        shapes_ttl = """
        @prefix sh: <http://www.w3.org/ns/shacl#> .
        @prefix ex: <urn:ex:> .

        ex:MemoShape a sh:NodeShape ;
            sh:targetClass ex:Memo ;
            sh:name "Memo Shape" .
        """

        async def mock_query(sparql: str):
            if "MentalModel" in sparql:
                return {"results": {"bindings": [{"modelId": {"value": "ex"}}]}}
            return {"results": {"bindings": []}}

        client = SimpleNamespace(
            query=AsyncMock(side_effect=mock_query),
            construct=AsyncMock(return_value=shapes_ttl.encode("utf-8")),
        )
        label_service = SimpleNamespace(
            resolve_batch=AsyncMock(return_value={"urn:ex:Memo": "Field Memo"})
        )
        svc = ShapesService(client, label_service=label_service)
        form = await svc.get_form_for_type("urn:ex:Memo")
        assert form is not None
        assert form.target_class_label == "Field Memo"

    def test_object_form_uses_target_class_label(self):
        env = _jinja_env()
        tpl = env.get_template("forms/object_form.html")
        form = NodeShapeForm(
            shape_iri="urn:ex:MemoShape",
            target_class="urn:ex:Memo",
            label="Memo Shape",
            target_class_label="Field Memo",
            properties=[
                PropertyShape(
                    path="http://purl.org/dc/terms/title",
                    name="Title",
                    datatype="http://www.w3.org/2001/XMLSchema#string",
                )
            ],
        )
        html = tpl.render(form=form, values={}, mode="create", object_iri=None)
        assert "Create Field Memo" in html
        assert "Create Memo Shape" not in html


# ── A.2: Humanized Predicate Labels & Copy IRI ────────────────────────────


class TestA2PredicateHumanizationAndCopyIri:
    def test_humanize_local_name(self):
        assert _humanize_local_name("urn:sempkm:model:basic-pkm:hasNote") == "Has note"
        assert _humanize_local_name("urn:sempkm:model:basic-pkm:targetDate") == "Target date"
        assert _humanize_local_name("http://example.org/due_date") == "Due date"
        assert _humanize_local_name("urn:ex:relatedURL") == "Related URL"
        # _local_name remains exact for internal callers & instance fallbacks
        assert _local_name("urn:task:my-task") == "my-task"
        assert _local_name("urn:sempkm:model:basic-pkm:hasNote") == "hasNote"

    def test_properties_template_renders_csp_safe_copy_iri_button(self):
        env = _jinja_env()
        tpl = env.get_template("browser/properties.html")
        html = tpl.render(
            object_iri="urn:ex:note-1",
            outbound_grouped={
                "Has note": [
                    {
                        "iri": "urn:ex:note-2",
                        "label": "Second Note",
                        "source": "user",
                        "predicate_iri": "urn:sempkm:model:basic-pkm:hasNote",
                    }
                ]
            },
            inbound_grouped={
                "Related to": [
                    {
                        "iri": "urn:ex:proj-1",
                        "label": "Alpha Project",
                        "source": "inferred",
                        "predicate_iri": "urn:sempkm:model:basic-pkm:relatedTo",
                    }
                ]
            },
            unlinked_mentions=[],
        )
        assert 'data-testid="relation-copy-iri-btn"' in html
        assert 'data-fn="copyRelationIri"' in html
        assert 'data-iri="urn:ex:note-2"' in html
        assert 'data-iri="urn:ex:proj-1"' in html
        assert "onclick=" not in html.lower()

    def test_workspace_js_defines_copy_relation_iri(self):
        js = (STATIC_DIR / "js" / "workspace.js").read_text(encoding="utf-8")
        assert "function copyRelationIri(" in js
        assert "window.SemPKM.copyRelationIri = copyRelationIri;" in js


# ── A.4: Human Event Log Verbs ────────────────────────────────────────────


class TestA4EventLogVerbs:
    def test_event_log_maps_raw_operations_to_human_verbs(self):
        env = _jinja_env()
        tpl = env.get_template("browser/event_log.html")
        op_pairs = [
            ("object.create", "Created"),
            ("object.patch", "Updated"),
            ("body.set", "Edited body"),
            ("body.diff", "Edited body"),
            ("edge.create", "Linked"),
            ("edge.delete", "Unlinked"),
            ("object.delete", "Deleted"),
        ]
        events = [
            {
                "event_iri": f"urn:sempkm:event:{idx}",
                "operation_type": op,
                "affected_iris": [f"urn:ex:obj-{idx}"],
                "performed_by": "urn:ex:user-1",
                "timestamp": f"2026-12-11T01:0{idx}:00Z",
                "summary": "",
            }
            for idx, (op, _) in enumerate(op_pairs)
        ]
        html = tpl.render(
            events=events,
            labels={f"urn:ex:obj-{idx}": f"Object {idx}" for idx in range(len(op_pairs))},
            user_names={"urn:ex:user-1": "Alice"},
            current_params={},
            active_filters=[],
            next_cursor=None,
        )
        for op, verb in op_pairs:
            assert f'title="{op}"' in html
            assert f">{verb}<" in html or f">{verb}" in html


# ── B.1 & C.4: Sidebar Hover-Expand & Unified Logo ────────────────────────


class TestB1AndC4SidebarAndBrand:
    def test_canonical_favicon_svg_used_across_sidebar_and_auth_pages(self):
        sidebar_html = (TEMPLATES_DIR / "components" / "_sidebar.html").read_text(encoding="utf-8")
        assert 'src="/favicon.svg"' in sidebar_html
        assert 'data-lucide="hexagon"' not in sidebar_html

        for page in ("login.html", "setup.html", "invite.html"):
            content = (STATIC_DIR / page).read_text(encoding="utf-8")
            assert 'src="/favicon.svg"' in content, f"{page} missing /favicon.svg"
            assert "<circle cx=" not in content, f"{page} still has legacy triangle logo"

    def test_sidebar_js_and_theme_css_support_hover_expand_and_reduced_motion(self):
        js = (STATIC_DIR / "js" / "sidebar.js").read_text(encoding="utf-8")
        css = (STATIC_DIR / "css" / "theme.css").read_text(encoding="utf-8")
        assert "is-hover-expanded" in js
        assert "toggleSidebarHoverExpand" in js
        assert "prefers-reduced-motion" in js
        assert ".sidebar.is-hover-expanded" in css
        assert "@media (prefers-reduced-motion: reduce)" in css


# ── B.3: Conditional Inbox & Collaboration Panels ─────────────────────────


class TestB3ConditionalFederationPanels:
    @pytest.mark.asyncio
    async def test_is_federation_configured_checks_user_and_graphs(self):
        plain_user = SimpleNamespace(webid_published=False, webid_url=None, public_key_pem=None)
        empty_client = SimpleNamespace(query=AsyncMock(return_value={"boolean": False}))
        assert await _is_federation_configured(empty_client, plain_user) is False

        webid_user = SimpleNamespace(webid_published=True, webid_url="https://example.org/me", public_key_pem=None)
        assert await _is_federation_configured(empty_client, webid_user) is True

        active_client = SimpleNamespace(query=AsyncMock(return_value={"boolean": True}))
        assert await _is_federation_configured(active_client, plain_user) is True

    @pytest.mark.asyncio
    async def test_is_federation_configured_matches_per_notification_inbox_graphs(self):
        plain_user = SimpleNamespace(webid_published=False, webid_url=None, public_key_pem=None)
        dataset = Dataset()
        captured_queries: list[str] = []

        async def run_query(sparql: str):
            captured_queries.append(sparql)
            return {"boolean": bool(dataset.query(sparql).askAnswer)}

        client = SimpleNamespace(query=AsyncMock(side_effect=run_query))

        # Empty dataset (and unrelated graph) -> False
        dataset.graph(URIRef("urn:sempkm:current")).add(
            (URIRef("urn:ex:note-1"), RDF.type, URIRef("urn:ex:Note"))
        )
        assert await _is_federation_configured(client, plain_user) is False

        # Notification stored in per-notification graph urn:sempkm:inbox:notif-1 -> True
        notif_graph = URIRef("urn:sempkm:inbox:notif-1")
        dataset.graph(notif_graph).add(
            (notif_graph, RDF.type, URIRef("https://www.w3.org/ns/activitystreams#Offer"))
        )
        assert await _is_federation_configured(client, plain_user) is True
        assert captured_queries
        assert 'STRSTARTS(STR(?inbox_g), "urn:sempkm:inbox")' in captured_queries[-1]
        assert "LIMIT 1" in captured_queries[-1]

    def test_workspace_template_omits_federation_panels_when_unconfigured(self):
        ws_tpl = (TEMPLATES_DIR / "browser" / "workspace.html").read_text(encoding="utf-8")
        assert "federation_configured" in ws_tpl

        env = _jinja_env()
        inbox_hidden = env.get_template("browser/partials/inbox_panel.html").render(
            federation_configured=False
        ).strip()
        collab_hidden = env.get_template("browser/partials/collaboration_panel.html").render(
            federation_configured=False
        ).strip()
        assert inbox_hidden == ""
        assert collab_hidden == ""

        inbox_shown = env.get_template("browser/partials/inbox_panel.html").render(
            federation_configured=True
        )
        assert "/api/federation/inbox-partial" in inbox_shown
        assert "every 60s" in inbox_shown


# ── B.5: Explorer Per-Type Counts & More Types Disclosure ─────────────────


class TestB5ExplorerTypeCounts:
    @pytest.mark.asyncio
    async def test_get_types_with_counts_queries_current_graph(self):
        shapes_service = SimpleNamespace(
            get_types=AsyncMock(
                return_value=[
                    {"iri": "urn:ex:Note", "label": "Note"},
                    {"iri": "urn:ex:Project", "label": "Project"},
                    {"iri": "urn:ex:Person", "label": "Person"},
                ]
            )
        )
        client = SimpleNamespace(
            query=AsyncMock(
                return_value={
                    "results": {
                        "bindings": [
                            {"type": {"value": "urn:ex:Note"}, "cnt": {"value": "4"}},
                            {"type": {"value": "urn:ex:Project"}, "cnt": {"value": "1"}},
                        ]
                    }
                }
            )
        )
        types = await _get_types_with_counts(client, shapes_service)
        counts = {t["iri"]: t["count"] for t in types}
        assert counts == {"urn:ex:Note": 4, "urn:ex:Project": 1, "urn:ex:Person": 0}

    def test_nav_tree_renders_count_badges_and_folds_zero_count_types(self):
        env = _jinja_env()
        tpl = env.get_template("browser/nav_tree.html")
        html = tpl.render(
            types=[
                {"iri": "urn:ex:Note", "label": "Note", "count": 3},
                {"iri": "urn:ex:EmptyA", "label": "Empty A", "count": 0},
                {"iri": "urn:ex:EmptyB", "label": "Empty B", "count": 0},
            ],
            type_icons={},
        )
        assert "More types (2)" in html
        assert 'data-testid="more-types-disclosure"' in html
        assert 'data-testid="type-count-badge">3<' in html


# ── D.5 & D.7: Popover Dismissal & App Tab Flat Parity ────────────────────


class TestD5AndD7WorkspacePolish:
    def test_ref_pill_popover_dismisses_on_tab_lifecycle_events(self):
        obj_read = (TEMPLATES_DIR / "browser" / "object_read.html").read_text(encoding="utf-8")
        ws_js = (STATIC_DIR / "js" / "workspace.js").read_text(encoding="utf-8")
        assert "sempkm:tab-activated" in obj_read
        assert "sempkm:tabs-empty" in obj_read
        assert "dismissReadPopovers" in ws_js

    def test_object_tab_app_uses_flat_surface_without_flip_container(self):
        env = _jinja_env()
        tpl = env.get_template("browser/object_tab_app.html")
        form = NodeShapeForm(
            shape_iri="urn:ex:NoteShape",
            target_class="urn:ex:Note",
            label="Note Shape",
            target_class_label="Note",
            properties=[
                PropertyShape(
                    path="http://purl.org/dc/terms/title",
                    name="Title",
                    datatype="http://www.w3.org/2001/XMLSchema#string",
                )
            ],
        )
        html = tpl.render(
            object_iri="urn:ex:note-1",
            object_label="My Note",
            object_type_label="Note",
            type_icon={"icon": "file-text", "color": "#0f766e"},
            renderer_app_id="demo-app",
            renderer_label="Demo App",
            read_fragment="/app/demo-app/read",
            edit_fragment="/app/demo-app/edit",
            has_custom_edit=False,
            is_favorite=False,
            mode="read",
            body_text="Hello",
            body_predicate="urn:sempkm:body",
            form=form,
            values={"http://purl.org/dc/terms/title": ["My Note"]},
            read_values={"http://purl.org/dc/terms/title": [{"value": "My Note", "source": "user"}]},
            ref_labels={},
            property_count=1,
        )
        assert "object-flip-container" not in html
        assert "object-flip-inner" not in html
        assert "object-face-read" not in html
        assert "object-face-edit" not in html
        assert 'class="object-stage"' in html
        assert 'class="object-surface"' in html
        assert 'data-testid="app-properties-disclosure"' in html
        assert 'data-testid="properties-sheet"' in html


# ── E.4 & admin/models.html: Offline Fonts & Button Classes ───────────────


class TestE4FontsAndAdminButtons:
    def test_theme_css_defines_offline_font_stacks_and_tabular_nums(self):
        css = (STATIC_DIR / "css" / "theme.css").read_text(encoding="utf-8")
        for token in ("--font-sans:", "--font-display:", "--font-serif:", "--font-mono:"):
            assert token in css, f"Missing {token} in theme.css"
        assert "tabular-nums" in css
        for external in ("fonts.googleapis.com", "fonts.gstatic.com", "use.typekit.net", "@import url"):
            assert external not in css

    def test_admin_models_has_no_undefined_warning_or_info_buttons(self):
        models_html = (TEMPLATES_DIR / "admin" / "models.html").read_text(encoding="utf-8")
        assert "btn-warning" not in models_html
        assert "btn-info" not in models_html
        assert "btn-secondary" in models_html
