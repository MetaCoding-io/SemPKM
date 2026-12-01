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


# ---------------------------------------------------------------------------
# Iteration 3: Compound-Event Restore with Real EventStore + EventQueryService
# ---------------------------------------------------------------------------


class _InMemoryDatasetTriplestoreClient:
    """Minimal real-SPARQL TriplestoreClient backed by ``rdflib.Dataset``."""

    def __init__(self) -> None:
        from rdflib import Dataset

        self.dataset = Dataset()
        self._txns: dict[str, list[str]] = {}

    async def query(self, sparql: str) -> dict:
        import json

        res = self.dataset.query(sparql)
        return json.loads(res.serialize(format="json"))

    async def update(self, sparql: str) -> None:
        self.dataset.update(sparql)

    async def begin_transaction(self) -> str:
        txn_id = f"txn:{uuid.uuid4()}"
        self._txns[txn_id] = []
        return txn_id

    async def transaction_update(self, txn_url: str, sparql: str) -> None:
        self._txns[txn_url].append(sparql)

    async def commit_transaction(self, txn_url: str) -> None:
        stmts = self._txns.pop(txn_url, [])
        for stmt in stmts:
            self.dataset.update(stmt)

    async def rollback_transaction(self, txn_url: str) -> None:
        self._txns.pop(txn_url, None)


def _current_graph_values(dataset, subject_iri: str, predicate_iri: str) -> list[str]:
    from app.rdf.namespaces import CURRENT_GRAPH_IRI

    g = dataset.graph(CURRENT_GRAPH_IRI)
    return [
        str(o) for o in g.objects(URIRef(subject_iri), URIRef(predicate_iri))
    ]


