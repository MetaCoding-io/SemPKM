"""Tests for Wave 15 Milestone 3: Parameterized Views, Holon Lenses & Model-Bundled Personas."""

import json
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth.models import User, UserSetting
from app.browser.objects import create_form, get_object
from app.browser.search import object_search, search_references
from app.browser.workspace import (
    _handle_by_tag,
    _handle_by_type,
    _handle_hierarchy,
    get_lens_closure,
    get_lens_stack,
    pop_lens,
    push_lens,
    tag_children,
    tree_children,
)
from app.dashboard.service import DashboardService
from app.db.base import Base
from app.models.manifest import ManifestSchema
from app.persona.router import api_router as persona_api_router
from app.persona.service import PersonaService
from app.services.models import ModelService
from app.services.prefixes import PrefixRegistry
from app.sparql.query_service import (
    QueryService,
    inject_lens_scope,
    normalize_parameters,
    substitute_bindings,
)
from app.sparql.router import SavedQueryCreate, SavedQueryOut, SavedQueryUpdate, router as sparql_router
from app.views.service import ViewSpec, ViewSpecService, apply_view_bindings, resolve_primary_subject_var


@pytest_asyncio.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite://", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


@pytest_asyncio.fixture
async def test_user(session_factory):
    uid = uuid.uuid4()
    async with session_factory() as session:
        user = User(
            id=uid,
            username="holon-tester",
            email="holon@example.com",
            display_name="Holon Tester",
            role="owner",
        )
        session.add(user)
        await session.commit()
    return SimpleNamespace(id=uid, username="holon-tester", email="holon@example.com", role="owner")


def _make_mock_request(triplestore_client, view_spec_service=None, query_params=None):
    from fastapi.templating import Jinja2Templates

    templates_dir = Path(__file__).resolve().parent.parent / "app" / "templates"
    templates = Jinja2Templates(directory=str(templates_dir))
    templates.env.filters["compact_iri"] = lambda v: v
    req = MagicMock()
    req.app.state.templates = templates
    req.app.state.triplestore_client = triplestore_client
    req.app.state.view_spec_service = view_spec_service
    req.query_params = query_params or {}
    req.headers = {}
    return req


class TestParameterizedBindings:
    def test_normalize_parameters_valid_and_rejects_invalid(self):
        assert normalize_parameters(["focus", "lens", "focus", "  item_1 "]) == ["focus", "lens", "item_1"]
        with pytest.raises(ValueError):
            normalize_parameters(["bad-name"])
        with pytest.raises(ValueError):
            normalize_parameters(["1startsWithDigit"])

    def test_substitute_bindings_injects_values_in_outer_where(self):
        q = (
            "PREFIX dcterms: <http://purl.org/dc/terms/>\n"
            "SELECT ?s ?title WHERE {\n"
            "  ?s dcterms:isPartOf ?focus ;\n"
            "     dcterms:title ?title .\n"
            "}"
        )
        bound = substitute_bindings(q, {"focus": "urn:example:proj-1"})
        assert "VALUES ?focus { <urn:example:proj-1> }" in bound
        assert bound.index("VALUES ?focus") > bound.index("WHERE {")

    def test_substitute_bindings_skips_when_var_unused_and_rejects_bad_iri(self):
        q = "SELECT ?s WHERE { ?s a <urn:example:Note> . }"
        assert substitute_bindings(q, {"focus": "urn:example:proj-1"}) == q
        with pytest.raises(ValueError):
            substitute_bindings(
                "SELECT ?s WHERE { ?s <urn:p> ?focus }",
                {"focus": "urn:bad> } SELECT * WHERE { ?x ?y ?z"},
            )

    def test_inject_lens_scope_supports_custom_subject_var(self):
        q = "SELECT ?item ?label WHERE { ?item a <urn:example:Task> . }"
        scoped = inject_lens_scope(q, "urn:example:proj-1", subject_var="?item")
        assert "?item <http://purl.org/dc/terms/isPartOf>* <urn:example:proj-1> ." in scoped

    def test_sparql_router_local_schemas_keep_parameters(self):
        c = SavedQueryCreate(name="Focus Q", query_text="SELECT ?s WHERE { ?s ?p ?focus }", parameters=["focus"])
        assert c.parameters == ["focus"]
        u = SavedQueryUpdate(parameters=["focus", "lens"])
        assert u.parameters == ["focus", "lens"]
        o = SavedQueryOut(
            id=str(uuid.uuid4()),
            name="Focus Q",
            description="",
            query_text="SELECT ?s WHERE { ?s ?p ?focus }",
            parameters=["focus"],
            created_at="2026-01-01T00:00:00Z",
            updated_at="2026-01-01T00:00:00Z",
        )
        assert o.parameters == ["focus"]


