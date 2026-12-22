"""Strict Content-Security-Policy middleware with per-request cryptographic nonces.

Generates a fresh 128-bit URL-safe nonce per request, exposes it to Jinja
templates via ``get_csp_nonce()`` (so ``base.html`` / ``base_embed.html`` can
populate ``<meta name="csp-nonce">`` and ``<meta name="htmx-config">``),
automatically attaches ``nonce="..."`` to inline ``<script>`` tags in HTML
responses, and emits a strict ``Content-Security-Policy`` header without
``'unsafe-inline'`` in ``script-src``.
"""

from __future__ import annotations

import re
import secrets
from contextvars import ContextVar

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response, StreamingResponse

_csp_nonce_var: ContextVar[str] = ContextVar("csp_nonce", default="")

# Routes whose CSP is intentionally managed by nginx (Swagger UI / ReDoc CDN assets)
_BYPASS_PATHS = frozenset({"/docs", "/docs/oauth2-redirect", "/redoc"})

# Match complete <script ...>...</script> blocks so we only rewrite the opening
# tag and never touch "<script>" substrings inside JavaScript string literals.
_SCRIPT_BLOCK_RE = re.compile(
    r"(<script\b)([^>]*)(>)([\s\S]*?)(</script\s*>)",
    re.IGNORECASE,
)
_HAS_NONCE_RE = re.compile(r"\bnonce\s*=", re.IGNORECASE)
_HAS_SRC_RE = re.compile(r"\bsrc\s*=", re.IGNORECASE)
_JSON_TYPE_RE = re.compile(
    r"""\btype\s*=\s*["']application/(?:ld\+)?json["']""",
    re.IGNORECASE,
)


def get_csp_nonce() -> str:
    """Return the current request's CSP nonce (empty string outside a request)."""
    return _csp_nonce_var.get()


def _replay_enabled() -> bool:
    from app.monitoring.sentry import replay_enabled

    return replay_enabled()


def build_csp_header(nonce: str, *, allow_same_origin_framing: bool = False) -> str:
    """Build a strict Content-Security-Policy header using ``nonce``."""
    frame_ancestors = "'self'" if allow_same_origin_framing else "'none'"
    # Session replay compresses recordings in a blob: worker; only allow that when replay is on.
    worker_src = "worker-src 'self' blob:; " if _replay_enabled() else ""
    return (
        "default-src 'self'; "
        f"script-src 'self' 'nonce-{nonce}'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: https:; "
        "connect-src 'self'; "
        f"{worker_src}"
        "object-src 'none'; "
        "base-uri 'self'; "
        "form-action 'self'; "
        f"frame-ancestors {frame_ancestors}"
    )


def inject_script_nonces(html: str, nonce: str) -> str:
    """Inject ``nonce="..."`` onto inline executable ``<script>`` tags."""
    if "<script" not in html.lower():
        return html

    def _rewrite(match: re.Match[str]) -> str:
        open_tag, attrs, close_bracket, body, end_tag = match.groups()
        if _HAS_NONCE_RE.search(attrs) or _HAS_SRC_RE.search(attrs) or _JSON_TYPE_RE.search(attrs):
            return match.group(0)
        return f'{open_tag} nonce="{nonce}"{attrs}{close_bracket}{body}{end_tag}'

    return _SCRIPT_BLOCK_RE.sub(_rewrite, html)


class CSPMiddleware(BaseHTTPMiddleware):
    """Per-request nonce CSP middleware for FastAPI responses."""

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        path = request.url.path
        if path in _BYPASS_PATHS or path.startswith("/dav"):
            return await call_next(request)

        nonce = secrets.token_urlsafe(16)
        token = _csp_nonce_var.set(nonce)
        request.state.csp_nonce = nonce
        try:
            response = await call_next(request)
        finally:
            _csp_nonce_var.reset(token)

        allow_framing = path.startswith("/browser/")
        csp_value = build_csp_header(nonce, allow_same_origin_framing=allow_framing)
        content_type = response.headers.get("content-type", "")

        # Never buffer SSE or streaming responses; just attach the CSP header.
        if (
            isinstance(response, StreamingResponse)
            and "text/html" not in content_type.lower()
        ) or "text/event-stream" in content_type.lower():
            response.headers["Content-Security-Policy"] = csp_value
            return response

        if "text/html" not in content_type.lower():
            response.headers["Content-Security-Policy"] = csp_value
            return response

        # Read HTML body, inject nonces into inline <script> tags, and preserve
        # all multi-value headers (such as multiple Set-Cookie headers).
        body_bytes = b"".join([chunk async for chunk in response.body_iterator])
        try:
            html_text = body_bytes.decode("utf-8")
            rewritten = inject_script_nonces(html_text, nonce)
            new_body = rewritten.encode("utf-8")
        except UnicodeDecodeError:
            new_body = body_bytes

        new_response = Response(
            content=new_body,
            status_code=response.status_code,
            media_type=response.media_type,
        )
        # Copy all raw headers except content-length / content-security-policy
        new_response.raw_headers = [
            (k, v)
            for k, v in response.raw_headers
            if k.lower() not in (b"content-length", b"content-security-policy")
        ]
        new_response.headers["Content-Length"] = str(len(new_body))
        new_response.headers["Content-Security-Policy"] = csp_value
        return new_response
