"""Tests for Wave 13 M2: self-contained Dockerfile.cloud, cloud_static.py, and GHCR workflow."""

from __future__ import annotations

import gzip
import importlib
import os
from pathlib import Path

import httpx
import pytest
import yaml
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

from app.cloud_static import (
    STATIC_AUTH_CSP,
    StaticAuthCSPMiddleware,
    _resolve_safe_file,
    register_cloud_static_routes,
    should_serve_static_assets,
)
from app.middleware.csp import CSPMiddleware

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_dockerignore_excludes_dev_and_secret_artifacts():
    dockerignore = (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8")
    lines = {line.strip() for line in dockerignore.splitlines() if line.strip() and not line.strip().startswith("#")}
    for expected in (
        ".git",
        "**/node_modules",
        "backend/.venv",
        "data",
        "e2e/test-results",
        "e2e/playwright-report",
        ".gsd",
        ".archive",
        "__pycache__",
        "*.pyc",
        ".env",
    ):
        assert expected in lines, f"Missing {expected!r} in .dockerignore"


def test_dockerfile_cloud_structure_and_baked_directories():
    df = (REPO_ROOT / "Dockerfile.cloud").read_text(encoding="utf-8")

    # Multi-stage definitions
    assert "FROM node:20-alpine AS frontend-builder" in df
    assert "FROM python:3.12-slim AS runtime" in df

    # Stage 1 frontend build
    assert "COPY frontend/package.json frontend/package-lock.json ./" in df
    assert "RUN npm ci --no-audit --no-fund" in df
    assert "COPY frontend/build.js ./" in df
    assert "COPY frontend/static/ ./static/" in df
    assert "COPY frontend/src/ ./src/" in df
    assert "RUN node build.js" in df

    # Stage 2 runtime dependencies + SDK pre-install
    assert "uv sync --frozen --no-dev --no-editable" in df
    assert "COPY backend/sdk/ /app/backend/sdk/" in df
    assert "uv pip install --no-cache --no-deps /app/backend/sdk" in df

    # Baked runtime directories & static assets
    for required_copy in (
        "COPY backend/alembic.ini ./alembic.ini",
        "COPY backend/migrations/ ./migrations/",
        "COPY backend/app/ ./app/",
        "COPY backend/docker-entrypoint.sh /app/docker-entrypoint.sh",
        "COPY config/ ./config/",
        "COPY models/ ./models/",
        "COPY backend/ontologies/ ./ontologies/",
        "COPY docs/guide/ ./docs/guide/",
        "COPY apps/ ./apps/",
        "COPY --from=frontend-builder /build/dist/ ./frontend_assets/",
        "COPY frontend/static/ ./frontend_static/",
    ):
        assert required_copy in df, f"Missing {required_copy!r} in Dockerfile.cloud"

    # Security & runtime config
    assert "useradd -r -u 1000 -g sempkm sempkm" in df
    assert "ENV SERVE_STATIC_ASSETS=true" in df
    assert "EXPOSE 8000" in df
    assert "USER sempkm" in df
    assert 'ENTRYPOINT ["/app/docker-entrypoint.sh"]' in df


def test_publish_release_workflow_builds_multiarch_cloud_image():
    workflow_path = REPO_ROOT / ".github" / "workflows" / "publish-release.yml"
    data = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))

    assert data["permissions"]["contents"] == "write"
    assert data["permissions"]["packages"] == "write"

    release_job = data["jobs"]["publish-release"]
    assert "outputs" in release_job
    assert release_job["outputs"]["version"] == "${{ steps.ver.outputs.version }}"
    assert release_job["outputs"]["tag"] == "${{ steps.ver.outputs.tag }}"

    cloud_job = data["jobs"]["publish-cloud-image"]
    assert cloud_job["needs"] == "publish-release"
    uses_list = [step.get("uses", "") for step in cloud_job["steps"]]
    assert "docker/setup-qemu-action@v3" in uses_list
    assert "docker/setup-buildx-action@v3" in uses_list
    assert "docker/login-action@v3" in uses_list
    assert "docker/build-push-action@v6" in uses_list

    login_step = next(s for s in cloud_job["steps"] if s.get("uses") == "docker/login-action@v3")
    assert login_step["with"]["registry"] == "ghcr.io"

    build_step = next(s for s in cloud_job["steps"] if s.get("uses") == "docker/build-push-action@v6")
    assert build_step["with"]["file"] == "Dockerfile.cloud"
    assert build_step["with"]["context"] == "."
    assert build_step["with"]["platforms"] == "linux/amd64,linux/arm64"
    assert build_step["with"]["push"] is True
    assert build_step["with"]["cache-from"] == "type=gha"
    assert build_step["with"]["cache-to"] == "type=gha,mode=max"
    tags_text = build_step["with"]["tags"]
    assert "${{ needs.publish-release.outputs.version }}" in tags_text
    assert "${{ needs.publish-release.outputs.tag }}" in tags_text
    assert ":latest" in tags_text


