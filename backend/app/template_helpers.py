"""Jinja2 template helpers for asset URL resolution.

In production (Docker build): manifest.json maps logical names to content-hashed filenames.
In development (volume mounts): no manifest exists, paths return original dev locations.

Decision D270: JSON manifest + Jinja2 filter
Decision D275: manifest file presence is the dev/prod signal
"""

import json
import logging
import os
from pathlib import Path

from jinja2 import pass_context

logger = logging.getLogger(__name__)

# Search paths for the asset manifest (checked in order):
# 1. ASSET_MANIFEST_PATH env var (explicit override, e.g. for tests)
# 2. /app/frontend_assets/manifest.json (Docker shared volume between frontend→api)
# 3. /usr/share/nginx/html/assets/manifest.json (same-container, won't exist for API)
_MANIFEST_SEARCH_PATHS = [
    "/app/frontend_assets/manifest.json",
    "/usr/share/nginx/html/assets/manifest.json",
]
_MANIFEST_PATH_OVERRIDE = os.environ.get("ASSET_MANIFEST_PATH")

_manifest: dict[str, str] | None = None
_manifest_loaded: bool = False
_manifest_path: str | None = None
_manifest_stat: tuple[int, int, int] | None = None  # (st_mtime_ns, st_size, st_ino)
_last_failed_stat: tuple[str, int, int, int] | None = None  # (path, mtime_ns, size, ino)


def _candidate_paths() -> list[str]:
    """Build manifest candidate list: env var override first, then search paths."""
    candidates: list[str] = []
    if _MANIFEST_PATH_OVERRIDE:
        candidates.append(_MANIFEST_PATH_OVERRIDE)
    candidates.extend(_MANIFEST_SEARCH_PATHS)
    return candidates


def _reset_manifest_cache() -> None:
    """Reset all module-level manifest cache state (primarily for tests)."""
    global _manifest, _manifest_loaded, _manifest_path, _manifest_stat, _last_failed_stat
    _manifest = None
    _manifest_loaded = False
    _manifest_path = None
    _manifest_stat = None
    _last_failed_stat = None


def _load_manifest() -> dict[str, str] | None:
    """Load or hot-reload the asset manifest from disk.

    Checks ASSET_MANIFEST_PATH env var first (if set), then searches
    _MANIFEST_SEARCH_PATHS in order. Caches the parsed dict keyed by
    (path, st_mtime_ns, st_size, st_ino) so that:
    - Steady-state requests do only a cheap stat() check with zero JSON parsing.
    - When the frontend container updates the shared volume after API startup
      (e.g. `docker compose up -d --build`), the new manifest is picked up
      automatically without restarting the API container.
    - On transient read/JSON errors during a concurrent update, the last known
      valid manifest is preserved rather than falling back to broken dev URLs.
    - If the manifest file is removed, falls back cleanly to dev mode.
    """
    global _manifest, _manifest_loaded, _manifest_path, _manifest_stat, _last_failed_stat

    was_loaded_before = _manifest_loaded
    had_previous_manifest = _manifest is not None
    previous_manifest = _manifest
    previous_path = _manifest_path
    previous_stat = _manifest_stat

    candidates = _candidate_paths()

    # Fast path: disk-backed manifest is still the highest-priority existing file
    # and its (mtime_ns, size, ino) signature is unchanged.
    if _manifest_loaded and _manifest_path is not None:
        for candidate_path in candidates:
            try:
                st = os.stat(candidate_path)
            except FileNotFoundError:
                continue
            except OSError:
                break
            if (
                candidate_path == _manifest_path
                and (st.st_mtime_ns, st.st_size, st.st_ino) == _manifest_stat
            ):
                return _manifest
            break

    # Preserve directly injected in-memory manifests (used in unit tests) when
    # no real manifest file exists at any candidate path on disk.
    if _manifest_loaded and _manifest is not None and _manifest_path is None:
        any_exists = False
        for candidate_path in candidates:
            try:
                os.stat(candidate_path)
                any_exists = True
                break
            except OSError:
                continue
        if not any_exists:
            return _manifest

    _manifest_loaded = True
    saw_transient_failure = False

    for candidate_path in candidates:
        try:
            st = os.stat(candidate_path)
        except FileNotFoundError:
            continue
        except OSError as exc:
            logger.warning(
                "Could not stat asset manifest at %s: %s", candidate_path, exc
            )
            saw_transient_failure = True
            continue

        sig = (st.st_mtime_ns, st.st_size, st.st_ino)
        if candidate_path == _manifest_path and sig == _manifest_stat:
            return _manifest

        failed_sig = (candidate_path, sig[0], sig[1], sig[2])
        if _last_failed_stat == failed_sig:
            saw_transient_failure = True
            continue

        manifest_path = Path(candidate_path)
        try:
            data = manifest_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            continue
        except OSError as exc:
            logger.warning(
                "Could not read asset manifest at %s: %s", candidate_path, exc
            )
            _last_failed_stat = failed_sig
            saw_transient_failure = True
            continue

        try:
            parsed = json.loads(data)
        except (json.JSONDecodeError, ValueError) as exc:
            logger.warning(
                "Invalid JSON in asset manifest at %s: %s", candidate_path, exc
            )
            _last_failed_stat = failed_sig
            saw_transient_failure = True
            continue

        if not isinstance(parsed, dict):
            logger.warning(
                "Asset manifest at %s is not a JSON object (got %s)",
                candidate_path,
                type(parsed).__name__,
            )
            _last_failed_stat = failed_sig
            saw_transient_failure = True
            continue

        was_reload = had_previous_manifest and (
            candidate_path != previous_path or sig != previous_stat
        )
        _manifest = parsed
        _manifest_path = candidate_path
        _manifest_stat = sig
        _last_failed_stat = None
        logger.info(
            "%s asset manifest from %s (%d entries)",
            "Reloaded" if was_reload else "Loaded",
            candidate_path,
            len(_manifest),
        )
        return _manifest

    # Preserve last known valid manifest on transient read/parse failures.
    if saw_transient_failure and had_previous_manifest:
        _manifest = previous_manifest
        _manifest_path = previous_path
        _manifest_stat = previous_stat
        return _manifest

    if had_previous_manifest:
        logger.info(
            "Asset manifest removed from %s — falling back to dev mode",
            previous_path,
        )
    elif not was_loaded_before and not saw_transient_failure:
        logger.info(
            "Asset manifest not found at any search path — running in dev mode"
        )
    _manifest = None
    _manifest_path = None
    _manifest_stat = None
    return None