class TestIteration3CompoundEventRestoreRealSparql:
    async def test_real_sparql_body_diff_and_body_set_edge_create_with_edge_first(
        self,
    ):
        import asyncio
        import difflib

        from app.commands.handlers.body_diff import handle_body_diff
        from app.commands.handlers.body_set import handle_body_set
        from app.commands.handlers.edge_create import handle_edge_create
        from app.commands.handlers.object_create import handle_object_create
        from app.commands.schemas import (
            BodyDiffParams,
            BodySetParams,
            EdgeCreateParams,
            ObjectCreateParams,
        )
        from app.events.store import EventStore

        client = _InMemoryDatasetTriplestoreClient()
        event_store = EventStore(client)
        query_svc = EventQueryService(client)

        body_pred = "urn:sempkm:model:basic-pkm:body"
        user = _make_user()
        user_iri = URIRef(f"urn:sempkm:user:{user.id}")

        # Create source, second source, and target notes
        op_src = await handle_object_create(
            ObjectCreateParams(
                type="urn:sempkm:model:basic-pkm:Note",
                properties={str(DCTERMS.title): "Source Note"},
            ),
            "https://example.org/data/",
        )
        src_iri = op_src.affected_iris[0]
        await event_store.commit([op_src], performed_by=user_iri)
        await asyncio.sleep(0.002)

        op_src2 = await handle_object_create(
            ObjectCreateParams(
                type="urn:sempkm:model:basic-pkm:Note",
                properties={str(DCTERMS.title): "Source Note 2"},
            ),
            "https://example.org/data/",
        )
        src2_iri = op_src2.affected_iris[0]
        await event_store.commit([op_src2], performed_by=user_iri)
        await asyncio.sleep(0.002)

        op_tgt = await handle_object_create(
            ObjectCreateParams(
                type="urn:sempkm:model:basic-pkm:Note",
                properties={str(DCTERMS.title): "Target Note"},
            ),
            "https://example.org/data/",
        )
        tgt_iri = op_tgt.affected_iris[0]
        await event_store.commit([op_tgt], performed_by=user_iri)
        await asyncio.sleep(0.002)

        # Initial bodies for src and src2
        op_init_1 = await handle_body_set(
            BodySetParams(iri=src_iri, body="Initial body", predicate=body_pred),
            "https://example.org/data/",
        )
        await event_store.commit([op_init_1], performed_by=user_iri)
        await asyncio.sleep(0.002)

        op_init_2 = await handle_body_set(
            BodySetParams(iri=src2_iri, body="Original set body", predicate=body_pred),
            "https://example.org/data/",
        )
        await event_store.commit([op_init_2], performed_by=user_iri)
        await asyncio.sleep(0.002)

        # 1. Compound body.diff,edge.create committed in [edge_op, body_op] order (like link_unlinked_mention)
        new_body_1 = "Initial body with [[Target Note]]"
        diff_1 = "".join(
            difflib.unified_diff(
                "Initial body".splitlines(keepends=True),
                new_body_1.splitlines(keepends=True),
                lineterm="",
            )
        )
        edge_op_1 = await handle_edge_create(
            EdgeCreateParams(
                source=src_iri,
                target=tgt_iri,
                predicate=str(DCTERMS.references),
            ),
            "https://example.org/data/",
        )
        bdiff_op_1 = await handle_body_diff(
            BodyDiffParams(
                iri=src_iri,
                body=new_body_1,
                diff_text=diff_1,
                predicate=body_pred,
            ),
            "https://example.org/data/",
        )
        res_diff_edge = await event_store.commit(
            [edge_op_1, bdiff_op_1], performed_by=user_iri
        )
        ev_diff_edge = str(res_diff_edge.event_iri)
        await asyncio.sleep(0.002)

        # 2. Compound body.set,edge.create committed in [edge_op, body_set_op] order
        edge_op_2 = await handle_edge_create(
            EdgeCreateParams(
                source=src2_iri,
                target=tgt_iri,
                predicate=str(DCTERMS.references),
            ),
            "https://example.org/data/",
        )
        bset_op_2 = await handle_body_set(
            BodySetParams(
                iri=src2_iri,
                body="Replaced [[Target Note]]",
                predicate=body_pred,
            ),
            "https://example.org/data/",
        )
        res_set_edge = await event_store.commit(
            [edge_op_2, bset_op_2], performed_by=user_iri
        )
        ev_set_edge = str(res_set_edge.event_iri)
        await asyncio.sleep(0.002)

        # Verify real get_event_detail has Edge/... or non-source first (reproducing the trigger)
        real_detail_1 = await query_svc.get_event_detail(ev_diff_edge)
        assert real_detail_1 is not None
        assert real_detail_1.summary.operation_type == "body.diff,edge.create"

        shapes_svc = MagicMock()
        shapes_svc.get_labels_for_predicates = AsyncMock(return_value={})
        shapes_svc.get_helptext_for_predicates = AsyncMock(return_value={})
        label_svc = MagicMock()
        label_svc.invalidate = MagicMock()
        label_svc.resolve_batch = AsyncMock(
            return_value={src_iri: "Source Note", src2_iri: "Source Note 2", tgt_iri: "Target Note"}
        )
        vq = MagicMock()
        vq.enqueue = AsyncMock()

        app, engine, _ = await _make_test_app(
            user=user,
            triplestore_client=client,
            shapes_service=shapes_svc,
            event_store=event_store,
            label_service=label_svc,
            validation_queue=vq,
        )
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://t"
            ) as http:
                # Source history shows Restore button for ev_diff_edge
                h_src = await http.get(f"/browser/objects/{src_iri}/history")
                assert h_src.status_code == 200
                assert f'data-event-iri="{ev_diff_edge}"' in h_src.text
                assert 'data-testid="history-restore-btn"' in h_src.text

                # Target history hides Restore button and POST restore is denied (400)
                h_tgt = await http.get(f"/browser/objects/{tgt_iri}/history")
                assert h_tgt.status_code == 200
                assert 'data-testid="history-restore-btn"' not in h_tgt.text

                r_tgt = await http.post(
                    f"/browser/objects/{tgt_iri}/history/restore",
                    json={"event_iri": ev_diff_edge},
                )
                assert r_tgt.status_code == 400
                assert _current_graph_values(client.dataset, src_iri, body_pred) == [
                    new_body_1
                ]

                # Source restores body.diff,edge.create -> prior body restored in current graph
                r_src = await http.post(
                    f"/browser/objects/{src_iri}/history/restore",
                    json={"event_iri": ev_diff_edge},
                )
                assert r_src.status_code == 200
                assert _current_graph_values(client.dataset, src_iri, body_pred) == [
                    "Initial body"
                ]

                # Source 2 history shows Restore button & body_diff for body.set,edge.create
                h_src2 = await http.get(f"/browser/objects/{src2_iri}/history")
                assert h_src2.status_code == 200
                assert 'data-testid="history-restore-btn"' in h_src2.text
                assert "diff-line-add" in h_src2.text

                # Source 2 restores body.set,edge.create -> prior body restored
                r_src2 = await http.post(
                    f"/browser/objects/{src2_iri}/history/restore",
                    json={"event_iri": ev_set_edge},
                )
                assert r_src2.status_code == 200
                assert _current_graph_values(client.dataset, src2_iri, body_pred) == [
                    "Original set body"
                ]
        finally:
            await engine.dispose()

    async def test_real_sparql_edge_create_object_patch_restores_title_instead_of_wiping(
        self,
    ):
        import asyncio

        from app.commands.handlers.edge_create import handle_edge_create
        from app.commands.handlers.object_create import handle_object_create
        from app.commands.handlers.object_patch import handle_object_patch
        from app.commands.schemas import (
            EdgeCreateParams,
            ObjectCreateParams,
            ObjectPatchParams,
        )
        from app.events.store import EventStore

        client = _InMemoryDatasetTriplestoreClient()
        event_store = EventStore(client)
        user = _make_user()
        user_iri = URIRef(f"urn:sempkm:user:{user.id}")

        op_src = await handle_object_create(
            ObjectCreateParams(
                type="urn:sempkm:model:basic-pkm:Note",
                properties={str(DCTERMS.title): "Original Title"},
            ),
            "https://example.org/data/",
        )
        src_iri = op_src.affected_iris[0]
        await event_store.commit([op_src], performed_by=user_iri)
        await asyncio.sleep(0.002)

        op_tgt = await handle_object_create(
            ObjectCreateParams(
                type="urn:sempkm:model:basic-pkm:Note",
                properties={str(DCTERMS.title): "Target Title"},
            ),
            "https://example.org/data/",
        )
        tgt_iri = op_tgt.affected_iris[0]
        await event_store.commit([op_tgt], performed_by=user_iri)
        await asyncio.sleep(0.002)

        op_patch = await handle_object_patch(
            ObjectPatchParams(
                iri=src_iri,
                properties={str(DCTERMS.title): "Patched Title"},
            ),
            "https://example.org/data/",
        )
        op_edge = await handle_edge_create(
            EdgeCreateParams(
                source=src_iri,
                target=tgt_iri,
                predicate=str(DCTERMS.references),
            ),
            "https://example.org/data/",
        )
        res_compound = await event_store.commit(
            [op_patch, op_edge], performed_by=user_iri
        )
        ev_compound = str(res_compound.event_iri)
        await asyncio.sleep(0.002)

        assert _current_graph_values(client.dataset, src_iri, str(DCTERMS.title)) == [
            "Patched Title"
        ]

        shapes_svc = MagicMock()
        shapes_svc.get_labels_for_predicates = AsyncMock(
            return_value={str(DCTERMS.title): "Title"}
        )
        shapes_svc.get_helptext_for_predicates = AsyncMock(return_value={})
        label_svc = MagicMock()
        label_svc.invalidate = MagicMock()
        label_svc.resolve_batch = AsyncMock(
            return_value={src_iri: "Patched Title", tgt_iri: "Target Title"}
        )
        vq = MagicMock()
        vq.enqueue = AsyncMock()

        app, engine, _ = await _make_test_app(
            user=user,
            triplestore_client=client,
            shapes_service=shapes_svc,
            event_store=event_store,
            label_service=label_svc,
            validation_queue=vq,
        )
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://t"
            ) as http:
                h_src = await http.get(f"/browser/objects/{src_iri}/history")
                assert h_src.status_code == 200
                assert "Original Title" in h_src.text
                assert "Patched Title" in h_src.text
                assert 'data-testid="history-restore-btn"' in h_src.text

                # Target of edge cannot restore source's patch
                r_tgt = await http.post(
                    f"/browser/objects/{tgt_iri}/history/restore",
                    json={"event_iri": ev_compound},
                )
                assert r_tgt.status_code == 400

                # Source restores original title instead of wiping it
                r_src = await http.post(
                    f"/browser/objects/{src_iri}/history/restore",
                    json={"event_iri": ev_compound},
                )
                assert r_src.status_code == 200
                assert _current_graph_values(
                    client.dataset, src_iri, str(DCTERMS.title)
                ) == ["Original Title"]
        finally:
            await engine.dispose()

    async def test_real_sparql_body_set_object_patch_restores_both_body_and_title(
        self,
    ):
        import asyncio

        from app.commands.handlers.body_set import handle_body_set
        from app.commands.handlers.object_create import handle_object_create
        from app.commands.handlers.object_patch import handle_object_patch
        from app.commands.schemas import (
            BodySetParams,
            ObjectCreateParams,
            ObjectPatchParams,
        )
        from app.events.store import EventStore

        client = _InMemoryDatasetTriplestoreClient()
        event_store = EventStore(client)
        body_pred = "urn:sempkm:model:basic-pkm:body"
        user = _make_user()
        user_iri = URIRef(f"urn:sempkm:user:{user.id}")

        op_create = await handle_object_create(
            ObjectCreateParams(
                type="urn:sempkm:model:basic-pkm:Note",
                properties={str(DCTERMS.title): "Original Title"},
            ),
            "https://example.org/data/",
        )
        obj_iri = op_create.affected_iris[0]
        await event_store.commit([op_create], performed_by=user_iri)
        await asyncio.sleep(0.002)

        op_body_init = await handle_body_set(
            BodySetParams(iri=obj_iri, body="Original Body", predicate=body_pred),
            "https://example.org/data/",
        )
        await event_store.commit([op_body_init], performed_by=user_iri)
        await asyncio.sleep(0.002)

        # Commit compound [object.patch, body.set] where title precedes body
        op_patch = await handle_object_patch(
            ObjectPatchParams(
                iri=obj_iri,
                properties={str(DCTERMS.title): "Title V2"},
            ),
            "https://example.org/data/",
        )
        op_body_v2 = await handle_body_set(
            BodySetParams(iri=obj_iri, body="Body V2", predicate=body_pred),
            "https://example.org/data/",
        )
        res_compound = await event_store.commit(
            [op_patch, op_body_v2], performed_by=user_iri
        )
        ev_compound = str(res_compound.event_iri)
        await asyncio.sleep(0.002)

        shapes_svc = MagicMock()
        shapes_svc.get_labels_for_predicates = AsyncMock(
            return_value={str(DCTERMS.title): "Title"}
        )
        shapes_svc.get_helptext_for_predicates = AsyncMock(return_value={})
        label_svc = MagicMock()
        label_svc.invalidate = MagicMock()
        label_svc.resolve_batch = AsyncMock(return_value={obj_iri: "Title V2"})
        vq = MagicMock()
        vq.enqueue = AsyncMock()

        app, engine, _ = await _make_test_app(
            user=user,
            triplestore_client=client,
            shapes_service=shapes_svc,
            event_store=event_store,
            label_service=label_svc,
            validation_queue=vq,
        )
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://t"
            ) as http:
                h_resp = await http.get(f"/browser/objects/{obj_iri}/history")
                assert h_resp.status_code == 200
                assert "Original Title" in h_resp.text
                assert "Title V2" in h_resp.text
                assert "diff-line-add" in h_resp.text

                r_resp = await http.post(
                    f"/browser/objects/{obj_iri}/history/restore",
                    json={"event_iri": ev_compound},
                )
                assert r_resp.status_code == 200
                assert _current_graph_values(
                    client.dataset, obj_iri, str(DCTERMS.title)
                ) == ["Original Title"]
                assert _current_graph_values(
                    client.dataset, obj_iri, body_pred
                ) == ["Original Body"]
        finally:
            await engine.dispose()

    async def test_real_sparql_edge_create_object_patch_without_prior_value_rejects_safely(
        self,
    ):
        import asyncio

        from app.commands.handlers.edge_create import handle_edge_create
        from app.commands.handlers.object_create import handle_object_create
        from app.commands.handlers.object_patch import handle_object_patch
        from app.commands.schemas import (
            EdgeCreateParams,
            ObjectCreateParams,
            ObjectPatchParams,
        )
        from app.events.store import EventStore

        client = _InMemoryDatasetTriplestoreClient()
        event_store = EventStore(client)
        user = _make_user()
        user_iri = URIRef(f"urn:sempkm:user:{user.id}")

        op_src = await handle_object_create(
            ObjectCreateParams(
                type="urn:sempkm:model:basic-pkm:Note",
                properties={str(DCTERMS.title): "Keep Title"},
            ),
            "https://example.org/data/",
        )
        src_iri = op_src.affected_iris[0]
        await event_store.commit([op_src], performed_by=user_iri)
        await asyncio.sleep(0.002)

        op_tgt = await handle_object_create(
            ObjectCreateParams(
                type="urn:sempkm:model:basic-pkm:Note",
                properties={str(DCTERMS.title): "Target"},
            ),
            "https://example.org/data/",
        )
        tgt_iri = op_tgt.affected_iris[0]
        await event_store.commit([op_tgt], performed_by=user_iri)
        await asyncio.sleep(0.002)

        # Patch adds a brand new predicate with no prior value alongside edge.create
        op_patch = await handle_object_patch(
            ObjectPatchParams(
                iri=src_iri,
                properties={str(DCTERMS.description): "Added description"},
            ),
            "https://example.org/data/",
        )
        op_edge = await handle_edge_create(
            EdgeCreateParams(
                source=src_iri,
                target=tgt_iri,
                predicate=str(DCTERMS.references),
            ),
            "https://example.org/data/",
        )
        res_compound = await event_store.commit(
            [op_patch, op_edge], performed_by=user_iri
        )
        ev_compound = str(res_compound.event_iri)

        label_svc = MagicMock()
        label_svc.invalidate = MagicMock()
        label_svc.resolve_batch = AsyncMock(return_value={src_iri: "Keep Title"})
        vq = MagicMock()
        vq.enqueue = AsyncMock()

        app, engine, _ = await _make_test_app(
            user=user,
            triplestore_client=client,
            event_store=event_store,
            label_service=label_svc,
            validation_queue=vq,
        )
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://t"
            ) as http:
                r_resp = await http.post(
                    f"/browser/objects/{src_iri}/history/restore",
                    json={"event_iri": ev_compound},
                )
                assert r_resp.status_code == 400
                # Must NOT wipe existing title or description via edge.create.undo
                assert _current_graph_values(
                    client.dataset, src_iri, str(DCTERMS.title)
                ) == ["Keep Title"]
                assert _current_graph_values(
                    client.dataset, src_iri, str(DCTERMS.description)
                ) == ["Added description"]
        finally:
            await engine.dispose()

    async def test_compound_edge_first_and_title_before_body_deterministic(self):
        """Deterministic guard for affected_iris[0]=Edge/... and title-before-body order."""
        from app.browser.objects import _build_object_history_compensation

        obj_iri = "https://example.org/data/Note/det-1"
        tgt_iri = "https://example.org/data/Note/det-tgt"
        edge_iri = "https://example.org/data/Edge/det-edge"
        body_pred = "urn:sempkm:model:basic-pkm:body"

        # 1. Edge-first affected_iris + detail.new_values containing only Edge triples
        ev_edge_first = "urn:sempkm:event:det-edge-first"
        detail_edge_first = EventDetail(
            summary=EventSummary(
                event_iri=ev_edge_first,
                timestamp="2026-11-30T15:00:00Z",
                operation_type="body.diff,edge.create",
                affected_iris=[edge_iri, obj_iri, tgt_iri],
            ),
            data_triples=[
                (edge_iri, str(RDF.type), "urn:sempkm:Edge"),
                (edge_iri, "urn:sempkm:source", obj_iri),
                (edge_iri, "urn:sempkm:target", tgt_iri),
                (obj_iri, "urn:sempkm:bodyDiff", "---\n+++\n-Old\n+New"),
                (obj_iri, body_pred, "New"),
            ],
            before_values={},
            new_values={
                str(RDF.type): "urn:sempkm:Edge",
                "urn:sempkm:source": obj_iri,
                "urn:sempkm:target": tgt_iri,
            },
            body_diff=[{"type": "remove", "text": "Old"}, {"type": "add", "text": "New"}],
        )
        query_svc = MagicMock()
        query_svc._query_before_value = AsyncMock(return_value="Old")

        comp_src = await _build_object_history_compensation(
            query_svc, ev_edge_first, detail_edge_first, target_object_iri=obj_iri
        )
        assert isinstance(comp_src, Operation)
        assert comp_src.operation_type == "body.set"
        assert comp_src.affected_iris == [obj_iri]
        assert any(str(o) == "Old" for _s, _p, o in comp_src.materialize_inserts)
        query_svc._query_before_value.assert_awaited_once_with(
            obj_iri, body_pred, "2026-11-30T15:00:00Z"
        )

        # Target object must still be denied without calling build_compensation
        query_svc.build_compensation = AsyncMock()
        comp_tgt = await _build_object_history_compensation(
            query_svc, ev_edge_first, detail_edge_first, target_object_iri=tgt_iri
        )
        assert comp_tgt is None
        query_svc.build_compensation.assert_not_called()

        # 2. body.set,object.patch with dcterms:title preceding body_pred
        ev_title_first = "urn:sempkm:event:det-title-first"
        detail_title_first = EventDetail(
            summary=EventSummary(
                event_iri=ev_title_first,
                timestamp="2026-11-30T15:10:00Z",
                operation_type="body.set,object.patch",
                affected_iris=[obj_iri],
            ),
            data_triples=[
                (obj_iri, str(DCTERMS.title), "New Title"),
                (obj_iri, body_pred, "New Body"),
            ],
            before_values={
                str(DCTERMS.title): "Old Title",
                body_pred: "Old Body",
            },
            new_values={
                str(DCTERMS.title): "New Title",
                body_pred: "New Body",
            },
            body_diff=None,
        )
        comp_both = await _build_object_history_compensation(
            query_svc, ev_title_first, detail_title_first, target_object_iri=obj_iri
        )
        assert isinstance(comp_both, list)
        assert [op.operation_type for op in comp_both] == ["body.set", "object.patch"]
        assert str(comp_both[0].data_triples[0][1]) == body_pred
        assert str(comp_both[0].data_triples[0][2]) == "Old Body"
        assert str(comp_both[1].data_triples[0][1]) == str(DCTERMS.title)
        assert str(comp_both[1].data_triples[0][2]) == "Old Title"