class TestQueryServiceParameters:
    @pytest.mark.asyncio
    async def test_save_get_update_fork_and_promote_with_parameters(self):
        mock_client = MagicMock()
        mock_client.update = AsyncMock(return_value=None)
        mock_client.query = AsyncMock()
        svc = QueryService(mock_client)
        uid = uuid.uuid4()

        saved = await svc.save_query(
            user_id=uid,
            name="Children",
            query_text="SELECT ?s WHERE { ?s <http://purl.org/dc/terms/isPartOf> ?focus }",
            parameters=["focus"],
        )
        assert saved.parameters == ["focus"]
        insert_sparql = mock_client.update.call_args_list[0][0][0]
        assert "<urn:sempkm:vocab:parameter> 'focus'" in insert_sparql or '<urn:sempkm:vocab:parameter> "focus"' in insert_sparql

        mock_client.query.return_value = {
            "results": {
                "bindings": [
                    {
                        "name": {"value": "Children"},
                        "text": {"value": "SELECT ?s WHERE { ?s <http://purl.org/dc/terms/isPartOf> ?focus }"},
                        "created": {"value": "2026-01-01T00:00:00Z"},
                        "updated": {"value": "2026-01-01T00:00:00Z"},
                        "owner": {"value": f"urn:sempkm:user:{uid}"},
                        "param": {"value": "focus"},
                    },
                    {
                        "name": {"value": "Children"},
                        "text": {"value": "SELECT ?s WHERE { ?s <http://purl.org/dc/terms/isPartOf> ?focus }"},
                        "created": {"value": "2026-01-01T00:00:00Z"},
                        "updated": {"value": "2026-01-01T00:00:00Z"},
                        "owner": {"value": f"urn:sempkm:user:{uid}"},
                        "param": {"value": "lens"},
                    },
                ]
            }
        }
        loaded = await svc.get_query(uuid.UUID(saved.id), uid)
        assert loaded is not None
        assert loaded.parameters == ["focus", "lens"]

        # For promote_query: get_promotion_status expects empty bindings (not yet promoted),
        # then promote_query calls get_query again.
        saved_bindings = mock_client.query.return_value
        mock_client.query = AsyncMock(side_effect=[
            saved_bindings,
            {"results": {"bindings": []}},
        ])
        promoted = await svc.promote_query(uuid.UUID(saved.id), uid, "Subitems", "table")
        assert promoted.parameters == ["focus", "lens"]


