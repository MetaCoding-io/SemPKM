"""Tests for Markdown editor image attachment upload, serving, and CM6 drop/paste (GH #119)."""

from __future__ import annotations

import asyncio
import json
import subprocess
import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.browser.attachments import (
    MAX_ATTACHMENT_BYTES,
    attachments_router,
    detect_image_format,
    sanitize_filename,
)
from app.browser.router import router as browser_router

REPO_ROOT = Path(__file__).resolve().parents[2]
JS_DIR = REPO_ROOT / "frontend" / "static" / "js"
NGINX_CONF = REPO_ROOT / "frontend" / "nginx.conf"

# Valid minimal magic-byte payloads for each allowed raster format
PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x0cIDATx\x9cc```\x00\x00\x00\x04\x00\x01\xf6\x178U"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)
JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
GIF89_BYTES = b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
WEBP_BYTES = b"RIFF\x1a\x00\x00\x00WEBPVP8 \x0e\x00\x00\x00\x30\x01\x00\x9d\x01\x2a\x01\x00\x01\x00\x01\x40\x25\xa4\x00"


def _make_user(role: str = "owner") -> User:
    return User(id=uuid.uuid4(), email=f"{role}@example.com", role=role)


def _build_test_app(user: User | None = None) -> FastAPI:
    app = FastAPI()
    app.include_router(browser_router)
    if user is not None:
        app.dependency_overrides[get_current_user] = lambda: user
    return app


# ---------------------------------------------------------------------------
# 1. Pure magic-byte validation & filename sanitization
# ---------------------------------------------------------------------------


class TestMagicBytesAndSanitization:
    @pytest.mark.parametrize(
        ("payload", "expected"),
        [
            (PNG_BYTES, ("image/png", ".png")),
            (JPEG_BYTES, ("image/jpeg", ".jpg")),
            (b"GIF87a" + GIF89_BYTES[6:], ("image/gif", ".gif")),
            (GIF89_BYTES, ("image/gif", ".gif")),
            (WEBP_BYTES, ("image/webp", ".webp")),
        ],
    )
    def test_detect_allowed_raster_formats(self, payload: bytes, expected: tuple[str, str]):
        assert detect_image_format(payload) == expected

    @pytest.mark.parametrize(
        "malicious",
        [
            b"",
            b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
            b'<?xml version="1.0"?><svg onload="alert(1)"></svg>',
            b"   \n<!DOCTYPE html><html><script>alert(1)</script></html>",
            b"<html><body><img src=x onerror=alert(1)></body></html>",
            b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n",
            b"not an image at all",
        ],
    )
    def test_rejects_svg_html_and_non_image_bytes(self, malicious: bytes):
        with pytest.raises(ValueError):
            detect_image_format(malicious)

    def test_sanitize_filename_strips_traversal_and_markdown_chars(self):
        assert sanitize_filename("../../etc/passwd.png", ".png") == "passwd.png"
        assert sanitize_filename(r"C:\Users\alice\my [shot] (1).jpeg", ".jpg") == "my-shot-1.jpeg"
        assert sanitize_filename("evil.svg", ".png") == "evil.png"
        assert sanitize_filename("..", ".png") == "image.png"
        assert sanitize_filename("", ".webp") == "image.webp"
        long_name = "a" * 120 + ".png"
        sanitized = sanitize_filename(long_name, ".png")
        assert sanitized.endswith(".png")
        assert len(sanitized) <= 84


# ---------------------------------------------------------------------------
# 2. Router ordering & nginx config
# ---------------------------------------------------------------------------


class TestRoutingAndNginxConfig:
    def test_attachments_routes_mounted_before_objects_catchall(self):
        paths = [getattr(r, "path", "") for r in browser_router.routes]
        upload_idx = paths.index("/browser/attachments/upload")
        serve_idx = paths.index("/browser/attachments/{attachment_id}/{filename}")
        object_catchall_idx = paths.index("/browser/object/{object_iri:path}")
        assert upload_idx < object_catchall_idx
        assert serve_idx < object_catchall_idx

    def test_nginx_config_sets_11m_limit_for_attachments(self):
        conf = NGINX_CONF.read_text(encoding="utf-8")
        attach_pos = conf.index("location /browser/attachments/")
        browser_pos = conf.index("location /browser/ {")
        assert attach_pos < browser_pos
        block = conf[attach_pos:browser_pos]
        assert "client_max_body_size 11m;" in block


# ---------------------------------------------------------------------------
# 3. Upload & Serving HTTP Endpoints
# ---------------------------------------------------------------------------


class TestAttachmentEndpoints:
    @pytest.mark.asyncio
    async def test_owner_and_member_can_upload_and_read_all_formats(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SEMPKM_ATTACHMENTS_DIR", str(tmp_path))
        for role in ("owner", "member"):
            app = _build_test_app(_make_user(role=role))
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                for fname, data, expected_mime, expected_ext in (
                    ("diagram.png", PNG_BYTES, "image/png", ".png"),
                    ("photo.jpeg", JPEG_BYTES, "image/jpeg", ".jpeg"),
                    ("anim.gif", GIF89_BYTES, "image/gif", ".gif"),
                    ("pic.webp", WEBP_BYTES, "image/webp", ".webp"),
                ):
                    up = await client.post(
                        "/browser/attachments/upload",
                        files={"file": (fname, data, expected_mime)},
                    )
                    assert up.status_code == 201, up.text
                    body = up.json()
                    assert body["content_type"] == expected_mime
                    assert body["size"] == len(data)
                    assert body["filename"].endswith(expected_ext)
                    assert body["url"] == f"/browser/attachments/{body['id']}/{body['filename']}"

                    get_resp = await client.get(body["url"])
                    assert get_resp.status_code == 200
                    assert get_resp.content == data
                    assert get_resp.headers["content-type"].startswith(expected_mime)
                    assert get_resp.headers["x-content-type-options"] == "nosniff"
                    assert "max-age=31536000" in get_resp.headers["cache-control"]
                    assert "private" in get_resp.headers["cache-control"]

    @pytest.mark.asyncio
    async def test_guest_cannot_upload_but_authenticated_guest_can_read(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SEMPKM_ATTACHMENTS_DIR", str(tmp_path))

        # Upload as owner first
        owner_app = _build_test_app(_make_user(role="owner"))
        async with AsyncClient(transport=ASGITransport(app=owner_app), base_url="http://test") as client:
            up = await client.post(
                "/browser/attachments/upload",
                files={"file": ("note.png", PNG_BYTES, "image/png")},
            )
            assert up.status_code == 201
            url = up.json()["url"]

        # Guest gets 403 on upload, 200 on read
        guest_app = _build_test_app(_make_user(role="guest"))
        async with AsyncClient(transport=ASGITransport(app=guest_app), base_url="http://test") as client:
            up_guest = await client.post(
                "/browser/attachments/upload",
                files={"file": ("note.png", PNG_BYTES, "image/png")},
            )
            assert up_guest.status_code == 403

            read_guest = await client.get(url)
            assert read_guest.status_code == 200
            assert read_guest.content == PNG_BYTES

    @pytest.mark.asyncio
    async def test_unauthenticated_rejected_on_upload_and_read(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SEMPKM_ATTACHMENTS_DIR", str(tmp_path))
        anon_app = _build_test_app(user=None)
        async with AsyncClient(transport=ASGITransport(app=anon_app), base_url="http://test") as client:
            up = await client.post(
                "/browser/attachments/upload",
                files={"file": ("note.png", PNG_BYTES, "image/png")},
            )
            assert up.status_code == 401

            get_resp = await client.get("/browser/attachments/" + ("a" * 32) + "/note.png")
            assert get_resp.status_code == 401

    @pytest.mark.asyncio
    async def test_spoofed_svg_and_html_rejected_and_not_persisted(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SEMPKM_ATTACHMENTS_DIR", str(tmp_path))
        app = _build_test_app(_make_user(role="owner"))
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Spoofed SVG disguised with .png filename and image/png MIME
            svg_payload = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
            resp_svg = await client.post(
                "/browser/attachments/upload",
                files={"file": ("spoof.png", svg_payload, "image/png")},
            )
            assert resp_svg.status_code == 400
            assert "SVG" in resp_svg.json()["detail"]

            # Spoofed HTML disguised as .jpg
            html_payload = b"<!DOCTYPE html><html><script>alert(1)</script></html>"
            resp_html = await client.post(
                "/browser/attachments/upload",
                files={"file": ("spoof.jpg", html_payload, "image/jpeg")},
            )
            assert resp_html.status_code == 400

            # PNG bytes declared as image/svg+xml
            resp_mime = await client.post(
                "/browser/attachments/upload",
                files={"file": ("bad.svg", PNG_BYTES, "image/svg+xml")},
            )
            assert resp_mime.status_code == 400

        # Ensure zero attachments were stored
        assert not (tmp_path / "index.json").exists()

    @pytest.mark.asyncio
    async def test_oversized_upload_rejected_with_413(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SEMPKM_ATTACHMENTS_DIR", str(tmp_path))
        app = _build_test_app(_make_user(role="owner"))
        oversized = PNG_BYTES + (b"\x00" * (MAX_ATTACHMENT_BYTES + 1 - len(PNG_BYTES)))
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/browser/attachments/upload",
                files={"file": ("huge.png", oversized, "image/png")},
            )
            assert resp.status_code == 413

    @pytest.mark.asyncio
    async def test_get_rejects_mismatched_filename_or_bad_id(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SEMPKM_ATTACHMENTS_DIR", str(tmp_path))
        app = _build_test_app(_make_user(role="owner"))
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            up = await client.post(
                "/browser/attachments/upload",
                files={"file": ("real.png", PNG_BYTES, "image/png")},
            )
            att_id = up.json()["id"]

            assert (await client.get(f"/browser/attachments/{att_id}/wrong.png")).status_code == 404
            assert (await client.get("/browser/attachments/not-a-hex-id/real.png")).status_code == 404
            assert (await client.get(f"/browser/attachments/{att_id}/..real.png")).status_code == 404

    @pytest.mark.asyncio
    async def test_concurrent_uploads_preserve_all_index_records(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SEMPKM_ATTACHMENTS_DIR", str(tmp_path))
        app = _build_test_app(_make_user(role="member"))
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            tasks = [
                client.post(
                    "/browser/attachments/upload",
                    files={"file": (f"img-{i}.png", PNG_BYTES, "image/png")},
                )
                for i in range(10)
            ]
            responses = await asyncio.gather(*tasks)

        ids = []
        for r in responses:
            assert r.status_code == 201
            ids.append(r.json()["id"])

        assert len(set(ids)) == 10
        index_data = json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))
        assert set(ids).issubset(set(index_data.keys()))


# ---------------------------------------------------------------------------
# 4. CodeMirror 6 Drop & Paste Behavior (editor.js via Node VM)
# ---------------------------------------------------------------------------


class TestEditorJsImageDropAndPaste:
    def test_drop_and_paste_insert_placeholder_and_replace_in_place(self):
        editor_src = (JS_DIR / "editor.js").read_text(encoding="utf-8")
        commonjs_src = (
            editor_src.replace("export function ", "function ")
            .replace("export {", "// export {")
        )

        script = f"""
const vm = require('vm');

function makeNode(tag) {{
  const listeners = [];
  const node = {{
    tagName: tag.toUpperCase(),
    isConnected: true,
    dataset: {{}},
    className: '',
    _listeners: listeners,
    closest() {{ return null; }},
    querySelector() {{ return null; }},
    addEventListener(t, fn, o) {{ listeners.push({{ t, fn, o }}); }},
    removeEventListener() {{}},
    appendChild() {{}},
  }};
  return node;
}}

let domHandlersSpec = null;
class FakeEditorView {{
  constructor(cfg) {{
    this._doc = cfg.state.doc;
    this._head = 0;
    this.contentDOM = makeNode('div');
    this.dom = makeNode('div');
    this.state = {{
      doc: {{ toString: () => this._doc }},
      selection: {{ main: {{ empty: true, head: 0, from: 0, to: 0 }} }},
    }};
  }}
  posAtCoords() {{ return this._head; }}
  focus() {{}}
  destroy() {{}}
  dispatch(tr) {{
    if (tr.changes) {{
      this._doc = this._doc.slice(0, tr.changes.from) + tr.changes.insert + this._doc.slice(tr.changes.to);
    }}
    if (tr.selection) {{
      this._head = tr.selection.anchor;
    }}
    this.state = {{
      doc: {{ toString: () => this._doc }},
      selection: {{ main: {{ empty: true, head: this._head, from: this._head, to: this._head }} }},
    }};
  }}
}}
FakeEditorView.theme = () => ({{}});
FakeEditorView.lineWrapping = {{}};
FakeEditorView.domEventHandlers = (spec) => {{ domHandlersSpec = spec; return {{}}; }};
FakeEditorView.updateListener = {{ of: () => ({{}}) }};

class FakeFormData {{
  constructor() {{ this.entries = []; }}
  append(k, v, name) {{ this.entries.push({{ k, v, name }}); }}
}}

const toasts = [];
const uploadCalls = [];
let nextOutcome = 'ok';
let resolveUpload = null;

const sandbox = {{
  FormData: FakeFormData,
  window: {{
    SemPKM: {{
      showToast: (msg) => toasts.push(msg),
      apiFetch: (url, opts) => {{
        uploadCalls.push({{ url, opts }});
        return new Promise((res, rej) => {{
          resolveUpload = (mode) => {{
            if (mode === 'ok') {{
              res({{
                ok: true,
                json: async () => ({{
                  id: 'deadbeef12345678deadbeef12345678',
                  filename: 'diagram.png',
                  url: '/browser/attachments/deadbeef12345678deadbeef12345678/diagram.png',
                }}),
              }});
            }} else if (mode === 'paste') {{
              res({{
                ok: true,
                json: async () => ({{
                  id: 'cafebabe12345678cafebabe12345678',
                  filename: 'pasted-image.png',
                  url: '/browser/attachments/cafebabe12345678cafebabe12345678/pasted-image.png',
                }}),
              }});
            }} else {{
              const err = new Error('Request failed (400)');
              err.status = 400;
              err.body = JSON.stringify({{ detail: 'SVG and HTML files are not permitted for security reasons' }});
              rej(err);
            }}
          }};
          if (nextOutcome === 'auto-fail') resolveUpload('fail');
        }});
      }},
    }},
    CM_Markdown: {{
      EditorView: FakeEditorView,
      EditorState: {{ create: (c) => c }},
      keymap: {{ of: () => ({{}}) }},
      basicSetup: {{}},
      markdown: () => ({{}}),
    }},
  }},
  document: {{
    body: makeNode('body'),
    getElementById: () => makeNode('div'),
    createElement: (t) => makeNode(t),
  }},
  setTimeout,
  clearTimeout,
  console,
}};
sandbox.globalThis = sandbox;
vm.runInNewContext({json.dumps(commonjs_src)}, sandbox);

(async () => {{
  const view = sandbox.window.SemPKM.initEditor('ed', 'Intro ', 'urn:test:note1');
  view._head = 6;
  view.state.selection.main = {{ empty: true, head: 6, from: 6, to: 6 }};

  // 1. Non-image drop falls through (returns false)
  const textDropHandled = domHandlersSpec.drop({{
    dataTransfer: {{ files: [{{ name: 'notes.txt', type: 'text/plain', size: 10 }}], items: [] }},
    preventDefault() {{}},
    stopPropagation() {{}},
  }}, view);

  // 2. Image drop inserts immediate placeholder, survives typing elsewhere, then replaces in place
  let dropPrevented = false;
  const imgDropHandled = domHandlersSpec.drop({{
    clientX: 10,
    clientY: 10,
    dataTransfer: {{ files: [{{ name: 'diagram.png', type: 'image/png', size: 100 }}], items: [] }},
    preventDefault() {{ dropPrevented = true; }},
    stopPropagation() {{}},
  }}, view);
  const docImmediateDrop = view.state.doc.toString();

  // Simulate user typing at the end while upload is in-flight
  view.dispatch({{ changes: {{ from: docImmediateDrop.length, to: docImmediateDrop.length, insert: ' trailing' }} }});
  resolveUpload('ok');
  await new Promise((r) => setTimeout(r, 20));
  const docAfterDropResolve = view.state.doc.toString();

  // 3. Clipboard paste via clipboardData.items (empty files[])
  view._head = docAfterDropResolve.length;
  view.state.selection.main = {{ empty: true, head: view._head, from: view._head, to: view._head }};
  let pastePrevented = false;
  const imgPasteHandled = domHandlersSpec.paste({{
    clipboardData: {{
      files: [],
      items: [{{ kind: 'file', type: 'image/png', getAsFile: () => ({{ name: '', type: 'image/png', size: 50 }}) }}],
    }},
    preventDefault() {{ pastePrevented = true; }},
    stopPropagation() {{}},
  }}, view);
  const docImmediatePaste = view.state.doc.toString();
  resolveUpload('paste');
  await new Promise((r) => setTimeout(r, 20));
  const docAfterPasteResolve = view.state.doc.toString();

  // 4. Failed upload removes placeholder and toasts error detail
  nextOutcome = 'auto-fail';
  view._head = docAfterPasteResolve.length;
  view.state.selection.main = {{ empty: true, head: view._head, from: view._head, to: view._head }};
  domHandlersSpec.paste({{
    clipboardData: {{ files: [{{ name: 'bad.svg', type: 'image/svg+xml', size: 30 }}], items: [] }},
    preventDefault() {{}},
    stopPropagation() {{}},
  }}, view);
  await new Promise((r) => setTimeout(r, 20));
  const docAfterFailedUpload = view.state.doc.toString();

  const compatPlaceholder = sandbox.window.SemPKM.buildUploadingPlaceholder('diagram.png', 'image/png');
  const taggedPlaceholder = sandbox.window.SemPKM.buildUploadingPlaceholder('', 'image/png', 42);

  console.log(JSON.stringify({{
    hasDragover: typeof domHandlersSpec.dragover === 'function',
    hasDrop: typeof domHandlersSpec.drop === 'function',
    hasPaste: typeof domHandlersSpec.paste === 'function',
    compatPlaceholder,
    taggedPlaceholder,
    textDropHandled,
    imgDropHandled,
    dropPrevented,
    docImmediateDrop,
    docAfterDropResolve,
    imgPasteHandled,
    pastePrevented,
    docImmediatePaste,
    docAfterPasteResolve,
    docAfterFailedUpload,
    uploadUrls: uploadCalls.map((c) => c.url),
    toasts,
  }}));
}})();
"""
        proc = subprocess.run(
            ["node", "-e", script],
            check=True,
            capture_output=True,
            text=True,
        )
        out = json.loads(proc.stdout)
        assert out["hasDragover"] is True
        assert out["hasDrop"] is True
        assert out["hasPaste"] is True
        assert out["compatPlaceholder"] == "![Uploading diagram.png...]()"
        assert out["taggedPlaceholder"] == "![Uploading pasted-image.png (#42)...]()"
        assert out["textDropHandled"] is False
        assert out["imgDropHandled"] is True
        assert out["dropPrevented"] is True
        assert out["docImmediateDrop"] == "Intro ![Uploading diagram.png (#1)...]()"
        assert out["docAfterDropResolve"] == (
            "Intro ![diagram](/browser/attachments/deadbeef12345678deadbeef12345678/diagram.png) trailing"
        )
        assert out["imgPasteHandled"] is True
        assert out["pastePrevented"] is True
        assert out["docImmediatePaste"].endswith("![Uploading pasted-image.png (#2)...]()")
        assert out["docAfterPasteResolve"].endswith(
            "![pasted-image](/browser/attachments/cafebabe12345678cafebabe12345678/pasted-image.png)"
        )
        assert out["docAfterFailedUpload"] == out["docAfterPasteResolve"]
        assert out["uploadUrls"] == [
            "/browser/attachments/upload",
            "/browser/attachments/upload",
            "/browser/attachments/upload",
        ]
        assert out["toasts"] == ["SVG and HTML files are not permitted for security reasons"]

    def test_concurrent_unnamed_uploads_with_prefix_edit_and_out_of_order_or_413_resolution(self):
        editor_src = (JS_DIR / "editor.js").read_text(encoding="utf-8")
        commonjs_src = (
            editor_src.replace("export function ", "function ")
            .replace("export {", "// export {")
        )

        script = f"""
const vm = require('vm');

function makeNode(tag) {{
  return {{
    tagName: tag.toUpperCase(),
    isConnected: true,
    dataset: {{}},
    className: '',
    closest() {{ return null; }},
    querySelector() {{ return null; }},
    addEventListener() {{}},
    removeEventListener() {{}},
    appendChild() {{}},
  }};
}}

let domHandlersSpec = null;
class FakeEditorView {{
  constructor(cfg) {{
    this._doc = cfg.state.doc;
    this._head = 0;
    this.contentDOM = makeNode('div');
    this.dom = makeNode('div');
    this.state = {{
      doc: {{ toString: () => this._doc }},
      selection: {{ main: {{ empty: true, head: 0, from: 0, to: 0 }} }},
    }};
  }}
  posAtCoords() {{ return this._head; }}
  focus() {{}}
  destroy() {{}}
  dispatch(tr) {{
    if (tr.changes) {{
      this._doc = this._doc.slice(0, tr.changes.from) + tr.changes.insert + this._doc.slice(tr.changes.to);
    }}
    if (tr.selection) {{
      this._head = tr.selection.anchor;
    }}
    this.state = {{
      doc: {{ toString: () => this._doc }},
      selection: {{ main: {{ empty: true, head: this._head, from: this._head, to: this._head }} }},
    }};
  }}
}}
FakeEditorView.theme = () => ({{}});
FakeEditorView.lineWrapping = {{}};
FakeEditorView.domEventHandlers = (spec) => {{ domHandlersSpec = spec; return {{}}; }};
FakeEditorView.updateListener = {{ of: () => ({{}}) }};

class FakeFormData {{
  constructor() {{ this.entries = []; }}
  append(k, v, name) {{ this.entries.push({{ k, v, name }}); }}
}}

const toasts = [];
const resolvers = [];

const sandbox = {{
  FormData: FakeFormData,
  window: {{
    SemPKM: {{
      showToast: (msg) => toasts.push(msg),
      apiFetch: () => new Promise((res, rej) => {{
        resolvers.push({{ res, rej }});
      }}),
    }},
    CM_Markdown: {{
      EditorView: FakeEditorView,
      EditorState: {{ create: (c) => c }},
      keymap: {{ of: () => ({{}}) }},
      basicSetup: {{}},
      markdown: () => ({{}}),
    }},
  }},
  document: {{
    body: makeNode('body'),
    getElementById: () => makeNode('div'),
    createElement: (t) => makeNode(t),
  }},
  setTimeout,
  clearTimeout,
  console,
}};
sandbox.globalThis = sandbox;
vm.runInNewContext({json.dumps(commonjs_src)}, sandbox);

function makeOkResp(hexId) {{
  return {{
    ok: true,
    json: async () => ({{
      id: hexId,
      filename: 'pasted-image.png',
      url: '/browser/attachments/' + hexId + '/pasted-image.png',
    }}),
  }};
}}

function make413Err() {{
  const err = new Error('Request failed (413)');
  err.status = 413;
  err.body = JSON.stringify({{ detail: 'Image exceeds maximum allowed size of 10 MB.' }});
  return err;
}}

(async () => {{
  // Case A: Two unnamed image/png pastes, >=64 chars inserted above #1, upload #2 resolves BEFORE upload #1
  const viewA = sandbox.window.SemPKM.initEditor('ed-a', '\\nSECOND:', 'urn:test:a');
  viewA._head = 0;
  viewA.state.selection.main = {{ empty: true, head: 0, from: 0, to: 0 }};
  domHandlersSpec.paste({{
    clipboardData: {{
      files: [],
      items: [{{ kind: 'file', type: 'image/png', getAsFile: () => ({{ name: '', type: 'image/png', size: 100 }}) }}],
    }},
    preventDefault() {{}},
    stopPropagation() {{}},
  }}, viewA);

  const endA = viewA.state.doc.toString().length;
  viewA._head = endA;
  viewA.state.selection.main = {{ empty: true, head: endA, from: endA, to: endA }};
  domHandlersSpec.paste({{
    clipboardData: {{
      files: [],
      items: [{{ kind: 'file', type: 'image/png', getAsFile: () => ({{ name: '', type: 'image/png', size: 200 }}) }}],
    }},
    preventDefault() {{}},
    stopPropagation() {{}},
  }}, viewA);

  // Insert >=64 chars above placeholder #1 while both uploads are in flight
  const prefixA = 'PREFIX_' + 'X'.repeat(72) + '\\n';
  viewA.dispatch({{ changes: {{ from: 0, to: 0, insert: prefixA }} }});

  // Resolve upload #2 first, then upload #1
  resolvers[1].res(makeOkResp('22222222222222222222222222222222'));
  await new Promise((r) => setTimeout(r, 15));
  const docAMid = viewA.state.doc.toString();

  resolvers[0].res(makeOkResp('11111111111111111111111111111111'));
  await new Promise((r) => setTimeout(r, 15));
  const docAFinal = viewA.state.doc.toString();

  // Case B: Two unnamed image/png pastes, >=64 chars inserted above #1, upload #2 fails (413) BEFORE upload #1 resolves
  const viewB = sandbox.window.SemPKM.initEditor('ed-b', '\\nSECOND:', 'urn:test:b');
  viewB._head = 0;
  viewB.state.selection.main = {{ empty: true, head: 0, from: 0, to: 0 }};
  domHandlersSpec.paste({{
    clipboardData: {{
      files: [],
      items: [{{ kind: 'file', type: 'image/png', getAsFile: () => ({{ name: '', type: 'image/png', size: 100 }}) }}],
    }},
    preventDefault() {{}},
    stopPropagation() {{}},
  }}, viewB);

  const endB = viewB.state.doc.toString().length;
  viewB._head = endB;
  viewB.state.selection.main = {{ empty: true, head: endB, from: endB, to: endB }};
  domHandlersSpec.paste({{
    clipboardData: {{
      files: [],
      items: [{{ kind: 'file', type: 'image/png', getAsFile: () => ({{ name: '', type: 'image/png', size: 11 * 1024 * 1024 }}) }}],
    }},
    preventDefault() {{}},
    stopPropagation() {{}},
  }}, viewB);

  const prefixB = 'FIRST_SECTION_' + 'A'.repeat(64) + '\\n';
  viewB.dispatch({{ changes: {{ from: 0, to: 0, insert: prefixB }} }});

  // Upload #2 rejects with 413 before upload #1 resolves
  resolvers[3].rej(make413Err());
  await new Promise((r) => setTimeout(r, 15));
  const docBMid = viewB.state.doc.toString();

  // Now upload #1 resolves
  resolvers[2].res(makeOkResp('33333333333333333333333333333333'));
  await new Promise((r) => setTimeout(r, 15));
  const docBFinal = viewB.state.doc.toString();

  // Case C: Single multi-file drop of two unnamed image/png files, >=64 chars inserted above #1, out-of-order resolution
  const viewC = sandbox.window.SemPKM.initEditor('ed-c', '', 'urn:test:c');
  viewC._head = 0;
  viewC.state.selection.main = {{ empty: true, head: 0, from: 0, to: 0 }};
  domHandlersSpec.drop({{
    clientX: 5,
    clientY: 5,
    dataTransfer: {{
      files: [
        {{ name: '', type: 'image/png', size: 50 }},
        {{ name: '', type: 'image/png', size: 60 }},
      ],
      items: [],
    }},
    preventDefault() {{}},
    stopPropagation() {{}},
  }}, viewC);

  const prefixC = 'HEADER_' + 'C'.repeat(70) + '\\n';
  viewC.dispatch({{ changes: {{ from: 0, to: 0, insert: prefixC }} }});

  resolvers[5].res(makeOkResp('55555555555555555555555555555555'));
  await new Promise((r) => setTimeout(r, 15));
  resolvers[4].res(makeOkResp('44444444444444444444444444444444'));
  await new Promise((r) => setTimeout(r, 15));
  const docCFinal = viewC.state.doc.toString();

  console.log(JSON.stringify({{
    prefixA,
    docAMid,
    docAFinal,
    prefixB,
    docBMid,
    docBFinal,
    prefixC,
    docCFinal,
    toasts,
  }}));
}})();
"""
        proc = subprocess.run(
            ["node", "-e", script],
            check=True,
            capture_output=True,
            text=True,
        )
        out = json.loads(proc.stdout)

        # Case A: out-of-order resolution keeps each URL at its own slot
        assert out["docAMid"] == (
            out["prefixA"]
            + "![Uploading pasted-image.png (#1)...]()\nSECOND:"
            + "![pasted-image](/browser/attachments/22222222222222222222222222222222/pasted-image.png)"
        )
        assert out["docAFinal"] == (
            out["prefixA"]
            + "![pasted-image](/browser/attachments/11111111111111111111111111111111/pasted-image.png)"
            + "\nSECOND:"
            + "![pasted-image](/browser/attachments/22222222222222222222222222222222/pasted-image.png)"
        )

        # Case B: upload #2 413 deletes ONLY placeholder #2; upload #1 stays intact and resolves in place
        assert out["docBMid"] == (
            out["prefixB"]
            + "![Uploading pasted-image.png (#3)...]()\nSECOND:"
        )
        assert out["docBFinal"] == (
            out["prefixB"]
            + "![pasted-image](/browser/attachments/33333333333333333333333333333333/pasted-image.png)"
            + "\nSECOND:"
        )
        assert out["toasts"] == ["Image exceeds maximum allowed size of 10 MB."]

        # Case C: single multi-file drop of two unnamed images resolves in exact order despite reverse response
        assert out["docCFinal"] == (
            out["prefixC"]
            + "![pasted-image](/browser/attachments/44444444444444444444444444444444/pasted-image.png)\n"
            + "![pasted-image](/browser/attachments/55555555555555555555555555555555/pasted-image.png)"
        )
