"""Tests enforcing single-source platform SemVer consistency and UI version hooks."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from packaging.version import Version

from app._version import __version__
from app.config import settings

REPO_ROOT = Path(__file__).resolve().parents[2]
PYPROJECT_PATH = REPO_ROOT / "backend" / "pyproject.toml"
UV_LOCK_PATH = REPO_ROOT / "backend" / "uv.lock"
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"


def test_version_single_source_matches_config_pyproject_and_lock():
    parsed = Version(__version__)
    assert str(parsed) == __version__
    assert re.fullmatch(r"\d+\.\d+\.\d+", __version__)
    assert parsed >= Version("2.7.0")
    assert settings.app_version == __version__

    pyproject = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
    assert pyproject["project"]["version"] == __version__

    uv_lock = tomllib.loads(UV_LOCK_PATH.read_text(encoding="utf-8"))
    pkg = next((p for p in uv_lock.get("package", []) if p.get("name") == "sempkm"), None)
    assert pkg is not None, "Expected sempkm package entry in uv.lock"
    assert pkg["version"] == __version__


def test_sidebar_and_health_templates_expose_version_hooks():
    sidebar = (TEMPLATES_DIR / "components" / "_sidebar.html").read_text(encoding="utf-8")
    assert 'data-testid="sidebar-version"' in sidebar
    assert 'data-testid="user-menu-version"' in sidebar
    assert 'href="/health/"' in sidebar
    assert 'data-action="hide-popover"' in sidebar
    assert "app_version" in sidebar

    health = (TEMPLATES_DIR / "health.html").read_text(encoding="utf-8")
    assert 'data-testid="health-app-version"' in health
    assert 'data-testid="health-config-version"' in health
    assert 'data-testid="health-api-version"' in health
    assert "__sempkmHealthSwapBound" in health
    assert not re.search(r"<script[^>]*>\s*\$", health)