class TestViewSpecBindingsAndCompatibility:
    def test_resolve_primary_subject_var_and_apply_view_bindings(self):
        assert resolve_primary_subject_var("SELECT DISTINCT ?task ?title WHERE { ?task a ?t }") == "task"
        assert resolve_primary_subject_var("CONSTRUCT { ?s ?p ?o } WHERE { ?s ?p ?o }") == "s"

        spec = ViewSpec(
            spec_iri="urn:sempkm:view:child-tasks",
            label="Child Tasks",
            target_class="urn:example:Project",
            renderer_type="table",
            sparql_query="SELECT ?task ?title WHERE { ?task <http://purl.org/dc/terms/isPartOf> ?focus . ?task <urn:title> ?title . }",
            parameters=["focus"],
        )
        bound = apply_view_bindings(spec, focus_iri="urn:example:p1", lens_iri="urn:example:root")
        assert "VALUES ?focus { <urn:example:p1> }" in bound.sparql_query
        assert "?task <http://purl.org/dc/terms/isPartOf>* <urn:example:root> ." in bound.sparql_query

    def test_resolve_primary_subject_var_ignores_aggregate_alias_precedence(self):
        """Regression: lens scoping must bind primary subject var (?task), not aggregate alias (?count)."""
        q = (
            "SELECT ?task (COUNT(?sub) AS ?count) "
            "WHERE { ?task a <urn:example:Task> . OPTIONAL { ?sub <urn:example:p> ?task } } "
            "GROUP BY ?task"
        )
        assert resolve_primary_subject_var(q) == "task"
        q_alias_first = (
            "SELECT (COUNT(?sub) AS ?count) ?task "
            "WHERE { ?task a <urn:example:Task> . OPTIONAL { ?sub <urn:example:p> ?task } } "
            "GROUP BY ?task"
        )
        assert resolve_primary_subject_var(q_alias_first) == "task"
        spec = ViewSpec(
            spec_iri="urn:sempkm:view:task-counts",
            label="Task Counts",
            target_class="urn:example:Task",
            renderer_type="table",
            sparql_query=q,
        )
        bound = apply_view_bindings(spec, lens_iri="urn:example:root")
        assert "?task <http://purl.org/dc/terms/isPartOf>* <urn:example:root> ." in bound.sparql_query
        assert "?count <http://purl.org/dc/terms/isPartOf>*" not in bound.sparql_query

    @pytest.mark.asyncio
    async def test_get_compatible_views_for_object(self):
        mock_client = MagicMock()
        mock_client.query = AsyncMock(side_effect=[
            {
                "results": {
                    "bindings": [{"modelId": {"value": "example"}}]
                }
            },
            {
                "results": {
                    "bindings": [
                        {
                            "g": {"value": "urn:sempkm:model:example:views"},
                            "spec": {"value": "urn:view:project-tasks"},
                            "label": {"value": "Project Tasks"},
                            "targetClass": {"value": "urn:example:Project"},
                            "renderer": {"value": "table"},
                            "query": {"value": "SELECT ?s WHERE { ?s <urn:p> ?focus }"},
                            "param": {"value": "focus"},
                        },
                        {
                            "g": {"value": "urn:sempkm:model:example:views"},
                            "spec": {"value": "urn:view:note-only"},
                            "label": {"value": "Note Only"},
                            "targetClass": {"value": "urn:example:Note"},
                            "renderer": {"value": "table"},
                            "query": {"value": "SELECT ?s WHERE { ?s a <urn:example:Note> }"},
                            "param": {"value": "focus"},
                        },
                    ]
                }
            },
        ])
        mock_query_service = MagicMock()
        mock_query_service.list_promoted_views = AsyncMock(return_value=[
            SimpleNamespace(
                id="pv-1",
                display_label="Backlinks Focus",
                renderer_type="cards",
                type_filter="",
                query_text="SELECT ?s WHERE { ?s ?p ?focus }",
                parameters=["focus"],
            )
        ])
        svc = ViewSpecService(mock_client, MagicMock(), query_service=mock_query_service)
        views = await svc.get_compatible_views_for_object(["urn:example:Project"], user_id=uuid.uuid4())
        iris = [v.spec_iri for v in views]
        assert "urn:view:project-tasks" in iris
        assert "urn:sempkm:user-view:pv-1" in iris
        assert "urn:view:note-only" not in iris