# ---------------------------------------------------------------------------
# Iteration 4: Challenger R3 Edge-Case Fixes (Real-SPARQL Regression Suite)
# ---------------------------------------------------------------------------


class _TitleFirstDatasetTriplestoreClient(_InMemoryDatasetTriplestoreClient):
    """Test client that sorts data_sparql bindings so dcterms:title precedes body_pred."""

    async def query(self, sparql: str) -> dict:
        res = await super().query(sparql)
        bindings = res.get("results", {}).get("bindings", [])
        if bindings and all("p" in b and "s" in b and "o" in b for b in bindings):
            bindings.sort(key=lambda b: b["p"]["value"])
        return res


class TestIteration4EdgeCaseFixesRealSparql:
    async def test_real_sparql_body_set_object_patch_title_first_renders_true_body_diff(
        self,
    ):
        import asyncio
        import re

        from app.commands.handlers.body_set import handle_body_set
        from app.commands.handlers.object_create import handle_object_create
        from app.commands.handlers.object_patch import handle_object_patch
        from app.commands.schemas import (
            BodySetParams,
            ObjectCreateParams,
            ObjectPatchParams,
        )
        from app.events.store import EventStore

        client = _TitleFirstDatasetTriplestoreClient()
        event_store = EventStore(client)
        query_svc = EventQueryService(client)
        body_pred = "urn:sempkm:model:basic-pkm:body"
        user = _make_user()
        user_iri = URIRef(f"urn:sempkm:user:{user.id}")

        op_create = await handle_object_create(
            ObjectCreateParams(
                type="urn:sempkm:model:basic-pkm:Note",
                properties={str(DCTERMS.title): "TitleE V1"},
            ),
            "https://example.org/data/",
        )
        obj_iri = op_create.affected_iris[0]
        await event_store.commit([op_create], performed_by=user_iri)
        await asyncio.sleep(0.002)

        op_body_init = await handle_body_set(
            BodySetParams(iri=obj_iri, body="BodyE V1", predicate=body_pred),
            "https://example.org/data/",
        )
        await event_store.commit([op_body_init], performed_by=user_iri)
        await asyncio.sleep(0.002)

        op_patch = await handle_object_patch(
            ObjectPatchParams(
                iri=obj_iri,
                properties={str(DCTERMS.title): "TitleE V2"},
            ),
            "https://example.org/data/",
        )
        op_body_v2 = await handle_body_set(
            BodySetParams(iri=obj_iri, body="BodyE V2", predicate=body_pred),
            "https://example.org/data/",
        )
        res_compound = await event_store.commit(
            [op_patch, op_body_v2], performed_by=user_iri
        )
        ev_compound = str(res_compound.event_iri)

        # Confirm the upstream EventQueryService trigger is reproduced:
        # dcterms:title precedes body_pred so detail.body_diff has TitleE diff.
        detail = await query_svc.get_event_detail(ev_compound)
        assert detail is not None
        assert list(detail.new_values.keys())[0] == str(DCTERMS.title)
        assert any("TitleE V1" in line.get("text", "") for line in (detail.body_diff or []))

        shapes_svc = MagicMock()
        shapes_svc.get_labels_for_predicates = AsyncMock(
            return_value={str(DCTERMS.title): "Title"}
        )
        shapes_svc.get_helptext_for_predicates = AsyncMock(return_value={})
        label_svc = MagicMock()
        label_svc.invalidate = MagicMock()
        label_svc.resolve_batch = AsyncMock(return_value={obj_iri: "TitleE V2"})
        vq = MagicMock()
        vq.enqueue = AsyncMock()

        app, engine, _ = await _make_test_app(
            user=user,
            triplestore_client=client,
            shapes_service=shapes_svc,
            event_store=event_store,
            label_service=label_svc,
            validation_queue=vq,
        )
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://t"
            ) as http:
                h_resp = await http.get(f"/browser/objects/{obj_iri}/history")
                assert h_resp.status_code == 200
                html = h_resp.text

                # Body changes block must show BodyE V1 -> BodyE V2, NOT TitleE V1 -> TitleE V2
                body_diff_match = re.search(
                    rf'data-event-iri="{re.escape(ev_compound)}".*?'
                    r'data-testid="history-body-diff"(.*?)</div>\s*</div>',
                    html,
                    re.DOTALL,
                )
                assert body_diff_match is not None
                body_diff_html = body_diff_match.group(1)
                assert "BodyE V1" in body_diff_html
                assert "BodyE V2" in body_diff_html
                assert "TitleE V1" not in body_diff_html
                assert "TitleE V2" not in body_diff_html

                # Property diff table must still display TitleE V1 -> TitleE V2
                prop_diff_match = re.search(
                    rf'data-event-iri="{re.escape(ev_compound)}".*?'
                    r'data-testid="history-property-diff"(.*?)</table>',
                    html,
                    re.DOTALL,
                )
                assert prop_diff_match is not None
                prop_diff_html = prop_diff_match.group(1)
                assert "TitleE V1" in prop_diff_html
                assert "TitleE V2" in prop_diff_html
        finally:
            await engine.dispose()

    async def test_real_sparql_mixed_patch_and_body_patch_with_new_property_removes_new_property_on_restore(
        self,
    ):
        import asyncio

        from app.commands.handlers.body_set import handle_body_set
        from app.commands.handlers.object_create import handle_object_create
        from app.commands.handlers.object_patch import handle_object_patch
        from app.commands.schemas import (
            BodySetParams,
            ObjectCreateParams,
            ObjectPatchParams,
        )
        from app.events.store import EventStore

        client = _InMemoryDatasetTriplestoreClient()
        event_store = EventStore(client)
        body_pred = "urn:sempkm:model:basic-pkm:body"
        user = _make_user()
        user_iri = URIRef(f"urn:sempkm:user:{user.id}")

        # Object A: object.patch modifying title + adding brand-new description
        op_create_a = await handle_object_create(
            ObjectCreateParams(
                type="urn:sempkm:model:basic-pkm:Note",
                properties={str(DCTERMS.title): "Orig Mix Title"},
            ),
            "https://example.org/data/",
        )
        obj_a = op_create_a.affected_iris[0]
        await event_store.commit([op_create_a], performed_by=user_iri)
        await asyncio.sleep(0.002)

        op_mix_a = await handle_object_patch(
            ObjectPatchParams(
                iri=obj_a,
                properties={
                    str(DCTERMS.title): "New Mix Title",
                    str(DCTERMS.description): "Brand New Description",
                },
            ),
            "https://example.org/data/",
        )
        res_a = await event_store.commit([op_mix_a], performed_by=user_iri)
        ev_a = str(res_a.event_iri)
        await asyncio.sleep(0.002)

        # Object B: body.set,object.patch modifying body + adding brand-new description
        op_create_b = await handle_object_create(
            ObjectCreateParams(
                type="urn:sempkm:model:basic-pkm:Note",
                properties={str(DCTERMS.title): "Note B"},
            ),
            "https://example.org/data/",
        )
        obj_b = op_create_b.affected_iris[0]
        await event_store.commit([op_create_b], performed_by=user_iri)
        await asyncio.sleep(0.002)

        op_body_b1 = await handle_body_set(
            BodySetParams(iri=obj_b, body="Old Body C", predicate=body_pred),
            "https://example.org/data/",
        )
        await event_store.commit([op_body_b1], performed_by=user_iri)
        await asyncio.sleep(0.002)

        op_body_b2 = await handle_body_set(
            BodySetParams(iri=obj_b, body="New Body C", predicate=body_pred),
            "https://example.org/data/",
        )
        op_patch_b2 = await handle_object_patch(
            ObjectPatchParams(
                iri=obj_b,
                properties={str(DCTERMS.description): "Added Desc C"},
            ),
            "https://example.org/data/",
        )
        res_b = await event_store.commit(
            [op_body_b2, op_patch_b2], performed_by=user_iri
        )
        ev_b = str(res_b.event_iri)

        label_svc = MagicMock()
        label_svc.invalidate = MagicMock()
        label_svc.resolve_batch = AsyncMock(
            return_value={obj_a: "Orig Mix Title", obj_b: "Note B"}
        )
        vq = MagicMock()
        vq.enqueue = AsyncMock()

        app, engine, _ = await _make_test_app(
            user=user,
            triplestore_client=client,
            event_store=event_store,
            label_service=label_svc,
            validation_queue=vq,
        )
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://t"
            ) as http:
                r_a = await http.post(
                    f"/browser/objects/{obj_a}/history/restore",
                    json={"event_iri": ev_a},
                )
                assert r_a.status_code == 200
                assert _current_graph_values(
                    client.dataset, obj_a, str(DCTERMS.title)
                ) == ["Orig Mix Title"]
                assert _current_graph_values(
                    client.dataset, obj_a, str(DCTERMS.description)
                ) == []

                r_b = await http.post(
                    f"/browser/objects/{obj_b}/history/restore",
                    json={"event_iri": ev_b},
                )
                assert r_b.status_code == 200
                assert _current_graph_values(
                    client.dataset, obj_b, body_pred
                ) == ["Old Body C"]
                assert _current_graph_values(
                    client.dataset, obj_b, str(DCTERMS.description)
                ) == []
        finally:
            await engine.dispose()

    async def test_real_sparql_target_history_does_not_leak_source_triples_on_compound_events(
        self,
    ):
        import asyncio
        import difflib

        from app.commands.handlers.body_diff import handle_body_diff
        from app.commands.handlers.edge_create import handle_edge_create
        from app.commands.handlers.object_create import handle_object_create
        from app.commands.handlers.object_patch import handle_object_patch
        from app.commands.schemas import (
            BodyDiffParams,
            EdgeCreateParams,
            ObjectCreateParams,
            ObjectPatchParams,
        )
        from app.events.store import EventStore

        client = _InMemoryDatasetTriplestoreClient()
        event_store = EventStore(client)
        body_pred = "urn:sempkm:model:basic-pkm:body"
        user = _make_user()
        user_iri = URIRef(f"urn:sempkm:user:{user.id}")

        op_src = await handle_object_create(
            ObjectCreateParams(
                type="urn:sempkm:model:basic-pkm:Note",
                properties={str(DCTERMS.title): "Source Alpha"},
            ),
            "https://example.org/data/",
        )
        src_iri = op_src.affected_iris[0]
        await event_store.commit([op_src], performed_by=user_iri)
        await asyncio.sleep(0.002)

        op_tgt = await handle_object_create(
            ObjectCreateParams(
                type="urn:sempkm:model:basic-pkm:Note",
                properties={str(DCTERMS.title): "Target Beta"},
            ),
            "https://example.org/data/",
        )
        tgt_iri = op_tgt.affected_iris[0]
        await event_store.commit([op_tgt], performed_by=user_iri)
        await asyncio.sleep(0.002)

        # 1. body.diff,edge.create linking src -> tgt
        new_body = "Secret Source Body XYZ referencing [[Target Beta]]"
        diff_txt = "".join(
            difflib.unified_diff(
                "Old".splitlines(keepends=True),
                new_body.splitlines(keepends=True),
                lineterm="",
            )
        )
        op_bdiff = await handle_body_diff(
            BodyDiffParams(
                iri=src_iri,
                body=new_body,
                diff_text=diff_txt,
                predicate=body_pred,
            ),
            "https://example.org/data/",
        )
        op_edge_1 = await handle_edge_create(
            EdgeCreateParams(
                source=src_iri,
                target=tgt_iri,
                predicate=str(DCTERMS.references),
            ),
            "https://example.org/data/",
        )
        await event_store.commit([op_bdiff, op_edge_1], performed_by=user_iri)
        await asyncio.sleep(0.002)

        # 2. edge.create,object.patch patching source title + linking src -> tgt
        op_patch = await handle_object_patch(
            ObjectPatchParams(
                iri=src_iri,
                properties={str(DCTERMS.title): "Patched Source Title ABC"},
            ),
            "https://example.org/data/",
        )
        op_edge_2 = await handle_edge_create(
            EdgeCreateParams(
                source=src_iri,
                target=tgt_iri,
                predicate=str(DCTERMS.references),
            ),
            "https://example.org/data/",
        )
        await event_store.commit([op_patch, op_edge_2], performed_by=user_iri)

        shapes_svc = MagicMock()
        shapes_svc.get_labels_for_predicates = AsyncMock(return_value={})
        shapes_svc.get_helptext_for_predicates = AsyncMock(return_value={})
        label_svc = MagicMock()
        label_svc.invalidate = MagicMock()
        label_svc.resolve_batch = AsyncMock(
            return_value={src_iri: "Source Alpha", tgt_iri: "Target Beta"}
        )

        app, engine, _ = await _make_test_app(
            user=user,
            triplestore_client=client,
            shapes_service=shapes_svc,
            event_store=event_store,
            label_service=label_svc,
        )
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://t"
            ) as http:
                h_tgt = await http.get(f"/browser/objects/{tgt_iri}/history")
                assert h_tgt.status_code == 200
                html = h_tgt.text
                assert 'data-testid="history-triples"' in html
                assert 'data-testid="history-restore-btn"' not in html
                assert "Secret Source Body XYZ" not in html
                assert "Patched Source Title ABC" not in html
        finally:
            await engine.dispose()

    async def test_real_sparql_multivalued_tags_restore_recovers_all_values(self):
        import asyncio

        from app.browser.objects import _query_all_before_terms
        from app.commands.handlers.edge_create import handle_edge_create
        from app.commands.handlers.object_create import handle_object_create
        from app.commands.handlers.object_patch import handle_object_patch
        from app.commands.schemas import (
            EdgeCreateParams,
            ObjectCreateParams,
            ObjectPatchParams,
        )
        from app.events.store import EventStore

        client = _InMemoryDatasetTriplestoreClient()
        event_store = EventStore(client)
        tags_pred = "urn:sempkm:model:basic-pkm:tags"
        user = _make_user()
        user_iri = URIRef(f"urn:sempkm:user:{user.id}")

        op_create = await handle_object_create(
            ObjectCreateParams(
                type="urn:sempkm:model:basic-pkm:Note",
                properties={
                    str(DCTERMS.title): "Tagged Note",
                    tags_pred: ["tag-alpha", "tag-beta"],
                },
            ),
            "https://example.org/data/",
        )
        obj_iri = op_create.affected_iris[0]
        await event_store.commit([op_create], performed_by=user_iri)
        await asyncio.sleep(0.002)

        op_tgt = await handle_object_create(
            ObjectCreateParams(
                type="urn:sempkm:model:basic-pkm:Note",
                properties={str(DCTERMS.title): "Target"},
            ),
            "https://example.org/data/",
        )
        tgt_iri = op_tgt.affected_iris[0]
        await event_store.commit([op_tgt], performed_by=user_iri)
        await asyncio.sleep(0.002)

        # 1. Standalone object.patch changing tags ["tag-alpha", "tag-beta"] -> ["tag-gamma", "tag-delta"]
        op_patch_1 = await handle_object_patch(
            ObjectPatchParams(
                iri=obj_iri,
                properties={tags_pred: ["tag-gamma", "tag-delta"]},
            ),
            "https://example.org/data/",
        )
        res_patch_1 = await event_store.commit([op_patch_1], performed_by=user_iri)
        ev_patch_1 = str(res_patch_1.event_iri)
        await asyncio.sleep(0.002)

        label_svc = MagicMock()
        label_svc.invalidate = MagicMock()
        label_svc.resolve_batch = AsyncMock(return_value={obj_iri: "Tagged Note"})
        vq = MagicMock()
        vq.enqueue = AsyncMock()

        app, engine, _ = await _make_test_app(
            user=user,
            triplestore_client=client,
            event_store=event_store,
            label_service=label_svc,
            validation_queue=vq,
        )
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://t"
            ) as http:
                r1 = await http.post(
                    f"/browser/objects/{obj_iri}/history/restore",
                    json={"event_iri": ev_patch_1},
                )
                assert r1.status_code == 200
                assert sorted(
                    _current_graph_values(client.dataset, obj_iri, tags_pred)
                ) == ["tag-alpha", "tag-beta"]

                await asyncio.sleep(0.002)

                # 2. Compound edge.create,object.patch changing tags -> ["tag-eps", "tag-zeta"]
                op_patch_2 = await handle_object_patch(
                    ObjectPatchParams(
                        iri=obj_iri,
                        properties={tags_pred: ["tag-eps", "tag-zeta"]},
                    ),
                    "https://example.org/data/",
                )
                op_edge_2 = await handle_edge_create(
                    EdgeCreateParams(
                        source=obj_iri,
                        target=tgt_iri,
                        predicate=str(DCTERMS.references),
                    ),
                    "https://example.org/data/",
                )
                res_patch_2 = await event_store.commit(
                    [op_patch_2, op_edge_2], performed_by=user_iri
                )
                ev_patch_2 = str(res_patch_2.event_iri)
                await asyncio.sleep(0.002)

                r2 = await http.post(
                    f"/browser/objects/{obj_iri}/history/restore",
                    json={"event_iri": ev_patch_2},
                )
                assert r2.status_code == 200
                assert sorted(
                    _current_graph_values(client.dataset, obj_iri, tags_pred)
                ) == ["tag-alpha", "tag-beta"]
        finally:
            await engine.dispose()

        # 3. Direct fallback test for mocked query_svc
        mock_qsvc = MagicMock()
        mock_qsvc._query_before_value = AsyncMock(return_value="fallback-tag")
        fallback_terms = await _query_all_before_terms(
            mock_qsvc, obj_iri, tags_pred, "2026-11-30T15:00:00Z"
        )
        assert [str(t) for t in fallback_terms] == ["fallback-tag"]


