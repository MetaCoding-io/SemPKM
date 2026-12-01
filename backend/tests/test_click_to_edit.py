"""Unit and template tests for #105 Click-to-Edit Object View (D.7)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

os.environ.setdefault("SECRET_KEY", "test-secret-key-for-pytest")

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from jinja2_fragments.fastapi import Jinja2Blocks
from rdflib.namespace import DCTERMS, RDF

from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.browser._helpers import get_icon_service
from app.browser.objects import objects_router
from app.db.base import Base
from app.db.session import get_db_session
from app.dependencies import (
    get_label_service,
    get_shapes_service,
    get_triplestore_client,
)
from app.services.icons import IconService
from app.services.shapes import NodeShapeForm, PropertyShape
from app.template_helpers import init_template_helpers

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"
JS_DIR = REPO_ROOT / "frontend" / "static" / "js"


def _make_user() -> User:
    return User(id=uuid.uuid4(), email="click-edit-test@example.com", role="owner")


def _make_note_form(target_class: str = "urn:sempkm:model:basic-pkm:Note") -> NodeShapeForm:
    return NodeShapeForm(
        shape_iri="urn:sempkm:model:basic-pkm:NoteShape",
        target_class=target_class,
        label="Note Shape",
        groups=[],
        properties=[
            PropertyShape(
                path=str(DCTERMS.title),
                name="Title",
                datatype="http://www.w3.org/2001/XMLSchema#string",
                min_count=1,
                max_count=1,
            ),
            PropertyShape(
                path="urn:sempkm:model:basic-pkm:noteType",
                name="Note Type",
                datatype="http://www.w3.org/2001/XMLSchema#string",
                max_count=1,
            ),
            PropertyShape(
                path="urn:sempkm:model:basic-pkm:body",
                name="Body",
                datatype="http://www.w3.org/2001/XMLSchema#string",
                max_count=1,
            ),
        ],
    )


async def _render_object_tab(
    *,
    object_iri: str,
    bindings: list[dict],
    form: NodeShapeForm | None,
    mode: str = "read",
) -> str:
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    app = FastAPI()
    templates = Jinja2Blocks(directory=TEMPLATES_DIR)
    templates.env.filters["compact_iri"] = lambda iri: iri.rsplit(":", 1)[-1].rsplit("/", 1)[-1]
    templates.env.filters["dict_without"] = lambda d, k: {kk: vv for kk, vv in d.items() if kk != k}
    app.state.templates = templates
    init_template_helpers(app)
    app.include_router(objects_router, prefix="/browser")

    user = _make_user()
    app.dependency_overrides[get_current_user] = lambda: user

    async def _override_db():
        async with factory() as sess:
            yield sess

    app.dependency_overrides[get_db_session] = _override_db

    client = MagicMock()
    client.query = AsyncMock(return_value={"results": {"bindings": bindings}})
    app.dependency_overrides[get_triplestore_client] = lambda: client

    shapes_svc = MagicMock()
    shapes_svc.get_form_for_type = AsyncMock(return_value=form)
    app.dependency_overrides[get_shapes_service] = lambda: shapes_svc

    label_svc = MagicMock()
    label_svc.resolve_batch = AsyncMock(
        return_value={
            object_iri: "Click-to-Edit Test Note",
            "urn:sempkm:model:basic-pkm:Note": "Note",
            "urn:sempkm:model:research:Paper": "Paper",
        }
    )
    app.dependency_overrides[get_label_service] = lambda: label_svc

    icon_svc = MagicMock(spec=IconService)
    icon_svc.get_type_icon = MagicMock(return_value=None)
    app.dependency_overrides[get_icon_service] = lambda: icon_svc

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        resp = await ac.get(f"/browser/object/{object_iri}?mode={mode}")

    await engine.dispose()
    assert resp.status_code == 200
    return resp.text


@pytest.mark.asyncio
async def test_object_tab_renders_click_to_edit_without_flip_card():
    iri = "https://example.org/data/Note/click-edit-1"
    bindings = [
        {"p": {"value": str(RDF.type)}, "o": {"value": "urn:sempkm:model:basic-pkm:Note"}, "source": {"value": "user"}},
        {"p": {"value": str(DCTERMS.title)}, "o": {"value": "Click-to-Edit Test Note"}, "source": {"value": "user"}},
        {"p": {"value": "urn:sempkm:model:basic-pkm:noteType"}, "o": {"value": "observation"}, "source": {"value": "user"}},
        {"p": {"value": "urn:sempkm:model:basic-pkm:body"}, "o": {"value": "# Heading\n\nSome body prose."}, "source": {"value": "user"}},
    ]
    html = await _render_object_tab(object_iri=iri, bindings=bindings, form=_make_note_form(), mode="read")

    # Zero 3D flip-card container/face classes in object_tab.html
    assert "object-flip-container" not in html
    assert "object-flip-inner" not in html
    assert "object-face-read" not in html
    assert "object-face-edit" not in html

    # Flat surface + click-to-edit body region
    assert 'class="object-surface"' in html
    assert 'class="object-body-region"' in html
    assert 'data-testid="object-body-read"' in html
    assert 'data-testid="object-markdown-body"' in html
    assert "object-body-clickable" in html
    assert 'data-testid="object-body-editor"' in html
    assert 'data-editing="false"' in html

    # Explicit Edit Properties sheet with Save primary / Cancel ghost
    assert 'data-testid="edit-properties-btn"' in html
    assert 'data-testid="properties-sheet"' in html
    assert 'data-testid="properties-save-btn"' in html
    assert 'data-testid="properties-cancel-btn"' in html
    assert "btn-primary properties-sheet-save" in html
    assert "btn-ghost properties-sheet-cancel" in html

    # Toolbar Edit/Save buttons
    assert 'class="btn btn-sm btn-secondary mode-toggle"' in html
    assert ">Edit</button>" in html
    assert re.search(r'id="save-btn-[^"]+"[^>]*hidden', html)


@pytest.mark.asyncio
async def test_object_tab_empty_body_renders_clickable_placeholder_and_edit_mode_toggles_hidden():
    iri = "https://example.org/data/Note/click-edit-empty"
    bindings = [
        {"p": {"value": str(RDF.type)}, "o": {"value": "urn:sempkm:model:basic-pkm:Note"}, "source": {"value": "user"}},
        {"p": {"value": str(DCTERMS.title)}, "o": {"value": "Empty Body Note"}, "source": {"value": "user"}},
    ]
    html_read = await _render_object_tab(object_iri=iri, bindings=bindings, form=_make_note_form(), mode="read")
    assert 'data-testid="object-body-placeholder"' in html_read
    assert "click to start writing" in html_read

    html_edit = await _render_object_tab(object_iri=iri, bindings=bindings, form=_make_note_form(), mode="edit")
    assert 'data-editing="true"' in html_edit
    assert ">Cancel</button>" in html_edit
    assert 'data-testid="object-body-read" hidden' in html_edit
    assert 'data-testid="object-body-editor"' in html_edit
    assert 'data-testid="object-body-editor" hidden' not in html_edit


@pytest.mark.asyncio
async def test_object_tab_preserves_paper_reader_and_daily_notes_integrations():
    paper_iri = "https://example.org/data/Paper/paper-1"
    paper_bindings = [
        {"p": {"value": str(RDF.type)}, "o": {"value": "urn:sempkm:model:research:Paper"}, "source": {"value": "user"}},
        {"p": {"value": str(DCTERMS.title)}, "o": {"value": "Sample Paper"}, "source": {"value": "user"}},
    ]
    paper_html = await _render_object_tab(
        object_iri=paper_iri,
        bindings=paper_bindings,
        form=_make_note_form("urn:sempkm:model:research:Paper"),
        mode="read",
    )
    assert 'data-testid="paper-reader-toggle"' in paper_html
    assert 'data-testid="paper-reader-banner"' in paper_html
    assert 'data-testid="open-paper-reader-btn"' in paper_html
    assert 'data-testid="edit-properties-btn"' in paper_html

    daily_iri = "https://example.org/data/Note/daily-2026-11-30"
    daily_bindings = [
        {"p": {"value": str(RDF.type)}, "o": {"value": "urn:sempkm:model:basic-pkm:Note"}, "source": {"value": "user"}},
        {"p": {"value": str(DCTERMS.title)}, "o": {"value": "Daily Note — 2026-11-30"}, "source": {"value": "user"}},
        {"p": {"value": "urn:sempkm:model:basic-pkm:noteType"}, "o": {"value": "journal"}, "source": {"value": "user"}},
        {"p": {"value": str(DCTERMS.date)}, "o": {"value": "2026-11-30"}, "source": {"value": "user"}},
    ]
    daily_html = await _render_object_tab(
        object_iri=daily_iri,
        bindings=daily_bindings,
        form=_make_note_form(),
        mode="read",
    )
    assert 'data-testid="daily-note-nav"' in daily_html
    assert 'data-testid="daily-note-prev"' in daily_html
    assert 'data-testid="daily-note-next"' in daily_html


def test_workspace_js_click_to_edit_and_split_dirty_tracking():
    if not shutil.which("node"):
        pytest.skip("node not installed")

    ws_path = JS_DIR / "workspace.js"
    ws_src = ws_path.read_text(encoding="utf-8")

    # Extract markDirty/markClean to verify bodyDirty vs propsDirty isolation
    m = re.search(
        r"(function markDirty\(objectIri, part\)\s*\{.*?\n  \})\s*\n\s*(function markClean\(objectIri, part\)\s*\{.*?\n  \})",
        ws_src,
        re.S,
    )
    assert m is not None, "markDirty/markClean with split part tracking not found"

    script = f"""
