"""In-process static asset serving for self-contained cloud deployments.

When ``SERVE_STATIC_ASSETS`` is enabled (e.g. inside ``Dockerfile.cloud``),
FastAPI serves the built frontend bundles, raw static JS/CSS, favicons,
app-provided static files, and static HTML auth pages directly with full
header parity against ``frontend/nginx.conf``.
"""

from __future__ import annotations

import mimetypes
import os
from pathlib import Path, PurePosixPath

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import FileResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_REPO_ROOT = Path(__file__).resolve().parents[2]

STATIC_AUTH_PATHS = frozenset({"/login.html", "/setup.html", "/invite.html"})

STATIC_AUTH_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: https:; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)

_SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}

_MEDIA_TYPE_FALLBACKS: dict[str, str] = {
    ".js": "application/javascript",
    ".mjs": "application/javascript",
    ".css": "text/css",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".html": "text/html",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".map": "application/json",
}


def should_serve_static_assets() -> bool:
    """Return True when ``SERVE_STATIC_ASSETS`` env var is enabled."""
    return os.environ.get("SERVE_STATIC_ASSETS", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )


def _default_assets_dir() -> Path:
    baked = Path("/app/frontend_assets")
    if baked.is_dir():
        return baked
    return _REPO_ROOT / "frontend" / "dist"


def _default_static_dir() -> Path:
    baked = Path("/app/frontend_static")
    if baked.is_dir():
        return baked
    return _REPO_ROOT / "frontend" / "static"


def _default_app_static_dir() -> Path:
    return Path("/app/data/apps-static")


def _resolve_safe_file(base_dir: Path, rel_path: str) -> Path | None:
    """Resolve ``rel_path`` strictly beneath ``base_dir``, rejecting traversal."""
    if not rel_path or "\x00" in rel_path or "\\" in rel_path or rel_path.startswith("/"):
        return None
    posix_parts = PurePosixPath(rel_path).parts
    if not posix_parts or ".." in posix_parts:
        return None

    try:
        base_resolved = base_dir.resolve()
        target = (base_dir / rel_path).resolve()
    except (OSError, ValueError):
        return None

    if target == base_resolved or not target.is_relative_to(base_resolved):
        return None
    if not target.is_file():
        return None
    return target