class TestObjectTabFocusAndCreatePrefill:
    @pytest.mark.asyncio
    async def test_get_object_detects_focusable_and_renders_picker_preserving_editor(
        self, session_factory, test_user
    ):
        obj_iri = "https://example.org/proj-1"
        mock_client = MagicMock()
        mock_client.query = AsyncMock(return_value={
            "results": {
                "bindings": [
                    {
                        "p": {"value": "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"},
                        "o": {"value": "urn:example:Project"},
                        "source": {"value": "user"},
                    },
                    {
                        "p": {"value": "urn:sempkm:lens:focusable"},
                        "o": {"value": "true"},
                        "source": {"value": "lens_meta"},
                    },
                ]
            }
        })
        mock_shapes = MagicMock()
        mock_shapes.get_form_for_type = AsyncMock(return_value=None)
        mock_labels = MagicMock()
        mock_labels.resolve_batch = AsyncMock(return_value={obj_iri: "Alpha Project", "urn:example:Project": "Project"})
        mock_icons = MagicMock()
        mock_icons.get_type_icon = MagicMock(return_value={"icon": "folder", "color": "#000"})

        mock_view_spec_svc = MagicMock(spec=ViewSpecService)
        mock_view_spec_svc.get_compatible_views_for_object = AsyncMock(return_value=[
            ViewSpec(
                spec_iri="urn:view:tasks",
                label="Project Tasks",
                target_class="urn:example:Project",
                renderer_type="table",
                sparql_query="SELECT ?s WHERE { ?s ?p ?focus }",
                parameters=["focus"],
            )
        ])

        req = _make_mock_request(mock_client, view_spec_service=mock_view_spec_svc)
        async with session_factory() as db:
            resp = await get_object(
                request=req,
                object_iri=obj_iri,
                mode="read",
                embed=0,
                user=test_user,
                shapes_service=mock_shapes,
                label_service=mock_labels,
                client=mock_client,
                icon_svc=mock_icons,
                db=db,
            )

        assert resp.status_code == 200
        assert mock_client.query.call_count == 1
        html = resp.body.decode("utf-8")
        assert 'data-action="enter-lens"' in html
        assert 'data-change-action="object-view-select"' in html
        assert "Project Tasks" in html
        assert 'id="object-lens-view-' in html
        assert 'id="editor-section-' in html

    @pytest.mark.asyncio
    async def test_get_object_card_view_spec_emits_singular_card_route(
        self, session_factory, test_user
    ):
        obj_iri = "https://example.org/proj-1"
        mock_client = MagicMock()
        mock_client.query = AsyncMock(return_value={
            "results": {
                "bindings": [
                    {
                        "p": {"value": "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"},
                        "o": {"value": "urn:example:Project"},
                        "source": {"value": "user"},
                    },
                ]
            }
        })
        mock_shapes = MagicMock()
        mock_shapes.get_form_for_type = AsyncMock(return_value=None)
        mock_labels = MagicMock()
        mock_labels.resolve_batch = AsyncMock(return_value={obj_iri: "Alpha Project", "urn:example:Project": "Project"})
        mock_icons = MagicMock()
        mock_icons.get_type_icon = MagicMock(return_value={"icon": "folder", "color": "#000"})

        mock_view_spec_svc = MagicMock(spec=ViewSpecService)
        mock_view_spec_svc.get_compatible_views_for_object = AsyncMock(return_value=[
            ViewSpec(
                spec_iri="urn:view:task-cards",
                label="Task Cards",
                target_class="urn:example:Project",
                renderer_type="card",
                sparql_query="SELECT ?s WHERE { ?s ?p ?focus }",
                parameters=["focus"],
            ),
            ViewSpec(
                spec_iri="urn:sempkm:user-view:pv-cards",
                label="Promoted Cards",
                target_class="urn:example:Project",
                renderer_type="cards",
                sparql_query="SELECT ?s WHERE { ?s ?p ?focus }",
                parameters=["focus"],
            ),
        ])

        req = _make_mock_request(mock_client, view_spec_service=mock_view_spec_svc)
        async with session_factory() as db:
            resp = await get_object(
                request=req,
                object_iri=obj_iri,
                mode="read",
                embed=0,
                user=test_user,
                shapes_service=mock_shapes,
                label_service=mock_labels,
                client=mock_client,
                icon_svc=mock_icons,
                db=db,
            )

        assert resp.status_code == 200
        html = resp.body.decode("utf-8")
        assert "/browser/views/card/urn%3Aview%3Atask-cards?focus=https%3A%2F%2Fexample.org%2Fproj-1" in html
        assert "/browser/views/card/urn%3Asempkm%3Auser-view%3Apv-cards?focus=https%3A%2F%2Fexample.org%2Fproj-1" in html
        assert "/browser/views/cards/" not in html
        assert 'data-renderer="card"' in html
        assert 'data-renderer="cards"' not in html

    @pytest.mark.asyncio
    async def test_create_form_prefills_is_part_of_from_active_lens(self, session_factory, test_user):
        async with session_factory() as db:
            db.add(
                UserSetting(
                    user_id=test_user.id,
                    key="workspace.lens_stack",
                    value=json.dumps([{"iri": "https://example.org/proj-active", "label": "Active Proj"}]),
                )
            )
            await db.commit()

        prop_part = SimpleNamespace(
            path="http://purl.org/dc/terms/isPartOf",
            name="Part Of",
            datatype=None,
            target_class="urn:example:Project",
            order=1,
            group=None,
            min_count=0,
            max_count=None,
            in_values=[],
            default_value=None,
            description="",
            helptext="",
        )
        form = SimpleNamespace(
            target_class="urn:example:Task",
            label="Task",
            properties=[prop_part],
            groups=[],
            helptext="",
        )
        mock_shapes = MagicMock()
        mock_shapes.get_form_for_type = AsyncMock(return_value=form)
        mock_labels = MagicMock()
        mock_labels.resolve_batch = AsyncMock(return_value={"https://example.org/proj-active": "Active Proj"})
        mock_settings = MagicMock()
        mock_settings.get = AsyncMock(return_value="")

        req = _make_mock_request(MagicMock(), query_params={})
        async with session_factory() as db:
            resp = await create_form(
                request=req,
                type="urn:example:Task",
                prefill="",
                user=test_user,
                shapes_service=mock_shapes,
                label_service=mock_labels,
                settings_svc=mock_settings,
                db=db,
            )

        html = resp.body.decode("utf-8")
        assert "https://example.org/proj-active" in html


