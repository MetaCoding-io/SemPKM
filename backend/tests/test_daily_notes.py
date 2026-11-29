"""Unit tests for Daily Notes backend API, helpers, templates, and JS module."""

from __future__ import annotations

import json
import subprocess
import uuid
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import jinja2
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from jinja2_fragments.fastapi import Jinja2Blocks
from rdflib import Literal, URIRef
from rdflib.namespace import DCTERMS, RDF, XSD

from app.auth.dependencies import get_current_user, require_role
from app.auth.models import User
from app.browser._helpers import get_icon_service
from app.browser.daily_notes import (
    BPKM_BODY_PRED,
    BPKM_NOTE_TYPE,
    BPKM_NOTE_TYPE_PRED,
    DAILY_NOTE_TYPE_VALUE,
    DCTERMS_DATE,
    _build_daily_note_lookup_sparql,
    adjacent_date,
    daily_notes_router,
    extract_daily_note_date,
    format_daily_note_body,
    format_daily_note_title,
    parse_daily_date,
)
from app.browser.objects import objects_router
from app.dependencies import (
    get_event_store,
    get_label_service,
    get_shapes_service,
    get_triplestore_client,
    get_validation_queue,
)
from app.services.icons import IconService

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"
JS_DIR = REPO_ROOT / "frontend" / "static" / "js"


def _make_user(role: str = "owner") -> User:
    return User(
        id=uuid.uuid4(),
        email="daily-test@example.com",
        role=role,
    )


def _make_templates() -> Jinja2Blocks:
    templates = Jinja2Blocks(directory=TEMPLATES_DIR)
    templates.env.filters["asset_url"] = lambda name: f"/static/{name}"
    return templates


class FakeTriplestoreClient:
    """In-memory mock TriplestoreClient capturing SPARQL queries and EventStore inserts."""

    def __init__(self, initial_bindings: list[dict] | None = None) -> None:
        self.queries: list[str] = []
        self.updates: list[str] = []
        self.transactions: list[list[tuple]] = []
        self.bindings = list(initial_bindings or [])

    async def query(self, sparql: str) -> dict:
        self.queries.append(sparql)
        if sparql.lstrip().upper().startswith("ASK"):
            return {"boolean": False}
        return {"results": {"bindings": self.bindings}}

    async def update(self, sparql: str) -> None:
        self.updates.append(sparql)

    async def begin_transaction(self) -> str:
        return "tx://mock-1"

    async def commit_transaction(self, tx_url: str) -> None:
        return None

    async def rollback_transaction(self, tx_url: str) -> None:
        return None

    async def transaction_update(self, tx_url: str, sparql: str) -> None:
        self.updates.append(sparql)


def _build_test_app(
    *,
    user: User | None = None,
    client: FakeTriplestoreClient | None = None,
    label_service=None,
    validation_queue=None,
    shapes_service=None,
) -> FastAPI:
    app = FastAPI()
    app.state.templates = _make_templates()
    app.include_router(daily_notes_router, prefix="/browser")
    app.include_router(objects_router, prefix="/browser")

    if user is not None:
        app.dependency_overrides[get_current_user] = lambda: user
        if user.role in ("owner", "member"):
            app.dependency_overrides[require_role("owner", "member")] = lambda: user

    if client is not None:
        app.state.triplestore_client = client
        app.dependency_overrides[get_triplestore_client] = lambda: client

    if label_service is None:
        label_service = MagicMock()
        label_service.invalidate = MagicMock()
        label_service.resolve_batch = AsyncMock(return_value={})
    app.dependency_overrides[get_label_service] = lambda: label_service

    if validation_queue is None:
        validation_queue = MagicMock()
        validation_queue.enqueue = AsyncMock()
    app.dependency_overrides[get_validation_queue] = lambda: validation_queue

    if shapes_service is None:
        shapes_service = MagicMock()
        shapes_service.get_form_for_type = AsyncMock(return_value=None)
    app.dependency_overrides[get_shapes_service] = lambda: shapes_service

    app.dependency_overrides[get_icon_service] = lambda: IconService(
        models_dir=str(REPO_ROOT / "models")
    )
    return app


