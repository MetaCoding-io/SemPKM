"""Unit & workflow tests for declarative PR release automation and dev build stamps."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from app._version import __version__, get_build_info
from app.config import settings

REPO_ROOT = Path(__file__).resolve().parents[2]
PREPARE_SCRIPT = REPO_ROOT / "scripts" / "prepare_release.py"
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"


def _load_prepare_release():
    spec = importlib.util.spec_from_file_location("prepare_release", PREPARE_SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_compute_release_plan_variants():
    mod = _load_prepare_release()

    p_patch = mod.compute_release_plan("2.7.0", "2.7.0", "patch", None)
    assert p_patch["target_version"] == "2.7.1"
    assert p_patch["already_prepared"] is False
    assert p_patch["version_changed"] is True

    p_minor = mod.compute_release_plan("2.7.0", "2.7.0", "minor", None)
    assert p_minor["target_version"] == "2.8.0"

    p_major = mod.compute_release_plan("2.7.0", "2.7.0", "major", None)
    assert p_major["target_version"] == "3.0.0"

    # Already bumped ahead of main baseline (e.g., develop=2.7.0 vs main=2.6.0)
    p_ahead = mod.compute_release_plan("2.7.0", "2.6.0", "patch", None)
    assert p_ahead["target_version"] == "2.7.0"
    assert p_ahead["already_prepared"] is True
    assert p_ahead["version_changed"] is False

    # Explicit target_version override
    p_explicit = mod.compute_release_plan("2.7.0", "2.6.0", "patch", "3.0.0")
    assert p_explicit["target_version"] == "3.0.0"
    assert p_explicit["version_changed"] is True

    # Target downgrade or equal to baseline must fail
    with pytest.raises(ValueError, match="greater than base"):
        mod.compute_release_plan("2.7.0", "2.7.0", "patch", "2.5.0")


def test_set_release_bump_is_monotonic_unless_forced(tmp_path: Path):
    mod = _load_prepare_release()
    mod.write_release_config(tmp_path, {"bump": "patch", "target_version": None})

    cfg = mod.set_release_bump(tmp_path, "minor")
    assert cfg["bump"] == "minor"

    # Lower bump does not overwrite higher bump unless --force is passed
    cfg = mod.set_release_bump(tmp_path, "patch")
    assert cfg["bump"] == "minor"

    cfg = mod.set_release_bump(tmp_path, "major")
    assert cfg["bump"] == "major"

    cfg = mod.set_release_bump(tmp_path, "patch", force=True)
    assert cfg["bump"] == "patch"


def test_get_build_info_release_vs_dev_channels(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("SEMPKM_CHANNEL", raising=False)
    monkeypatch.delenv("SEMPKM_GIT_SHA", raising=False)
    monkeypatch.delenv("SEMPKM_COMMITS_AHEAD", raising=False)

    assert settings.app_version == __version__

    rel_meta = tmp_path / "release_meta.json"
    rel_meta.write_text(
        json.dumps({"branch": "main", "git_sha": "deadbeef", "commits_ahead_of_main": 0, "channel": "release"}),
        encoding="utf-8",
    )
    rel_info = get_build_info("2.7.0", meta_path=rel_meta)
    assert rel_info["version"] == "2.7.0"
    assert rel_info["compact_version"] == "2.7.0"
    assert rel_info["display_version"] == "2.7.0"
    assert rel_info["channel"] == "release"

    dev_meta = tmp_path / "dev_meta.json"
    dev_meta.write_text(
        json.dumps({"branch": "develop", "git_sha": "abc12345", "commits_ahead_of_main": 6, "channel": "dev"}),
        encoding="utf-8",
    )
    dev_info = get_build_info("2.7.0", meta_path=dev_meta)
    assert dev_info["version"] == "2.7.0"
    assert dev_info["compact_version"] == "2.7.0-dev.6"
    assert dev_info["display_version"] == "2.7.0-dev.6+abc12345"
    assert dev_info["channel"] == "dev"
    assert dev_info["git_sha"] == "abc12345"

    # Missing file falls back safely to clean release version
    missing_info = get_build_info("2.7.0", meta_path=tmp_path / "nonexistent.json")
    assert missing_info["display_version"] == "2.7.0"
    assert missing_info["channel"] == "release"


def test_github_release_workflows_valid_yaml_and_cli_check():
    prep = yaml.safe_load((WORKFLOWS_DIR / "prepare-release.yml").read_text(encoding="utf-8"))
    pub = yaml.safe_load((WORKFLOWS_DIR / "publish-release.yml").read_text(encoding="utf-8"))

    # Note: PyYAML parses unquoted YAML 1.1 `on` key as boolean True
    prep_on = prep.get("on") if "on" in prep else prep.get(True)
    pub_on = pub.get("on") if "on" in pub else pub.get(True)

    assert "pull_request" in prep_on
    assert prep_on["pull_request"]["branches"] == ["main"]
    assert prep["permissions"]["contents"] == "write"
    assert prep["permissions"]["pull-requests"] == "write"
    prep_yaml_text = (WORKFLOWS_DIR / "prepare-release.yml").read_text(encoding="utf-8")
    assert "scripts/prepare_release.py" in prep_yaml_text

    assert "push" in pub_on
    assert pub_on["push"]["branches"] == ["main"]
    assert pub["permissions"]["contents"] == "write"
    pub_yaml_text = (WORKFLOWS_DIR / "publish-release.yml").read_text(encoding="utf-8")
    assert "git tag -a" in pub_yaml_text
    assert "gh release create" in pub_yaml_text

    proc = subprocess.run(
        [sys.executable, str(PREPARE_SCRIPT), "--base-ref", "origin/main", "--check"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert f"Current: v{__version__}" in proc.stdout
    assert "Target: v" in proc.stdout