# ---------------------------------------------------------------------------
# Iteration 5: Challenger R4 Residual Edge-Case Fixes (Real-SPARQL Regression Suite)
# ---------------------------------------------------------------------------


class TestIteration5EdgeCaseFixesRealSparql:
    async def test_real_sparql_compound_first_time_body_set_with_title_patch_removes_added_body_on_restore(
        self,
    ):
        import asyncio
        import re

        from app.commands.handlers.body_set import handle_body_set
        from app.commands.handlers.object_create import handle_object_create
        from app.commands.handlers.object_patch import handle_object_patch
        from app.commands.schemas import (
            BodySetParams,
            ObjectCreateParams,
            ObjectPatchParams,
        )
        from app.events.store import EventStore

        client = _InMemoryDatasetTriplestoreClient()
        event_store = EventStore(client)
        body_pred = "urn:sempkm:model:basic-pkm:body"
        user = _make_user()
        user_iri = URIRef(f"urn:sempkm:user:{user.id}")

        # 1. Object A (Probe 1d): no prior body, title modified + first-time body added
        op_create_a = await handle_object_create(
            ObjectCreateParams(
                type="urn:sempkm:model:basic-pkm:Note",
                properties={str(DCTERMS.title): "Title1d V1"},
            ),
            "https://example.org/data/",
        )
        obj_a = op_create_a.affected_iris[0]
        await event_store.commit([op_create_a], performed_by=user_iri)
        await asyncio.sleep(0.002)

        op_patch_a = await handle_object_patch(
            ObjectPatchParams(
                iri=obj_a,
                properties={str(DCTERMS.title): "Title1d V2"},
            ),
            "https://example.org/data/",
        )
        op_body_a = await handle_body_set(
            BodySetParams(iri=obj_a, body="Brand New Body 1d", predicate=body_pred),
            "https://example.org/data/",
        )
        res_a = await event_store.commit(
            [op_patch_a, op_body_a], performed_by=user_iri
        )
        ev_a = str(res_a.event_iri)
        await asyncio.sleep(0.002)

        # 2. Object B (Probe 1c): standalone first-time body.set (must still return 400)
        op_create_b = await handle_object_create(
            ObjectCreateParams(
                type="urn:sempkm:model:basic-pkm:Note",
                properties={str(DCTERMS.title): "Title1c"},
            ),
            "https://example.org/data/",
        )
        obj_b = op_create_b.affected_iris[0]
        await event_store.commit([op_create_b], performed_by=user_iri)
        await asyncio.sleep(0.002)

        op_body_b = await handle_body_set(
            BodySetParams(iri=obj_b, body="Standalone First Body", predicate=body_pred),
            "https://example.org/data/",
        )
        res_b = await event_store.commit([op_body_b], performed_by=user_iri)
        ev_b = str(res_b.event_iri)
        await asyncio.sleep(0.002)

        # 3. Object C (Edge Case Y): first-time body.set + brand-new description (must still return 400)
        op_create_c = await handle_object_create(
            ObjectCreateParams(
                type="urn:sempkm:model:basic-pkm:Note",
                properties={str(DCTERMS.title): "TitleY"},
            ),
            "https://example.org/data/",
        )
        obj_c = op_create_c.affected_iris[0]
        await event_store.commit([op_create_c], performed_by=user_iri)
        await asyncio.sleep(0.002)

        op_patch_c = await handle_object_patch(
            ObjectPatchParams(
                iri=obj_c,
                properties={str(DCTERMS.description): "Brand New Desc Y"},
            ),
            "https://example.org/data/",
        )
        op_body_c = await handle_body_set(
            BodySetParams(iri=obj_c, body="Brand New Body Y", predicate=body_pred),
            "https://example.org/data/",
        )
        res_c = await event_store.commit(
            [op_patch_c, op_body_c], performed_by=user_iri
        )
        ev_c = str(res_c.event_iri)

        shapes_svc = MagicMock()
        shapes_svc.get_labels_for_predicates = AsyncMock(
            return_value={str(DCTERMS.title): "Title"}
        )
        shapes_svc.get_helptext_for_predicates = AsyncMock(return_value={})
        label_svc = MagicMock()
        label_svc.invalidate = MagicMock()
        label_svc.resolve_batch = AsyncMock(
            return_value={obj_a: "Title1d V2", obj_b: "Title1c", obj_c: "TitleY"}
        )
        vq = MagicMock()
        vq.enqueue = AsyncMock()

        app, engine, _ = await _make_test_app(
            user=user,
            triplestore_client=client,
            shapes_service=shapes_svc,
            event_store=event_store,
            label_service=label_svc,
            validation_queue=vq,
        )
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://t"
            ) as http:
                # Probe 1d history shows Restore button, title diff, and added body diff
                h_a = await http.get(f"/browser/objects/{obj_a}/history")
                assert h_a.status_code == 200
                ev_a_block = re.search(
                    rf'data-event-iri="{re.escape(ev_a)}".*?</article>',
                    h_a.text,
                    re.DOTALL,
                )
                assert ev_a_block is not None
                assert 'data-testid="history-restore-btn"' in ev_a_block.group(0)
                assert "Title1d V1" in ev_a_block.group(0)
                assert "Title1d V2" in ev_a_block.group(0)
                assert "Brand New Body 1d" in ev_a_block.group(0)

                # Probe 1d restore -> 200 OK, restores title AND removes brand-new body
                r_a = await http.post(
                    f"/browser/objects/{obj_a}/history/restore",
                    json={"event_iri": ev_a},
                )
                assert r_a.status_code == 200
                assert _current_graph_values(
                    client.dataset, obj_a, str(DCTERMS.title)
                ) == ["Title1d V1"]
                assert _current_graph_values(
                    client.dataset, obj_a, body_pred
                ) == []

                h_a_after = await http.get(f"/browser/objects/{obj_a}/history")
                assert h_a_after.status_code == 200

                # Standalone first-time body.set -> still 400
                r_b = await http.post(
                    f"/browser/objects/{obj_b}/history/restore",
                    json={"event_iri": ev_b},
                )
                assert r_b.status_code == 400
                assert _current_graph_values(
                    client.dataset, obj_b, body_pred
                ) == ["Standalone First Body"]

                # Edge Case Y (first-time body + brand-new description) -> still 400
                r_c = await http.post(
                    f"/browser/objects/{obj_c}/history/restore",
                    json={"event_iri": ev_c},
                )
                assert r_c.status_code == 400
                assert _current_graph_values(
                    client.dataset, obj_c, body_pred
                ) == ["Brand New Body Y"]
                assert _current_graph_values(
                    client.dataset, obj_c, str(DCTERMS.description)
                ) == ["Brand New Desc Y"]
        finally:
            await engine.dispose()

    async def test_real_sparql_multivalued_tags_history_diff_renders_shrinking_and_disjoint_values(
        self,
    ):
        import asyncio
        import re

        from app.commands.handlers.object_create import handle_object_create
        from app.commands.handlers.object_patch import handle_object_patch
        from app.commands.schemas import ObjectCreateParams, ObjectPatchParams
        from app.events.store import EventStore

        client = _InMemoryDatasetTriplestoreClient()
        event_store = EventStore(client)
        tags_pred = "urn:sempkm:model:basic-pkm:tags"
        user = _make_user()
        user_iri = URIRef(f"urn:sempkm:user:{user.id}")

        # Object 1: shrinking ["tag-alpha", "tag-beta"] -> ["tag-alpha"]
        op_create_1 = await handle_object_create(
            ObjectCreateParams(
                type="urn:sempkm:model:basic-pkm:Note",
                properties={
                    str(DCTERMS.title): "Shrink Note",
                    tags_pred: ["tag-alpha", "tag-beta"],
                },
            ),
            "https://example.org/data/",
        )
        obj_1 = op_create_1.affected_iris[0]
        await event_store.commit([op_create_1], performed_by=user_iri)
        await asyncio.sleep(0.002)

        op_shrink = await handle_object_patch(
            ObjectPatchParams(
                iri=obj_1,
                properties={tags_pred: ["tag-alpha"]},
            ),
            "https://example.org/data/",
        )
        res_shrink = await event_store.commit([op_shrink], performed_by=user_iri)
        ev_shrink = str(res_shrink.event_iri)
        await asyncio.sleep(0.002)

        # Object 2: disjoint ["tag-alpha", "tag-beta"] -> ["tag-gamma", "tag-delta"]
        op_create_2 = await handle_object_create(
            ObjectCreateParams(
                type="urn:sempkm:model:basic-pkm:Note",
                properties={
                    str(DCTERMS.title): "Disjoint Note",
                    tags_pred: ["tag-alpha", "tag-beta"],
                },
            ),
            "https://example.org/data/",
        )
        obj_2 = op_create_2.affected_iris[0]
        await event_store.commit([op_create_2], performed_by=user_iri)
        await asyncio.sleep(0.002)

        op_disjoint = await handle_object_patch(
            ObjectPatchParams(
                iri=obj_2,
                properties={tags_pred: ["tag-gamma", "tag-delta"]},
            ),
            "https://example.org/data/",
        )
        res_disjoint = await event_store.commit([op_disjoint], performed_by=user_iri)
        ev_disjoint = str(res_disjoint.event_iri)

        shapes_svc = MagicMock()
        shapes_svc.get_labels_for_predicates = AsyncMock(
            return_value={tags_pred: "Tags", str(DCTERMS.title): "Title"}
        )
        shapes_svc.get_helptext_for_predicates = AsyncMock(return_value={})
        label_svc = MagicMock()
        label_svc.invalidate = MagicMock()
        label_svc.resolve_batch = AsyncMock(
            return_value={obj_1: "Shrink Note", obj_2: "Disjoint Note"}
        )

        app, engine, _ = await _make_test_app(
            user=user,
            triplestore_client=client,
            shapes_service=shapes_svc,
            event_store=event_store,
            label_service=label_svc,
        )
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://t"
            ) as http:
                h_shrink = await http.get(f"/browser/objects/{obj_1}/history")
                assert h_shrink.status_code == 200
                shrink_diff = re.search(
                    rf'data-event-iri="{re.escape(ev_shrink)}".*?'
                    r'data-testid="history-property-diff"(.*?)</table>',
                    h_shrink.text,
                    re.DOTALL,
                )
                assert shrink_diff is not None
                shrink_html = shrink_diff.group(1)
                before_cell = re.search(
                    r'<td class="diff-col-before">(.*?)</td>', shrink_html, re.DOTALL
                )
                after_cell = re.search(
                    r'<td class="diff-col-after">(.*?)</td>', shrink_html, re.DOTALL
                )
                assert before_cell is not None and after_cell is not None
                assert "tag-alpha, tag-beta" in before_cell.group(1)
                assert "tag-alpha" in after_cell.group(1)
                assert "tag-beta" not in after_cell.group(1)

                h_disjoint = await http.get(f"/browser/objects/{obj_2}/history")
                assert h_disjoint.status_code == 200
                disjoint_diff = re.search(
                    rf'data-event-iri="{re.escape(ev_disjoint)}".*?'
                    r'data-testid="history-property-diff"(.*?)</table>',
                    h_disjoint.text,
                    re.DOTALL,
                )
                assert disjoint_diff is not None
                disjoint_html = disjoint_diff.group(1)
                disjoint_before = re.search(
                    r'<td class="diff-col-before">(.*?)</td>', disjoint_html, re.DOTALL
                )
                disjoint_after = re.search(
                    r'<td class="diff-col-after">(.*?)</td>', disjoint_html, re.DOTALL
                )
                assert disjoint_before is not None and disjoint_after is not None
                assert "tag-alpha, tag-beta" in disjoint_before.group(1)
                assert "tag-delta, tag-gamma" in disjoint_after.group(1)
        finally:
            await engine.dispose()