# ---------------------------------------------------------------------------
# 1. Pure helpers
# ---------------------------------------------------------------------------


def test_parse_daily_date_valid_and_default():
    assert parse_daily_date("2026-11-29") == date(2026, 11, 29)
    assert parse_daily_date(" 2024-02-29 ") == date(2024, 2, 29)
    default_d = parse_daily_date(None)
    assert isinstance(default_d, date)


@pytest.mark.parametrize(
    "bad_date",
    [
        "",
        "   ",
        "2026/11/29",
        "2026-13-01",
        "2026-02-30",
        "2025-02-29",
        "not-a-date",
        "2026-11-29T10:00:00",
    ],
)
def test_parse_daily_date_rejects_invalid(bad_date: str):
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc_info:
        parse_daily_date(bad_date)
    assert exc_info.value.status_code == 400


def test_adjacent_date_boundaries():
    assert adjacent_date(date(2026, 12, 1), "prev") == date(2026, 11, 30)
    assert adjacent_date(date(2026, 11, 30), "next") == date(2026, 12, 1)
    assert adjacent_date(date(2026, 1, 1), "prev") == date(2025, 12, 31)
    assert adjacent_date(date(2024, 3, 1), "prev") == date(2024, 2, 29)


def test_adjacent_date_overflow_raises_http_400():
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc_min:
        adjacent_date(date.min, "prev")
    assert exc_min.value.status_code == 400
    assert "calendar range" in exc_min.value.detail

    with pytest.raises(HTTPException) as exc_max:
        adjacent_date(date.max, "next")
    assert exc_max.value.status_code == 400
    assert "calendar range" in exc_max.value.detail


def test_adjacent_date_invalid_direction():
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc_info:
        adjacent_date(date(2026, 11, 29), "sideways")
    assert exc_info.value.status_code == 400


def test_format_helpers_and_extract_daily_note_date():
    d = date(2026, 11, 29)
    assert format_daily_note_title(d) == "Daily Note — 2026-11-29"
    assert "November 29, 2026" in format_daily_note_body(d)

    # Positive match for journal Note with dcterms:date
    assert (
        extract_daily_note_date(
            [BPKM_NOTE_TYPE],
            {BPKM_NOTE_TYPE_PRED: ["journal"], DCTERMS_DATE: ["2026-11-29"]},
        )
        == "2026-11-29"
    )
    # Non-journal note should return None
    assert (
        extract_daily_note_date(
            [BPKM_NOTE_TYPE],
            {BPKM_NOTE_TYPE_PRED: ["observation"], DCTERMS_DATE: ["2026-11-29"]},
        )
        is None
    )
    # Journal note without dcterms:date returns None
    assert (
        extract_daily_note_date(
            [BPKM_NOTE_TYPE],
            {BPKM_NOTE_TYPE_PRED: ["journal"]},
        )
        is None
    )


def test_lookup_sparql_targets_current_graph_and_journal():
    q = _build_daily_note_lookup_sparql("2026-11-29")
    assert "GRAPH <urn:sempkm:current>" in q
    assert BPKM_NOTE_TYPE in q
    assert BPKM_NOTE_TYPE_PRED in q
    assert '"journal"' in q
    assert DCTERMS_DATE in q
    assert '"2026-11-29"' in q


# ---------------------------------------------------------------------------
# 2. Route registration & auth
# ---------------------------------------------------------------------------


def test_daily_notes_routes_registered_on_main_app():
    from app.main import app as main_app

    paths = {route.path for route in main_app.routes}
    assert "/browser/daily-notes/today" in paths
    assert "/browser/daily-notes/open" in paths
    assert "/browser/daily-notes/navigate" in paths
    assert "/browser/daily-notes/lookup" in paths