def _guess_media_type(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in _MEDIA_TYPE_FALLBACKS:
        return _MEDIA_TYPE_FALLBACKS[suffix]
    guessed, _ = mimetypes.guess_type(path.name)
    return guessed or "application/octet-stream"


def _accepts_gzip(request: Request) -> bool:
    """Return True if the client advertises non-zero gzip acceptance."""
    accept_encoding = request.headers.get("accept-encoding", "")
    for item in accept_encoding.split(","):
        parts = [p.strip().lower() for p in item.split(";")]
        if not parts or parts[0] != "gzip":
            continue
        q_zero = any(
            p in ("q=0", "q=0.0", "q=0.00", "q=0.000") for p in parts[1:]
        )
        if not q_zero:
            return True
    return False


class StaticAuthCSPMiddleware:
    """Pure-ASGI middleware restoring static ``script-src 'self'`` CSP on auth pages.

    ``CSPMiddleware`` replaces ``Content-Security-Policy`` on all ``text/html``
    responses with a nonce policy. Adding this middleware outside ``CSPMiddleware``
    restores ``STATIC_AUTH_CSP`` on ``/login.html``, ``/setup.html``, and
    ``/invite.html`` without buffering bodies or touching SSE streams.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") not in STATIC_AUTH_PATHS:
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start" and message.get("status") == 200:
                headers = [
                    (k, v)
                    for k, v in message.get("headers", [])
                    if k.lower() != b"content-security-policy"
                ]
                headers.append(
                    (b"content-security-policy", STATIC_AUTH_CSP.encode("latin-1"))
                )
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_wrapper)


def register_cloud_static_routes(
    app: FastAPI,
    *,
    assets_dir: Path | None = None,
    static_dir: Path | None = None,
    app_static_dir: Path | None = None,
) -> None:
    """Register in-process static asset routes with nginx.conf header parity."""
    resolved_assets_dir = assets_dir if assets_dir is not None else _default_assets_dir()
    resolved_static_dir = static_dir if static_dir is not None else _default_static_dir()
    resolved_app_static_dir = (
        app_static_dir if app_static_dir is not None else _default_app_static_dir()
    )

    try:
        resolved_app_static_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

    router = APIRouter(include_in_schema=False)

    @router.get("/assets/{file_path:path}")
    async def serve_built_asset(file_path: str, request: Request) -> Response:
        target = _resolve_safe_file(resolved_assets_dir, file_path)
        if target is None:
            return Response(status_code=404)

        media_type = _guess_media_type(target)
        if not file_path.endswith(".gz") and _accepts_gzip(request):
            gz_target = _resolve_safe_file(resolved_assets_dir, f"{file_path}.gz")
            if gz_target is not None:
                return FileResponse(
                    gz_target,
                    media_type=media_type,
                    headers={
                        "Cache-Control": "public, max-age=31536000, immutable",
                        "Content-Encoding": "gzip",
                        "Vary": "Accept-Encoding",
                    },
                )

        return FileResponse(
            target,
            media_type=media_type,
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )

    @router.get("/css/{file_path:path}")
    async def serve_static_css(file_path: str) -> Response:
        target = _resolve_safe_file(resolved_static_dir / "css", file_path)
        if target is None:
            return Response(status_code=404)
        return FileResponse(
            target,
            media_type=_guess_media_type(target),
            headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
        )

    @router.get("/js/{file_path:path}")
    async def serve_static_js(file_path: str) -> Response:
        target = _resolve_safe_file(resolved_static_dir / "js", file_path)
        if target is None:
            return Response(status_code=404)
        return FileResponse(
            target,
            media_type=_guess_media_type(target),
            headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
        )

    @router.get("/fonts/{file_path:path}")
    async def serve_static_fonts(file_path: str) -> Response:
        target = _resolve_safe_file(resolved_static_dir / "fonts", file_path)
        if target is None:
            return Response(status_code=404)
        return FileResponse(
            target,
            media_type=_guess_media_type(target),
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )

    @router.get("/app-static/{file_path:path}")
    async def serve_app_static(file_path: str) -> Response:
        target = _resolve_safe_file(resolved_app_static_dir, file_path)
        if target is None:
            return Response(status_code=404)
        return FileResponse(
            target,
            media_type=_guess_media_type(target),
            headers={
                "Cache-Control": "no-cache",
                **_SECURITY_HEADERS,
            },
        )

    def _serve_favicon(filename: str) -> Response:
        target = _resolve_safe_file(resolved_static_dir, filename)
        if target is None:
            return Response(status_code=404)
        return FileResponse(
            target,
            media_type=_guess_media_type(target),
            headers={"Cache-Control": "public, max-age=86400"},
        )

    @router.get("/favicon.svg")
    async def serve_favicon_svg() -> Response:
        return _serve_favicon("favicon.svg")

    @router.get("/favicon-active.svg")
    async def serve_favicon_active_svg() -> Response:
        return _serve_favicon("favicon-active.svg")

    @router.get("/favicon.png")
    async def serve_favicon_png() -> Response:
        return _serve_favicon("favicon.png")

    @router.get("/apple-touch-icon.png")
    async def serve_apple_touch_icon() -> Response:
        return _serve_favicon("apple-touch-icon.png")

    @router.get("/favicon.ico")
    async def serve_favicon_ico() -> Response:
        return _serve_favicon("favicon.png")

    def _serve_auth_html(filename: str) -> Response:
        target = _resolve_safe_file(resolved_static_dir, filename)
        if target is None:
            return Response(status_code=404)
        return FileResponse(
            target,
            media_type="text/html",
            headers={
                "Cache-Control": "no-cache",
                "Content-Security-Policy": STATIC_AUTH_CSP,
                **_SECURITY_HEADERS,
            },
        )

    @router.get("/login.html")
    async def serve_login_html() -> Response:
        return _serve_auth_html("login.html")

    @router.get("/setup.html")
    async def serve_setup_html() -> Response:
        return _serve_auth_html("setup.html")

    @router.get("/invite.html")
    async def serve_invite_html() -> Response:
        return _serve_auth_html("invite.html")

    app.include_router(router)