class TestLensEndpointsAndScoping:
    @pytest.mark.asyncio
    async def test_lens_push_pop_clear_and_closure(self, session_factory, test_user):
        async with session_factory() as db:
            mock_labels = MagicMock()
            mock_labels.resolve_batch = AsyncMock(return_value={"https://example.org/p1": "Proj 1"})

            req1 = MagicMock()
            req1.json = AsyncMock(return_value={"iri": "https://example.org/p1", "label": "Proj 1"})
            res1 = await push_lens(req1, user=test_user, label_service=mock_labels, db=db)
            body1 = json.loads(res1.body)
            assert len(body1["stack"]) == 1
            assert body1["active"]["iri"] == "https://example.org/p1"

            req2 = MagicMock()
            req2.json = AsyncMock(return_value={"iri": "https://example.org/p2", "label": "Sub 2"})
            res2 = await push_lens(req2, user=test_user, label_service=mock_labels, db=db)
            body2 = json.loads(res2.body)
            assert [c["iri"] for c in body2["stack"]] == ["https://example.org/p1", "https://example.org/p2"]

            mock_client = MagicMock()
            mock_client.query = AsyncMock(return_value={
                "results": {"bindings": [{"s": {"value": "https://example.org/p2"}}, {"s": {"value": "https://example.org/leaf"}}]}
            })
            closure_resp = await get_lens_closure(lens=None, user=test_user, client=mock_client, db=db)
            closure = json.loads(closure_resp.body)
            assert closure["lens"] == "https://example.org/p2"
            assert "https://example.org/leaf" in closure["iris"]

            popped = await pop_lens(all=0, keep=None, user=test_user, db=db)
            assert json.loads(popped.body)["active"]["iri"] == "https://example.org/p1"

            cleared = await pop_lens(all=1, keep=None, user=test_user, db=db)
            assert json.loads(cleared.body)["stack"] == []

    @pytest.mark.asyncio
    async def test_explorer_and_search_scoping_queries_include_is_part_of_closure(
        self, session_factory, test_user
    ):
        lens_iri = "https://example.org/proj-root"
        mock_client = MagicMock()
        mock_client.query = AsyncMock(return_value={"results": {"bindings": []}})
        mock_shapes = MagicMock()
        mock_shapes.get_types = AsyncMock(return_value=[{"iri": "urn:example:Task", "label": "Task"}])
        mock_labels = MagicMock()
        mock_labels.resolve_batch = AsyncMock(return_value={})
        mock_icons = MagicMock()
        mock_icons.get_icon_map = MagicMock(return_value={})
        mock_icons.get_type_icon = MagicMock(return_value={"icon": "circle", "color": "#000"})

        req = _make_mock_request(mock_client)
        await _handle_by_type(req, mock_shapes, mock_icons, label_service=mock_labels, lens_iri=lens_iri)
        assert f"<http://purl.org/dc/terms/isPartOf>* <{lens_iri}>" in mock_client.query.call_args[0][0]

        await _handle_hierarchy(req, mock_labels, mock_icons, lens_iri=lens_iri)
        assert f"dcterms:isPartOf <{lens_iri}>" in mock_client.query.call_args[0][0]

        await _handle_by_tag(req, mock_labels, mock_icons, lens_iri=lens_iri)
        assert f"<http://purl.org/dc/terms/isPartOf>* <{lens_iri}>" in mock_client.query.call_args[0][0]

        async with session_factory() as db:
            await tree_children(
                req,
                "urn:example:Task",
                lens=lens_iri,
                user=test_user,
                shapes_service=mock_shapes,
                label_service=mock_labels,
                icon_svc=mock_icons,
                db=db,
            )
            assert f"<http://purl.org/dc/terms/isPartOf>* <{lens_iri}>" in mock_client.query.call_args[0][0]

            await tag_children(
                req,
                tag="alpha",
                prefix=None,
                lens=lens_iri,
                user=test_user,
                label_service=mock_labels,
                icon_svc=mock_icons,
                db=db,
            )
            assert f"<http://purl.org/dc/terms/isPartOf>* <{lens_iri}>" in mock_client.query.call_args[0][0]

        await search_references(
            req,
            type="urn:example:Task",
            q="",
            lens=lens_iri,
            user=test_user,
            label_service=mock_labels,
            icon_svc=mock_icons,
            client=mock_client,
        )
        assert f"<http://purl.org/dc/terms/isPartOf>* <{lens_iri}>" in mock_client.query.call_args[0][0]

        await object_search(req, q="hello", lens=lens_iri, user=test_user, client=mock_client)
        assert f"dcterms:isPartOf* <{lens_iri}>" in mock_client.query.call_args[0][0]