@pytest.mark.asyncio
async def test_daily_notes_requires_auth_and_writer_role():
    from app.main import app as main_app

    async with AsyncClient(
        transport=ASGITransport(app=main_app), base_url="http://test"
    ) as ac:
        resp = await ac.post("/browser/daily-notes/today")
        assert resp.status_code in (302, 401, 403)

    guest_app = _build_test_app(
        user=_make_user(role="guest"),
        client=FakeTriplestoreClient(),
    )
    async with AsyncClient(
        transport=ASGITransport(app=guest_app), base_url="http://test"
    ) as gac:
        resp_guest = await gac.post("/browser/daily-notes/today")
        assert resp_guest.status_code == 403


@pytest.mark.asyncio
async def test_object_tab_renders_daily_nav_only_for_daily_notes():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from app.db.base import Base
    from app.db.session import get_db_session

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    daily_iri = "https://example.org/data/Note/daily-2026-11-29"
    regular_iri = "https://example.org/data/Note/regular-note"

    class TabClient(FakeTriplestoreClient):
        def __init__(self, target_bindings: list[dict]):
            super().__init__(initial_bindings=target_bindings)

        async def query(self, sparql: str) -> dict:
            return {"results": {"bindings": self.bindings}}

    daily_bindings = [
        {"p": {"value": str(RDF.type)}, "o": {"value": BPKM_NOTE_TYPE}, "source": {"value": "user"}},
        {"p": {"value": str(DCTERMS.title)}, "o": {"value": "Daily Note — 2026-11-29"}, "source": {"value": "user"}},
        {"p": {"value": BPKM_NOTE_TYPE_PRED}, "o": {"value": "journal"}, "source": {"value": "user"}},
        {"p": {"value": DCTERMS_DATE}, "o": {"value": "2026-11-29"}, "source": {"value": "user"}},
    ]
    regular_bindings = [
        {"p": {"value": str(RDF.type)}, "o": {"value": BPKM_NOTE_TYPE}, "source": {"value": "user"}},
        {"p": {"value": str(DCTERMS.title)}, "o": {"value": "Regular Note"}, "source": {"value": "user"}},
        {"p": {"value": BPKM_NOTE_TYPE_PRED}, "o": {"value": "observation"}, "source": {"value": "user"}},
    ]

    ls = MagicMock()
    ls.resolve_batch = AsyncMock(
        return_value={
            daily_iri: "Daily Note — 2026-11-29",
            regular_iri: "Regular Note",
            BPKM_NOTE_TYPE: "Note",
        }
    )

    async def _override_db():
        async with factory() as sess:
            yield sess

    app_daily = _build_test_app(
        user=_make_user(), client=TabClient(daily_bindings), label_service=ls
    )
    app_daily.dependency_overrides[get_db_session] = _override_db
    async with AsyncClient(transport=ASGITransport(app=app_daily), base_url="http://test") as ac:
        r_daily = await ac.get(f"/browser/object/{daily_iri}")
    assert r_daily.status_code == 200
    assert 'data-testid="daily-note-nav"' in r_daily.text
    assert 'data-action="daily-note-prev"' in r_daily.text
    assert 'data-action="daily-note-next"' in r_daily.text
    assert "2026-11-29" in r_daily.text

    app_regular = _build_test_app(
        user=_make_user(), client=TabClient(regular_bindings), label_service=ls
    )
    app_regular.dependency_overrides[get_db_session] = _override_db
    async with AsyncClient(transport=ASGITransport(app=app_regular), base_url="http://test") as ac:
        r_regular = await ac.get(f"/browser/object/{regular_iri}")
    assert r_regular.status_code == 200
    assert 'data-testid="daily-note-nav"' not in r_regular.text
    await engine.dispose()