const assert = require('assert');
const window = {{ SemPKM: {{ _tabMeta: {{ 'urn:note:1': {{ label: 'Note', dirty: false }} }} }} }};
{m.group(1)}
{m.group(2)}
markDirty('urn:note:1', 'body');
assert.strictEqual(window.SemPKM._tabMeta['urn:note:1'].dirty, true);
assert.strictEqual(window.SemPKM._tabMeta['urn:note:1'].bodyDirty, true);
assert.ok(!window.SemPKM._tabMeta['urn:note:1'].propsDirty);

markDirty('urn:note:1', 'props');
markClean('urn:note:1', 'body');
assert.strictEqual(window.SemPKM._tabMeta['urn:note:1'].dirty, true, 'props still dirty');
assert.strictEqual(window.SemPKM._tabMeta['urn:note:1'].bodyDirty, false);
assert.strictEqual(window.SemPKM._tabMeta['urn:note:1'].propsDirty, true);

markClean('urn:note:1', 'props');
assert.strictEqual(window.SemPKM._tabMeta['urn:note:1'].dirty, false);
console.log('SPLIT_DIRTY_OK');
"""
    res = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    assert res.stdout.strip() == "SPLIT_DIRTY_OK"

    # Also verify required SemPKM exports exist in workspace.js
    for export_name in (
        "window.SemPKM.toggleObjectMode = toggleObjectMode",
        "window.SemPKM.enterBodyEdit = enterBodyEdit",
        "window.SemPKM.exitBodyEdit = exitBodyEdit",
        "window.SemPKM.openPropertiesSheet = openPropertiesSheet",
        "window.SemPKM.closePropertiesSheet = closePropertiesSheet",
        "window.SemPKM.savePropertiesSheet = savePropertiesSheet",
    ):
        assert export_name in ws_src
