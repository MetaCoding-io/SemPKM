"""Regression tests for interactive API Docs (/docs Swagger UI & /redoc ReDoc).

Verifies:
1. FastAPI serves /docs, /docs/oauth2-redirect, /redoc, and /openapi.json with 200
   and valid OpenAPI schema URLs, without colliding with /docs/guide/*.
2. frontend/nginx.conf and frontend/nginx.demo.conf scope a relaxed CSP solely to
   ^/(docs(/oauth2-redirect)?|redoc)$ so jsDelivr CDN assets, Google Fonts, and
   ReDoc's blob: search worker load cleanly while keeping the strict default CSP
   on all other routes (including /docs/guide/*).
3. All existing nginx invariants remain intact (lazy Docker DNS, absolute_redirect off,
   Host $http_host, /browser/ SAMEORIGIN, and SSE blocks).
4. All UI API Doc links (_sidebar.html, browser/docs_page.html, guide.html / GUIDE_SECTIONS)
   match the working /redoc and /docs endpoints with target="_blank" and rel="noopener".
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app as sempkm_app
from app.shell.router import GUIDE_SECTIONS

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "app" / "templates"
API_DOCS_LOCATION_PATTERN = r"^/(docs(/oauth2-redirect)?|redoc)$"


def _extract_location_block(conf_text: str, location_header: str) -> str:
    """Extract the body of a specific nginx location block."""
    pattern = re.compile(
        rf"location\s+{re.escape(location_header)}\s*\{{(.*?)\n\s*\}}",
        re.DOTALL,
    )
    match = pattern.search(conf_text)
    assert match is not None, f"Missing nginx block: location {location_header}"
    return match.group(1)


def _extract_csp(block_text: str) -> str:
    """Extract the Content-Security-Policy header value from an nginx block."""
    match = re.search(
        r'add_header\s+Content-Security-Policy\s+"([^"]+)"\s+always;',
        block_text,
    )
    assert match is not None, "Missing Content-Security-Policy add_header directive"
    return match.group(1)


class TestApiDocsEndpoints:
    """Verify FastAPI's built-in Swagger UI, ReDoc, and OpenAPI endpoints."""

    @pytest.mark.asyncio
    async def test_swagger_redoc_and_openapi_endpoints_return_200(self):
        transport = ASGITransport(app=sempkm_app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            swagger_resp = await client.get("/docs")
            assert swagger_resp.status_code == 200
            assert "text/html" in swagger_resp.headers.get("content-type", "")
            assert "SwaggerUIBundle" in swagger_resp.text
            assert "/openapi.json" in swagger_resp.text
            assert "https://cdn.jsdelivr.net/npm/swagger-ui-dist" in swagger_resp.text

            oauth_resp = await client.get("/docs/oauth2-redirect")
            assert oauth_resp.status_code == 200
            assert "text/html" in oauth_resp.headers.get("content-type", "")

            redoc_resp = await client.get("/redoc")
            assert redoc_resp.status_code == 200
            assert "text/html" in redoc_resp.headers.get("content-type", "")
            assert 'spec-url="/openapi.json"' in redoc_resp.text
            assert "https://cdn.jsdelivr.net/npm/redoc" in redoc_resp.text

            openapi_resp = await client.get("/openapi.json")
            assert openapi_resp.status_code == 200
            schema = openapi_resp.json()
            assert schema["info"]["title"] == "SemPKM API"
            assert "/api/health" in schema["paths"]

    @pytest.mark.asyncio
    async def test_user_guide_docs_static_mount_does_not_collide_with_swagger(self):
        transport = ASGITransport(app=sempkm_app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            guide_resp = await client.get("/docs/guide/01-what-is-sempkm.md")
            assert guide_resp.status_code == 200
            assert "SemPKM" in guide_resp.text


class TestNginxApiDocsCsp:
    """Verify nginx routes and scoped CSP for /docs and /redoc in both configs."""

    def test_api_docs_regex_matches_only_api_doc_paths(self):
        rx = re.compile(API_DOCS_LOCATION_PATTERN)
        assert rx.match("/docs") is not None
        assert rx.match("/docs/oauth2-redirect") is not None
        assert rx.match("/redoc") is not None

        # Must NOT match User Guide static files or workspace routes
        assert rx.match("/docs/guide/01-what-is-sempkm.md") is None
        assert rx.match("/docs/guide/") is None
        assert rx.match("/browser/docs") is None
        assert rx.match("/guide") is None
        assert rx.match("/api/models/basic-pkm/docs") is None

    @pytest.mark.parametrize("filename", ["nginx.conf", "nginx.demo.conf"])
    def test_nginx_scoped_api_docs_block_and_invariants(self, filename: str):
        conf = (REPO_ROOT / "frontend" / filename).read_text(encoding="utf-8")

        # Server-level default CSP stays strict (no external script CDNs globally)
        server_csp_match = re.search(
            r'^\s+add_header\s+Content-Security-Policy\s+"([^"]+)"\s+always;',
            conf,
            re.MULTILINE,
        )
        assert server_csp_match is not None
        server_csp = server_csp_match.group(1)
        assert "cdn.jsdelivr.net" not in server_csp
        assert "fonts.googleapis.com" not in server_csp
        assert "frame-ancestors 'none'" in server_csp

        # Scoped API Docs location block exists and permits Swagger UI + ReDoc assets
        docs_block = _extract_location_block(conf, f"~ {API_DOCS_LOCATION_PATTERN}")
        assert "proxy_set_header Host $http_host;" in docs_block
        assert 'add_header X-Content-Type-Options "nosniff" always;' in docs_block
        assert 'add_header X-Frame-Options "DENY" always;' in docs_block
        assert 'add_header Referrer-Policy "strict-origin-when-cross-origin" always;' in docs_block
        assert "add_header Permissions-Policy" in docs_block

        docs_csp = _extract_csp(docs_block)
        assert "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net" in docs_csp
        assert (
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://fonts.googleapis.com"
            in docs_csp
        )
        assert "font-src 'self' https://fonts.gstatic.com data:" in docs_csp
        assert "connect-src 'self'" in docs_csp
        assert "worker-src 'self' blob:" in docs_csp
        assert "child-src 'self' blob:" in docs_csp
        assert "frame-ancestors 'none'" in docs_csp

        # Port preservation & /browser/ SAMEORIGIN invariants remain intact
        # (per-request nonce CSP with frame-ancestors 'self' is emitted by FastAPI CSPMiddleware)
        assert "absolute_redirect off;" in conf
        assert "proxy_set_header Host $host;" not in conf
        browser_block = _extract_location_block(conf, "/browser/")
        assert 'add_header X-Frame-Options "SAMEORIGIN" always;' in browser_block
        assert "Content-Security-Policy" not in browser_block
        from app.middleware.csp import build_csp_header
        assert "frame-ancestors 'self'" in build_csp_header("test-nonce", allow_same_origin_framing=True)

        # Lazy Docker DNS preserved in both nginx.conf and nginx.demo.conf (including API docs block)
        assert "resolver 127.0.0.11" in conf
        assert 'set $sempkm_api "api:8000";' in conf
        assert "proxy_pass http://$sempkm_api$request_uri;" in docs_block
        if filename == "nginx.conf":
            # SSE endpoints preserved
            _extract_location_block(conf, "= /api/context/stream")
            _extract_location_block(conf, "= /api/events/stream")


class TestApiDocsUiLinks:
    """Verify sidebar and Docs & Tutorials templates point to working API Doc routes."""

    def test_sidebar_links_point_to_redoc_and_docs(self):
        sidebar = (TEMPLATES_DIR / "components" / "_sidebar.html").read_text(encoding="utf-8")
        assert 'href="/redoc"' in sidebar
        assert 'href="/docs"' in sidebar
        assert re.search(
            r'<a\s+href="/redoc"[^>]*target="_blank"[^>]*rel="noopener"', sidebar
        )
        assert re.search(
            r'<a\s+href="/docs"[^>]*target="_blank"[^>]*rel="noopener"', sidebar
        )

    def test_docs_page_template_links_point_to_redoc_and_docs(self):
        docs_page = (TEMPLATES_DIR / "browser" / "docs_page.html").read_text(encoding="utf-8")
        assert re.search(
            r'<a\s+href="/redoc"[^>]*target="_blank"[^>]*rel="noopener"', docs_page
        )
        assert re.search(
            r'<a\s+href="/docs"[^>]*target="_blank"[^>]*rel="noopener"', docs_page
        )

    def test_guide_sections_and_template_link_to_redoc_and_docs(self):
        link_sections = [s for s in GUIDE_SECTIONS if s.get("type") == "links"]
        assert link_sections, "Expected External References links section in GUIDE_SECTIONS"
        urls = {item["url"] for s in link_sections for item in s["items"]}
        assert "/redoc" in urls
        assert "/docs" in urls

        guide_tpl = (TEMPLATES_DIR / "guide.html").read_text(encoding="utf-8")
        assert 'target="_blank" rel="noopener"' in guide_tpl