@pytest.mark.asyncio
async def test_object_tab_renders_cleanly_at_date_min_and_date_max():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from app.db.base import Base
    from app.db.session import get_db_session

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    min_iri = "https://example.org/data/Note/daily-0001-01-01"
    max_iri = "https://example.org/data/Note/daily-9999-12-31"

    class TabClient(FakeTriplestoreClient):
        def __init__(self, target_bindings: list[dict]):
            super().__init__(initial_bindings=target_bindings)

        async def query(self, sparql: str) -> dict:
            return {"results": {"bindings": self.bindings}}

    def _bindings_for(date_iso: str) -> list[dict]:
        return [
            {"p": {"value": str(RDF.type)}, "o": {"value": BPKM_NOTE_TYPE}, "source": {"value": "user"}},
            {"p": {"value": str(DCTERMS.title)}, "o": {"value": f"Daily Note — {date_iso}"}, "source": {"value": "user"}},
            {"p": {"value": BPKM_NOTE_TYPE_PRED}, "o": {"value": "journal"}, "source": {"value": "user"}},
            {"p": {"value": DCTERMS_DATE}, "o": {"value": date_iso}, "source": {"value": "user"}},
        ]

    ls = MagicMock()
    ls.resolve_batch = AsyncMock(
        return_value={
            min_iri: "Daily Note — 0001-01-01",
            max_iri: "Daily Note — 9999-12-31",
            BPKM_NOTE_TYPE: "Note",
        }
    )

    async def _override_db():
        async with factory() as sess:
            yield sess

    app_min = _build_test_app(
        user=_make_user(), client=TabClient(_bindings_for("0001-01-01")), label_service=ls
    )
    app_min.dependency_overrides[get_db_session] = _override_db
    async with AsyncClient(transport=ASGITransport(app=app_min), base_url="http://test") as ac:
        r_min = await ac.get(f"/browser/object/{min_iri}")
    assert r_min.status_code == 200
    assert 'data-testid="daily-note-nav"' in r_min.text
    assert 'data-action="daily-note-prev"' not in r_min.text
    assert 'data-action="daily-note-next"' in r_min.text
    assert "Next day (0001-01-02)" in r_min.text
    assert 'aria-disabled="true"' in r_min.text

    app_max = _build_test_app(
        user=_make_user(), client=TabClient(_bindings_for("9999-12-31")), label_service=ls
    )
    app_max.dependency_overrides[get_db_session] = _override_db
    async with AsyncClient(transport=ASGITransport(app=app_max), base_url="http://test") as ac:
        r_max = await ac.get(f"/browser/object/{max_iri}")
    assert r_max.status_code == 200
    assert 'data-testid="daily-note-nav"' in r_max.text
    assert 'data-action="daily-note-prev"' in r_max.text
    assert "Previous day (9999-12-30)" in r_max.text
    assert 'data-action="daily-note-next"' not in r_max.text
    assert 'aria-disabled="true"' in r_max.text
    await engine.dispose()


# ---------------------------------------------------------------------------
# 3. Idempotent lookup & creation with clean RDF metadata
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_open_daily_note_returns_existing_without_duplicate(monkeypatch):
    existing_iri = "https://example.org/data/Note/daily-2026-11-29"
    client = FakeTriplestoreClient(
        initial_bindings=[
            {
                "iri": {"value": existing_iri},
                "title": {"value": "Daily Note — 2026-11-29"},
            }
        ]
    )
    commit_mock = AsyncMock()
    monkeypatch.setattr("app.browser.daily_notes.EventStore.commit", commit_mock)

    vq = MagicMock()
    vq.enqueue = AsyncMock()
    app = _build_test_app(user=_make_user(), client=client, validation_queue=vq)

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as ac:
        r1 = await ac.post("/browser/daily-notes/open?date=2026-11-29")
        r2 = await ac.post("/browser/daily-notes/today?date=2026-11-29")

    assert r1.status_code == 200
    assert r2.status_code == 200
    d1 = r1.json()
    d2 = r2.json()
    assert d1["iri"] == existing_iri
    assert d1["created"] is False
    assert d1["date"] == "2026-11-29"
    assert d1["noteType"] == DAILY_NOTE_TYPE_VALUE
    assert d2["iri"] == existing_iri
    assert d2["created"] is False
    commit_mock.assert_not_awaited()
    vq.enqueue.assert_not_awaited()