class TestManifestPersonaEntrypointAndLifecycle:
    def test_manifest_resolves_and_validates_personas_entrypoint(self):
        manifest = ManifestSchema.model_validate({
            "manifest_version": "2.0",
            "modelId": "holon-demo",
            "version": "1.0.0",
            "name": "Holon Demo",
            "namespace": "urn:sempkm:model:holon-demo:",
            "entrypoints": {
                "personas": "personas/{modelId}.json",
            },
        })
        assert manifest.entrypoints.personas == "personas/holon-demo.json"

        with pytest.raises(ValueError):
            ManifestSchema.model_validate({
                "manifest_version": "2.0",
                "modelId": "holon-demo",
                "version": "1.0.0",
                "name": "Holon Demo",
                "namespace": "urn:sempkm:model:holon-demo:",
                "entrypoints": {
                    "personas": "../escape.json",
                },
            })

    @pytest.mark.asyncio
    async def test_persona_service_preserves_home_dashboard_and_source_model(self, session_factory, test_user):
        svc = PersonaService(session_factory)
        created = await svc.create(
            user_id=test_user.id,
            name="Workspace",
            home_dashboard_id="dash-uuid-1",
            source_model="crm",
        )
        assert created.home_dashboard_id == "dash-uuid-1"
        assert created.source_model == "crm"

        saved = await svc.save_state(
            uuid.UUID(created.id),
            test_user.id,
            layout_json='{"grid": {"root": {}}}',
        )
        assert saved is not None
        assert saved.home_dashboard_id == "dash-uuid-1"
        assert saved.source_model == "crm"
        assert '"grid"' in saved.layout_json

        # Upsert model persona idempotently & delete_by_model removes only tagged rows
        c1 = await svc.upsert_model_persona(
            model_id="crm",
            name="Sales Desk",
            explorer_mode="by-type",
            home_dashboard_id="dash-crm-1",
            user_id=test_user.id,
        )
        c2 = await svc.upsert_model_persona(
            model_id="crm",
            name="Sales Desk",
            explorer_mode="by-tag",
            home_dashboard_id="dash-crm-2",
            user_id=test_user.id,
        )
        assert c1 == 1
        assert c2 == 0
        deleted = await svc.delete_by_model("crm")
        assert deleted == 2

    @pytest.mark.asyncio
    async def test_model_service_install_and_remove_personas(self, tmp_path, session_factory, test_user):
        model_dir = tmp_path / "crm-mini"
        for sub in ("ontology", "shapes", "views", "dashboards", "personas"):
            (model_dir / sub).mkdir(parents=True)
        (model_dir / "manifest.yaml").write_text(
            "manifest_version: '2.0'\n"
            "modelId: crm-mini\n"
            "version: '1.0.0'\n"
            "name: CRM Mini\n"
            "namespace: 'urn:sempkm:model:crm-mini:'\n"
            "entrypoints:\n"
            "  dashboards: dashboards/dashboards.json\n"
            "  personas: personas/personas.json\n"
        )
        (model_dir / "ontology" / "crm-mini.jsonld").write_text(json.dumps({
            "@context": {"owl": "http://www.w3.org/2002/07/owl#"},
            "@graph": [{"@id": "urn:sempkm:model:crm-mini:Ontology", "@type": "owl:Ontology"}],
        }))
        (model_dir / "shapes" / "crm-mini.jsonld").write_text(json.dumps({"@graph": []}))
        (model_dir / "views" / "crm-mini.jsonld").write_text(json.dumps({"@graph": []}))
        (model_dir / "dashboards" / "dashboards.json").write_text(json.dumps({
            "dashboards": [
                {"name": "Sales Overview", "layout": "single", "blocks": []}
            ]
        }))
        (model_dir / "personas" / "personas.json").write_text(json.dumps([
            {
                "name": "Account Executive",
                "explorer_mode": "by-type",
                "home_dashboard_name": "Sales Overview",
            }
        ]))

        mock_client = MagicMock()
        mock_client.query = AsyncMock(return_value={"boolean": False, "results": {"bindings": []}})
        mock_client.construct = AsyncMock(return_value="@prefix owl: <http://www.w3.org/2002/07/owl#> .\n")
        mock_client.begin_transaction = AsyncMock(return_value="txn-1")
        mock_client.transaction_update = AsyncMock(return_value=None)
        mock_client.commit_transaction = AsyncMock(return_value=None)
        mock_client.rollback_transaction = AsyncMock(return_value=None)
        mock_client.update = AsyncMock(return_value=None)

        dash_svc = DashboardService(session_factory)
        persona_svc = PersonaService(session_factory)
        model_svc = ModelService(
            triplestore_client=mock_client,
            event_store=MagicMock(),
            prefix_registry=PrefixRegistry(),
            dashboard_service=dash_svc,
            persona_service=persona_svc,
        )

        with patch("app.services.models.is_model_installed", AsyncMock(return_value=False)), \
             patch("app.services.models.check_user_data_exists", AsyncMock(return_value=False)), \
             patch("app.services.models.clear_model_graphs", AsyncMock(return_value=None)), \
             patch("app.services.models.unregister_model", AsyncMock(return_value=None)):
            res = await model_svc.install(model_dir, user_id=test_user.id)
            assert res.success is True
            assert res.dashboards_created == 1
            assert res.personas_created == 1

            personas = await persona_svc.list_for_user(test_user.id)
            assert len(personas) == 1
            assert personas[0].name == "Account Executive"
            assert personas[0].source_model == "crm-mini"
            assert personas[0].home_dashboard_id is not None

            # Idempotent refresh doesn't duplicate
            with patch("app.services.models.is_model_installed", AsyncMock(return_value=True)):
                await model_svc.refresh_artifacts("crm-mini", model_dir=model_dir, user_id=test_user.id)
                assert len(await persona_svc.list_for_user(test_user.id)) == 1

                # Remove deletes bundled personas
                rem = await model_svc.remove("crm-mini")
                assert rem.success is True
                assert rem.personas_deleted == 1
                assert await persona_svc.list_for_user(test_user.id) == []
