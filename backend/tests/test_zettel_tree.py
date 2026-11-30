"""Unit and integration tests for Zettel Tree Viewer (GH #64, ZT-01..ZT-12)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import jinja2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth.dependencies import get_current_user
from app.dependencies import (
    get_label_service,
    get_query_service,
    get_shapes_service,
    get_view_spec_service,
)
from app.middleware.csp import CSPMiddleware
from app.services.shapes import NodeShapeForm, PropertyShape
from app.views.folgezettel import (
    ZettelNoteInput,
    build_zettel_forest,
    derive_parent_id,
    extract_section,
    folgezettel_sort_key,
)
from app.views.registry import RENDERER_REGISTRY, get_registered_renderers
from app.views.router import _VALID_RENDERERS, router as views_router
from app.views.service import ZK_PERMANENT_NOTE, ZK_SEQUENCE_ID, ViewSpec, ViewSpecService

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"
JS_DIR = REPO_ROOT / "frontend" / "static" / "js"


class TestFolgezettelParserAndSort:
    def test_derive_parent_id_chain_and_edge_cases(self):
        # PRD ZT-02 chain: 4.1b1a1 -> 4.1b1a -> 4.1b1 -> 4.1b -> 4.1 -> 4 -> None
        assert derive_parent_id("4.1b1a1") == "4.1b1a"
        assert derive_parent_id("4.1b1a") == "4.1b1"
        assert derive_parent_id("4.1b1") == "4.1b"
        assert derive_parent_id("4.1b") == "4.1"
        assert derive_parent_id("4.1") == "4"
        assert derive_parent_id("4") is None

        # Multi-digit and multi-letter runs
        assert derive_parent_id("4.12b") == "4.12"
        assert derive_parent_id("4.12") == "4"
        assert derive_parent_id("4.1aa") == "4.1"
        assert derive_parent_id("2.2a1b1a") == "2.2a1b1"

        # ID with no dot
        assert derive_parent_id("1a2b") == "1a2"
        assert derive_parent_id("1a2") == "1a"
        assert derive_parent_id("1a") == "1"
        assert derive_parent_id("12") is None
        assert derive_parent_id("") is None

    def test_extract_section(self):
        assert extract_section("4.1b1a1") == "4"
        assert extract_section("4") == "4"
        assert extract_section("12.3a") == "12"
        assert extract_section("1a") == "1"
        assert extract_section("09.3c") == "9"
        assert extract_section("") is None
        assert extract_section("abc") is None

    def test_natural_sibling_sort_order(self):
        # PRD ZT-03: [4.1b10, 4.1b2, 4.1b1] -> [4.1b1, 4.1b2, 4.1b10]
        ids = ["4.1b10", "4.1b2", "4.1b1"]
        assert sorted(ids, key=folgezettel_sort_key) == ["4.1b1", "4.1b2", "4.1b10"]

        # Letters & multi-letter runs: a < b < z < aa < ab
        alpha_ids = ["4.1aa", "4.1b", "4.1z", "4.1a", "4.1ab"]
        assert sorted(alpha_ids, key=folgezettel_sort_key) == [
            "4.1a",
            "4.1b",
            "4.1z",
            "4.1aa",
            "4.1ab",
        ]


class TestFolgezettelForestBuilder:
    def test_orphan_renders_under_unattached_in_section(self):
        # PRD ZT-04: 9.3c with no 9.3 renders under "Unattached" in section 9
        notes = [
            ZettelNoteInput(uri="urn:n:9.3c", label="Orphan Note", sequence_id="9.3c"),
            ZettelNoteInput(uri="urn:n:9.3c1", label="Orphan Child", sequence_id="9.3c1"),
        ]
        forest = build_zettel_forest(notes)
        assert len(forest.sections) == 1
        sec = forest.sections[0]
        assert sec.section_id == "9"
        assert sec.has_heading_note is False
        assert len(sec.roots) == 1
        unattached = sec.roots[0]
        assert unattached.is_synthetic is True
        assert unattached.label == "Unattached"
        assert len(unattached.children) == 1
        orphan = unattached.children[0]
        assert orphan.uri == "urn:n:9.3c"
        assert orphan.is_unattached is True
        assert len(orphan.children) == 1
        assert orphan.children[0].uri == "urn:n:9.3c1"
        assert orphan.children[0].is_unattached is False

    def test_follows_from_fallback_breaks_cycles_without_dropping_notes(self):
        # PRD ZT-04: two notes with no sequenceId that followsFrom each other
        notes = [
            ZettelNoteInput(uri="urn:n:a", label="Alpha", sequence_id="", follows_from=["urn:n:b"]),
            ZettelNoteInput(uri="urn:n:b", label="Beta", sequence_id="", follows_from=["urn:n:a"]),
        ]
        forest = build_zettel_forest(notes)
        assert forest.total_notes == 2
        assert len(forest.sections) == 1
        unattached = forest.sections[0].roots[0]
        assert unattached.is_synthetic is True
        # Both notes appear in the rendered tree with no infinite loop
        rendered_uris: list[str] = []

        def _collect(node):
            if not node.is_synthetic:
                rendered_uris.append(node.uri)
            for c in node.children:
                _collect(c)

        _collect(unattached)
        assert set(rendered_uris) == {"urn:n:a", "urn:n:b"}

    def test_section_and_structure_note_scoping_and_depth2_collapse(self):
        notes = [
            ZettelNoteInput(uri="urn:n:4", label="Section 4 Root", sequence_id="4"),
            ZettelNoteInput(uri="urn:n:4.1", label="Sub 4.1", sequence_id="4.1"),
            ZettelNoteInput(uri="urn:n:4.1b", label="Branch 4.1b", sequence_id="4.1b"),
            ZettelNoteInput(uri="urn:n:4.1b1", label="Leaf 4.1b1", sequence_id="4.1b1"),
            ZettelNoteInput(uri="urn:n:2", label="Section 2 Root", sequence_id="2"),
        ]
        structures = [
            {"uri": "urn:s:1", "label": "Argument Map", "includes": ["urn:n:4.1", "urn:n:4.1b"]},
        ]

        # Default: all sections, collapsed at depth >= 2
        all_forest = build_zettel_forest(notes, structure_notes=structures)
        assert [s.section_id for s in all_forest.sections] == ["2", "4"]
        sec4 = all_forest.sections[1]
        assert sec4.has_heading_note is True
        node_4 = sec4.roots[0]
        assert node_4.collapsed_by_default is False
        node_4_1 = node_4.children[0]
        assert node_4_1.collapsed_by_default is True  # depth 2 with child 4.1b

        # Scoped to section 4: only 4.* notes, not collapsed by default
        sec4_forest = build_zettel_forest(notes, section_filter="4", structure_notes=structures)
        assert [s.section_id for s in sec4_forest.sections] == ["4"]
        assert sec4_forest.total_notes == 4
        assert sec4_forest.sections[0].roots[0].children[0].collapsed_by_default is False

        # Scoped to StructureNote: only included notes
        struct_forest = build_zettel_forest(notes, section_filter="structure:urn:s:1", structure_notes=structures)
        assert struct_forest.total_notes == 2
        assert len(struct_forest.available_sections) == 2  # dropdown still lists all sections


class TestTreeRendererRegistrationAndModel:
    def test_tree_registered_in_registry_and_router(self):
        assert "tree" in RENDERER_REGISTRY
        entry = get_registered_renderers()["tree"]
        assert entry["type"] == "tree"
        assert entry["template"] == "browser/tree_view.html"
        assert "tree" in _VALID_RENDERERS

    @pytest.mark.asyncio
    async def test_compatible_types_filters_to_sequence_id_shapes(self):
        shapes_svc = AsyncMock()
        shapes_svc.get_types = AsyncMock(
            return_value=[
                {"iri": ZK_PERMANENT_NOTE, "label": "Permanent Note"},
                {"iri": "urn:sempkm:model:basic-pkm:Note", "label": "Note"},
            ]
        )

        async def _get_form(t_iri: str):
            if t_iri == ZK_PERMANENT_NOTE:
                return NodeShapeForm(
                    shape_iri="urn:s:perm",
                    target_class=ZK_PERMANENT_NOTE,
                    label="Permanent Note Shape",
                    properties=[PropertyShape(path=ZK_SEQUENCE_ID, name="Sequence ID")],
                )
            return NodeShapeForm(
                shape_iri="urn:s:note",
                target_class=t_iri,
                label="Note Shape",
                properties=[PropertyShape(path="http://purl.org/dc/terms/title", name="Title")],
            )

        shapes_svc.get_form_for_type = _get_form
        svc = ViewSpecService(client=AsyncMock(), label_service=MagicMock(), shapes_service=shapes_svc)
        compat = await svc.get_compatible_types("tree")
        assert compat == [{"iri": ZK_PERMANENT_NOTE, "label": "Permanent Note"}]

    def test_zettelkasten_bundle_defines_trains_of_thought_tree_view(self):
        views_path = REPO_ROOT / "models" / "zettelkasten" / "views" / "zettelkasten.jsonld"
        data = json.loads(views_path.read_text(encoding="utf-8"))
        specs = [
            item
            for item in data["@graph"]
            if item.get("@type") == "sempkm:ViewSpec" and item.get("sempkm:rendererType") == "tree"
        ]
        assert len(specs) == 1
        assert specs[0]["@id"] == "zk:view-trains-of-thought"
        assert specs[0]["rdfs:label"] == "Trains of Thought"
        assert specs[0]["sempkm:targetClass"] == {"@id": "zk:PermanentNote"}

    def test_tree_view_js_syntax(self):
        proc = subprocess.run(
            ["node", "--check", str(JS_DIR / "tree-view.js")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr


class TestTreeViewRoutes:
    def _build_test_client(self) -> TestClient:
        app = FastAPI()
        app.add_middleware(CSPMiddleware)
        app.include_router(views_router)

        env = jinja2.Environment(
            loader=jinja2.FileSystemLoader(str(TEMPLATES_DIR)),
            autoescape=True,
        )
        env.filters["asset_url"] = lambda name: f"/static/{name}"
        templates = MagicMock()
        templates.env = env

        def _render(request, name, context):
            from fastapi.responses import HTMLResponse
            return HTMLResponse(content=env.get_template(name).render(context))

        templates.TemplateResponse = _render
        app.state.templates = templates

        triplestore_client = MagicMock()

        async def _mock_query(sparql: str):
            if "StructureNote" in sparql:
                return {"results": {"bindings": []}}
            if "STRSTARTS" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {
                                "pred": {"value": "urn:sempkm:model:zettelkasten:supports"},
                                "target": {"value": "urn:n:4.1"},
                                "targetSeq": {"value": "4.1"},
                            }
                        ]
                    }
                }
            if "?source ?pred" in sparql:
                return {"results": {"bindings": []}}
            if "LIMIT 1" in sparql:
                return {"results": {"bindings": [{"seq": {"value": "4.1b"}}]}}
            return {
                "results": {
                    "bindings": [
                        {
                            "s": {"value": "urn:n:4"},
                            "type": {"value": ZK_PERMANENT_NOTE},
                            "sequenceId": {"value": "4"},
                            "body": {"value": "Root body"},
                        },
                        {
                            "s": {"value": "urn:n:4.1"},
                            "type": {"value": ZK_PERMANENT_NOTE},
                            "sequenceId": {"value": "4.1"},
                            "body": {"value": "Child body"},
                        },
                        {
                            "s": {"value": "urn:n:4.1b"},
                            "type": {"value": ZK_PERMANENT_NOTE},
                            "sequenceId": {"value": "4.1b"},
                            "body": {"value": "Branch body"},
                        },
                    ]
                }
            }

        triplestore_client.query = AsyncMock(side_effect=_mock_query)

        label_svc = MagicMock()
        label_svc.resolve_batch = AsyncMock(
            return_value={
                "urn:n:4": "Root Four",
                "urn:n:4.1": "Note 4.1",
                "urn:n:4.1b": "Note 4.1b",
                ZK_PERMANENT_NOTE: "Permanent Note",
                "urn:sempkm:model:zettelkasten:supports": "Supports",
            }
        )

        shapes_svc = AsyncMock()
        shapes_svc.get_types = AsyncMock(
            return_value=[{"iri": ZK_PERMANENT_NOTE, "label": "Permanent Note"}]
        )
        shapes_svc.get_form_for_type = AsyncMock(
            return_value=NodeShapeForm(
                shape_iri="urn:s:perm",
                target_class=ZK_PERMANENT_NOTE,
                label="Permanent Note Shape",
                properties=[PropertyShape(path=ZK_SEQUENCE_ID, name="Sequence ID")],
            )
        )

        view_svc = ViewSpecService(
            client=triplestore_client,
            label_service=label_svc,
            shapes_service=shapes_svc,
        )
        view_svc.get_all_view_specs = AsyncMock(
            return_value=[
                ViewSpec(
                    spec_iri="urn:sempkm:model:zettelkasten:view-trains-of-thought",
                    label="Trains of Thought",
                    target_class=ZK_PERMANENT_NOTE,
                    renderer_type="tree",
                    sparql_query="SELECT ?s WHERE { ?s a <urn:sempkm:model:zettelkasten:PermanentNote> }",
                    source_model="zettelkasten",
                )
            ]
        )

        query_svc = MagicMock()
        query_svc.list_user_queries = AsyncMock(return_value=[])
        query_svc.list_model_queries = AsyncMock(return_value=[])

        fake_user = MagicMock()
        fake_user.id = "00000000-0000-0000-0000-000000000001"

        app.dependency_overrides[get_current_user] = lambda: fake_user
        app.dependency_overrides[get_view_spec_service] = lambda: view_svc
        app.dependency_overrides[get_label_service] = lambda: label_svc
        app.dependency_overrides[get_shapes_service] = lambda: shapes_svc
        app.dependency_overrides[get_query_service] = lambda: query_svc
        return TestClient(app)

    def test_tree_spec_route_and_detail_endpoint(self):
        client = self._build_test_client()

        resp = client.get(
            "/browser/views/tree/urn%3Asempkm%3Amodel%3Azettelkasten%3Aview-trains-of-thought"
        )
        assert resp.status_code == 200
        assert 'role="tree"' in resp.text
        assert 'role="treeitem"' in resp.text
        assert "Root Four" in resp.text
        assert "Note 4.1b" in resp.text
        csp = resp.headers.get("content-security-policy", "")
        assert "'unsafe-inline'" not in csp.split("style-src")[0]
        assert "'nonce-" in csp

        embed_resp = client.get(
            "/browser/views/tree/urn%3Asempkm%3Amodel%3Azettelkasten%3Aview-trains-of-thought?embed=1"
        )
        assert embed_resp.status_code == 200
        assert embed_resp.headers.get("x-embed-mode") == "1"

        detail_resp = client.get("/browser/views/tree/detail?uri=urn:n:4.1b")
        assert detail_resp.status_code == 200
        assert "Chain" in detail_resp.text
        assert "previous" in detail_resp.text
        assert "Supports" in detail_resp.text
        assert "Nothing links here yet" in detail_resp.text
