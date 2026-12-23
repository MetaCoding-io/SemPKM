"""Stage 0 backend & nginx stabilizer tests.

Covers:
1. AsyncValidationQueue clean shutdown / coalescing without task_done() ValueError (TOUR #67)
2. POST /api/commands tiered rate limiting (120/min session vs 20/min API/unauthenticated)
3. POST /api/commands @slot:<name> resolution for body.set, body.diff, object.patch, edge.create
4. EventQueryService.build_compensation() rollback for multi-command atomic batches
5. browser/objects.py HX-Trigger JSON escaping via json.dumps()
6. frontend/nginx.conf & frontend/nginx.demo.conf security headers, lazy DNS, and context SSE
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse
from httpx import ASGITransport, AsyncClient
from rdflib import Literal, URIRef
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from starlette.requests import Request

from app.auth.dependencies import get_current_user, get_current_user_or_api
from app.auth.models import User
from app.auth.rate_limit import limiter
from app.commands.router import (
    _command_rate_limit,
    _command_rate_limit_key,
    router as commands_router,
)
from app.dependencies import (
    get_event_store,
    get_label_service,
    get_shapes_service,
    get_triplestore_client,
    get_validation_queue,
    get_webhook_service,
)
from app.events.query import EventDetail, EventQueryService, EventSummary
from app.events.store import Operation
from app.validation.queue import AsyncValidationQueue
from app.validation.report import ValidationReport, ValidationReportSummary

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_user(role: str = "owner") -> User:
    return User(
        id=uuid.uuid4(),
        email="stage0-test@example.com",
        role=role,
    )


def _make_mock_report(event_iri: str, timestamp: str) -> MagicMock:
    summary = ValidationReportSummary(
        report_iri=f"urn:sempkm:report:{event_iri}",
        event_iri=event_iri,
        conforms=True,
        violation_count=0,
        warning_count=0,
        info_count=0,
        timestamp=timestamp,
    )
    report = MagicMock(spec=ValidationReport)
    report.conforms = True
    report.summary.return_value = summary
    return report


@dataclass
class _FakeEventResult:
    event_iri: str = "urn:sempkm:event:stage0-batch-1"
    timestamp: str = "2026-01-01T00:00:00+00:00"
    affected_iris: list[str] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.affected_iris is None:
            self.affected_iris = []


# ---------------------------------------------------------------------------
# 1. AsyncValidationQueue shutdown & coalescing (TOUR #67)
# ---------------------------------------------------------------------------


class TestValidationQueueShutdown:
    """Ensure AsyncValidationQueue never raises ValueError: task_done() called too many times."""

    @pytest.mark.asyncio
    async def test_stop_while_idle_does_not_raise_task_done_error(self):
        """Cancelling the worker while waiting on an empty queue must not call task_done()."""
        validation_service = AsyncMock()
        queue = AsyncValidationQueue(validation_service)

        await queue.start()
        # Give the worker task a turn to block on await self._queue.get()
        await asyncio.sleep(0)

        # Must stop cleanly without ValueError: task_done() called too many times
        await queue.stop()
        assert queue._queue._unfinished_tasks == 0
        # Calling stop() a second time is also a safe no-op
        await queue.stop()

    @pytest.mark.asyncio
    async def test_stop_mid_validation_balances_task_done(self):
        """Cancelling the worker while a job is running still calls task_done() exactly once."""
        started = asyncio.Event()
        release = asyncio.Event()

        async def slow_validate(event_iri: str, timestamp: str, **_kwargs):
            started.set()
            await release.wait()
            return _make_mock_report(event_iri, timestamp)

        validation_service = AsyncMock()
        validation_service.validate.side_effect = slow_validate

        queue = AsyncValidationQueue(validation_service)
        await queue.start()
        await queue.enqueue("urn:sempkm:event:in-flight", "2026-01-01T00:00:00Z")
        await asyncio.wait_for(started.wait(), timeout=2.0)

        await queue.stop()
        assert queue._queue._unfinished_tasks == 0

    @pytest.mark.asyncio
    async def test_coalescing_drains_queued_jobs_and_balances_task_done(self):
        """Multiple queued jobs coalesce to the latest and keep task_done() balanced."""
        validated_events: list[str] = []

        async def record_validate(event_iri: str, timestamp: str, **_kwargs):
            validated_events.append(event_iri)
            return _make_mock_report(event_iri, timestamp)

        validation_service = AsyncMock()
        validation_service.validate.side_effect = record_validate

        queue = AsyncValidationQueue(validation_service)
        # Enqueue 3 jobs before starting the worker so all 3 are queued together
        await queue.enqueue("urn:sempkm:event:1", "2026-01-01T00:00:01Z")
        await queue.enqueue("urn:sempkm:event:2", "2026-01-01T00:00:02Z")
        await queue.enqueue("urn:sempkm:event:3", "2026-01-01T00:00:03Z")

        await queue.start()
        await asyncio.wait_for(queue._queue.join(), timeout=2.0)
        await queue.stop()

        assert validated_events == ["urn:sempkm:event:3"]
        assert queue.latest_report is not None
        assert queue.latest_report.event_iri == "urn:sempkm:event:3"
        assert queue._queue._unfinished_tasks == 0

    @pytest.mark.asyncio
    async def test_worker_survives_validation_exception(self):
        """An exception in one validation run is logged and does not kill the worker."""
        calls: list[str] = []

        async def flaky_validate(event_iri: str, timestamp: str, **_kwargs):
            calls.append(event_iri)
            if event_iri.endswith(":bad"):
                raise RuntimeError("boom")
            return _make_mock_report(event_iri, timestamp)

        validation_service = AsyncMock()
        validation_service.validate.side_effect = flaky_validate

        queue = AsyncValidationQueue(validation_service)
        await queue.start()

        await queue.enqueue("urn:sempkm:event:bad", "2026-01-01T00:00:01Z")
        await asyncio.wait_for(queue._queue.join(), timeout=2.0)

        await queue.enqueue("urn:sempkm:event:good", "2026-01-01T00:00:02Z")
        await asyncio.wait_for(queue._queue.join(), timeout=2.0)

        await queue.stop()
        assert calls == ["urn:sempkm:event:bad", "urn:sempkm:event:good"]
        assert queue._queue._unfinished_tasks == 0


# ---------------------------------------------------------------------------
# 2. POST /api/commands tiered rate limits
# ---------------------------------------------------------------------------


def _build_rate_limited_commands_app(user: User) -> FastAPI:
    app = FastAPI()
    app.state.limiter = limiter
    app.add_middleware(SlowAPIMiddleware)

    def _rate_limit_handler(request, exc):
        resp = JSONResponse(
            {"error": f"Rate limit exceeded: {exc.detail}"},
            status_code=429,
        )
        resp.headers["Retry-After"] = "60"
        return resp

    app.add_exception_handler(RateLimitExceeded, _rate_limit_handler)
    app.include_router(commands_router)

    # Simulate dual-auth setting request.state.auth_method accurately
    async def _fake_dual_auth(request: Request) -> User:
        if request.cookies.get("sempkm_session"):
            request.state.auth_method = "session"
            return user
        if request.headers.get("authorization", "").lower().startswith("bearer "):
            request.state.auth_method = "bearer"
            request.state.api_token_scopes = {"*"}
            request.state.api_token_id = "test-tok"
            return user
        return user

    app.dependency_overrides[get_current_user_or_api] = _fake_dual_auth
    app.dependency_overrides[get_triplestore_client] = lambda: AsyncMock()
    mock_vq = AsyncMock()
    mock_vq.enqueue = AsyncMock()
    app.dependency_overrides[get_validation_queue] = lambda: mock_vq
    mock_wh = AsyncMock()
    mock_wh.dispatch = AsyncMock()
    app.dependency_overrides[get_webhook_service] = lambda: mock_wh
    return app


class TestCommandsRateLimits:
    """Verify tiered rate limiting on POST /api/commands."""

    @pytest.fixture(autouse=True)
    def enable_and_reset_limiter(self):
        original = limiter.enabled
        limiter.enabled = True
        limiter.reset()
        yield
        limiter.reset()
        limiter.enabled = original

    def test_rate_limit_key_and_quota_for_unauthenticated_request(self):
        """Unauthenticated requests map to the tighter api tier (20/minute)."""
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/api/commands",
            "headers": [],
            "client": ("127.0.0.1", 12345),
        }
        req = Request(scope)
        key = _command_rate_limit_key(req)
        assert key.startswith("api:")
        assert _command_rate_limit(key) == "20/minute"

    @pytest.mark.asyncio
    async def test_session_caller_allows_120_per_minute_and_limits_121st(self):
        """Authenticated browser sessions can send 120/min; the 121st returns 429."""
        app = _build_rate_limited_commands_app(_make_user())
        fake_op = Operation(
            operation_type="object.create",
            affected_iris=["urn:sempkm:obj:rl-1"],
            description="Created",
            data_triples=[],
        )

        with (
            patch("app.commands.router.dispatch", new_callable=AsyncMock, return_value=fake_op),
            patch("app.commands.router.EventStore") as MockEventStore,
        ):
            mock_store = AsyncMock()
            mock_store.commit = AsyncMock(return_value=_FakeEventResult())
            MockEventStore.return_value = mock_store

            payload = {
                "command": "object.create",
                "params": {"type": "Note", "properties": {}},
            }
            transport = ASGITransport(app=app)
            async with AsyncClient(
                transport=transport,
                base_url="http://test",
                cookies={"sempkm_session": "valid-session-token"},
            ) as client:
                for i in range(120):
                    resp = await client.post("/api/commands", json=payload)
                    assert resp.status_code == 200, f"Session req {i + 1} returned {resp.status_code}"

                resp_121 = await client.post("/api/commands", json=payload)
                assert resp_121.status_code == 429
                assert "retry-after" in resp_121.headers

    @pytest.mark.asyncio
    async def test_bearer_api_caller_limited_at_20_per_minute_and_isolated_from_session(self):
        """Bearer API callers hit 429 on request 21 without exhausting the session bucket."""
        app = _build_rate_limited_commands_app(_make_user())
        fake_op = Operation(
            operation_type="object.create",
            affected_iris=["urn:sempkm:obj:rl-2"],
            description="Created",
            data_triples=[],
        )

        with (
            patch("app.commands.router.dispatch", new_callable=AsyncMock, return_value=fake_op),
            patch("app.commands.router.EventStore") as MockEventStore,
        ):
            mock_store = AsyncMock()
            mock_store.commit = AsyncMock(return_value=_FakeEventResult())
            MockEventStore.return_value = mock_store

            payload = {
                "command": "object.create",
                "params": {"type": "Note", "properties": {}},
            }
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as api_client:
                for i in range(20):
                    resp = await api_client.post(
                        "/api/commands",
                        json=payload,
                        headers={"Authorization": "Bearer valid-api-token"},
                    )
                    assert resp.status_code == 200, f"API req {i + 1} returned {resp.status_code}"

                resp_21 = await api_client.post(
                    "/api/commands",
                    json=payload,
                    headers={"Authorization": "Bearer valid-api-token"},
                )
                assert resp_21.status_code == 429

            # Same IP with a browser session cookie must still succeed (separate bucket)
            async with AsyncClient(
                transport=transport,
                base_url="http://test",
                cookies={"sempkm_session": "valid-session-token"},
            ) as session_client:
                resp_session = await session_client.post("/api/commands", json=payload)
                assert resp_session.status_code == 200


# ---------------------------------------------------------------------------
# 3. Atomic multi-command batch @slot: resolution & build_compensation()
# ---------------------------------------------------------------------------


class TestBatchSlotResolutionAndCompensation:
    """Verify @slot:name resolution across body.set, body.diff, object.patch, edge.create."""

    @pytest.fixture(autouse=True)
    def disable_limiter(self):
        original = limiter.enabled
        limiter.enabled = False
        yield
        limiter.enabled = original

    @pytest.mark.asyncio
    async def test_atomic_batch_resolves_slots_and_builds_compensation(self):
        """Atomic batch [object.create, body.set, object.patch, edge.create] resolves @slot:new_1
        and EventQueryService.build_compensation() computes rollback deletes for every triple."""
        app = _build_rate_limited_commands_app(_make_user())
        committed_ops: list[Operation] = []

        async def capture_commit(operations, **kwargs):
            committed_ops.extend(operations)
            all_affected = [iri for op in operations for iri in op.affected_iris]
            return _FakeEventResult(
                event_iri="urn:sempkm:event:atomic-batch-1",
                timestamp="2026-01-01T12:00:00+00:00",
                affected_iris=all_affected,
            )

        target_iri = "https://example.org/data/Project/existing-project"
        batch_payload = [
            {
                "command": "object.create",
                "slot": "new_1",
                "params": {
                    "type": "urn:sempkm:model:basic-pkm:Note",
                    "slug": "atomic-note",
                    "properties": {
                        "dcterms:title": "Atomic Batch Note",
                    },
                },
            },
            {
                "command": "body.set",
                "params": {
                    "iri": "@slot:new_1",
                    "body": "# Hello from atomic batch",
                },
            },
            {
                "command": "object.patch",
                "params": {
                    "iri": "@slot:new_1",
                    "properties": {
                        "urn:sempkm:model:basic-pkm:tags": "stage0",
                    },
                },
            },
            {
                "command": "edge.create",
                "params": {
                    "source": "@slot:new_1",
                    "target": target_iri,
                    "predicate": "urn:sempkm:model:basic-pkm:relatedTo",
                },
            },
        ]

        with patch("app.commands.router.EventStore") as MockEventStore:
            mock_store = AsyncMock()
            mock_store.commit = AsyncMock(side_effect=capture_commit)
            MockEventStore.return_value = mock_store

            transport = ASGITransport(app=app)
            async with AsyncClient(
                transport=transport,
                base_url="http://test",
                cookies={"sempkm_session": "valid-session"},
            ) as client:
                resp = await client.post("/api/commands", json=batch_payload)

        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert len(data["results"]) == 4
        assert len(committed_ops) == 4

        minted_iri = data["results"][0]["iri"]
        assert minted_iri and not minted_iri.startswith("@slot:")

        # Every subsequent command referencing @slot:new_1 resolved to minted_iri
        assert data["results"][0]["command"] == "object.create"
        assert data["results"][1] == {
            "iri": minted_iri,
            "event_iri": "urn:sempkm:event:atomic-batch-1",
            "command": "body.set",
        }
        assert data["results"][2] == {
            "iri": minted_iri,
            "event_iri": "urn:sempkm:event:atomic-batch-1",
            "command": "object.patch",
        }
        assert data["results"][3]["command"] == "edge.create"
        edge_iri = data["results"][3]["iri"]

        # Verify edge.create's RDF triples actually use minted_iri as source
        edge_op = committed_ops[3]
        assert any(
            str(p) == "urn:sempkm:source" and str(o) == minted_iri
            for (_s, p, o) in edge_op.data_triples
        )
        assert any(
            str(p) == "urn:sempkm:target" and str(o) == target_iri
            for (_s, p, o) in edge_op.data_triples
        )

        # Verify EventQueryService.build_compensation() computes rollback for the batch
        combined_op_type = ",".join(sorted({op.operation_type for op in committed_ops}))
        assert combined_op_type == "body.set,edge.create,object.create,object.patch"

        combined_affected = list(dict.fromkeys(iri for op in committed_ops for iri in op.affected_iris))
        combined_data_triples = [
            (str(s), str(p), str(o))
            for op in committed_ops
            for (s, p, o) in op.data_triples
        ]

        detail = EventDetail(
            summary=EventSummary(
                event_iri="urn:sempkm:event:atomic-batch-1",
                timestamp="2026-01-01T12:00:00+00:00",
                operation_type=combined_op_type,
                affected_iris=combined_affected,
            ),
            data_triples=combined_data_triples,
            before_values={},
            new_values={},
            body_diff=None,
        )

        query_svc = EventQueryService(client=AsyncMock())
        compensation = await query_svc.build_compensation(
            "urn:sempkm:event:atomic-batch-1", detail
        )

        assert compensation is not None
        assert compensation.operation_type == "object.create.undo"
        assert compensation.materialize_inserts == []
        assert minted_iri in compensation.affected_iris
        assert edge_iri in compensation.affected_iris

        from rdflib import Variable

        delete_predicates = {
            (str(s), str(p))
            for (s, p, o) in compensation.materialize_deletes
            if isinstance(o, Variable)
        }
        # Object creation triple (rdf:type) — wildcard object delete avoids typed-literal mismatch
        assert (
            minted_iri,
            "http://www.w3.org/1999/02/22-rdf-syntax-ns#type",
        ) in delete_predicates
        # body.set triple
        assert (
            minted_iri,
            "urn:sempkm:body",
        ) in delete_predicates
        # object.patch triple
        assert (
            minted_iri,
            "urn:sempkm:model:basic-pkm:tags",
        ) in delete_predicates
        # edge.create source triple
        assert (
            edge_iri,
            "urn:sempkm:source",
        ) in delete_predicates

    @pytest.mark.asyncio
    async def test_body_diff_resolves_slot_reference(self):
        """body.diff resolves params.iri when given @slot:<name>."""
        app = _build_rate_limited_commands_app(_make_user())
        committed_ops: list[Operation] = []

        async def capture_commit(operations, **kwargs):
            committed_ops.extend(operations)
            return _FakeEventResult(
                affected_iris=[iri for op in operations for iri in op.affected_iris]
            )

        batch_payload = [
            {
                "command": "object.create",
                "slot": "draft",
                "params": {
                    "type": "urn:sempkm:model:basic-pkm:Note",
                    "slug": "diff-note",
                    "properties": {},
                },
            },
            {
                "command": "body.diff",
                "params": {
                    "iri": "@slot:draft",
                    "body": "Updated body text",
                    "diff_text": "@@ -0,0 +1 @@\n+Updated body text\n",
                },
            },
        ]

        with patch("app.commands.router.EventStore") as MockEventStore:
            mock_store = AsyncMock()
            mock_store.commit = AsyncMock(side_effect=capture_commit)
            MockEventStore.return_value = mock_store

            transport = ASGITransport(app=app)
            async with AsyncClient(
                transport=transport,
                base_url="http://test",
                cookies={"sempkm_session": "valid-session"},
            ) as client:
                resp = await client.post("/api/commands", json=batch_payload)

        assert resp.status_code == 200
        minted_iri = resp.json()["results"][0]["iri"]
        assert resp.json()["results"][1]["iri"] == minted_iri
        assert committed_ops[1].operation_type == "body.diff"
        assert committed_ops[1].affected_iris == [minted_iri]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "cmd_payload",
        [
            {"command": "body.set", "params": {"iri": "@slot:missing", "body": "x"}},
            {
                "command": "body.diff",
                "params": {"iri": "@slot:missing", "body": "x", "diff_text": "+x"},
            },
            {
                "command": "object.patch",
                "params": {"iri": "@slot:missing", "properties": {"dcterms:title": "x"}},
            },
            {
                "command": "edge.create",
                "params": {
                    "source": "@slot:missing",
                    "target": "urn:sempkm:obj:t",
                    "predicate": "urn:sempkm:relatedTo",
                },
            },
        ],
    )
    async def test_unresolved_slot_returns_400_without_committing(self, cmd_payload):
        """Unresolved @slot: references fail with 400 and never call EventStore.commit()."""
        app = _build_rate_limited_commands_app(_make_user())

        with patch("app.commands.router.EventStore") as MockEventStore:
            mock_store = AsyncMock()
            mock_store.commit = AsyncMock()
            MockEventStore.return_value = mock_store

            transport = ASGITransport(app=app)
            async with AsyncClient(
                transport=transport,
                base_url="http://test",
                cookies={"sempkm_session": "valid-session"},
            ) as client:
                resp = await client.post("/api/commands", json=[cmd_payload])

        assert resp.status_code == 400
        assert "Unresolved slot reference: @slot:missing" in resp.json()["error"]
        mock_store.commit.assert_not_called()


# ---------------------------------------------------------------------------
# 4. browser/objects.py HX-Trigger JSON escaping
# ---------------------------------------------------------------------------


class TestBrowserObjectsHxTrigger:
    """Verify POST /browser/objects encodes HX-Trigger with json.dumps()."""

    @pytest.mark.asyncio
    async def test_create_object_hx_trigger_handles_quotes_backslashes_newlines_unicode(self):
        """Labels with quotes, backslashes, newlines, and unicode produce valid HX-Trigger JSON."""
        from app.browser.objects import objects_router

        app = FastAPI()
        mock_templates = MagicMock()
        mock_templates.TemplateResponse.side_effect = (
            lambda req, tmpl, ctx: HTMLResponse("<div>ok</div>")
        )
        app.state.templates = mock_templates
        app.include_router(objects_router, prefix="/browser")

        user = _make_user("owner")
        tricky_label = 'Project "Alpha" \\ \'Beta\' — café\nLine 2'
        created_iri = "https://example.org/data/Note/test-special-chars"

        fake_op = Operation(
            operation_type="object.create",
            affected_iris=[created_iri],
            description="Created Note",
            data_triples=[],
        )
        fake_event_result = _FakeEventResult(
            event_iri="urn:sempkm:event:create-special-1",
            timestamp="2026-01-01T00:00:00Z",
            affected_iris=[created_iri],
        )

        mock_event_store = AsyncMock()
        mock_event_store.commit = AsyncMock(return_value=fake_event_result)

        mock_label_service = AsyncMock()
        mock_label_service.invalidate = MagicMock()
        mock_label_service.resolve_batch = AsyncMock(return_value={created_iri: tricky_label})

        mock_shapes_service = AsyncMock()
        mock_form = MagicMock()
        mock_form.properties = []
        mock_shapes_service.get_form_for_type = AsyncMock(return_value=mock_form)

        mock_vq = AsyncMock()
        mock_vq.enqueue = AsyncMock()

        app.dependency_overrides[get_current_user] = lambda: user
        app.dependency_overrides[get_event_store] = lambda: mock_event_store
        app.dependency_overrides[get_label_service] = lambda: mock_label_service
        app.dependency_overrides[get_shapes_service] = lambda: mock_shapes_service
        app.dependency_overrides[get_triplestore_client] = lambda: AsyncMock()
        app.dependency_overrides[get_validation_queue] = lambda: mock_vq

        with patch(
            "app.commands.handlers.object_create.handle_object_create",
            new_callable=AsyncMock,
            return_value=fake_op,
        ):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                resp = await client.post(
                    "/browser/objects",
                    data={
                        "type_iri": "urn:sempkm:model:basic-pkm:Note",
                        "http://purl.org/dc/terms/title": tricky_label,
                    },
                )

        assert resp.status_code == 200
        raw_header = resp.headers["HX-Trigger"]
        # Must be strictly valid JSON and ASCII-safe for HTTP headers
        raw_header.encode("latin-1")
        parsed = json.loads(raw_header)
        assert parsed == {
            "objectCreated": {
                "iri": created_iri,
                "label": tricky_label,
            }
        }


# ---------------------------------------------------------------------------
# 5. Nginx configuration checks
# ---------------------------------------------------------------------------


def _extract_location_block(conf_text: str, location_header: str) -> str:
    """Extract the body of a specific nginx location block."""
    pattern = re.compile(
        rf"location\s+{re.escape(location_header)}\s*\{{(.*?)\n\s*\}}",
        re.DOTALL,
    )
    match = pattern.search(conf_text)
    assert match is not None, f"Missing nginx block: location {location_header}"
    return match.group(1)


class TestNginxConfigs:
    """Verify Stage 0 nginx security headers, lazy DNS, and SSE streaming rules."""

    def test_nginx_conf_lazy_dns_browser_framing_and_context_stream(self):
        conf = (REPO_ROOT / "frontend" / "nginx.conf").read_text(encoding="utf-8")

        # Lazy Docker DNS resolution preserved
        assert "resolver 127.0.0.11" in conf
        assert 'set $sempkm_api "api:8000";' in conf

        # Server-level default still DENY / frame-ancestors 'none'
        assert 'add_header X-Frame-Options "DENY" always;' in conf
        assert "frame-ancestors 'none'" in conf

        # /browser/ allows SAMEORIGIN and carries over security headers
        # (per-request nonce CSP with frame-ancestors 'self' is emitted by FastAPI CSPMiddleware)
        browser_block = _extract_location_block(conf, "/browser/")
        assert "proxy_pass http://$sempkm_api$request_uri;" in browser_block
        assert 'add_header X-Frame-Options "SAMEORIGIN" always;' in browser_block
        assert "Content-Security-Policy" not in browser_block
        from app.middleware.csp import build_csp_header
        assert "frame-ancestors 'self'" in build_csp_header("test-nonce", allow_same_origin_framing=True)
        assert 'add_header X-Content-Type-Options "nosniff" always;' in browser_block
        assert 'add_header Referrer-Policy "strict-origin-when-cross-origin" always;' in browser_block
        assert 'add_header Permissions-Policy' in browser_block

        # Unbuffered SSE for /api/context/stream
        context_sse_block = _extract_location_block(conf, "= /api/context/stream")
        assert "proxy_pass http://$sempkm_api$request_uri;" in context_sse_block
        assert "proxy_buffering off;" in context_sse_block
        assert "proxy_cache off;" in context_sse_block
        assert "proxy_read_timeout 86400s;" in context_sse_block

    def test_nginx_demo_conf_allows_sameorigin_for_browser_routes(self):
        conf = (REPO_ROOT / "frontend" / "nginx.demo.conf").read_text(encoding="utf-8")

        # Server-level default still DENY / frame-ancestors 'none'
        assert 'add_header X-Frame-Options "DENY" always;' in conf
        assert "frame-ancestors 'none'" in conf

        # /browser/ allows SAMEORIGIN and carries over security headers
        # (per-request nonce CSP with frame-ancestors 'self' is emitted by FastAPI CSPMiddleware)
        browser_block = _extract_location_block(conf, "/browser/")
        assert 'add_header X-Frame-Options "SAMEORIGIN" always;' in browser_block
        assert "Content-Security-Policy" not in browser_block
        from app.middleware.csp import build_csp_header
        assert "frame-ancestors 'self'" in build_csp_header("test-nonce", allow_same_origin_framing=True)
        assert 'add_header X-Content-Type-Options "nosniff" always;' in browser_block
        assert 'add_header Referrer-Policy "strict-origin-when-cross-origin" always;' in browser_block
        assert 'add_header Permissions-Policy' in browser_block
