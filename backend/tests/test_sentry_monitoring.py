"""Tests for the optional Sentry-protocol error reporting integration.

Covers DSN parsing, event/breadcrumb scrubbing, the public config endpoint,
the same-origin envelope tunnel, and the replay-only CSP relaxation.
"""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import settings
from app.middleware.csp import build_csp_header
from app.monitoring import router as monitoring_router
from app.monitoring.sentry import (
    envelope_url,
    replay_enabled,
    scrub_breadcrumb,
    scrub_event,
    strip_query,
)

DSN = "https://publickey@errors.example.com/42"


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(monitoring_router.router)
    return TestClient(app)


@pytest.fixture
def sentry_on(monkeypatch):
    monkeypatch.setattr(settings, "sentry_dsn", DSN)
    monkeypatch.setattr(settings, "sentry_environment", "staging")
    monkeypatch.setattr(
        monitoring_router, "asset_url", lambda name: f"/assets/{name[:-3]}-abc123.min.js"
    )


# ---------------------------------------------------------------------------
# DSN parsing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("dsn", "expected"),
    [
        (DSN, "https://errors.example.com/api/42/envelope/"),
        ("https://key@o1.ingest.sentry.io/123", "https://o1.ingest.sentry.io/api/123/envelope/"),
        ("http://key@glitchtip:8000/7", "http://glitchtip:8000/api/7/envelope/"),
        ("https://key@host.example/prefix/9", "https://host.example/prefix/api/9/envelope/"),
        ("https://errors.example.com/42", None),  # no public key
        ("https://key@errors.example.com", None),  # no project id
        ("ftp://key@errors.example.com/1", None),
        ("not a dsn", None),
        ("", None),
    ],
)
def test_envelope_url(dsn, expected):
    assert envelope_url(dsn) == expected


def test_strip_query():
    assert strip_query("https://x.test/object/1?q=secret#frag") == "https://x.test/object/1"
    assert strip_query("/browser/search?q=my+private+note") == "/browser/search"


# ---------------------------------------------------------------------------
# Scrubbing
# ---------------------------------------------------------------------------


def test_scrub_event_removes_content_bearing_request_data():
    event = {
        "request": {
            "url": "https://kb.example.com/browser/search?q=private",
            "query_string": "q=private",
            "cookies": {"sempkm_session": "abc"},
            "data": {"title": "My private note"},
            "env": {"REMOTE_ADDR": "203.0.113.9"},
            "headers": {
                "Cookie": "sempkm_session=abc",
                "Authorization": "Bearer t",
                "Referer": "https://kb.example.com/?q=private",
                "User-Agent": "pytest",
                "Host": "kb.example.com",
            },
        },
        "user": {"ip_address": "203.0.113.9"},
        "exception": {"values": [{"type": "ValueError", "value": "boom"}]},
    }
    scrubbed = scrub_event(event, {})
    assert scrubbed["request"] == {
        "url": "https://kb.example.com/browser/search",
        "headers": {"User-Agent": "pytest", "Host": "kb.example.com"},
    }
    assert "user" not in scrubbed
    assert "private" not in json.dumps(scrubbed)
    # The error itself is untouched
    assert scrubbed["exception"]["values"][0]["type"] == "ValueError"


def test_scrub_breadcrumb_strips_query_from_outgoing_requests():
    crumb = {
        "type": "http",
        "category": "httplib",
        "data": {
            "url": "http://triplestore:8080/repositories/sempkm?query=SELECT+secret",
            "http.query": "query=SELECT+secret",
            "http.fragment": "x",
            "method": "GET",
        },
    }
    scrubbed = scrub_breadcrumb(crumb, {})
    assert scrubbed["data"] == {
        "url": "http://triplestore:8080/repositories/sempkm",
        "method": "GET",
    }


# ---------------------------------------------------------------------------
# GET /api/monitoring/config
# ---------------------------------------------------------------------------


def test_config_disabled_without_dsn(client, monkeypatch):
    monkeypatch.setattr(settings, "sentry_dsn", "")
    data = client.get("/api/monitoring/config").json()
    assert data["enabled"] is False
    assert data["dsn"] == ""
    assert data["sdk_url"] == ""


def test_config_disabled_when_sdk_bundle_not_built(client, monkeypatch):
    monkeypatch.setattr(settings, "sentry_dsn", DSN)
    # Dev-mode fallback URL (no manifest entry) means the bundle does not exist
    monkeypatch.setattr(monitoring_router, "asset_url", lambda name: f"/js/{name}")
    assert client.get("/api/monitoring/config").json()["enabled"] is False