def asset_url(name: str) -> str:
    """Resolve a logical asset name to a URL path.

    With manifest (production): returns /assets/<hashed-filename>
    Without manifest (dev):     returns /js/<name>, /css/<name>, or /<name>
    """
    if not name:
        return ""

    manifest = _load_manifest()

    # Production mode: manifest available and contains this key
    if manifest is not None and name in manifest:
        return f"/assets/{manifest[name]}"

    # Dev mode fallback: route by extension
    if name.endswith(".js"):
        return f"/js/{name}"
    if name.endswith(".css"):
        return f"/css/{name}"

    return f"/{name}"


def is_asset_manifest_available() -> bool:
    """Return True if a valid asset manifest is currently available."""
    return _load_manifest() is not None


class _DynamicManifestFlag:
    """Jinja2 global proxy whose truthiness reflects live manifest availability."""

    def __bool__(self) -> bool:
        return is_asset_manifest_available()

    def __repr__(self) -> str:
        return f"<DynamicManifestFlag available={bool(self)}>"


_DYNAMIC_MANIFEST_FLAG = _DynamicManifestFlag()


@pass_context
def _asset_url_filter(_ctx, name: str) -> str:
    """Jinja filter wrapper for :func:`asset_url`.

    ``pass_context`` is load-bearing: Jinja's compile-time optimizer
    constant-folds plain filters applied to literals, so
    ``{{ 'workspace.css' | asset_url }}`` would be evaluated once when the
    template is first compiled and the hashed URL baked into the cached
    template — defeating manifest hot-reload after a frontend rebuild (pages
    keep requesting pruned hashes and 404). Context filters are never folded.
    """
    return asset_url(name)


def init_template_helpers(app) -> None:
    """Register asset helpers on the app's Jinja2 environment.

    Call after templates are configured on app.state.templates.
    """
    manifest = _load_manifest()

    from app._version import get_build_info
    from app.config import settings
    from app.middleware.csp import get_csp_nonce

    env = app.state.templates.env
    env.filters["asset_url"] = _asset_url_filter
    env.globals["asset_manifest_available"] = _DYNAMIC_MANIFEST_FLAG
    env.globals["csp_nonce"] = get_csp_nonce
    env.globals["app_version"] = lambda: settings.app_version
    env.globals["app_build_info"] = lambda: get_build_info(settings.app_version)

    mode = "production" if manifest is not None else "development"
    logger.info("Asset template helpers registered (mode=%s)", mode)