@pytest.mark.asyncio
async def test_open_daily_note_creates_with_clean_rdf_metadata(monkeypatch):
    client = FakeTriplestoreClient(initial_bindings=[])
    captured_ops: list = []

    class FakeEventResult:
        event_iri = URIRef("urn:sempkm:event:test-daily-1")
        timestamp = "2026-11-29T21:30:00+00:00"
        affected_iris = ["https://example.org/data/Note/daily-2026-11-29"]

    async def fake_commit(self, operations, performed_by=None, performed_by_role=None, **kwargs):
        captured_ops.extend(operations)
        return FakeEventResult()

    monkeypatch.setattr("app.browser.daily_notes.EventStore.commit", fake_commit)

    vq = MagicMock()
    vq.enqueue = AsyncMock()
    ls = MagicMock()
    ls.invalidate = MagicMock()
    app = _build_test_app(
        user=_make_user(),
        client=client,
        validation_queue=vq,
        label_service=ls,
    )

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as ac:
        resp = await ac.post("/browser/daily-notes/open?date=2026-11-29")

    assert resp.status_code == 200
    body = resp.json()
    assert body["created"] is True
    assert body["date"] == "2026-11-29"
    assert body["title"] == "Daily Note — 2026-11-29"
    assert body["noteType"] == "journal"
    assert body["iri"].endswith("/Note/daily-2026-11-29")

    # Verify genuine Command API operations were committed
    assert len(captured_ops) == 2
    create_op, body_op = captured_ops
    assert create_op.operation_type == "object.create"
    assert body_op.operation_type == "body.set"

    triples = create_op.data_triples
    subj = URIRef(body["iri"])
    assert (subj, RDF.type, URIRef(BPKM_NOTE_TYPE)) in triples
    assert (subj, URIRef(BPKM_NOTE_TYPE_PRED), Literal("journal")) in triples
    assert (subj, DCTERMS.title, Literal("Daily Note — 2026-11-29")) in triples
    # Clean xsd:date literal (no concatenated title or malformed xsd:dateTime)
    assert (subj, DCTERMS.date, Literal("2026-11-29", datatype=XSD.date)) in triples
    # Valid xsd:dateTime auto-injected for dcterms:created and dcterms:modified
    created_vals = [o for (s, p, o) in triples if p == DCTERMS.created]
    assert len(created_vals) == 1
    assert created_vals[0].datatype == XSD.dateTime

    # Body set targets bpkm:body
    assert body_op.data_triples[0][1] == URIRef(BPKM_BODY_PRED)
    assert "November 29, 2026" in str(body_op.data_triples[0][2])

    vq.enqueue.assert_awaited_once()
    ls.invalidate.assert_called_once()


# ---------------------------------------------------------------------------
# 4. Prev/Next navigation & read-only lookup
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_navigate_daily_note_prev_and_next(monkeypatch):
    client = FakeTriplestoreClient(initial_bindings=[])

    class FakeEventResult:
        event_iri = URIRef("urn:sempkm:event:nav-1")
        timestamp = "2026-11-29T21:30:00+00:00"
        affected_iris = []

    async def fake_commit(self, operations, **kwargs):
        return FakeEventResult()

    monkeypatch.setattr("app.browser.daily_notes.EventStore.commit", fake_commit)
    app = _build_test_app(user=_make_user(), client=client)

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as ac:
        prev_resp = await ac.post(
            "/browser/daily-notes/navigate?date=2026-12-01&direction=prev"
        )
        next_resp = await ac.post(
            "/browser/daily-notes/navigate?date=2026-11-30&direction=next"
        )

    assert prev_resp.status_code == 200
    assert prev_resp.json()["date"] == "2026-11-30"
    assert prev_resp.json()["direction"] == "prev"
    assert prev_resp.json()["fromDate"] == "2026-12-01"

    assert next_resp.status_code == 200
    assert next_resp.json()["date"] == "2026-12-01"
    assert next_resp.json()["direction"] == "next"
    assert next_resp.json()["fromDate"] == "2026-11-30"


