"""Comprehensive tests for Block-Based Custom Multi-Object SHACL Forms,
Widget Library, KPI Progress & Action Bar blocks, and RDF Codec (GH #122).
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from jinja2 import Environment, FileSystemLoader
from jinja2_fragments.fastapi import Jinja2Blocks
from rdflib import Graph, Namespace
from rdflib.namespace import RDF
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.commands.router import _parse_commands, _resolve_slot_references
from app.dashboard.rdf_codec import (
    SEMPKM,
    dashboard_to_graph,
    parse_dashboard_rdf,
    serialize_dashboard_rdf,
)
from app.dashboard.registry import BLOCK_REGISTRY
from app.dashboard.router import api_router, browser_router
from app.dashboard.service import DashboardService
from app.dashboard.widgets import (
    WIDGET_CATALOG,
    XSD_ANY_URI,
    XSD_BOOLEAN,
    XSD_DATE,
    XSD_DATETIME,
    XSD_DECIMAL,
    XSD_INTEGER,
    XSD_STRING,
    assert_widget_compatible,
    get_widget,
    list_compatible_widgets,
    list_widgets,
    resolve_default_widget,
    validate_slot_config,
    validate_widget_compatibility,
    widget_names,
)
from app.db.base import Base
from app.services.shapes import NodeShapeForm, PropertyShape

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "app" / "templates"


def _prop(
    path: str = "urn:test:prop",
    name: str = "Prop",
    datatype: str | None = XSD_STRING,
    target_class: str | None = None,
    in_values: list[str] | None = None,
    min_count: int = 0,
    max_count: int | None = 1,
    default_value: str | None = None,
    node_kind: str | None = None,
) -> PropertyShape:
    return PropertyShape(
        path=path,
        name=name,
        datatype=datatype,
        target_class=target_class,
        in_values=in_values or [],
        min_count=min_count,
        max_count=max_count,
        default_value=default_value,
        node_kind=node_kind,
    )


# ---------------------------------------------------------------------------
# 1. SHACL Widget Library Catalog & Validation
# ---------------------------------------------------------------------------


class TestWidgetCatalog:
    EXPECTED_WIDGETS = {
        "text",
        "textarea",
        "markdown",
        "number-stepper",
        "slider",
        "toggle-switch",
        "segmented-pills",
        "rating-stars",
        "color-swatch",
        "date-picker",
        "reference-autocomplete",
        "tag-chips",
    }

    def test_all_twelve_widgets_registered(self):
        assert set(WIDGET_CATALOG.keys()) == self.EXPECTED_WIDGETS
        assert set(widget_names()) == self.EXPECTED_WIDGETS
        assert len(list_widgets()) == 12

    def test_get_widget_unknown_raises_key_error(self):
        with pytest.raises(KeyError, match="Unknown widget"):
            get_widget("nonexistent-widget")

    @pytest.mark.parametrize("wname", sorted(EXPECTED_WIDGETS))
    def test_every_widget_partial_template_exists(self, wname: str):
        spec = get_widget(wname)
        partial_path = TEMPLATES_DIR / spec.partial_template
        assert partial_path.is_file(), f"Missing partial {partial_path}"

    def test_text_textarea_markdown_tag_chips_compatibility(self):
        str_prop = _prop(datatype=XSD_STRING)
        untyped_prop = _prop(datatype=None)
        uri_prop = _prop(datatype=XSD_ANY_URI)
        int_prop = _prop(datatype=XSD_INTEGER)
        ref_prop = _prop(datatype=None, target_class="urn:test:Person")

        for w in ("text", "textarea", "markdown", "tag-chips"):
            assert validate_widget_compatibility(w, str_prop)[0] is True
            assert validate_widget_compatibility(w, untyped_prop)[0] is True
            assert validate_widget_compatibility(w, int_prop)[0] is False
            assert validate_widget_compatibility(w, ref_prop)[0] is False

        assert validate_widget_compatibility("text", uri_prop)[0] is True

    def test_numeric_widgets_compatibility(self):
        int_prop = _prop(datatype=XSD_INTEGER)
        dec_prop = _prop(datatype=XSD_DECIMAL)
        str_prop = _prop(datatype=XSD_STRING)
        date_prop = _prop(datatype=XSD_DATE)
        enum_num_prop = _prop(datatype=XSD_STRING, in_values=["1", "2", "3", "4", "5"])

        for w in ("number-stepper", "slider", "rating-stars"):
            assert validate_widget_compatibility(w, int_prop)[0] is True
            assert validate_widget_compatibility(w, dec_prop)[0] is True
            assert validate_widget_compatibility(w, str_prop)[0] is False
            assert validate_widget_compatibility(w, date_prop)[0] is False

        assert validate_widget_compatibility("rating-stars", enum_num_prop)[0] is True

    def test_toggle_switch_compatibility(self):
        bool_prop = _prop(datatype=XSD_BOOLEAN)
        two_enum = _prop(datatype=XSD_STRING, in_values=["yes", "no"])
        three_enum = _prop(datatype=XSD_STRING, in_values=["a", "b", "c"])
        str_prop = _prop(datatype=XSD_STRING)

        assert validate_widget_compatibility("toggle-switch", bool_prop)[0] is True
        assert validate_widget_compatibility("toggle-switch", two_enum)[0] is True
        assert validate_widget_compatibility("toggle-switch", three_enum)[0] is False
        assert validate_widget_compatibility("toggle-switch", str_prop)[0] is False

    def test_segmented_pills_compatibility(self):
        enum_prop = _prop(datatype=XSD_STRING, in_values=["todo", "in-progress", "done"])
        plain_str = _prop(datatype=XSD_STRING)
        ref_prop = _prop(datatype=None, target_class="urn:test:Project")

        assert validate_widget_compatibility("segmented-pills", enum_prop)[0] is True
        assert validate_widget_compatibility("segmented-pills", plain_str)[0] is False
        assert (
            validate_widget_compatibility(
                "segmented-pills", plain_str, {"options": ["a", "b"]}
            )[0]
            is True
        )
        assert validate_widget_compatibility("segmented-pills", ref_prop)[0] is False

    def test_color_swatch_date_picker_and_reference_compatibility(self):
        str_prop = _prop(datatype=XSD_STRING)
        date_prop = _prop(datatype=XSD_DATE)
        dt_prop = _prop(datatype=XSD_DATETIME)
        ref_prop = _prop(datatype=None, target_class="urn:test:Project")

        assert validate_widget_compatibility("color-swatch", str_prop)[0] is True
        assert validate_widget_compatibility("color-swatch", date_prop)[0] is False

        assert validate_widget_compatibility("date-picker", date_prop)[0] is True
        assert validate_widget_compatibility("date-picker", dt_prop)[0] is True
        assert validate_widget_compatibility("date-picker", str_prop)[0] is False

        assert validate_widget_compatibility("reference-autocomplete", ref_prop)[0] is True
        assert validate_widget_compatibility("reference-autocomplete", str_prop)[0] is False

    def test_assert_widget_compatible_raises_value_error(self):
        with pytest.raises(ValueError, match="requires xsd:date"):
            assert_widget_compatible("date-picker", _prop(datatype=XSD_INTEGER))

    def test_list_compatible_widgets_and_defaults(self):
        ref_prop = _prop(datatype=None, target_class="urn:test:Project")
        assert [w.name for w in list_compatible_widgets(ref_prop)] == [
            "reference-autocomplete"
        ]
        assert resolve_default_widget(ref_prop) == "reference-autocomplete"
        assert resolve_default_widget(_prop(datatype=XSD_BOOLEAN)) == "toggle-switch"
        assert resolve_default_widget(_prop(datatype=XSD_DATE)) == "date-picker"
        assert resolve_default_widget(_prop(datatype=XSD_INTEGER)) == "number-stepper"
        assert (
            resolve_default_widget(_prop(datatype=XSD_STRING, in_values=["a", "b"]))
            == "segmented-pills"
        )
        assert (
            resolve_default_widget(_prop(path="urn:sempkm:model:basic-pkm:tags"))
            == "tag-chips"
        )
        assert resolve_default_widget(_prop(path="urn:sempkm:body", name="Body")) == "markdown"

    def test_validate_slot_config_checks_bounds_and_compatibility(self):
        prop_map = {
            "dcterms:title": _prop(path="dcterms:title", name="Title", datatype=XSD_STRING),
            "bpkm:dueDate": _prop(path="bpkm:dueDate", name="Due Date", datatype=XSD_DATE),
        }
        assert (
            validate_slot_config(
                {
                    "name": "task",
                    "target_class": "bpkm:Task",
                    "col_span": 2,
                    "repeatable": True,
                    "fields": ["dcterms:title", "bpkm:dueDate"],
                    "widgets": {
                        "dcterms:title": "text",
                        "bpkm:dueDate": "date-picker",
                    },
                    "defaults": {"dcterms:title": "New Task"},
                },
                prop_map=prop_map,
            )
            == []
        )

        # Bad col_span
        errs = validate_slot_config({"name": "task", "col_span": 3})
        assert any("col_span" in e for e in errs)

        # Incompatible widget
        errs2 = validate_slot_config(
            {
                "name": "task",
                "widgets": {"dcterms:title": "date-picker"},
            },
            prop_map=prop_map,
        )
        assert any("requires xsd:date" in e for e in errs2)


# ---------------------------------------------------------------------------
# 2. All 12 Widget Partials Render Cleanly & CSP-Safe
# ---------------------------------------------------------------------------


class TestWidgetPartialsRender:
    @pytest.fixture
    def jinja_env(self):
        env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)), autoescape=True)
        return env

    @pytest.mark.parametrize(
        "widget_name,prop,opts,val,vals,expected_token",
        [
            ("text", _prop(path="dcterms:title", name="Title"), {}, "Hello", [], 'name="dcterms:title"'),
            ("textarea", _prop(path="dcterms:description", name="Desc"), {"rows": 3}, "Body", [], "<textarea"),
            ("markdown", _prop(path="urn:sempkm:body", name="Body"), {}, "# Hi", [], 'data-action="bw-markdown-tab"'),
            ("number-stepper", _prop(path="ex:count", name="Count", datatype=XSD_INTEGER), {"min": 0, "max": 10}, "3", [], 'data-action="bw-step-number"'),
            ("slider", _prop(path="ex:pct", name="Pct", datatype=XSD_INTEGER), {"min": 0, "max": 100, "step": 5}, "45", [], 'data-input-action="bw-slider-sync"'),
            ("toggle-switch", _prop(path="ex:done", name="Done", datatype=XSD_BOOLEAN), {}, "true", [], 'data-change-action="bw-toggle-sync"'),
            ("segmented-pills", _prop(path="ex:status", name="Status", in_values=["todo", "doing", "done"]), {}, "doing", [], 'data-action="bw-select-pill"'),
            ("rating-stars", _prop(path="ex:rating", name="Rating", datatype=XSD_INTEGER), {"max_stars": 5}, "4", [], 'data-action="bw-select-rating"'),
            ("color-swatch", _prop(path="ex:color", name="Color"), {"swatches": ["#0f766e", "#dc2626"]}, "#0f766e", [], 'data-action="bw-select-swatch"'),
            ("date-picker", _prop(path="ex:due", name="Due", datatype=XSD_DATE), {}, "2026-12-01", [], 'data-action="bw-date-today"'),
            ("reference-autocomplete", _prop(path="ex:proj", name="Project", datatype=None, target_class="urn:test:Project"), {}, "urn:proj:1", [], 'data-action="bw-clear-reference"'),
            ("tag-chips", _prop(path="ex:tags", name="Tags"), {}, "alpha", ["alpha", "beta"], 'data-enter-action="bw-add-chip"'),
        ],
    )
    def test_partial_renders_expected_controls_without_inline_handlers(
        self, jinja_env, widget_name, prop, opts, val, vals, expected_token
    ):
        spec = get_widget(widget_name)
        tmpl = jinja_env.get_template(spec.partial_template)
        html = tmpl.render(
            prop=prop,
            widget=spec,
            widget_options={**spec.default_options, **opts},
            field_id=f"bw_test_{widget_name}",
            input_name=prop.path,
            value=val,
            values=vals,
            ref_labels={"urn:proj:1": "Apollo"},
            is_required=False,
        )
        assert expected_token in html
        assert "onclick=" not in html.lower()
        assert "onchange=" not in html.lower()
        assert "hx-on:" not in html.lower()


# ---------------------------------------------------------------------------
# 3. BlockRegistry: kpi-progress, action-bar & enhanced form-group
# ---------------------------------------------------------------------------


class TestNewAndEnhancedBlocks:
    def test_kpi_progress_and_action_bar_registered(self):
        assert "kpi-progress" in BLOCK_REGISTRY.all_types()
        assert "action-bar" in BLOCK_REGISTRY.all_types()

        kpi = BLOCK_REGISTRY.get("kpi-progress")
        assert kpi.category == "data"
        assert kpi.icon == "gauge"

        ab = BLOCK_REGISTRY.get("action-bar")
        assert ab.category == "layout"
        assert ab.icon == "mouse-pointer-click"

    def test_kpi_progress_validation(self):
        BLOCK_REGISTRY.validate_block({
            "type": "kpi-progress",
            "config": {
                "query": "SELECT (COUNT(*) AS ?c) WHERE { ?s a ?t }",
                "label": "Done Tasks",
                "target": 10,
                "unit": "tasks",
                "thresholds": {"warn": 40, "ok": 80},
            },
        })
        with pytest.raises(ValueError, match="target.*> 0"):
            BLOCK_REGISTRY.validate_block({
                "type": "kpi-progress",
                "config": {"query": "SELECT ?c WHERE {}", "target": 0},
            })

    def test_action_bar_validation(self):
        BLOCK_REGISTRY.validate_block({
            "type": "action-bar",
            "config": {
                "title": "Quick Actions",
                "align": "left",
                "buttons": [
                    {"label": "New Task", "action": "open-create-form", "target": "urn:test:Task", "variant": "primary"},
                ],
            },
        })
        with pytest.raises(ValueError, match="requires non-empty 'action'"):
            BLOCK_REGISTRY.validate_block({
                "type": "action-bar",
                "config": {"buttons": [{"label": "Broken"}]},
            })

    def test_enhanced_form_group_validation(self):
        BLOCK_REGISTRY.validate_block({
            "type": "form-group",
            "config": {
                "submit_label": "Create Project & Tasks",
                "columns": 2,
                "slots": [
                    {
                        "name": "project",
                        "target_class": "urn:sempkm:model:basic-pkm:Project",
                        "col_span": 2,
                        "repeatable": False,
                        "fields": ["http://purl.org/dc/terms/title"],
                        "widgets": {"http://purl.org/dc/terms/title": "text"},
                        "defaults": {"http://purl.org/dc/terms/title": "Q1 Launch"},
                    },
                    {
                        "name": "tasks",
                        "target_class": "urn:sempkm:model:basic-pkm:Task",
                        "col_span": 1,
                        "repeatable": True,
                        "min_rows": 1,
                    },
                ],
                "edges": [
                    {
                        "source_slot": "tasks",
                        "target_slot": "project",
                        "predicate": "urn:sempkm:model:basic-pkm:project",
                    }
                ],
            },
        })

    def test_multi_object_repeatable_slot_batch_resolution(self):
        """1 Project + 2 repeatable Tasks linked via @slot:project resolve cleanly."""
        batch = [
            {
                "command": "object.create",
                "slot": "project",
                "params": {"type": "urn:test:Project", "properties": {"dcterms:title": "Apollo"}},
            },
            {
                "command": "object.create",
                "slot": "tasks__0",
                "params": {"type": "urn:test:Task", "properties": {"dcterms:title": "Design"}},
            },
            {
                "command": "object.create",
                "slot": "tasks__1",
                "params": {"type": "urn:test:Task", "properties": {"dcterms:title": "Build"}},
            },
            {
                "command": "edge.create",
                "params": {
                    "source": "@slot:tasks__0",
                    "target": "@slot:project",
                    "predicate": "urn:test:project",
                },
            },
            {
                "command": "edge.create",
                "params": {
                    "source": "@slot:tasks__1",
                    "target": "@slot:project",
                    "predicate": "urn:test:project",
                },
            },
        ]
        commands = _parse_commands(batch)
        slot_map = {
            "project": "urn:sempkm:data:Project/p1",
            "tasks__0": "urn:sempkm:data:Task/t1",
            "tasks__1": "urn:sempkm:data:Task/t2",
        }
        _resolve_slot_references(commands[3], slot_map)
        _resolve_slot_references(commands[4], slot_map)
        assert commands[3].params.source == "urn:sempkm:data:Task/t1"
        assert commands[3].params.target == "urn:sempkm:data:Project/p1"
        assert commands[4].params.source == "urn:sempkm:data:Task/t2"
        assert commands[4].params.target == "urn:sempkm:data:Project/p1"


# ---------------------------------------------------------------------------
# 4. Lossless RDF Codec (Turtle & JSON-LD)
# ---------------------------------------------------------------------------


SAMPLE_COMPLEX_DASHBOARD = {
    "id": "11111111-2222-3333-4444-555555555555",
    "name": "Project Intake Screen",
    "description": "Custom multi-object intake screen",
    "layout": "gridstack",
    "blocks": [
        {
            "type": "action-bar",
            "x": 0,
            "y": 0,
            "w": 12,
            "h": 1,
            "config": {
                "title": "Quick Actions",
                "align": "left",
                "buttons": [
                    {
                        "label": "Open Tasks",
                        "action": "open-view",
                        "target": "table",
                        "variant": "secondary",
                        "icon": "table",
                    }
                ],
            },
        },
        {
            "type": "kpi-progress",
            "x": 0,
            "y": 1,
            "w": 4,
            "h": 2,
            "config": {
                "query": "SELECT (COUNT(?t) AS ?c) WHERE { ?t a <urn:test:Task> }",
                "label": "Sprint Target",
                "target": 12,
                "unit": "tasks",
                "icon": "gauge",
                "thresholds": {"warn": 40, "ok": 80},
            },
        },
        {
            "type": "form-group",
            "x": 0,
            "y": 3,
            "w": 12,
            "h": 8,
            "config": {
                "submit_label": "Create Project & Tasks",
                "columns": 2,
                "slots": [
                    {
                        "name": "project",
                        "target_class": "urn:sempkm:model:basic-pkm:Project",
                        "label": "Project Details",
                        "col_span": 2,
                        "repeatable": False,
                        "fields": [
                            "http://purl.org/dc/terms/title",
                            "urn:sempkm:model:basic-pkm:status",
                            "urn:sempkm:model:basic-pkm:tags",
                        ],
                        "widgets": {
                            "urn:sempkm:model:basic-pkm:status": "segmented-pills",
                            "urn:sempkm:model:basic-pkm:tags": "tag-chips",
                        },
                        "defaults": {
                            "urn:sempkm:model:basic-pkm:status": "active",
                        },
                        "widget_options": {
                            "urn:sempkm:model:basic-pkm:status": {"options": ["active", "on-hold"]},
                        },
                    },
                    {
                        "name": "tasks",
                        "target_class": "urn:sempkm:model:basic-pkm:Task",
                        "label": "Initial Tasks",
                        "col_span": 1,
                        "repeatable": True,
                        "min_rows": 1,
                        "max_rows": 10,
                        "fields": ["http://purl.org/dc/terms/title"],
                    },
                ],
                "edges": [
                    {
                        "source_slot": "tasks",
                        "target_slot": "project",
                        "predicate": "urn:sempkm:model:basic-pkm:project",
                    }
                ],
            },
        },
    ],
}


class TestDashboardRdfCodec:
    def test_graph_uses_sempkm_vocabulary(self):
        g = dashboard_to_graph(SAMPLE_COMPLEX_DASHBOARD)
        assert len(list(g.subjects(RDF.type, SEMPKM.Dashboard))) == 1
        assert len(list(g.subjects(RDF.type, SEMPKM.Block))) == 3
        assert len(list(g.subjects(RDF.type, SEMPKM.FormSlot))) == 2
        assert len(list(g.subjects(RDF.type, SEMPKM.FormEdge))) == 1
        assert len(list(g.subjects(RDF.type, SEMPKM.SlotField))) == 4

    @pytest.mark.parametrize("fmt", ["turtle", "json-ld"])
    def test_lossless_roundtrip_turtle_and_jsonld(self, fmt: str):
        serialized, media_type = serialize_dashboard_rdf(SAMPLE_COMPLEX_DASHBOARD, fmt)
        assert serialized.strip()
        if fmt == "json-ld":
            assert media_type == "application/ld+json"
        else:
            assert media_type == "text/turtle"

        parsed = parse_dashboard_rdf(serialized, rdf_format=fmt)
        assert parsed["name"] == SAMPLE_COMPLEX_DASHBOARD["name"]
        assert parsed["description"] == SAMPLE_COMPLEX_DASHBOARD["description"]
        assert parsed["layout"] == "gridstack"
        assert parsed["blocks"] == SAMPLE_COMPLEX_DASHBOARD["blocks"]

    def test_auto_detects_format_and_rejects_invalid_rdf(self):
        ttl, _ = serialize_dashboard_rdf(SAMPLE_COMPLEX_DASHBOARD, "turtle")
        jld, _ = serialize_dashboard_rdf(SAMPLE_COMPLEX_DASHBOARD, "json-ld")
        assert parse_dashboard_rdf(ttl)["name"] == SAMPLE_COMPLEX_DASHBOARD["name"]
        assert parse_dashboard_rdf(jld)["name"] == SAMPLE_COMPLEX_DASHBOARD["name"]

        with pytest.raises(ValueError, match="Failed to parse"):
            parse_dashboard_rdf("not valid turtle ::: {{{", rdf_format="turtle")

        with pytest.raises(ValueError, match="does not contain a sempkm:Dashboard"):
            parse_dashboard_rdf("<urn:a> <urn:b> <urn:c> .", rdf_format="turtle")


# ---------------------------------------------------------------------------
# 5. FastAPI Integration: Slot Rendering, KPI/ActionBar, RDF Export/Import
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def async_session_factory():
    engine = create_async_engine("sqlite+aiosqlite://", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


@pytest_asyncio.fixture
async def test_user(async_session_factory):
    user = User(
        id=uuid.uuid4(),
        username="blockforms_user",
        email="blockforms@example.com",
        display_name="Block Forms Tester",
    )
    async with async_session_factory() as session:
        session.add(user)
        await session.commit()
        await session.refresh(user)
    return user


@pytest_asyncio.fixture
async def dashboard_service(async_session_factory):
    return DashboardService(async_session_factory)


@pytest_asyncio.fixture
def mock_shapes_service():
    project_shape = NodeShapeForm(
        shape_iri="urn:sempkm:model:basic-pkm:ProjectShape",
        target_class="urn:sempkm:model:basic-pkm:Project",
        label="Project Shape",
        properties=[
            _prop(path="http://purl.org/dc/terms/title", name="Title", datatype=XSD_STRING, min_count=1),
            _prop(
                path="urn:sempkm:model:basic-pkm:status",
                name="Status",
                datatype=XSD_STRING,
                in_values=["active", "completed", "on-hold"],
                default_value="active",
            ),
            _prop(path="urn:sempkm:model:basic-pkm:priorityScore", name="Priority Score", datatype=XSD_INTEGER),
            _prop(path="urn:sempkm:model:basic-pkm:tags", name="Tags", datatype=XSD_STRING, max_count=None),
            _prop(path="http://purl.org/dc/terms/created", name="Created", datatype=XSD_DATETIME),
        ],
    )
    task_shape = NodeShapeForm(
        shape_iri="urn:sempkm:model:basic-pkm:TaskShape",
        target_class="urn:sempkm:model:basic-pkm:Task",
        label="Task Shape",
        properties=[
            _prop(path="http://purl.org/dc/terms/title", name="Title", datatype=XSD_STRING, min_count=1),
            _prop(path="https://schema.org/dateCreated", name="Due Date", datatype=XSD_DATE),
            _prop(
                path="urn:sempkm:model:basic-pkm:project",
                name="Project",
                datatype=None,
                target_class="urn:sempkm:model:basic-pkm:Project",
            ),
        ],
    )
    svc = AsyncMock()

    async def _get_form(type_iri: str):
        if type_iri == project_shape.target_class:
            return project_shape
        if type_iri == task_shape.target_class:
            return task_shape
        return None

    svc.get_form_for_type.side_effect = _get_form
    return svc


@pytest_asyncio.fixture
async def integration_client(dashboard_service, test_user, mock_shapes_service):
    app = FastAPI()
    templates = Jinja2Blocks(directory=TEMPLATES_DIR)
    templates.env.filters.setdefault("tojson", json.dumps)
    app.state.templates = templates
    app.state.dashboard_service = dashboard_service
    app.state.shapes_service = mock_shapes_service

    async def override_user():
        return test_user

    app.dependency_overrides[get_current_user] = override_user
    app.include_router(browser_router)
    app.include_router(api_router)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


class TestDashboardApiAndRenderingIntegration:
    @pytest.mark.asyncio
    async def test_render_kpi_progress_and_action_bar(
        self, integration_client, dashboard_service, test_user
    ):
        dash = await dashboard_service.create(
            user_id=test_user.id,
            name="KPI & Action Test",
            layout="gridstack",
            blocks=[
                {
                    "type": "kpi-progress",
                    "x": 0, "y": 0, "w": 4, "h": 2,
                    "config": {
                        "query": "SELECT (COUNT(*) AS ?c) WHERE { ?s a ?t }",
                        "label": "Sprint Velocity",
                        "target": 20,
                        "unit": "pts",
                        "thresholds": {"warn": 50, "ok": 85},
                    },
                },
                {
                    "type": "action-bar",
                    "x": 4, "y": 0, "w": 8, "h": 1,
                    "config": {
                        "title": "Actions",
                        "align": "right",
                        "buttons": [
                            {"label": "New Task", "action": "open-create-form", "target": "urn:test:Task", "variant": "primary", "icon": "plus"},
                        ],
                    },
                },
            ],
        )

        kpi_resp = await integration_client.get(f"/browser/dashboard/{dash.id}/block/0")
        assert kpi_resp.status_code == 200
        assert "data-kpi-progress" in kpi_resp.text
        assert 'data-kpi-target="20"' in kpi_resp.text
        assert 'data-kpi-unit="pts"' in kpi_resp.text
        assert "Sprint Velocity" in kpi_resp.text

        ab_resp = await integration_client.get(f"/browser/dashboard/{dash.id}/block/1")
        assert ab_resp.status_code == 200
        assert "dashboard-block-action-bar" in ab_resp.text
        assert "action-bar-align-right" in ab_resp.text
        assert 'data-action="action-bar-trigger"' in ab_resp.text
        assert "New Task" in ab_resp.text

    @pytest.mark.asyncio
    async def test_curated_slot_form_ordering_widget_overrides_and_defaults(
        self, integration_client, dashboard_service, test_user
    ):
        dash = await dashboard_service.create(
            user_id=test_user.id,
            name="Curated Form Test",
            layout="gridstack",
            blocks=[
                {
                    "type": "form-group",
                    "x": 0, "y": 0, "w": 12, "h": 8,
                    "config": {
                        "submit_label": "Launch Project",
                        "slots": [
                            {
                                "name": "project",
                                "target_class": "urn:sempkm:model:basic-pkm:Project",
                                "col_span": 2,
                                "fields": [
                                    "urn:sempkm:model:basic-pkm:priorityScore",
                                    "http://purl.org/dc/terms/title",
                                    "urn:sempkm:model:basic-pkm:status",
                                    "urn:sempkm:model:basic-pkm:tags",
                                ],
                                "widgets": {
                                    "urn:sempkm:model:basic-pkm:priorityScore": "rating-stars",
                                    "urn:sempkm:model:basic-pkm:status": "segmented-pills",
                                    "urn:sempkm:model:basic-pkm:tags": "tag-chips",
                                },
                                "defaults": {
                                    "http://purl.org/dc/terms/title": "Preset Project",
                                    "urn:sempkm:model:basic-pkm:priorityScore": "4",
                                    "urn:sempkm:model:basic-pkm:tags": ["alpha", "beta"],
                                },
                            },
                            {
                                "name": "tasks",
                                "target_class": "urn:sempkm:model:basic-pkm:Task",
                                "col_span": 1,
                                "repeatable": True,
                                "fields": ["http://purl.org/dc/terms/title"],
                            },
                        ],
                        "edges": [
                            {
                                "source_slot": "tasks",
                                "target_slot": "project",
                                "predicate": "urn:sempkm:model:basic-pkm:project",
                            }
                        ],
                    },
                }
            ],
        )

        # Form-group container renders col_span, repeatable, and curated slot URLs
        fg_resp = await integration_client.get(f"/browser/dashboard/{dash.id}/block/0")
        assert fg_resp.status_code == 200
        fg_html = fg_resp.text
        assert "form-group-slot--span-2" in fg_html
        assert 'data-repeatable="true"' in fg_html
        assert 'data-action="fg-add-row"' in fg_html
        assert "Launch Project" in fg_html
        assert f"/browser/dashboard/{dash.id}/block/0/slot/project" in fg_html

        # Curated slot form renders fields in configured order with widget overrides & defaults
        slot_resp = await integration_client.get(
            f"/browser/dashboard/{dash.id}/block/0/slot/project?row_index=0"
        )
        assert slot_resp.status_code == 200
        slot_html = slot_resp.text
        idx_score = slot_html.index('data-prop-path="urn:sempkm:model:basic-pkm:priorityScore"')
        idx_title = slot_html.index('data-prop-path="http://purl.org/dc/terms/title"')
        idx_status = slot_html.index('data-prop-path="urn:sempkm:model:basic-pkm:status"')
        idx_tags = slot_html.index('data-prop-path="urn:sempkm:model:basic-pkm:tags"')
        assert idx_score < idx_title < idx_status < idx_tags
        assert 'data-bw-widget="rating-stars"' in slot_html
        assert 'data-bw-widget="segmented-pills"' in slot_html
        assert 'data-bw-widget="tag-chips"' in slot_html
        assert 'value="Preset Project"' in slot_html
        assert 'value="alpha"' in slot_html
        assert 'value="beta"' in slot_html
        # Excluded fields (like Created) are omitted
        assert "http://purl.org/dc/terms/created" not in slot_html

    @pytest.mark.asyncio
    async def test_shapes_fields_endpoint_returns_compatible_widgets(
        self, integration_client
    ):
        resp = await integration_client.get(
            "/browser/dashboard/shapes/fields",
            params={"type": "urn:sempkm:model:basic-pkm:Project"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["target_class"] == "urn:sempkm:model:basic-pkm:Project"
        by_path = {f["path"]: f for f in data["fields"]}
        assert "rating-stars" in by_path["urn:sempkm:model:basic-pkm:priorityScore"]["compatible_widgets"]
        assert "segmented-pills" in by_path["urn:sempkm:model:basic-pkm:status"]["compatible_widgets"]

    @pytest.mark.asyncio
    async def test_api_rejects_incompatible_widget_override(self, integration_client):
        resp = await integration_client.post(
            "/api/dashboard",
            json={
                "name": "Bad Widget Dashboard",
                "layout": "gridstack",
                "blocks": [
                    {
                        "type": "form-group",
                        "x": 0, "y": 0, "w": 12, "h": 6,
                        "config": {
                            "slots": [
                                {
                                    "name": "project",
                                    "target_class": "urn:sempkm:model:basic-pkm:Project",
                                    "widgets": {
                                        "http://purl.org/dc/terms/title": "date-picker"
                                    },
                                }
                            ],
                            "edges": [],
                        },
                    }
                ],
            },
        )
        assert resp.status_code == 400
        assert "requires xsd:date" in resp.json()["detail"]

    @pytest.mark.asyncio
    async def test_rdf_export_and_import_endpoints_roundtrip(
        self, integration_client, dashboard_service, test_user
    ):
        created = await dashboard_service.create(
            user_id=test_user.id,
            name=SAMPLE_COMPLEX_DASHBOARD["name"],
            description=SAMPLE_COMPLEX_DASHBOARD["description"],
            layout=SAMPLE_COMPLEX_DASHBOARD["layout"],
            blocks=SAMPLE_COMPLEX_DASHBOARD["blocks"],
        )

        # 1. Export Turtle
        ttl_resp = await integration_client.get(
            f"/api/dashboards/{created.id}/rdf?format=turtle"
        )
        assert ttl_resp.status_code == 200
        assert ttl_resp.headers["content-type"].startswith("text/turtle")
        assert "sempkm:Dashboard" in ttl_resp.text
        assert "sempkm:FormSlot" in ttl_resp.text

        # 2. Export JSON-LD via Accept header
        jld_resp = await integration_client.get(
            f"/api/dashboards/{created.id}/rdf",
            headers={"Accept": "application/ld+json"},
        )
        assert jld_resp.status_code == 200
        assert jld_resp.headers["content-type"].startswith("application/ld+json")

        # 3. Import raw Turtle
        imp_ttl = await integration_client.post(
            "/api/dashboards/import-rdf",
            content=ttl_resp.text,
            headers={"Content-Type": "text/turtle"},
        )
        assert imp_ttl.status_code == 201
        imp_data = imp_ttl.json()
        assert imp_data["id"] != created.id
        assert imp_data["name"] == SAMPLE_COMPLEX_DASHBOARD["name"]
        assert imp_data["blocks"] == SAMPLE_COMPLEX_DASHBOARD["blocks"]

        # 4. Import JSON-LD via JSON envelope with name override
        imp_jld = await integration_client.post(
            "/api/dashboards/import-rdf",
            json={
                "data": jld_resp.text,
                "format": "json-ld",
                "name": "Imported Clone",
            },
        )
        assert imp_jld.status_code == 201
        assert imp_jld.json()["name"] == "Imported Clone"
        assert imp_jld.json()["blocks"] == SAMPLE_COMPLEX_DASHBOARD["blocks"]

        # 5. Missing dashboard -> 404, bad RDF -> 400
        missing_resp = await integration_client.get(
            f"/api/dashboards/{uuid.uuid4()}/rdf"
        )
        assert missing_resp.status_code == 404

        bad_imp = await integration_client.post(
            "/api/dashboards/import-rdf",
            content="invalid ::: turtle",
            headers={"Content-Type": "text/turtle"},
        )
        assert bad_imp.status_code == 400
