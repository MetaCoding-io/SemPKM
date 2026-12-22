"""Single source of truth for platform SemVer version and optional git dev build info."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

__version__ = "2.10.5"

_BUILD_META_PATH = Path(__file__).resolve().with_name("_build_meta.json")
_meta_cache: tuple[str, tuple[int, int] | None, dict[str, Any]] | None = None


def _load_build_meta(meta_path: Path | None = None) -> dict[str, Any]:
    """Read and stat-cache ``_build_meta.json`` when present."""
    global _meta_cache
    target = meta_path or _BUILD_META_PATH
    try:
        st = target.stat()
        sig: tuple[int, int] | None = (st.st_mtime_ns, st.st_size)
    except OSError:
        sig = None

    if _meta_cache is not None and _meta_cache[0] == str(target) and _meta_cache[1] == sig:
        return dict(_meta_cache[2])

    parsed: dict[str, Any] = {}
    if sig is not None:
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                parsed = raw
        except (OSError, ValueError):
            parsed = {}

    _meta_cache = (str(target), sig, parsed)
    return dict(parsed)


def get_build_info(
    base_version: str | None = None,
    *,
    meta_path: Path | None = None,
) -> dict[str, Any]:
    """Return strict SemVer plus UI-friendly dev build metadata when on a dev branch.

    ``Settings.app_version`` remains strict SemVer (``"2.7.0"``) for app-platform
    ``packaging.specifiers.SpecifierSet`` checks, MCP, and OpenAPI, while UI surfaces
    render ``display_version`` (e.g., ``"2.7.0-dev.7+4c49de16"`` on ``develop`` and
    clean ``"2.7.0"`` on ``main`` / tagged release images).
    """
    ver = base_version or __version__
    meta = _load_build_meta(meta_path)

    channel = (os.environ.get("SEMPKM_CHANNEL") or meta.get("channel") or "release").strip()
    git_sha = (os.environ.get("SEMPKM_GIT_SHA") or meta.get("git_sha") or "").strip() or None
    branch = meta.get("branch")
    ahead_env = os.environ.get("SEMPKM_COMMITS_AHEAD")
    if ahead_env is not None:
        try:
            ahead = max(0, int(ahead_env))
        except ValueError:
            ahead = 0
    else:
        try:
            ahead = max(0, int(meta.get("commits_ahead_of_main", 0)))
        except (TypeError, ValueError):
            ahead = 0

    if channel == "dev":
        compact_version = f"{ver}-dev.{ahead}" if ahead > 0 else f"{ver}-dev"
        display_version = f"{compact_version}+{git_sha}" if git_sha else compact_version
    else:
        compact_version = ver
        display_version = ver

    return {
        "version": ver,
        "display_version": display_version,
        "compact_version": compact_version,
        "channel": channel,
        "git_sha": git_sha,
        "branch": branch,
        "commits_ahead": ahead,
    }