def test_should_serve_static_assets_env_flag(monkeypatch):
    monkeypatch.delenv("SERVE_STATIC_ASSETS", raising=False)
    assert should_serve_static_assets() is False

    for falsy in ("", "false", "0", "no"):
        monkeypatch.setenv("SERVE_STATIC_ASSETS", falsy)
        assert should_serve_static_assets() is False

    for truthy in ("1", "true", "TRUE", "yes", " Yes "):
        monkeypatch.setenv("SERVE_STATIC_ASSETS", truthy)
        assert should_serve_static_assets() is True


def test_resolve_safe_file_rejects_traversal_and_symlinks(tmp_path: Path):
    base = tmp_path / "base"
    base.mkdir()
    good = base / "sub" / "ok.js"
    good.parent.mkdir()
    good.write_text("console.log('ok');", encoding="utf-8")

    outside = tmp_path / "secret.txt"
    outside.write_text("top-secret", encoding="utf-8")

    escape_link = base / "escape.txt"
    escape_link.symlink_to(outside)

    assert _resolve_safe_file(base, "sub/ok.js") == good.resolve()
    assert _resolve_safe_file(base, "") is None
    assert _resolve_safe_file(base, "sub") is None
    assert _resolve_safe_file(base, "../secret.txt") is None
    assert _resolve_safe_file(base, "sub/../../secret.txt") is None
    assert _resolve_safe_file(base, "/etc/passwd") is None
    assert _resolve_safe_file(base, "sub\\ok.js") is None
    assert _resolve_safe_file(base, "sub/ok.js\x00.txt") is None
    assert _resolve_safe_file(base, "escape.txt") is None