@pytest.mark.asyncio
async def test_navigate_daily_note_extreme_dates_return_400():
    client = FakeTriplestoreClient(initial_bindings=[])
    app = _build_test_app(user=_make_user(), client=client)

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as ac:
        r_min_prev = await ac.post(
            "/browser/daily-notes/navigate?date=0001-01-01&direction=prev"
        )
        r_max_next = await ac.post(
            "/browser/daily-notes/navigate?date=9999-12-31&direction=next"
        )

    assert r_min_prev.status_code == 400
    assert r_min_prev.json()["detail"] == "Date out of supported calendar range"
    assert r_max_next.status_code == 400
    assert r_max_next.json()["detail"] == "Date out of supported calendar range"


@pytest.mark.asyncio
async def test_explicit_empty_date_returns_400_while_today_omitted_returns_200(monkeypatch):
    client = FakeTriplestoreClient(initial_bindings=[])

    class FakeEventResult:
        event_iri = URIRef("urn:sempkm:event:today-default-1")
        timestamp = "2026-11-29T21:30:00+00:00"
        affected_iris = []

    async def fake_commit(self, operations, **kwargs):
        return FakeEventResult()

    monkeypatch.setattr("app.browser.daily_notes.EventStore.commit", fake_commit)
    app = _build_test_app(user=_make_user(), client=client)

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as ac:
        r_lookup_empty = await ac.get("/browser/daily-notes/lookup?date=")
        r_lookup_ws = await ac.get("/browser/daily-notes/lookup?date=%20%20%20")
        r_open_empty = await ac.post("/browser/daily-notes/open?date=")
        r_open_json_empty = await ac.post("/browser/daily-notes/open", json={"date": ""})
        r_today_empty = await ac.post("/browser/daily-notes/today?date=")
        r_today_omitted = await ac.post("/browser/daily-notes/today")

    for resp in (r_lookup_empty, r_lookup_ws, r_open_empty, r_open_json_empty, r_today_empty):
        assert resp.status_code == 400
        assert resp.json()["detail"] == "Invalid date format; expected YYYY-MM-DD"

    assert r_today_omitted.status_code == 200
    assert r_today_omitted.json()["noteType"] == DAILY_NOTE_TYPE_VALUE
    assert r_today_omitted.json()["created"] is True


@pytest.mark.asyncio
async def test_lookup_daily_note_found_and_not_found():
    empty_client = FakeTriplestoreClient(initial_bindings=[])
    app_empty = _build_test_app(user=_make_user(), client=empty_client)
    async with AsyncClient(
        transport=ASGITransport(app=app_empty), base_url="http://test"
    ) as ac:
        r = await ac.get("/browser/daily-notes/lookup?date=2026-11-29")
    assert r.status_code == 200
    assert r.json() == {
        "found": False,
        "iri": None,
        "date": "2026-11-29",
        "title": None,
    }

    found_client = FakeTriplestoreClient(
        initial_bindings=[
            {
                "iri": {"value": "https://example.org/data/Note/daily-2026-11-29"},
                "title": {"value": "Daily Note — 2026-11-29"},
            }
        ]
    )
    app_found = _build_test_app(user=_make_user(), client=found_client)
    async with AsyncClient(
        transport=ASGITransport(app=app_found), base_url="http://test"
    ) as ac:
        r2 = await ac.get("/browser/daily-notes/lookup?date=2026-11-29")
    assert r2.status_code == 200
    assert r2.json()["found"] is True
    assert r2.json()["iri"] == "https://example.org/data/Note/daily-2026-11-29"


# ---------------------------------------------------------------------------
# 5. Template wiring & JS syntax verification
# ---------------------------------------------------------------------------