# ---------------------------------------------------------------------------
# Iteration 6: Post-Merge Cursor Round-Trip & Tie-Safe Before-Terms Tests
# ---------------------------------------------------------------------------


class TestIteration6PaginationAndTieBreakRealSparql:
    async def test_real_sparql_object_history_pagination_over_50_events(self):
        import html as html_mod
        import re
        from urllib.parse import parse_qs, urlsplit

        from app.commands.handlers.object_create import handle_object_create
        from app.commands.handlers.object_patch import handle_object_patch
        from app.commands.schemas import ObjectCreateParams, ObjectPatchParams
        from app.events.store import EventStore, reset_sequence_counters

        reset_sequence_counters()
        client = _InMemoryDatasetTriplestoreClient()
        event_store = EventStore(client)
        user = _make_user()
        user_iri = URIRef(f"urn:sempkm:user:{user.id}")

        committed_iris: list[str] = []
        try:
            op_create = await handle_object_create(
                ObjectCreateParams(
                    type="urn:sempkm:model:basic-pkm:Note",
                    properties={str(DCTERMS.title): "Paginated Note 1"},
                ),
                "https://example.org/data/",
            )
            obj_iri = op_create.affected_iris[0]
            res_create = await event_store.commit([op_create], performed_by=user_iri)
            assert res_create.sequence == 1
            committed_iris.append(str(res_create.event_iri))

            for idx in range(2, 53):
                op_patch = await handle_object_patch(
                    ObjectPatchParams(
                        iri=obj_iri,
                        properties={str(DCTERMS.title): f"Paginated Note {idx}"},
                    ),
                    "https://example.org/data/",
                )
                res_patch = await event_store.commit([op_patch], performed_by=user_iri)
                assert res_patch.sequence == idx
                committed_iris.append(str(res_patch.event_iri))

            assert len(committed_iris) == 52

            shapes_svc = MagicMock()
            shapes_svc.get_labels_for_predicates = AsyncMock(
                return_value={str(DCTERMS.title): "Title"}
            )
            shapes_svc.get_helptext_for_predicates = AsyncMock(return_value={})
            label_svc = MagicMock()
            label_svc.resolve_batch = AsyncMock(
                return_value={obj_iri: "Paginated Note 52"}
            )

            app, engine, _ = await _make_test_app(
                user=user,
                triplestore_client=client,
                shapes_service=shapes_svc,
                event_store=event_store,
                label_service=label_svc,
            )
            try:
                async with AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://t"
                ) as http:
                    p1_resp = await http.get(
                        f"/browser/objects/{obj_iri}/history",
                        params={"safe_id": "pag_safe"},
                    )
                    assert p1_resp.status_code == 200
                    p1_events = re.findall(
                        r'<article[^>]*data-event-iri="([^"]+)"', p1_resp.text
                    )
                    assert len(p1_events) == 50
                    assert p1_events[0] == committed_iris[51]
                    assert p1_events[-1] == committed_iris[2]

                    load_more_match = re.search(
                        r'<div class="object-history-load-more">.*?hx-get="([^"]+)"',
                        p1_resp.text,
                        re.DOTALL,
                    )
                    assert load_more_match is not None
                    load_more_url = html_mod.unescape(load_more_match.group(1))
                    qs = parse_qs(urlsplit(load_more_url).query)
                    assert "cursor" in qs
                    decoded_cursor = qs["cursor"][0]
                    assert decoded_cursor.startswith("seq:3:")
                    assert "|urn:sempkm:event:" in decoded_cursor

                    p2_resp = await http.get(load_more_url)
                    assert p2_resp.status_code == 200
                    p2_events = re.findall(
                        r'<article[^>]*data-event-iri="([^"]+)"', p2_resp.text
                    )
                    assert len(p2_events) == 2
                    assert p2_events == [committed_iris[1], committed_iris[0]]
                    assert set(p1_events).isdisjoint(set(p2_events))
                    assert set(p1_events) | set(p2_events) == set(committed_iris)
                    assert "object-history-load-more" not in p2_resp.text
            finally:
                await engine.dispose()
        finally:
            reset_sequence_counters()

    async def test_get_object_history_cursor_round_trip_and_injection_rejection(self):
        from app.events.query import encode_event_cursor

        obj_iri = "https://example.org/data/Note/cursor-roundtrip"
        triplestore = MagicMock()
        shapes_svc = MagicMock()
        shapes_svc.get_labels_for_predicates = AsyncMock(return_value={})
        shapes_svc.get_helptext_for_predicates = AsyncMock(return_value={})
        label_svc = MagicMock()
        label_svc.resolve_batch = AsyncMock(return_value={obj_iri: "Note"})

        seq_cursor = encode_event_cursor(
            EventSummary(
                event_iri="urn:sempkm:event:abc-123",
                timestamp="2026-11-30T18:00:00.123456+00:00",
                operation_type="body.set",
                sequence=5,
            )
        )
        ts_cursor = encode_event_cursor(
            EventSummary(
                event_iri="urn:sempkm:event:def-456",
                timestamp="2026-11-30T18:00:00+00:00",
                operation_type="body.set",
                sequence=None,
            )
        )
        valid_cursors = [
            seq_cursor,
            ts_cursor,
            "seq:5:urn:sempkm:event:abc",
            "2026-11-30T15:00:00Z",
        ]
        invalid_cursors = [
            '2026-01-01T00:00:00Z"^^xsd:dateTime) || true || ("',
            "not-a-timestamp",
            "seq:0:2026-11-30T15:00:00Z|urn:sempkm:event:a",
            "seq:-1:2026-11-30T15:00:00Z|urn:sempkm:event:a",
            "seq:+1:2026-11-30T15:00:00Z|urn:sempkm:event:a",
            "seq:abc:2026-11-30T15:00:00Z|urn:sempkm:event:a",
            "seq:1",
            "seq:1:",
            "seq:1:2026-11-30T15:00:00Z|",
            "seq:1:|urn:sempkm:event:a",
            "seq:1:2026-13-45T00:00:00Z|urn:sempkm:event:a",
            "seq:1:2026-11-30T15:00:00Z|https://evil.example/ev",
            'seq:1:2026-11-30T15:00:00Z|urn:sempkm:event:a" || true',
            "seq:1:urn:sempkm:event:a> ?x",
            "ts:2026-11-30T15:00:00Z",
            "ts:not-a-date|urn:sempkm:event:a",
            'ts:2026-11-30T15:00:00Z|urn:sempkm:event:a" || true',
            "ts:2026-11-30T15:00:00Z|https://evil.example/ev",
        ]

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
                ) as http:
                    for bad in invalid_cursors:
                        bad_resp = await http.get(
                            f"/browser/objects/{obj_iri}/history",
                            params={"cursor": bad},
                        )
                        assert bad_resp.status_code == 400, (
                            f"Expected 400 for cursor {bad!r}, got {bad_resp.status_code}"
                        )
                    mock_list.assert_not_called()

                    for cur in valid_cursors:
                        ok_resp = await http.get(
                            f"/browser/objects/{obj_iri}/history",
                            params={"cursor": cur},
                        )
                        assert ok_resp.status_code == 200, (
                            f"Expected 200 for cursor {cur!r}, got {ok_resp.status_code}"
                        )
                    assert mock_list.await_count == len(valid_cursors)
                    for call_args, cur in zip(mock_list.await_args_list, valid_cursors):
                        assert call_args.kwargs == {
                            "cursor_timestamp": cur,
                            "object_iri": obj_iri,
                        }
        finally:
            await engine.dispose()

    async def test_real_sparql_query_all_before_terms_breaks_timestamp_tie_by_sequence(
        self,
    ):
        from rdflib.namespace import PROV

        from app.browser.objects import _query_all_before_terms
        from app.events.models import EVENT_SEQUENCE, EVENT_TIMESTAMP, EVENT_TYPE
        from app.rdf.namespaces import SEMPKM

        client = _InMemoryDatasetTriplestoreClient()
        query_svc = EventQueryService(client)

        subj_iri = "https://example.org/data/Note/tie-note"
        pred_iri = str(DCTERMS.title)
        subj_ref = URIRef(subj_iri)
        pred_ref = URIRef(pred_iri)
        tie_ts = "2026-11-30T10:00:00+00:00"
        later_ts = "2026-11-30T10:00:05+00:00"

        # Intentionally pick IRIs where lexicographic descending order (zzz > mmm > aaa)
        # disagrees with sempkm:sequence (1 < 2 < 3) so only sequence ordering passes.
        events = [
            ("urn:sempkm:event:zzz-seq1", 1, tie_ts, "v1"),
            ("urn:sempkm:event:aaa-seq2", 2, tie_ts, "v2"),
            ("urn:sempkm:event:mmm-seq3", 3, tie_ts, "v3"),
            ("urn:sempkm:event:bbb-seq4", 4, later_ts, "v4"),
        ]
        for ev_iri, seq, ts, val in events:
            g = client.dataset.graph(URIRef(ev_iri))
            ev_ref = URIRef(ev_iri)
            g.add((ev_ref, RDF.type, SEMPKM.Event if hasattr(SEMPKM, "Event") else EVENT_TYPE))
            g.add((ev_ref, EVENT_TIMESTAMP, Literal(ts, datatype=XSD.dateTime)))
            g.add((ev_ref, EVENT_SEQUENCE, Literal(seq, datatype=XSD.integer)))
            g.add((subj_ref, pred_ref, Literal(val)))

        # Prior to seq=3 at the identical timestamp: must select seq=2 ("v2"), not seq=1 ("v1")
        before_seq3_same_ts = await _query_all_before_terms(
            query_svc,
            subj_iri,
            pred_iri,
            tie_ts,
            before_sequence=3,
        )
        assert before_seq3_same_ts == [Literal("v2")]

        # Prior to seq=4 at later_ts (without before_sequence): picks highest sequence (seq=3 -> "v3")
        before_later_ts = await _query_all_before_terms(
            query_svc,
            subj_iri,
            pred_iri,
            later_ts,
        )
        assert before_later_ts == [Literal("v3")]

        # Prior to seq=4 at later_ts with before_sequence=4: excludes seq=4, selects seq=3 ("v3")
        before_seq4_later_ts = await _query_all_before_terms(
            query_svc,
            subj_iri,
            pred_iri,
            later_ts,
            before_sequence=4,
        )
        assert before_seq4_later_ts == [Literal("v3")]

        # Prior to seq=2 at tie_ts with before_sequence=2: excludes seq=2..4 -> "v1"
        before_seq2_same_ts = await _query_all_before_terms(
            query_svc,
            subj_iri,
            pred_iri,
            tie_ts,
            before_sequence=2,
        )
        assert before_seq2_same_ts == [Literal("v1")]
