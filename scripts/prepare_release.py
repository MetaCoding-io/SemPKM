#!/usr/bin/env python3
"""File-driven SemVer release preparation helper for SemPKM.

Reads declarative release intent from ``.meta/release.json`` (``bump`` in
``patch|minor|major`` plus optional explicit ``target_version``), compares it
against the baseline release on ``main`` (or ``--base-ref``), and atomically
updates single-source version files when preparing a ``develop -> main`` PR:

- ``backend/app/_version.py``
- ``backend/pyproject.toml``
- ``backend/uv.lock``
- ``.meta/release.json`` (reset back to ``{"bump": "patch", "target_version": null}``)
- ``.meta/backlog.json`` + rendered ``.meta/MANAGER.md`` / ``.meta/dashboard.html``
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
RELEASE_CONFIG_REL = Path(".meta/release.json")
VERSION_FILE_REL = Path("backend/app/_version.py")
PYPROJECT_REL = Path("backend/pyproject.toml")
UV_LOCK_REL = Path("backend/uv.lock")
BACKLOG_JSON_REL = Path(".meta/backlog.json")
RENDER_SCRIPT_REL = Path("scripts/render_backlog.py")

BUMP_RANK: dict[str, int] = {"patch": 0, "minor": 1, "major": 2}
FLEX_SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)(?:\.(\d+))?$")
STRICT_SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
VERSION_ASSIGN_RE = re.compile(r'^(__version__\s*=\s*")([^"]+)(")', re.MULTILINE)
PYPROJECT_VERSION_RE = re.compile(r'^(version\s*=\s*")([^"]+)(")', re.MULTILINE)
CONFIG_VERSION_RE = re.compile(r'app_version:\s*str\s*=\s*"([^"]+)"')
UV_LOCK_PKG_RE = re.compile(
    r'(\[\[package\]\]\s*\nname\s*=\s*"sempkm"\s*\nversion\s*=\s*")([^"]+)(")',
    re.MULTILINE,
)


def parse_semver(text: str) -> tuple[int, int, int]:
    """Parse ``X.Y.Z``, ``vX.Y.Z``, or ``vX.Y`` into a 3-int tuple."""
    match = FLEX_SEMVER_RE.match(text.strip())
    if not match:
        raise ValueError(f"Invalid SemVer string: {text!r}")
    major = int(match.group(1))
    minor = int(match.group(2))
    patch = int(match.group(3) or 0)
    return (major, minor, patch)


def parse_strict_semver(text: str) -> tuple[int, int, int]:
    """Parse strict ``X.Y.Z`` into a 3-int tuple."""
    match = STRICT_SEMVER_RE.match(text.strip())
    if not match:
        raise ValueError(f"Expected strict X.Y.Z SemVer string, got {text!r}")
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def format_semver(parts: tuple[int, int, int]) -> str:
    return f"{parts[0]}.{parts[1]}.{parts[2]}"


def _run_git(repo_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )


def _git_ref_exists(repo_root: Path, ref: str) -> bool:
    proc = _run_git(repo_root, "rev-parse", "--verify", "--quiet", ref)
    return proc.returncode == 0


def read_current_version(repo_root: Path) -> str:
    """Read ``__version__`` from ``backend/app/_version.py``."""
    text = (repo_root / VERSION_FILE_REL).read_text(encoding="utf-8")
    match = VERSION_ASSIGN_RE.search(text)
    if not match:
        raise RuntimeError(f"Could not find __version__ assignment in {VERSION_FILE_REL}")
    return match.group(2)


def read_release_config(repo_root: Path) -> dict[str, Any]:
    """Load and validate ``.meta/release.json``."""
    cfg_path = repo_root / RELEASE_CONFIG_REL
    if not cfg_path.exists():
        return {"bump": "patch", "target_version": None}
    raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{RELEASE_CONFIG_REL} must contain a JSON object")
    bump = str(raw.get("bump", "patch")).lower()
    if bump not in BUMP_RANK:
        raise ValueError(f"Invalid bump {bump!r} in {RELEASE_CONFIG_REL}; expected patch, minor, or major")
    target = raw.get("target_version")
    if target is not None:
        if not isinstance(target, str):
            raise ValueError(f"target_version in {RELEASE_CONFIG_REL} must be a string or null")
        parse_strict_semver(target)
    return {"bump": bump, "target_version": target}


def write_release_config(repo_root: Path, cfg: dict[str, Any]) -> None:
    cfg_path = repo_root / RELEASE_CONFIG_REL
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")


def set_release_bump(repo_root: Path, bump: str, *, force: bool = False) -> dict[str, Any]:
    """Set desired SemVer bump in ``.meta/release.json`` (monotonic unless forced)."""
    norm = bump.strip().lower()
    if norm not in BUMP_RANK:
        raise ValueError(f"Invalid bump {bump!r}; expected patch, minor, or major")
    cfg = read_release_config(repo_root)
    cur = cfg["bump"]
    if force or BUMP_RANK[norm] > BUMP_RANK[cur]:
        cfg["bump"] = norm
        write_release_config(repo_root, cfg)
    return cfg


def set_release_target_version(repo_root: Path, version: str | None) -> dict[str, Any]:
    """Set or clear explicit ``target_version`` in ``.meta/release.json``."""
    if version is not None:
        parse_strict_semver(version)
    cfg = read_release_config(repo_root)
    cfg["target_version"] = version
    write_release_config(repo_root, cfg)
    return cfg


def resolve_base_version(repo_root: Path, base_ref: str = "origin/main") -> tuple[str, str]:
    """Determine the highest shipped SemVer baseline on ``base_ref`` (or fallback ``main``).

    Returns ``(resolved_ref, version_str)``. Inspecting both git tags merged into
    ``base_ref`` and the committed version file on ``base_ref`` avoids regressions
    when historical tags sit outside a pruned history graph.
    """
    ref = base_ref
    if not _git_ref_exists(repo_root, ref):
        fallback = "main" if base_ref != "main" else "HEAD"
        if _git_ref_exists(repo_root, fallback):
            ref = fallback
        else:
            return (ref, "0.0.0")

    candidates: list[tuple[int, int, int]] = []

    ver_proc = _run_git(repo_root, "show", f"{ref}:{VERSION_FILE_REL.as_posix()}")
    if ver_proc.returncode == 0:
        m = VERSION_ASSIGN_RE.search(ver_proc.stdout)
        if m:
            try:
                candidates.append(parse_semver(m.group(2)))
            except ValueError:
                pass

    cfg_proc = _run_git(repo_root, "show", f"{ref}:backend/app/config.py")
    if cfg_proc.returncode == 0:
        m = CONFIG_VERSION_RE.search(cfg_proc.stdout)
        if m:
            try:
                candidates.append(parse_semver(m.group(1)))
            except ValueError:
                pass

    tag_proc = _run_git(repo_root, "tag", "--merged", ref, "v*")
    if tag_proc.returncode == 0:
        for line in tag_proc.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                candidates.append(parse_semver(line))
            except ValueError:
                continue

    if not candidates:
        return (ref, "0.0.0")
    return (ref, format_semver(max(candidates)))


def compute_release_plan(
    current_version: str,
    base_version: str,
    bump: str,
    target_version: str | None,
) -> dict[str, Any]:
    """Compute target release version and whether files need updating."""
    norm_bump = bump.strip().lower()
    if norm_bump not in BUMP_RANK:
        raise ValueError(f"Invalid bump {bump!r}")
    cur_t = parse_strict_semver(current_version)
    base_t = parse_strict_semver(base_version)

    if target_version is not None:
        tgt_t = parse_strict_semver(target_version)
        if tgt_t <= base_t:
            raise ValueError(
                f"target_version {target_version!r} must be greater than base version {base_version!r}"
            )
        target = format_semver(tgt_t)
        already_prepared = cur_t == tgt_t
    elif cur_t > base_t:
        target = format_semver(cur_t)
        already_prepared = True
    else:
        if norm_bump == "major":
            next_t = (base_t[0] + 1, 0, 0)
        elif norm_bump == "minor":
            next_t = (base_t[0], base_t[1] + 1, 0)
        else:
            next_t = (base_t[0], base_t[1], base_t[2] + 1)
        target = format_semver(next_t)
        already_prepared = False

    return {
        "base_version": format_semver(base_t),
        "previous_version": format_semver(cur_t),
        "target_version": target,
        "bump": norm_bump,
        "explicit_target": target_version,
        "already_prepared": already_prepared,
        "version_changed": format_semver(cur_t) != target,
    }


def check_version_sync(repo_root: Path, expected_version: str) -> list[str]:
    """Return list of mismatches between _version.py, pyproject.toml, and uv.lock."""
    issues: list[str] = []
    cur = read_current_version(repo_root)
    if cur != expected_version:
        issues.append(f"{VERSION_FILE_REL}: found {cur!r}, expected {expected_version!r}")

    pyproject = tomllib.loads((repo_root / PYPROJECT_REL).read_text(encoding="utf-8"))
    py_ver = str(pyproject.get("project", {}).get("version", ""))
    if py_ver != expected_version:
        issues.append(f"{PYPROJECT_REL}: found {py_ver!r}, expected {expected_version!r}")

    uv_lock = tomllib.loads((repo_root / UV_LOCK_REL).read_text(encoding="utf-8"))
    pkg = next((p for p in uv_lock.get("package", []) if p.get("name") == "sempkm"), None)
    lock_ver = str(pkg.get("version", "")) if isinstance(pkg, dict) else ""
    if lock_ver != expected_version:
        issues.append(f"{UV_LOCK_REL}: found {lock_ver!r}, expected {expected_version!r}")

    return issues


def _find_uv_bin() -> str | None:
    found = shutil.which("uv")
    if found:
        return found
    home_uv = Path.home() / ".local" / "bin" / "uv"
    if home_uv.exists():
        return str(home_uv)
    return None


def _update_version_files(repo_root: Path, target_version: str) -> bool:
    """Update _version.py, pyproject.toml, uv.lock, .meta/release.json, and backlog."""
    changed = False

    ver_path = repo_root / VERSION_FILE_REL
    ver_old = ver_path.read_text(encoding="utf-8")
    ver_new, ver_subs = VERSION_ASSIGN_RE.subn(rf"\g<1>{target_version}\3", ver_old, count=1)
    if ver_subs != 1:
        raise RuntimeError(f"Failed to replace __version__ in {ver_path}")
    if ver_new != ver_old:
        ver_path.write_text(ver_new, encoding="utf-8")
        changed = True

    py_path = repo_root / PYPROJECT_REL
    py_old = py_path.read_text(encoding="utf-8")
    py_new, py_subs = PYPROJECT_VERSION_RE.subn(rf"\g<1>{target_version}\3", py_old, count=1)
    if py_subs != 1:
        raise RuntimeError(f"Failed to replace project version in {py_path}")
    if py_new != py_old:
        py_path.write_text(py_new, encoding="utf-8")
        changed = True

    lock_path = repo_root / UV_LOCK_REL
    lock_old = lock_path.read_text(encoding="utf-8")
    uv_bin = _find_uv_bin()
    if py_new != py_old or check_version_sync(repo_root, target_version):
        if uv_bin:
            proc = subprocess.run(
                [uv_bin, "lock"],
                cwd=repo_root / "backend",
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                # Offline fallback: update the editable sempkm version block directly.
                lock_new, lock_subs = UV_LOCK_PKG_RE.subn(
                    rf"\g<1>{target_version}\3", lock_old, count=1
                )
                if lock_subs != 1:
                    raise RuntimeError(f"uv lock failed: {proc.stderr.strip()}")
                lock_path.write_text(lock_new, encoding="utf-8")
        else:
            lock_new, lock_subs = UV_LOCK_PKG_RE.subn(
                rf"\g<1>{target_version}\3", lock_old, count=1
            )
            if lock_subs != 1:
                raise RuntimeError(f"Failed to update sempkm version in {lock_path}")
            lock_path.write_text(lock_new, encoding="utf-8")
        if lock_path.read_text(encoding="utf-8") != lock_old:
            changed = True

    cfg = read_release_config(repo_root)
    default_cfg = {"bump": "patch", "target_version": None}
    if cfg != default_cfg:
        write_release_config(repo_root, default_cfg)
        changed = True

    backlog_path = repo_root / BACKLOG_JSON_REL
    if backlog_path.exists():
        backlog_old = backlog_path.read_text(encoding="utf-8")
        backlog_data = json.loads(backlog_old)
        rel_block = backlog_data.setdefault("release", {})
        if rel_block.get("current_version") != target_version:
            rel_block["current_version"] = target_version
            backlog_path.write_text(
                json.dumps(backlog_data, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            changed = True

        render_script = repo_root / RENDER_SCRIPT_REL
        if render_script.exists():
            check_proc = subprocess.run(
                [sys.executable, str(render_script), "--check"],
                cwd=repo_root,
                capture_output=True,
                text=True,
                check=False,
            )
            if check_proc.returncode != 0:
                ren_proc = subprocess.run(
                    [sys.executable, str(render_script)],
                    cwd=repo_root,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if ren_proc.returncode != 0:
                    raise RuntimeError(f"render_backlog.py failed: {ren_proc.stderr.strip()}")
                changed = True

    return changed


def format_pr_summary(plan: dict[str, Any], *, base_ref: str, changed: bool, dry_run: bool) -> str:
    """Format sticky PR comment summarizing the file-driven release promotion."""
    target_tag = f"v{plan['target_version']}"
    rule = (
        f"explicit `target_version: \"{plan['explicit_target']}\"`"
        if plan.get("explicit_target")
        else f"`.meta/release.json` `bump: \"{plan['bump']}\"`"
    )
    if dry_run:
        status_line = f"Dry-run preview: would prepare **`{target_tag}`**."
    elif changed:
        status_line = f"Prepared **`{target_tag}`** on PR head (`{plan['previous_version']}` → `{plan['target_version']}`)."
    elif plan["already_prepared"]:
        status_line = f"Branch already prepared at **`{target_tag}`** (ahead of `{base_ref}` at `v{plan['base_version']}`)."
    else:
        status_line = f"Release files verified cleanly at **`{target_tag}`**."

    lines = [
        "<!-- sempkm-release-preview -->",
        f"### SemPKM Release Preview: `{target_tag}`",
        "",
        status_line,
        "",
        "| Field | Value |",
        "|---|---|",
        f"| **Baseline (`{base_ref}`)** | `v{plan['base_version']}` |",
        f"| **Target Release** | **`{target_tag}`** |",
        f"| **Rule Used** | {rule} |",
        "| **On Merge to `main`** | Auto-tag `"
        + f"`{target_tag}`"
        + "` and publish the GitHub Release |",
        "",
        "> To change the bump for a release PR before bumping occurs, run "
        "`python3 scripts/prepare_release.py --set-bump minor` (or `--set-version 3.0.0`) "
        "on `develop`.",
    ]
    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Prepare declarative SemVer release from .meta/release.json")
    parser.add_argument("--repo", type=Path, default=REPO_ROOT, help="Repository root path")
    parser.add_argument("--base-ref", default="origin/main", help="Git ref representing production baseline")
    parser.add_argument("--set-bump", choices=("patch", "minor", "major"), help="Set .meta/release.json bump level")
    parser.add_argument("--force", action="store_true", help="Allow downgrading bump level when using --set-bump")
    parser.add_argument("--set-version", help="Set explicit target_version X.Y.Z in .meta/release.json")
    parser.add_argument("--clear-version", action="store_true", help="Clear target_version in .meta/release.json")
    parser.add_argument("--check", action="store_true", help="Verify plan and file consistency without modifying files")
    parser.add_argument("--dry-run", action="store_true", help="Alias for --check")
    parser.add_argument("--apply", action="store_true", help="Apply computed release version to repo files")
    parser.add_argument("--summary-out", type=Path, help="Write Markdown PR comment preview to path")
    parser.add_argument("--json-out", type=Path, help="Write JSON result payload to path")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    repo_root = args.repo.resolve()

    if args.set_bump:
        cfg = set_release_bump(repo_root, args.set_bump, force=args.force)
        print(f"Updated {RELEASE_CONFIG_REL}: {json.dumps(cfg)}")
        return 0
    if args.set_version:
        cfg = set_release_target_version(repo_root, args.set_version)
        print(f"Updated {RELEASE_CONFIG_REL}: {json.dumps(cfg)}")
        return 0
    if args.clear_version:
        cfg = set_release_target_version(repo_root, None)
        print(f"Updated {RELEASE_CONFIG_REL}: {json.dumps(cfg)}")
        return 0

    cfg = read_release_config(repo_root)
    current_version = read_current_version(repo_root)
    resolved_ref, base_version = resolve_base_version(repo_root, base_ref=args.base_ref)
    plan = compute_release_plan(
        current_version=current_version,
        base_version=base_version,
        bump=cfg["bump"],
        target_version=cfg["target_version"],
    )

    changed = False
    if args.apply:
        changed = _update_version_files(repo_root, plan["target_version"])

    expected_after = plan["target_version"] if args.apply else current_version
    sync_issues = check_version_sync(repo_root, expected_after)

    result = {
        **plan,
        "resolved_base_ref": resolved_ref,
        "changed": changed,
        "sync_issues": sync_issues,
    }

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")

    if args.summary_out:
        args.summary_out.parent.mkdir(parents=True, exist_ok=True)
        dry_run = bool(args.check or args.dry_run or not args.apply)
        args.summary_out.write_text(
            format_pr_summary(plan, base_ref=resolved_ref, changed=changed, dry_run=dry_run),
            encoding="utf-8",
        )

    print(
        f"Base ({resolved_ref}): v{base_version} | Current: v{current_version} | "
        f"Target: v{plan['target_version']} | Changed: {changed}"
    )

    if sync_issues:
        for issue in sync_issues:
            print(f"ERROR: {issue}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