def test_templates_render_daily_note_controls_and_script():
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(TEMPLATES_DIR))
    env.filters["asset_url"] = lambda name: f"/static/{name}"

    for rel in (
        "browser/workspace.html",
        "browser/workspace_home.html",
        "browser/object_tab.html",
    ):
        src = (TEMPLATES_DIR / rel).read_text(encoding="utf-8")
        env.parse(src)

    ws_html = (TEMPLATES_DIR / "browser" / "workspace.html").read_text(encoding="utf-8")
    assert "daily-notes.js" in ws_html
    assert 'data-action="open-daily-note"' in ws_html

    wh_html = (TEMPLATES_DIR / "browser" / "workspace_home.html").read_text(encoding="utf-8")
    assert 'data-wh-action="open-daily-note"' in wh_html
    assert "Alt+D" in wh_html

    tab_html = (TEMPLATES_DIR / "browser" / "object_tab.html").read_text(encoding="utf-8")
    assert 'data-action="daily-note-prev"' in tab_html
    assert 'data-action="daily-note-next"' in tab_html


def test_daily_notes_js_node_syntax_and_helpers():
    js_path = JS_DIR / "daily-notes.js"
    assert js_path.is_file()
    script = f"""
const fs = require('fs');
const vm = require('vm');
const listeners = {{}};
const sandbox = {{
  window: {{ SemPKM: {{}} }},
  document: {{
    addEventListener: (ev, fn) => {{ listeners[ev] = fn; }},
    querySelector: () => null
  }},
  fetch: async () => ({{ ok: true, json: async () => ({{ iri: 'urn:test', date: '2026-11-29' }}) }}),
  customElements: undefined,
  console
}};
sandbox.window.window = sandbox.window;
vm.runInNewContext(fs.readFileSync({json.dumps(str(js_path))}, 'utf8'), sandbox);
const api = sandbox.window.SemPKM;
if (typeof api.openTodayDailyNote !== 'function') throw new Error('missing openTodayDailyNote');
if (typeof api.navigateDailyNote !== 'function') throw new Error('missing navigateDailyNote');
if (api.shiftIsoDate('2026-12-01', 'prev') !== '2026-11-30') throw new Error('prev shift failed');
if (api.shiftIsoDate('2026-11-30', 'next') !== '2026-12-01') throw new Error('next shift failed');
if (api.shiftIsoDate('0099-01-01', 'next') !== '0099-01-02') throw new Error('4-digit year < 100 failed');
if (api.shiftIsoDate('0001-01-02', 'prev') !== '0001-01-01') throw new Error('0001-01-02 prev failed');
const todayIso = api.formatLocalIsoDate();
if (api.shiftIsoDate('2026-02-30', 'next') !== todayIso) throw new Error('invalid calendar date should not roll over');
if (api.shiftIsoDate('2025-02-29', 'next') !== todayIso) throw new Error('invalid non-leap date should not roll over');
if (api.shiftIsoDate('0001-01-01', 'prev') !== todayIso) throw new Error('0001-01-01 prev should not roll below 0001');
if (api.shiftIsoDate('9999-12-31', 'next') !== todayIso) throw new Error('9999-12-31 next should not roll above 9999');
if (typeof listeners.keydown !== 'function') throw new Error('missing keydown listener');
let prevented = 0;
const makeEvt = (target) => ({{
  altKey: true, ctrlKey: false, metaKey: false, shiftKey: false,
  key: 'd', code: 'KeyD', target,
  preventDefault: () => {{ prevented += 1; }},
}});
// <svg> descendant inside [contenteditable] where isContentEditable is undefined must be skipped
listeners.keydown(makeEvt({{
  tagName: 'svg',
  isContentEditable: undefined,
  closest: (sel) => (sel === '[contenteditable]' ? {{ getAttribute: () => 'true' }} : null),
}}));
if (prevented !== 0) throw new Error('svg inside contenteditable should be skipped');
// <svg> inside [contenteditable="false"] should trigger Alt+D
listeners.keydown(makeEvt({{
  tagName: 'svg',
  isContentEditable: undefined,
  closest: (sel) => (sel === '[contenteditable]' ? {{ getAttribute: () => 'false' }} : null),
}}));
if (prevented !== 1) throw new Error('svg inside contenteditable=false should trigger shortcut');
console.log('OK');
"""
    res = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    assert res.stdout.strip() == "OK"