def test_config_enabled_errors_only(client, sentry_on):
    data = client.get("/api/monitoring/config").json()
    assert data["enabled"] is True
    assert data["dsn"] == DSN
    assert data["environment"] == "staging"
    assert data["release"] == f"sempkm@{settings.app_version}"
    assert data["tunnel"] == "/api/monitoring/envelope"
    assert data["sdk_url"] == "/assets/vendor-sentry-abc123.min.js"
    assert data["replay_session_sample_rate"] == 0
    assert data["replay_on_error_sample_rate"] == 0
    assert data["replay_mask_all"] is True


def test_config_serves_replay_bundle_only_when_replay_is_on(client, sentry_on, monkeypatch):
    monkeypatch.setattr(settings, "sentry_replay_on_error_sample_rate", 1.0)
    data = client.get("/api/monitoring/config").json()
    assert data["sdk_url"] == "/assets/vendor-sentry-replay-abc123.min.js"
    assert data["replay_on_error_sample_rate"] == 1.0


# ---------------------------------------------------------------------------
# POST /api/monitoring/envelope (tunnel)
# ---------------------------------------------------------------------------


def _envelope(dsn: str | None = DSN) -> bytes:
    header = {"event_id": "9ec79c33ec9942ab8353589fcb2e04dc"}
    if dsn is not None:
        header["dsn"] = dsn
    item = json.dumps({"message": "hi"})
    return "\n".join(
        [json.dumps(header), json.dumps({"type": "event", "length": len(item)}), item]
    ).encode()


def _mock_httpx(status_code: int = 200):
    upstream = MagicMock(status_code=status_code)
    http_client = MagicMock()
    http_client.post = AsyncMock(return_value=upstream)
    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=http_client)
    ctx.__aexit__ = AsyncMock(return_value=False)
    return patch.object(monitoring_router.httpx, "AsyncClient", return_value=ctx), http_client


def test_tunnel_404_when_disabled(client, monkeypatch):
    monkeypatch.setattr(settings, "sentry_dsn", "")
    assert client.post("/api/monitoring/envelope", content=_envelope()).status_code == 404


def test_tunnel_forwards_to_configured_collector(client, sentry_on):
    patcher, http_client = _mock_httpx(200)
    body = _envelope()
    with patcher:
        resp = client.post("/api/monitoring/envelope", content=body)
    assert resp.status_code == 200
    http_client.post.assert_awaited_once()
    args, kwargs = http_client.post.call_args
    assert args[0] == "https://errors.example.com/api/42/envelope/"
    assert kwargs["content"] == body
    assert kwargs["headers"] == {"Content-Type": "application/x-sentry-envelope"}


@pytest.mark.parametrize(
    "body",
    [
        _envelope("https://other@evil.example.com/1"),  # someone else's DSN
        _envelope(None),  # no DSN in header
        b"not json\n{}",
        b"[1,2,3]\n{}",
    ],
)
def test_tunnel_rejects_envelopes_not_addressed_to_our_dsn(client, sentry_on, body):
    patcher, http_client = _mock_httpx()
    with patcher:
        resp = client.post("/api/monitoring/envelope", content=body)
    assert resp.status_code == 400
    http_client.post.assert_not_awaited()


def test_tunnel_rejects_oversized_envelopes(client, sentry_on, monkeypatch):
    monkeypatch.setattr(monitoring_router, "MAX_ENVELOPE_BYTES", 64)
    patcher, http_client = _mock_httpx()
    with patcher:
        resp = client.post("/api/monitoring/envelope", content=_envelope() + b"x" * 100)
    assert resp.status_code == 413
    http_client.post.assert_not_awaited()


def test_tunnel_passes_through_collector_status(client, sentry_on):
    patcher, _ = _mock_httpx(429)
    with patcher:
        assert client.post("/api/monitoring/envelope", content=_envelope()).status_code == 429


# ---------------------------------------------------------------------------
# CSP
# ---------------------------------------------------------------------------


def test_csp_allows_blob_workers_only_when_replay_is_on(monkeypatch):
    monkeypatch.setattr(settings, "sentry_dsn", DSN)
    assert not replay_enabled()
    assert "worker-src" not in build_csp_header("n")

    monkeypatch.setattr(settings, "sentry_replay_session_sample_rate", 0.1)
    assert replay_enabled()
    assert "worker-src 'self' blob:; " in build_csp_header("n")
    assert "connect-src 'self'; " in build_csp_header("n")

    # A replay rate without a DSN does nothing
    monkeypatch.setattr(settings, "sentry_dsn", "")
    assert "worker-src" not in build_csp_header("n")
