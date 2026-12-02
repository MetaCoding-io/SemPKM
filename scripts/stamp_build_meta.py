#!/usr/bin/env python3
"""Stamp git branch/SHA/distance build metadata into backend/app/_build_meta.json.

Invoked automatically by git hooks (.githooks/post-commit, post-merge,
post-checkout) and scripts/worktree.py so dev stacks report
``<version>-dev.<N>+<sha>`` while release builds on ``main`` (or tagged commits)
report clean ``<version>``.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
VERSION_ASSIGN_RE = re.compile(r'^__version__\s*=\s*"([^"]+)"', re.MULTILINE)


def _git(repo_root: Path, *args: str) -> str | None:
    proc = subprocess.run(
        ["git", *args],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def _read_version(repo_root: Path) -> str:
    ver_file = repo_root / "backend" / "app" / "_version.py"
    if not ver_file.exists():
        return "0.0.0"
    m = VERSION_ASSIGN_RE.search(ver_file.read_text(encoding="utf-8"))
    return m.group(1) if m else "0.0.0"


def collect_build_meta(repo_root: Path) -> dict[str, Any] | None:
    """Inspect git state in *repo_root* and compute build metadata payload."""
    git_sha = _git(repo_root, "rev-parse", "--short=8", "HEAD")
    if not git_sha:
        return None

    branch = _git(repo_root, "symbolic-ref", "--quiet", "--short", "HEAD") or "HEAD"
    tags_raw = _git(repo_root, "tag", "--points-at", "HEAD") or ""
    tags_at_head = {t.strip() for t in tags_raw.splitlines() if t.strip()}
    version = _read_version(repo_root)

    ahead = 0
    for base in ("main", "origin/main"):
        count_raw = _git(repo_root, "rev-list", "--count", f"{base}..HEAD")
        if count_raw is not None:
            try:
                ahead = int(count_raw)
                break
            except ValueError:
                pass

    is_release = branch == "main" or f"v{version}" in tags_at_head
    channel = "release" if is_release else "dev"

    return {
        "branch": branch,
        "git_sha": git_sha,
        "commits_ahead_of_main": ahead,
        "channel": channel,
    }


def stamp_build_meta(repo_root: Path, *, quiet: bool = False) -> bool:
    """Write ``backend/app/_build_meta.json`` when metadata changes."""
    payload = collect_build_meta(repo_root)
    if payload is None:
        return False

    out_path = repo_root / "backend" / "app" / "_build_meta.json"
    encoded = json.dumps(payload, indent=2) + "\n"
    if out_path.exists() and out_path.read_text(encoding="utf-8") == encoded:
        if not quiet:
            print(f"{out_path}: unchanged ({payload['channel']} @ {payload['git_sha']})")
        return False

    tmp_path = out_path.with_suffix(".json.tmp")
    tmp_path.write_text(encoded, encoding="utf-8")
    tmp_path.replace(out_path)
    if not quiet:
        print(f"Stamped {out_path}: {payload}")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stamp git build metadata for SemPKM UI/health")
    parser.add_argument("--repo", type=Path, default=REPO_ROOT, help="Repository or worktree root")
    parser.add_argument("--quiet", action="store_true", help="Suppress output")
    args = parser.parse_args(argv)
    stamp_build_meta(args.repo.resolve(), quiet=args.quiet)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