def _build_static_fixture_dirs(tmp_path: Path) -> tuple[Path, Path, Path]:
    assets_dir = tmp_path / "assets"
    static_dir = tmp_path / "static"
    app_static_dir = tmp_path / "app_static"
    assets_dir.mkdir()
    (static_dir / "css").mkdir(parents=True)
    (static_dir / "js" / "canvas").mkdir(parents=True)
    (app_static_dir / "rss-reader").mkdir(parents=True)

    js_bytes = b"console.log('bundled');\n"
    (assets_dir / "app-deadbeef.min.js").write_bytes(js_bytes)
    (assets_dir / "app-deadbeef.min.js.gz").write_bytes(gzip.compress(js_bytes))
    (assets_dir / "manifest.json").write_text('{"app.js":"app-deadbeef.min.js"}', encoding="utf-8")

    (static_dir / "css" / "theme.css").write_text(":root { --x: 1; }", encoding="utf-8")
    (static_dir / "js" / "auth.js").write_text("window.auth = true;", encoding="utf-8")
    (static_dir / "js" / "canvas" / "canvas-state.js").write_text("window.cs = {};", encoding="utf-8")
    (static_dir / "favicon.svg").write_text("<svg></svg>", encoding="utf-8")
    (static_dir / "favicon-active.svg").write_text("<svg></svg>", encoding="utf-8")
    (static_dir / "favicon.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (static_dir / "apple-touch-icon.png").write_bytes(b"\x89PNG\r\n\x1a\n")

    for page in ("login.html", "setup.html", "invite.html"):
        (static_dir / page).write_text(
            f"<!doctype html><html><head><script src='/js/auth.js'></script></head><body>{page}</body></html>",
            encoding="utf-8",
        )

    (app_static_dir / "rss-reader" / "widget.js").write_text("console.log('app');", encoding="utf-8")
    (tmp_path / "outside.txt").write_text("nope", encoding="utf-8")
    return assets_dir, static_dir, app_static_dir


def test_cloud_static_routes_and_headers_parity(tmp_path: Path):
    assets_dir, static_dir, app_static_dir = _build_static_fixture_dirs(tmp_path)

    app = FastAPI()
    app.add_middleware(CSPMiddleware)
    app.add_middleware(StaticAuthCSPMiddleware)

    @app.get("/browser/view")
    async def dynamic_browser():
        return HTMLResponse("<script>window.ok = true;</script>")

    register_cloud_static_routes(
        app,
        assets_dir=assets_dir,
        static_dir=static_dir,
        app_static_dir=app_static_dir,
    )

    client = TestClient(app)

    # Built assets — uncompressed & pre-compressed .gz
    r_plain = client.get("/assets/app-deadbeef.min.js", headers={"Accept-Encoding": "identity"})
    assert r_plain.status_code == 200
    assert r_plain.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert "content-encoding" not in r_plain.headers
    assert b"bundled" in r_plain.content

    r_gz = client.get("/assets/app-deadbeef.min.js", headers={"Accept-Encoding": "gzip, deflate"})
    assert r_gz.status_code == 200
    assert r_gz.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert r_gz.headers["content-encoding"] == "gzip"
    assert "Accept-Encoding" in r_gz.headers["vary"]
    assert "javascript" in r_gz.headers["content-type"]

    # Raw CSS / JS (including subdirectories)
    r_css = client.get("/css/theme.css")
    assert r_css.status_code == 200
    assert r_css.headers["cache-control"] == "no-store, no-cache, must-revalidate"

    r_js = client.get("/js/canvas/canvas-state.js")
    assert r_js.status_code == 200
    assert r_js.headers["cache-control"] == "no-store, no-cache, must-revalidate"

    # App static assets
    r_app = client.get("/app-static/rss-reader/widget.js")
    assert r_app.status_code == 200
    assert r_app.headers["cache-control"] == "no-cache"
    assert r_app.headers["x-content-type-options"] == "nosniff"
    assert r_app.headers["x-frame-options"] == "DENY"
    assert r_app.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert r_app.headers["permissions-policy"] == "camera=(), microphone=(), geolocation=()"

    # Favicons
    for fav in (
        "/favicon.svg",
        "/favicon-active.svg",
        "/favicon.png",
        "/apple-touch-icon.png",
        "/favicon.ico",
    ):
        r_fav = client.get(fav)
        assert r_fav.status_code == 200, fav
        assert r_fav.headers["cache-control"] == "public, max-age=86400"

    # Static auth HTML pages preserve exact script-src 'self' CSP across CSPMiddleware
    for page in ("/login.html", "/setup.html", "/invite.html"):
        r_auth = client.get(f"{page}?next=/browser/")
        assert r_auth.status_code == 200
        assert r_auth.headers["cache-control"] == "no-cache"
        assert r_auth.headers["content-security-policy"] == STATIC_AUTH_CSP
        assert "'nonce-" not in r_auth.headers["content-security-policy"]
        assert "'unsafe-inline'" not in r_auth.headers["content-security-policy"].split("style-src")[0]
        assert r_auth.headers["x-content-type-options"] == "nosniff"
        assert r_auth.headers["x-frame-options"] == "DENY"

    # Dynamic FastAPI HTML routes still receive per-request nonce CSP
    r_dyn = client.get("/browser/view")
    assert r_dyn.status_code == 200
    assert "script-src 'self' 'nonce-" in r_dyn.headers["content-security-policy"]
    assert "frame-ancestors 'self'" in r_dyn.headers["content-security-policy"]

    # Path traversal attempts return 404 (use %2e%2e so httpx doesn't normalize URL client-side)
    for bad_path in (
        "/assets/../outside.txt",
        "/assets/%2e%2e/outside.txt",
        "/js/%2e%2e/login.html",
        "/css/../../outside.txt",
        "/app-static/../outside.txt",
    ):
        r_bad = client.get(bad_path)
        assert r_bad.status_code == 404, f"Expected 404 for {bad_path}, got {r_bad.status_code}"


@pytest.mark.asyncio
async def test_main_app_serves_static_assets_when_env_enabled(monkeypatch):
    import app.main as main_mod

    prev = os.environ.get("SERVE_STATIC_ASSETS")
    try:
        monkeypatch.setenv("SERVE_STATIC_ASSETS", "true")
        reloaded = importlib.reload(main_mod)

        transport = httpx.ASGITransport(app=reloaded.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            for page in ("/login.html", "/setup.html", "/invite.html"):
                resp = await client.get(page)
                assert resp.status_code == 200, f"{page} returned {resp.status_code}"
                assert resp.headers["content-security-policy"] == STATIC_AUTH_CSP
                assert "'nonce-" not in resp.headers["content-security-policy"]
                assert resp.headers["x-content-type-options"] == "nosniff"
                assert resp.headers["x-frame-options"] == "DENY"

            r_js = await client.get("/js/auth.js")
            assert r_js.status_code == 200
            assert r_js.headers["cache-control"] == "no-store, no-cache, must-revalidate"

            r_css = await client.get("/css/theme.css")
            assert r_css.status_code == 200
            assert r_css.headers["cache-control"] == "no-store, no-cache, must-revalidate"

            r_fav = await client.get("/favicon.ico")
            assert r_fav.status_code == 200
            assert r_fav.headers["cache-control"] == "public, max-age=86400"

            r_trav = await client.get("/assets/../../etc/passwd")
            assert r_trav.status_code == 404
    finally:
        if prev is None:
            monkeypatch.delenv("SERVE_STATIC_ASSETS", raising=False)
        else:
            monkeypatch.setenv("SERVE_STATIC_ASSETS", prev)
        importlib.reload(main_mod)
