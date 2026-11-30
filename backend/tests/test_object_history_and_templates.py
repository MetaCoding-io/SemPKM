"""Unit and endpoint tests for GH #117 (Per-Object History & Restore)
and GH #120 (Per-Shape Default Markdown Body Templates).
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

os.environ.setdefault("SECRET_KEY", "test-secret-key-for-pytest")

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from jinja2_fragments.fastapi import Jinja2Blocks
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import DCTERMS, RDF, RDFS, SH, XSD
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth.dependencies import get_current_user, require_role
from app.auth.models import User
from app.browser._helpers import get_icon_service, get_settings_service
from app.browser.objects import objects_router
from app.db.base import Base
from app.db.session import get_db_session
from app.dependencies import (
    get_event_store,
    get_label_service,
    get_shapes_service,
    get_triplestore_client,
    get_validation_queue,
)
from app.events.query import EventDetail, EventQueryService, EventSummary
from app.events.store import EventResult, Operation
from app.services.icons import IconService
from app.services.settings import SettingsService
from app.services.shapes import (
    SEMPKM_BODY_TEMPLATE,
    NodeShapeForm,
    PropertyShape,
    ShapesService,
)
from app.template_helpers import init_template_helpers

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"


def _make_user(role: str = "owner") -> User:
    return User(
        id=uuid.uuid4(),
        email="history-templates-test@example.com",
        display_name="Alice Tester",
        role=role,
    )


async def _make_test_app(
    *,
    user: User | None = None,
    triplestore_client=None,
    label_service=None,
    shapes_service=None,
    event_store=None,
    validation_queue=None,
    settings_service=None,
):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    app = FastAPI()
    templates = Jinja2Blocks(directory=TEMPLATES_DIR)
    templates.env.filters["compact_iri"] = (
        lambda iri: iri.rsplit(":", 1)[-1].rsplit("/", 1)[-1]
    )
    templates.env.filters["dict_without"] = (
        lambda d, k: {kk: vv for kk, vv in d.items() if kk != k}
    )
    app.state.templates = templates
    init_template_helpers(app)
    app.include_router(objects_router, prefix="/browser")

    u = user or _make_user()
    app.dependency_overrides[get_current_user] = lambda: u
    app.dependency_overrides[require_role("owner", "member")] = lambda: u

    async def _override_db():
        async with factory() as sess:
            yield sess

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_icon_service] = lambda: IconService(models_dir="/nonexistent")
    app.dependency_overrides[get_settings_service] = lambda: (
        settings_service or SettingsService(installed_models_dir=None)
    )

    if triplestore_client is not None:
        app.dependency_overrides[get_triplestore_client] = lambda: triplestore_client
    if label_service is not None:
        app.dependency_overrides[get_label_service] = lambda: label_service
    if shapes_service is not None:
        app.dependency_overrides[get_shapes_service] = lambda: shapes_service
    if event_store is not None:
        app.dependency_overrides[get_event_store] = lambda: event_store
    if validation_queue is not None:
        app.dependency_overrides[get_validation_queue] = lambda: validation_queue

    return app, engine, factory


# ---------------------------------------------------------------------------
# GH #120: ShapesService extraction & safe placeholder expansion
# ---------------------------------------------------------------------------


class TestShapeBodyTemplateExtractionAndExpansion:
    def test_extracts_body_template_from_nodeshape(self):
        g = Graph()
        shape = URIRef("urn:test:NoteShape")
        target = URIRef("urn:test:Note")
        g.add((shape, RDF.type, SH.NodeShape))
        g.add((shape, SH.targetClass, target))
        g.add((shape, RDFS.label, Literal("Note Shape")))
        g.add((shape, SEMPKM_BODY_TEMPLATE, Literal("# {{title}}\n\nDate: {{date}}")))

        svc = ShapesService(MagicMock())
        form = svc._extract_node_shape(g, shape)
        assert form is not None
        assert form.body_template == "# {{title}}\n\nDate: {{date}}"

    def test_extracts_body_template_from_body_property_shape_and_default_value(self):
        g = Graph()
        shape = URIRef("urn:test:JournalShape")
        target = URIRef("urn:test:Journal")
        body_prop = URIRef("urn:test:JournalBodyProp")
        status_prop = URIRef("urn:test:JournalStatusProp")

        g.add((shape, RDF.type, SH.NodeShape))
        g.add((shape, SH.targetClass, target))
        g.add((shape, SH.name, Literal("Journal")))
        g.add((shape, SH.property, status_prop))
        g.add((shape, SH.property, body_prop))

        # Non-body defaultValue must NOT become body_template
        g.add((status_prop, SH.path, URIRef("urn:test:status")))
        g.add((status_prop, SH.name, Literal("Status")))
        g.add((status_prop, SH.defaultValue, Literal("draft")))

        # Body PropertyShape sh:defaultValue fallback
        g.add((body_prop, SH.path, URIRef("urn:test:body")))
        g.add((body_prop, SH.name, Literal("Body")))
        g.add((body_prop, SH.defaultValue, Literal("## Highlights\n- ")))

        svc = ShapesService(MagicMock())
        form = svc._extract_node_shape(g, shape)
        assert form is not None
        assert form.body_template == "## Highlights\n- "

        # Explicit sempkm:bodyTemplate on body PropertyShape overrides sh:defaultValue
        g.add((body_prop, SEMPKM_BODY_TEMPLATE, Literal("## Template\n{{date}}")))
        form2 = svc._extract_node_shape(g, shape)
        assert form2 is not None
        assert form2.body_template == "## Template\n{{date}}"

    def test_render_body_template_safe_placeholder_expansion(self):
        fixed_now = datetime(2026, 11, 30, 14, 35, 12, tzinfo=timezone.utc)
        tpl = (
            "# {{title}}\n"
            "Type: {{ type }}\n"
            "Date: {{date}}\n"
            "Datetime: {{datetime}}\n"
            "ISO: {{iso_datetime}}\n"
            "Unknown: {{unknown_key}} {title.__class__}"
        )
        rendered = ShapesService.render_body_template(
            tpl,
            title="Design Notes",
            type_label="Note",
            now=fixed_now,
        )
        assert "# Design Notes" in rendered
        assert "Type: Note" in rendered
        assert "Date: 2026-11-30" in rendered
        assert "Datetime: 2026-11-30 14:35" in rendered
        assert "ISO: 2026-11-30T14:35:12+00:00" in rendered
        # Unknown placeholders and Python format expressions must remain literal
        assert "{{unknown_key}}" in rendered
        assert "{title.__class__}" in rendered

    def test_render_body_template_keeps_missing_title_when_requested(self):
        fixed_now = datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc)
        tpl = "# {{title}}\n\nCreated {{date}}"
        kept = ShapesService.render_body_template(
            tpl, title="", now=fixed_now, keep_missing_title=True
        )
        assert kept == "# {{title}}\n\nCreated 2026-11-30"
        cleared = ShapesService.render_body_template(
            tpl, title="", now=fixed_now, keep_missing_title=False
        )
        assert cleared == "# \n\nCreated 2026-11-30"


# ---------------------------------------------------------------------------
# GH #120: GET /objects/new, POST /objects, and /objects/body-template
# ---------------------------------------------------------------------------


def _make_note_form_with_template(body_template: str | None = None) -> NodeShapeForm:
    return NodeShapeForm(
        shape_iri="urn:sempkm:model:basic-pkm:NoteShape",
        target_class="urn:sempkm:model:basic-pkm:Note",
        label="Note Shape",
        groups=[],
        properties=[
            PropertyShape(
                path=str(DCTERMS.title),
                name="Title",
                datatype=str(XSD.string),
                min_count=1,
                max_count=1,
            ),
            PropertyShape(
                path="urn:sempkm:model:basic-pkm:body",
                name="Body",
                datatype=str(XSD.string),
                max_count=1,
            ),
        ],
        body_template=body_template,
    )


def _make_project_form_without_body(body_template: str | None = None) -> NodeShapeForm:
    return NodeShapeForm(
        shape_iri="urn:sempkm:model:basic-pkm:ProjectShape",
        target_class="urn:sempkm:model:basic-pkm:Project",
        label="Project Shape",
        groups=[],
        properties=[
            PropertyShape(
                path=str(DCTERMS.title),
                name="Title",
                datatype=str(XSD.string),
                min_count=1,
                max_count=1,
            ),
        ],
        body_template=body_template,
    )


class TestBodyTemplateEndpoints:
    async def test_create_form_prepopulates_shape_template(self):
        form = _make_note_form_with_template("# {{title}}\n\nDate: {{date}}\n\n## Summary\n")
        shapes_svc = MagicMock()
        shapes_svc.get_form_for_type = AsyncMock(return_value=form)
        label_svc = MagicMock()
        label_svc.resolve_batch = AsyncMock(return_value={})

        app, engine, _ = await _make_test_app(
            shapes_service=shapes_svc, label_service=label_svc
        )
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://t"
            ) as client:
                resp = await client.get(
                    "/browser/objects/new",
                    params={"type": "urn:sempkm:model:basic-pkm:Note"},
                )
            assert resp.status_code == 200
            today = datetime.now(timezone.utc).date().isoformat()
            assert f"Date: {today}" in resp.text
            assert "## Summary" in resp.text
            assert 'name="_template_applied"' in resp.text
            assert "Shape Default" in resp.text
        finally:
            await engine.dispose()

    async def test_create_object_applies_template_when_body_omitted_and_preserves_explicit_body(self):
        form = _make_note_form_with_template("# {{title}}\n\nCreated {{date}}")
        shapes_svc = MagicMock()
        shapes_svc.get_form_for_type = AsyncMock(return_value=form)
        shapes_svc.get_property_shapes_for_types = AsyncMock(
            return_value={p.path: p for p in form.properties}
        )
        label_svc = MagicMock()
        label_svc.resolve_batch = AsyncMock(return_value={})
        label_svc.invalidate = MagicMock()

        captured_ops: list[Operation] = []

        async def _commit(ops, **_kwargs):
            captured_ops.extend(ops)
            return EventResult(
                event_iri=URIRef("urn:sempkm:event:ev-1"),
                timestamp="2026-11-30T12:00:00Z",
                affected_iris=ops[0].affected_iris,
            )

        event_store = MagicMock()
        event_store.commit = AsyncMock(side_effect=_commit)
        vq = MagicMock()
        vq.enqueue = AsyncMock()
        triplestore = MagicMock()
        triplestore.query = AsyncMock(return_value={"results": {"bindings": []}})

        app, engine, _ = await _make_test_app(
            triplestore_client=triplestore,
            shapes_service=shapes_svc,
            label_service=label_svc,
            event_store=event_store,
            validation_queue=vq,
        )
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://t"
            ) as client:
                # 1. Omit body -> template applied with {{title}} expanded
                resp1 = await client.post(
                    "/browser/objects",
                    data={
                        "type_iri": "urn:sempkm:model:basic-pkm:Note",
                        str(DCTERMS.title): "Weekly Sync",
                    },
                )
                assert resp1.status_code == 200
                op1 = captured_ops[-1]
                body_triples_1 = [
                    str(o)
                    for _s, p, o in op1.data_triples
                    if str(p) == "urn:sempkm:model:basic-pkm:body"
                ]
                assert len(body_triples_1) == 1
                today = datetime.now(timezone.utc).date().isoformat()
                assert body_triples_1[0] == f"# Weekly Sync\n\nCreated {today}"

                # 2. Explicit body supplied -> NOT overwritten by template
                resp2 = await client.post(
                    "/browser/objects",
                    data={
                        "type_iri": "urn:sempkm:model:basic-pkm:Note",
                        str(DCTERMS.title): "Explicit Note",
                        "urn:sempkm:model:basic-pkm:body": "My explicit custom body",
                    },
                )
                assert resp2.status_code == 200
                op2 = captured_ops[-1]
                body_triples_2 = [
                    str(o)
                    for _s, p, o in op2.data_triples
                    if str(p) == "urn:sempkm:model:basic-pkm:body"
                ]
                assert body_triples_2 == ["My explicit custom body"]
        finally:
            await engine.dispose()

    async def test_user_override_crud_and_non_body_shape_application(self):
        form = _make_project_form_without_body(body_template=None)
        shapes_svc = MagicMock()
        shapes_svc.get_form_for_type = AsyncMock(return_value=form)
        shapes_svc.get_property_shapes_for_types = AsyncMock(
            return_value={p.path: p for p in form.properties}
        )
        label_svc = MagicMock()
        label_svc.resolve_batch = AsyncMock(return_value={})
        label_svc.invalidate = MagicMock()

        captured_ops: list[Operation] = []

        async def _commit(ops, **_kwargs):
            captured_ops.extend(ops)
            return EventResult(
                event_iri=URIRef("urn:sempkm:event:ev-proj"),
                timestamp="2026-11-30T12:00:00Z",
                affected_iris=ops[0].affected_iris,
            )

        event_store = MagicMock()
        event_store.commit = AsyncMock(side_effect=_commit)
        vq = MagicMock()
        vq.enqueue = AsyncMock()
        triplestore = MagicMock()
        triplestore.query = AsyncMock(return_value={"results": {"bindings": []}})

        app, engine, _ = await _make_test_app(
            triplestore_client=triplestore,
            shapes_service=shapes_svc,
            label_service=label_svc,
            event_store=event_store,
            validation_queue=vq,
        )
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://t"
            ) as client:
                # Save user per-type override for Project (which has no SHACL body field)
                put_resp = await client.put(
                    "/browser/objects/body-template",
                    json={
                        "type_iri": "urn:sempkm:model:basic-pkm:Project",
                        "template": "# Project: {{title}}\n\n## Milestones ({{date}})",
                    },
                )
                assert put_resp.status_code == 200
                put_data = put_resp.json()
                assert put_data["source"] == "user"
                assert "{{title}}" in put_data["expanded"]

                # GET /objects/new pre-populates starter-body-textarea for urn:sempkm:body
                new_resp = await client.get(
                    "/browser/objects/new",
                    params={"type": "urn:sempkm:model:basic-pkm:Project"},
                )
                assert new_resp.status_code == 200
                assert 'data-testid="starter-body-textarea"' in new_resp.text
                assert "## Milestones" in new_resp.text

                # POST /objects applies override to urn:sempkm:body
                create_resp = await client.post(
                    "/browser/objects",
                    data={
                        "type_iri": "urn:sempkm:model:basic-pkm:Project",
                        str(DCTERMS.title): "Apollo",
                    },
                )
                assert create_resp.status_code == 200
                body_vals = [
                    str(o)
                    for _s, p, o in captured_ops[-1].data_triples
                    if str(p) == "urn:sempkm:body"
                ]
                assert len(body_vals) == 1
                assert body_vals[0].startswith("# Project: Apollo\n\n## Milestones (")

                # DELETE resets override
                del_resp = await client.delete(
                    "/browser/objects/body-template",
                    params={"type": "urn:sempkm:model:basic-pkm:Project"},
                )
                assert del_resp.status_code == 200
                assert del_resp.json()["source"] == "none"
                assert del_resp.json()["template"] == ""
        finally:
            await engine.dispose()


# ---------------------------------------------------------------------------
# GH #117: Per-Object History & One-Click Restore
# ---------------------------------------------------------------------------


class TestObjectHistoryAndRestore:
    async def test_get_object_history_renders_property_diff_body_diff_and_restore_buttons(
        self,
    ):
        obj_iri = "https://example.org/data/Note/n1"
        ev_body = "urn:sempkm:event:ev-body-diff"
        ev_patch = "urn:sempkm:event:ev-patch"
        ev_create = "urn:sempkm:event:ev-create"

        user = _make_user()
        user_iri = f"urn:sempkm:user:{user.id}"

        summaries = [
            EventSummary(
                event_iri=ev_body,
                timestamp="2026-11-30T15:00:00Z",
                operation_type="body.diff",
                affected_iris=[obj_iri],
                performed_by=user_iri,
                description=f"Diff body on: {obj_iri}",
            ),
            EventSummary(
                event_iri=ev_patch,
                timestamp="2026-11-30T14:00:00Z",
                operation_type="object.patch",
                affected_iris=[obj_iri],
                performed_by=user_iri,
                description=f"Patched object: {obj_iri}",
            ),
            EventSummary(
                event_iri=ev_create,
                timestamp="2026-11-30T13:00:00Z",
                operation_type="object.create",
                affected_iris=[obj_iri],
                performed_by=user_iri,
                description="Created Note",
            ),
        ]
        details_by_iri = {
            ev_body: EventDetail(
                summary=summaries[0],
                data_triples=[
                    (obj_iri, "urn:sempkm:bodyDiff", "--- \n+++ \n@@ -1 +1,2 @@\n Line 1\n+Line 2"),
                    (obj_iri, "urn:sempkm:model:basic-pkm:body", "Line 1\nLine 2"),
                ],
                before_values={"urn:sempkm:model:basic-pkm:body": "Line 1"},
                new_values={
                    "urn:sempkm:bodyDiff": "--- \n+++ \n@@ -1 +1,2 @@\n Line 1\n+Line 2",
                    "urn:sempkm:model:basic-pkm:body": "Line 1\nLine 2",
                },
                body_diff=[
                    {"type": "context", "text": "Line 1"},
                    {"type": "add", "text": "Line 2"},
                ],
            ),
            ev_patch: EventDetail(
                summary=summaries[1],
                data_triples=[(obj_iri, str(DCTERMS.title), "Renamed Note")],
                before_values={str(DCTERMS.title): "Original Note"},
                new_values={str(DCTERMS.title): "Renamed Note"},
                body_diff=None,
            ),
            ev_create: EventDetail(
                summary=summaries[2],
                data_triples=[
                    (obj_iri, str(RDF.type), "urn:sempkm:model:basic-pkm:Note"),
                    (obj_iri, str(DCTERMS.title), "Original Note"),
                ],
                before_values={},
                new_values={
                    str(RDF.type): "urn:sempkm:model:basic-pkm:Note",
                    str(DCTERMS.title): "Original Note",
                },
                body_diff=None,
            ),
        }

        shapes_svc = MagicMock()
        shapes_svc.get_labels_for_predicates = AsyncMock(
            return_value={
                str(DCTERMS.title): "Title",
                str(RDF.type): "Type",
            }
        )
        shapes_svc.get_helptext_for_predicates = AsyncMock(return_value={})

        label_svc = MagicMock()
        label_svc.resolve_batch = AsyncMock(
            return_value={
                obj_iri: "Renamed Note",
                "urn:sempkm:model:basic-pkm:Note": "Note",
            }
        )

        triplestore = MagicMock()
        app, engine, factory = await _make_test_app(
            user=user,
            triplestore_client=triplestore,
            shapes_service=shapes_svc,
            label_service=label_svc,
        )
        # Insert user into SQLite so actor display name resolves
        async with factory() as sess:
            sess.add(user)
            await sess.commit()

        try:
            with patch.object(
                EventQueryService,
                "list_events",
                new=AsyncMock(return_value=(summaries, None)),
            ) as mock_list, patch.object(
                EventQueryService,
                "get_event_detail",
                new=AsyncMock(side_effect=lambda iri: details_by_iri.get(iri)),
            ):
                async with AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://t"
                ) as client:
                    resp = await client.get(
                        f"/browser/objects/{obj_iri}/history",
                        params={"safe_id": "test_safe"},
                    )
                mock_list.assert_awaited_once_with(
                    cursor_timestamp=None, object_iri=obj_iri
                )
            assert resp.status_code == 200
            html = resp.text
            assert "Edited body" in html
            assert "Edited properties" in html
            assert "Created" in html
            assert "Alice Tester" in html
            # Line-by-line body_diff rendered
            assert "diff-line-add" in html
            assert "Line 2" in html
            # Property before/after rendered
            assert "Original Note" in html
            assert "Renamed Note" in html
            # Restore buttons appear for ev_body and ev_patch, NOT ev_create
            assert f'data-event-iri="{ev_body}"' in html
            assert html.count('data-testid="history-restore-btn"') == 2
        finally:
            await engine.dispose()

    async def test_restore_object_history_commits_compensation_for_patch_and_body_diff(
        self,
    ):
        obj_iri = "https://example.org/data/Note/n2"
        ev_patch = "urn:sempkm:event:ev-patch-2"
        ev_body = "urn:sempkm:event:ev-body-2"
        ev_create = "urn:sempkm:event:ev-create-2"

        details = {
            ev_patch: EventDetail(
                summary=EventSummary(
                    event_iri=ev_patch,
                    timestamp="2026-11-30T14:00:00Z",
                    operation_type="object.patch",
                    affected_iris=[obj_iri],
                ),
                data_triples=[(obj_iri, str(DCTERMS.title), "New Title")],
                before_values={str(DCTERMS.title): "Old Title"},
                new_values={str(DCTERMS.title): "New Title"},
                body_diff=None,
            ),
            ev_body: EventDetail(
                summary=EventSummary(
                    event_iri=ev_body,
                    timestamp="2026-11-30T15:00:00Z",
                    operation_type="body.diff",
                    affected_iris=[obj_iri],
                ),
                data_triples=[
                    (obj_iri, "urn:sempkm:bodyDiff", "---\n+++\n-Old\n+New"),
                    (obj_iri, "urn:sempkm:model:basic-pkm:body", "New body text"),
                ],
                before_values={"urn:sempkm:model:basic-pkm:body": "Old body text"},
                new_values={
                    "urn:sempkm:bodyDiff": "---\n+++\n-Old\n+New",
                    "urn:sempkm:model:basic-pkm:body": "New body text",
                },
                body_diff=[
                    {"type": "remove", "text": "Old"},
                    {"type": "add", "text": "New"},
                ],
            ),
            ev_create: EventDetail(
                summary=EventSummary(
                    event_iri=ev_create,
                    timestamp="2026-11-30T13:00:00Z",
                    operation_type="object.create",
                    affected_iris=[obj_iri],
                ),
                data_triples=[(obj_iri, str(DCTERMS.title), "Old Title")],
                before_values={},
                new_values={str(DCTERMS.title): "Old Title"},
                body_diff=None,
            ),
        }

        committed: list[Operation] = []

        async def _commit(ops, **_kwargs):
            committed.extend(ops)
            return EventResult(
                event_iri=URIRef("urn:sempkm:event:ev-undo"),
                timestamp="2026-11-30T16:00:00Z",
                affected_iris=[obj_iri],
            )

        event_store = MagicMock()
        event_store.commit = AsyncMock(side_effect=_commit)
        label_svc = MagicMock()
        label_svc.invalidate = MagicMock()
        label_svc.resolve_batch = AsyncMock(return_value={obj_iri: "Old Title"})
        vq = MagicMock()
        vq.enqueue = AsyncMock()
        triplestore = MagicMock()

        app, engine, _ = await _make_test_app(
            triplestore_client=triplestore,
            event_store=event_store,
            label_service=label_svc,
            validation_queue=vq,
        )
        try:
            with patch.object(
                EventQueryService,
                "get_event_detail",
                new=AsyncMock(side_effect=lambda iri: details.get(iri)),
            ):
                async with AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://t"
                ) as client:
                    # 1. Restore object.patch
                    r1 = await client.post(
                        f"/browser/objects/{obj_iri}/history/restore",
                        json={"event_iri": ev_patch},
                    )
                    assert r1.status_code == 200
                    assert r1.json()["undo_event_iri"] == "urn:sempkm:event:ev-undo"
                    assert committed[-1].operation_type == "object.patch"
                    assert any(
                        str(o) == "Old Title"
                        for _s, _p, o in committed[-1].materialize_inserts
                    )

                    # 2. Restore body.diff
                    r2 = await client.post(
                        f"/browser/objects/{obj_iri}/history/restore",
                        json={"event_iri": ev_body},
                    )
                    assert r2.status_code == 200
                    assert committed[-1].operation_type == "body.set"
                    assert any(
                        str(o) == "Old body text"
                        for _s, _p, o in committed[-1].materialize_inserts
                    )

                    # 3. Reject non-reversible object.create
                    r3 = await client.post(
                        f"/browser/objects/{obj_iri}/history/restore",
                        json={"event_iri": ev_create},
                    )
                    assert r3.status_code == 400

                    # 4. Reject mismatched object_iri
                    r4 = await client.post(
                        "/browser/objects/https://example.org/data/Note/other/history/restore",
                        json={"event_iri": ev_patch},
                    )
                    assert r4.status_code == 400
        finally:
            await engine.dispose()


# ---------------------------------------------------------------------------
# Iteration 2 Regression Guards (Reviewer + Challenger findings)
# ---------------------------------------------------------------------------


class TestIteration2RegressionFixes:
    def test_render_body_template_guards_non_string_magicmock(self):
        assert ShapesService.render_body_template(MagicMock()) == ""
        rendered = ShapesService.render_body_template(
            "Hello {{title}} ({{type}})",
            title=MagicMock(),
            type_label=MagicMock(),
        )
        assert rendered == "Hello  ({{type}})"

    async def test_create_object_tolerates_magicmock_shape_form(self):
        mock_form = MagicMock()
        mock_form.properties = []
        shapes_svc = MagicMock()
        shapes_svc.get_form_for_type = AsyncMock(return_value=mock_form)

        created_iri = "https://example.org/data/Note/mock-safe-1"
        fake_op = Operation(
            operation_type="object.create",
            affected_iris=[created_iri],
            description="Created Note",
            data_triples=[],
        )
        event_store = MagicMock()
        event_store.commit = AsyncMock(
            return_value=EventResult(
                event_iri=URIRef("urn:sempkm:event:ev-mock-safe"),
                timestamp="2026-11-30T12:00:00Z",
                affected_iris=[created_iri],
            )
        )
        label_svc = MagicMock()
        label_svc.invalidate = MagicMock()
        label_svc.resolve_batch = AsyncMock(return_value={created_iri: "Mock Safe"})
        vq = MagicMock()
        vq.enqueue = AsyncMock()
        triplestore = MagicMock()
        triplestore.query = AsyncMock(return_value={"results": {"bindings": []}})

        app, engine, _ = await _make_test_app(
            triplestore_client=triplestore,
            shapes_service=shapes_svc,
            label_service=label_svc,
            event_store=event_store,
            validation_queue=vq,
        )
        try:
            with patch(
                "app.commands.handlers.object_create.handle_object_create",
                new_callable=AsyncMock,
                return_value=fake_op,
            ):
                async with AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://t"
                ) as client:
                    resp = await client.post(
                        "/browser/objects",
                        data={
                            "type_iri": "urn:sempkm:model:basic-pkm:Note",
                            str(DCTERMS.title): "Mock Safe",
                        },
                    )
            assert resp.status_code == 200
        finally:
            await engine.dispose()

    async def test_compound_body_edge_create_restore_and_boundary_denial(self):
        source_iri = "https://example.org/data/Note/source"
        target_iri = "https://example.org/data/Note/target"
        edge_iri = "urn:sempkm:edge:e1"
        body_pred = "urn:sempkm:model:basic-pkm:body"
        ev_diff_edge = "urn:sempkm:event:ev-body-diff-edge"
        ev_set_edge = "urn:sempkm:event:ev-body-set-edge"

        details = {
            ev_diff_edge: EventDetail(
                summary=EventSummary(
                    event_iri=ev_diff_edge,
                    timestamp="2026-11-30T15:00:00Z",
                    operation_type="body.diff,edge.create",
                    affected_iris=[source_iri, target_iri],
                ),
                data_triples=[
                    (source_iri, "urn:sempkm:bodyDiff", "---\n+++\n-Before\n+See [[Target]]"),
                    (source_iri, body_pred, "See [[Target]]"),
                    (edge_iri, "urn:sempkm:source", source_iri),
                    (edge_iri, "urn:sempkm:target", target_iri),
                ],
                data_triple_terms=[
                    (URIRef(source_iri), URIRef("urn:sempkm:bodyDiff"), Literal("---\n+++\n-Before\n+See [[Target]]")),
                    (URIRef(source_iri), URIRef(body_pred), Literal("See [[Target]]")),
                    (URIRef(edge_iri), URIRef("urn:sempkm:source"), URIRef(source_iri)),
                    (URIRef(edge_iri), URIRef("urn:sempkm:target"), URIRef(target_iri)),
                ],
                before_values={body_pred: "Before"},
                new_values={
                    "urn:sempkm:bodyDiff": "---\n+++\n-Before\n+See [[Target]]",
                    body_pred: "See [[Target]]",
                },
                body_diff=[
                    {"type": "remove", "text": "Before"},
                    {"type": "add", "text": "See [[Target]]"},
                ],
            ),
            ev_set_edge: EventDetail(
                summary=EventSummary(
                    event_iri=ev_set_edge,
                    timestamp="2026-11-30T15:05:00Z",
                    operation_type="body.set,edge.create",
                    affected_iris=[source_iri, target_iri],
                ),
                data_triples=[
                    (source_iri, body_pred, "Set with [[Target]]"),
                    (edge_iri, "urn:sempkm:source", source_iri),
                    (edge_iri, "urn:sempkm:target", target_iri),
                ],
                data_triple_terms=[
                    (URIRef(source_iri), URIRef(body_pred), Literal("Set with [[Target]]")),
                    (URIRef(edge_iri), URIRef("urn:sempkm:source"), URIRef(source_iri)),
                    (URIRef(edge_iri), URIRef("urn:sempkm:target"), URIRef(target_iri)),
                ],
                before_values={},
                new_values={body_pred: "Set with [[Target]]"},
                body_diff=None,
            ),
        }

        committed: list[Operation] = []

        async def _commit(ops, **_kwargs):
            committed.extend(ops)
            return EventResult(
                event_iri=URIRef("urn:sempkm:event:ev-undo-compound"),
                timestamp="2026-11-30T16:00:00Z",
                affected_iris=ops[0].affected_iris,
            )

        event_store = MagicMock()
        event_store.commit = AsyncMock(side_effect=_commit)
        label_svc = MagicMock()
        label_svc.invalidate = MagicMock()
        label_svc.resolve_batch = AsyncMock(return_value={source_iri: "Source", target_iri: "Target"})
        shapes_svc = MagicMock()
        shapes_svc.get_labels_for_predicates = AsyncMock(return_value={})
        shapes_svc.get_helptext_for_predicates = AsyncMock(return_value={})
        vq = MagicMock()
        vq.enqueue = AsyncMock()
        triplestore = MagicMock()
        triplestore.query = AsyncMock(
            return_value={"results": {"bindings": [{"old_value": {"value": "Recovered prior"}}]}}
        )

        app, engine, _ = await _make_test_app(
            triplestore_client=triplestore,
            shapes_service=shapes_svc,
            event_store=event_store,
            label_service=label_svc,
            validation_queue=vq,
        )
        try:
            with patch.object(
                EventQueryService,
                "get_event_detail",
                new=AsyncMock(side_effect=lambda iri: details.get(iri)),
            ), patch.object(
                EventQueryService,
                "list_events",
                new=AsyncMock(return_value=([details[ev_diff_edge].summary], None)),
            ):
                async with AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://t"
                ) as client:
                    # 1. Source object restores body.diff,edge.create -> body.set inserting "Before"
                    r_src = await client.post(
                        f"/browser/objects/{source_iri}/history/restore",
                        json={"event_iri": ev_diff_edge},
                    )
                    assert r_src.status_code == 200
                    assert committed[-1].operation_type == "body.set"
                    assert committed[-1].affected_iris == [source_iri]
                    assert any(
                        str(o) == "Before"
                        for _s, _p, o in committed[-1].materialize_inserts
                    )

                    # 2. Source object restores body.set,edge.create (recovering prior value via _query_before_value)
                    r_set = await client.post(
                        f"/browser/objects/{source_iri}/history/restore",
                        json={"event_iri": ev_set_edge},
                    )
                    assert r_set.status_code == 200
                    assert committed[-1].operation_type == "body.set"
                    assert any(
                        str(o) == "Recovered prior"
                        for _s, _p, o in committed[-1].materialize_inserts
                    )

                    # 3. Target object of the wikilink is denied (400) and commits nothing
                    commit_count_before = len(committed)
                    r_tgt = await client.post(
                        f"/browser/objects/{target_iri}/history/restore",
                        json={"event_iri": ev_diff_edge},
                    )
                    assert r_tgt.status_code == 400
                    assert len(committed) == commit_count_before

                    # 4. Target object history does not render a Restore button for source's body event
                    r_hist_tgt = await client.get(
                        f"/browser/objects/{target_iri}/history",
                        params={"safe_id": "tgt_safe"},
                    )
                    assert r_hist_tgt.status_code == 200
                    assert 'data-testid="history-restore-btn"' not in r_hist_tgt.text
        finally:
            await engine.dispose()

    async def test_create_object_template_applied_preserves_empty_clear_and_literal_braces(self):
        form = _make_note_form_with_template("# {{title}}\n\nCreated {{date}}")
        shapes_svc = MagicMock()
        shapes_svc.get_form_for_type = AsyncMock(return_value=form)
        shapes_svc.get_property_shapes_for_types = AsyncMock(
            return_value={p.path: p for p in form.properties}
        )
        label_svc = MagicMock()
        label_svc.resolve_batch = AsyncMock(return_value={})
        label_svc.invalidate = MagicMock()

        captured_ops: list[Operation] = []

        async def _commit(ops, **_kwargs):
            captured_ops.extend(ops)
            return EventResult(
                event_iri=URIRef("urn:sempkm:event:ev-tpl-edge"),
                timestamp="2026-11-30T12:00:00Z",
                affected_iris=ops[0].affected_iris,
            )

        event_store = MagicMock()
        event_store.commit = AsyncMock(side_effect=_commit)
        vq = MagicMock()
        vq.enqueue = AsyncMock()
        triplestore = MagicMock()
        triplestore.query = AsyncMock(return_value={"results": {"bindings": []}})

        app, engine, _ = await _make_test_app(
            triplestore_client=triplestore,
            shapes_service=shapes_svc,
            label_service=label_svc,
            event_store=event_store,
            validation_queue=vq,
        )
        try:
            today = datetime.now(timezone.utc).date().isoformat()
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://t"
            ) as client:
                # 1. User clears pre-populated body to "" -> omitted (NOT overwritten by template)
                r_empty = await client.post(
                    "/browser/objects",
                    data={
                        "type_iri": "urn:sempkm:model:basic-pkm:Note",
                        str(DCTERMS.title): "Intentionally Empty",
                        "_template_applied": "1",
                        "urn:sempkm:model:basic-pkm:body": "",
                    },
                )
                assert r_empty.status_code == 200
                body_triples_empty = [
                    str(o)
                    for _s, p, o in captured_ops[-1].data_triples
                    if str(p) == "urn:sempkm:model:basic-pkm:body"
                ]
                assert body_triples_empty == []

                # 2. User types custom body with literal {{date}} -> preserved verbatim
                r_literal = await client.post(
                    "/browser/objects",
                    data={
                        "type_iri": "urn:sempkm:model:basic-pkm:Note",
                        str(DCTERMS.title): "Template Docs",
                        "_template_applied": "1",
                        "urn:sempkm:model:basic-pkm:body": "Use {{date}} syntax in templates.",
                    },
                )
                assert r_literal.status_code == 200
                body_triples_literal = [
                    str(o)
                    for _s, p, o in captured_ops[-1].data_triples
                    if str(p) == "urn:sempkm:model:basic-pkm:body"
                ]
                assert body_triples_literal == ["Use {{date}} syntax in templates."]

                # 3. Unedited blank-title template expansion (even with CRLF) expands {{title}}
                r_unmodified = await client.post(
                    "/browser/objects",
                    data={
                        "type_iri": "urn:sempkm:model:basic-pkm:Note",
                        str(DCTERMS.title): "Filled Title",
                        "_template_applied": "1",
                        "urn:sempkm:model:basic-pkm:body": f"# {{{{title}}}}\r\n\r\nCreated {today}",
                    },
                )
                assert r_unmodified.status_code == 200
                body_triples_unmodified = [
                    str(o)
                    for _s, p, o in captured_ops[-1].data_triples
                    if str(p) == "urn:sempkm:model:basic-pkm:body"
                ]
                assert body_triples_unmodified == [f"# Filled Title\r\n\r\nCreated {today}"]
        finally:
            await engine.dispose()

    async def test_get_object_history_rejects_invalid_cursor_and_accepts_iso_cursor(self):
        obj_iri = "https://example.org/data/Note/n1"
        triplestore = MagicMock()
        shapes_svc = MagicMock()
        shapes_svc.get_labels_for_predicates = AsyncMock(return_value={})
        shapes_svc.get_helptext_for_predicates = AsyncMock(return_value={})
        label_svc = MagicMock()
        label_svc.resolve_batch = AsyncMock(return_value={obj_iri: "Note"})

        app, engine, _ = await _make_test_app(
            triplestore_client=triplestore,
            shapes_service=shapes_svc,
            label_service=label_svc,
        )
        try:
            with patch.object(
                EventQueryService,
                "list_events",
                new=AsyncMock(return_value=([], None)),
            ) as mock_list:
                async with AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://t"
                ) as client:
                    bad_injection = await client.get(
                        f"/browser/objects/{obj_iri}/history",
                        params={"cursor": '2026-01-01T00:00:00Z"^^xsd:dateTime) || true || ("'},
                    )
                    assert bad_injection.status_code == 400

                    bad_plain = await client.get(
                        f"/browser/objects/{obj_iri}/history",
                        params={"cursor": "not-a-timestamp"},
                    )
                    assert bad_plain.status_code == 400
                    mock_list.assert_not_called()

                    valid_resp = await client.get(
                        f"/browser/objects/{obj_iri}/history",
                        params={"cursor": "2026-11-30T15:00:00Z"},
                    )
                    assert valid_resp.status_code == 200
                    mock_list.assert_awaited_once_with(
                        cursor_timestamp="2026-11-30T15:00:00Z",
                        object_iri=obj_iri,
                    )
        finally:
            await engine.dispose()

    async def test_create_form_renders_textarea_for_hash_body_predicate(self):
        hash_body_path = "https://example.org/vocab#body"
        form = NodeShapeForm(
            shape_iri="urn:test:HashTypeShape",
            target_class="urn:test:HashType",
            label="Hash Type Shape",
            groups=[],
            properties=[
                PropertyShape(
                    path=str(DCTERMS.title),
                    name="Title",
                    datatype=str(XSD.string),
                    min_count=1,
                    max_count=1,
                ),
                PropertyShape(
                    path=hash_body_path,
                    name="Markdown Content",
                    datatype=str(XSD.string),
                    max_count=1,
                ),
            ],
            body_template="# {{title}}\n\nHash body",
        )
        shapes_svc = MagicMock()
        shapes_svc.get_form_for_type = AsyncMock(return_value=form)
        label_svc = MagicMock()
        label_svc.resolve_batch = AsyncMock(return_value={})

        app, engine, _ = await _make_test_app(
            shapes_service=shapes_svc, label_service=label_svc
        )
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://t"
            ) as client:
                resp = await client.get(
                    "/browser/objects/new",
                    params={"type": "urn:test:HashType"},
                )
            assert resp.status_code == 200
            assert f'<textarea name="{hash_body_path}"' in resp.text
            assert 'data-testid="starter-body-textarea"' not in resp.text
        finally:
            await engine.dispose()
