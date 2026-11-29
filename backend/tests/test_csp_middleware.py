"""Unit tests for strict Content-Security-Policy middleware with per-request nonces."""

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.testclient import TestClient

from app.middleware.csp import CSPMiddleware, get_csp_nonce, inject_script_nonces


def _make_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(CSPMiddleware)

    @app.get("/page")
    async def page():
        n = get_csp_nonce()
        html = (
            f'<html><head><meta name="csp-nonce" content="{n}"></head>'
            '<body>'
            '<script src="/js/app.js"></script>'
            '<script id="data" type="application/json">{"x":1}</script>'
            '<script>console.log("<script>inside string</script>");</script>'
            '<script nonce="preset">console.log(2);</script>'
            '</body></html>'
        )
        resp = HTMLResponse(html)
        resp.set_cookie("a", "1")
        resp.set_cookie("b", "2")
        return resp

    @app.get("/browser/view")
    async def browser_view():
        return HTMLResponse("<script>window.x = 1;</script>")

    @app.get("/api/ping")
    async def ping():
        return JSONResponse({"ok": True})

    @app.get("/api/stream")
    async def stream():
        async def gen():
            yield b"data: hello\n\n"
        return StreamingResponse(gen(), media_type="text/event-stream")

    @app.get("/docs")
    async def docs():
        return HTMLResponse("<script>swagger()</script>")

    return app


def test_inject_script_nonces_targets_only_inline_executable_scripts():
    html = (
        '<script src="/a.js"></script>'
        '<script type="application/json">{"a":1}</script>'
        '<script type="application/ld+json">{"@type":"Thing"}</script>'
        '<script>var x = "<script>";</script>'
        '<script type="module">import "/m.js";</script>'
        '<script nonce="keep">ok()</script>'
    )
    out = inject_script_nonces(html, "abc123")
    assert '<script src="/a.js"></script>' in out
    assert '<script type="application/json">{"a":1}</script>' in out
    assert '<script type="application/ld+json">{"@type":"Thing"}</script>' in out
    assert '<script nonce="abc123">var x = "<script>";</script>' in out
    assert '<script nonce="abc123" type="module">import "/m.js";</script>' in out
    assert '<script nonce="keep">ok()</script>' in out


def test_csp_middleware_generates_unique_nonces_and_preserves_cookies():
    client = TestClient(_make_app())
    r1 = client.get("/page")
    r2 = client.get("/page")
    assert r1.status_code == 200
    csp1 = r1.headers["content-security-policy"]
    csp2 = r2.headers["content-security-policy"]
    assert "'unsafe-inline'" not in csp1.split("style-src")[0]
    assert "script-src 'self' 'nonce-" in csp1
    assert "frame-ancestors 'none'" in csp1
    assert csp1 != csp2  # fresh nonce per request

    # Extract nonce from header and verify it matches meta tag + inline script
    nonce1 = csp1.split("'nonce-")[1].split("'")[0]
    assert f'content="{nonce1}"' in r1.text
    assert f'<script nonce="{nonce1}">console.log(' in r1.text
    # Multiple Set-Cookie headers preserved
    set_cookies = r1.headers.get_list("set-cookie")
    assert len(set_cookies) == 2


def test_csp_middleware_allows_same_origin_framing_on_browser_routes():
    client = TestClient(_make_app())
    r = client.get("/browser/view")
    csp = r.headers["content-security-policy"]
    assert "frame-ancestors 'self'" in csp
    assert "script-src 'self' 'nonce-" in csp
    assert "<script nonce=" in r.text


def test_csp_middleware_handles_json_sse_and_bypass():
    client = TestClient(_make_app())

    r_json = client.get("/api/ping")
    assert "script-src 'self' 'nonce-" in r_json.headers["content-security-policy"]

    r_sse = client.get("/api/stream")
    assert "script-src 'self' 'nonce-" in r_sse.headers["content-security-policy"]
    assert r_sse.text == "data: hello\n\n"

    r_docs = client.get("/docs")
    assert "content-security-policy" not in r_docs.headers
    assert "SwaggerUIBundle" in r_docs.text


def test_caddyfile_cloud_delegates_dynamic_csp_and_hardens_static_auth():
    from pathlib import Path
    import re

    caddy = (Path(__file__).resolve().parents[2] / "Caddyfile.cloud").read_text(encoding="utf-8")
    # Global header block must NOT emit a duplicate CSP header that would collide with FastAPI nonces
    global_hdr = re.search(r"^\theader\s*\{(.*?)^\t\}", caddy, re.MULTILINE | re.DOTALL)
    assert global_hdr is not None
    assert "Content-Security-Policy" not in global_hdr.group(1)

    # Static auth pages emit strict script-src 'self' (no 'unsafe-inline')
    for page in ("/setup.html", "/login.html", "/invite.html"):
        block = re.search(
            rf"handle\s+{re.escape(page)}\s*\{{(.*?)\n\t\}}", caddy, re.DOTALL
        )
        assert block is not None, f"Missing handle {page} in Caddyfile.cloud"
        assert "script-src 'self';" in block.group(1)
        assert "object-src 'none'" in block.group(1)

    # /browser/* allows same-origin framing to match FastAPI CSPMiddleware
    browser_block = re.search(r"handle\s+/browser/\*\s*\{(.*?)\n\t\}", caddy, re.DOTALL)
    assert browser_block is not None
    assert 'X-Frame-Options "SAMEORIGIN"' in browser_block.group(1)
