"""Tests for .meta/backlog.json integrity and scripts/render_backlog.py."""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "render_backlog.py"
BACKLOG_JSON = REPO_ROOT / ".meta" / "backlog.json"
MANAGER_MD = REPO_ROOT / ".meta" / "MANAGER.md"
DASHBOARD_HTML = REPO_ROOT / ".meta" / "dashboard.html"
TOUR_MD = REPO_ROOT / "TOUR.md"


def _load_renderer():
    spec = importlib.util.spec_from_file_location("render_backlog", SCRIPT_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_backlog_json_schema_and_lane_references():
    data = json.loads(BACKLOG_JSON.read_text(encoding="utf-8"))
    lanes = set(data["lanes"].keys())
    assert lanes, "Expected at least one parallel lane definition"

    seen_ids: set[str] = set()
    valid_priorities = {"P0", "P1", "P2", "P3"}
    valid_statuses = {"open", "in_progress", "done", "deferred"}

    for item in data["items"]:
        assert item["id"] not in seen_ids, f"Duplicate item id: {item['id']}"
        seen_ids.add(item["id"])
        assert item["priority"] in valid_priorities, f"Invalid priority on {item['id']}"
        assert item["status"] in valid_statuses, f"Invalid status on {item['id']}"
        assert item["lane"] in lanes, f"Unknown lane {item['lane']!r} on {item['id']}"
        assert item["title"].strip(), f"Empty title on {item['id']}"


def test_backlog_tracks_platform_release_and_matches_single_source_version():
    from app._version import __version__

    data = json.loads(BACKLOG_JSON.read_text(encoding="utf-8"))
    release = data.get("release")
    assert isinstance(release, dict)
    assert release.get("current_version") == __version__
    assert re.fullmatch(r"v\d+\.\d+(?:\.\d+)?", release.get("last_git_tag") or "")
    assert isinstance(release.get("github_releases_published"), int)

    manager_text = MANAGER_MD.read_text(encoding="utf-8")
    assert "Platform Version & Releases" in manager_text
    assert f"v{__version__}" in manager_text


def test_parse_tour_sections_live():
    mod = _load_renderer()
    sections = mod.parse_tour_sections(TOUR_MD)
    assert len(sections) == 24
    total_checks = sum(done + opn for _, done, opn in sections)
    assert total_checks >= 150


def test_generated_manager_md_and_dashboard_html_are_up_to_date():
    proc = subprocess.run(
        ["python3", str(SCRIPT_PATH), "--check"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert MANAGER_MD.exists()
    assert DASHBOARD_HTML.exists()

    # Validate embedded JS syntax in generated dashboard.html
    html_text = DASHBOARD_HTML.read_text(encoding="utf-8")
    start = html_text.rfind("<script>")
    end = html_text.rfind("</script>")
    assert start != -1 and end > start
    js_src = html_text[start + len("<script>") : end]
    node_check = subprocess.run(
        ["node", "-e", "new Function(require('fs').readFileSync(0, 'utf8'));"],
        input=js_src,
        capture_output=True,
        text=True,
        check=False,
    )
    assert node_check.returncode == 0, node_check.stderr
