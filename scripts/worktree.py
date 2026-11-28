#!/usr/bin/env python3
"""Manage isolated git worktrees and hot-reloading Docker stacks for parallel agents.

Each worktree gets:
  - Its own git branch and sibling directory (default: ../SemPKM-<name>)
  - An auto-assigned slot N (1..99) with collision-free host ports:
      FRONTEND_PORT = 4000 + 10 * N   (4010, 4020, ...)
      API_PORT      = 8001 + 10 * N   (8011, 8021, ...)
  - A gitignored `.env` setting COMPOSE_FILE=docker-compose.agent.yml and
    COMPOSE_PROJECT_NAME=sempkm-agent-<name>, so any `docker compose` command
    run inside the worktree automatically targets that worktree's isolated stack
    and non-external volumes without touching the main checkout.

See docs/AGENT-WORKTREES.md for full workflow documentation.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ENV_MARKER_START = "# --- Agent Worktree (managed by scripts/worktree.py) ---"
ENV_MARKER_END = "# --- End Agent Worktree ---"
MANAGED_ENV_KEYS = {
    "AGENT_WORKTREE_NAME",
    "AGENT_WORKTREE_SLOT",
    "COMPOSE_PROJECT_NAME",
    "COMPOSE_FILE",
    "FRONTEND_PORT",
    "API_PORT",
    "TEST_BASE_URL",
    "TEST_COMPOSE_FILE",
    "OTEL_ENABLED",
    "RATE_LIMIT_ENABLED",
}
AGENT_COMPOSE_FILE = "docker-compose.agent.yml"
DEFAULT_MAX_SLOT = 99


def run(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    capture: bool = False,
    check: bool = True,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        text=True,
        capture_output=capture,
        check=check,
        env=env,
    )


def main_repo_root() -> Path:
    """Resolve the primary SemPKM repository root even when invoked from a worktree."""
    res = run(["git", "rev-parse", "--git-common-dir"], capture=True)
    common_dir = Path(res.stdout.strip())
    if not common_dir.is_absolute():
        common_dir = (Path.cwd() / common_dir).resolve()
    return common_dir.parent


def current_worktree_root() -> Path:
    res = run(["git", "rev-parse", "--show-toplevel"], capture=True)
    return Path(res.stdout.strip()).resolve()


def current_branch(repo: Path) -> str:
    res = run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo, capture=True)
    branch = res.stdout.strip()
    if branch == "HEAD":
        res = run(["git", "rev-parse", "--short", "HEAD"], cwd=repo, capture=True)
        return res.stdout.strip()
    return branch


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", name.strip().lower()).strip("-")
    if not slug:
        raise SystemExit(f"Invalid worktree name: {name!r}")
    return slug


def parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        values[key.strip()] = val.strip().strip('"').strip("'")
    return values


def list_git_worktrees(repo: Path) -> list[dict[str, str]]:
    res = run(["git", "worktree", "list", "--porcelain"], cwd=repo, capture=True)
    entries: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for line in res.stdout.splitlines():
        if not line.strip():
            if current:
                entries.append(current)
                current = {}
            continue
        key, _, val = line.partition(" ")
        current[key] = val
    if current:
        entries.append(current)
    return entries


def slot_ports(slot: int) -> tuple[int, int]:
    return 4000 + 10 * slot, 8001 + 10 * slot


def is_port_in_use(port: int) -> bool:
    for host in ("127.0.0.1", "0.0.0.0"):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.15)
            if sock.connect_ex((host, port)) == 0:
                return True
    return False


def used_slots_and_ports(repo: Path) -> tuple[set[int], set[int]]:
    slots: set[int] = set()
    ports: set[int] = set()
    for wt in list_git_worktrees(repo):
        wt_path = Path(wt["worktree"])
        env_vals = parse_env_file(wt_path / ".env")
        if "AGENT_WORKTREE_SLOT" in env_vals:
            try:
                slots.add(int(env_vals["AGENT_WORKTREE_SLOT"]))
            except ValueError:
                pass
        for key in ("FRONTEND_PORT", "API_PORT"):
            if key in env_vals:
                try:
                    ports.add(int(env_vals[key]))
                except ValueError:
                    pass
    return slots, ports


def allocate_slot(repo: Path, requested: int | None) -> int:
    used_slots, used_ports = used_slots_and_ports(repo)
    if requested is not None:
        if requested < 1 or requested > DEFAULT_MAX_SLOT:
            raise SystemExit(f"--slot must be between 1 and {DEFAULT_MAX_SLOT}")
        if requested in used_slots:
            raise SystemExit(f"Slot {requested} is already assigned to an existing worktree.")
        fe, api = slot_ports(requested)
        if fe in used_ports or api in used_ports:
            raise SystemExit(f"Ports {fe}/{api} for slot {requested} are already assigned.")
        return requested

    for candidate in range(1, DEFAULT_MAX_SLOT + 1):
        if candidate in used_slots:
            continue
        fe, api = slot_ports(candidate)
        if fe in used_ports or api in used_ports:
            continue
        if is_port_in_use(fe) or is_port_in_use(api):
            continue
        return candidate

    raise SystemExit("No free worktree slots available.")


def write_worktree_env(
    main_repo: Path,
    wt_path: Path,
    *,
    name: str,
    slot: int,
) -> dict[str, str]:
    frontend_port, api_port = slot_ports(slot)
    project_name = f"sempkm-agent-{name}"
    base_url = f"http://localhost:{frontend_port}"

    base_lines: list[str] = []
    src_env = main_repo / ".env"
    if src_env.is_file():
        in_managed = False
        for line in src_env.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped == ENV_MARKER_START:
                in_managed = True
                continue
            if stripped == ENV_MARKER_END:
                in_managed = False
                continue
            if in_managed:
                continue
            key = stripped.split("=", 1)[0].strip() if "=" in stripped and not stripped.startswith("#") else ""
            if key in MANAGED_ENV_KEYS:
                continue
            base_lines.append(line)

    managed_values = {
        "AGENT_WORKTREE_NAME": name,
        "AGENT_WORKTREE_SLOT": str(slot),
        "COMPOSE_PROJECT_NAME": project_name,
        "COMPOSE_FILE": AGENT_COMPOSE_FILE,
        "FRONTEND_PORT": str(frontend_port),
        "API_PORT": str(api_port),
        "TEST_BASE_URL": base_url,
        "TEST_COMPOSE_FILE": AGENT_COMPOSE_FILE,
        "OTEL_ENABLED": "false",
        "RATE_LIMIT_ENABLED": "false",
    }

    managed_block = [
        "",
        ENV_MARKER_START,
        *(f"{k}={v}" for k, v in managed_values.items()),
        ENV_MARKER_END,
        "",
    ]

    content = "\n".join(base_lines).rstrip("\n") + "\n" + "\n".join(managed_block)
    (wt_path / ".env").write_text(content, encoding="utf-8")
    return managed_values


def setup_node_modules(main_repo: Path, wt_path: Path, *, install_deps: bool) -> None:
    if install_deps:
        for subdir in ("frontend", "e2e"):
            pkg_dir = wt_path / subdir
            if (pkg_dir / "package-lock.json").is_file():
                print(f"==> Installing npm dependencies in {pkg_dir}...")
                run(["npm", "ci", "--no-audit", "--no-fund"], cwd=pkg_dir)
        return

    for subdir in ("frontend", "e2e"):
        src = main_repo / subdir / "node_modules"
        dst = wt_path / subdir / "node_modules"
        if src.exists() and not dst.exists() and not dst.is_symlink():
            dst.symlink_to(src)
            print(f"==> Linked {dst} -> {src}")


def ensure_frontend_dist(wt_path: Path, *, force: bool = False) -> None:
    frontend_dir = wt_path / "frontend"
    dist_dir = frontend_dir / "dist"
    manifest = dist_dir / "manifest.json"
    dist_dir.mkdir(parents=True, exist_ok=True)
    if manifest.is_file() and not force:
        return
    if not (frontend_dir / "node_modules").exists():
        print(
            "Warning: frontend/node_modules is missing; skipping `node build.js`.\n"
            "Run `cd frontend && npm ci && node build.js` before starting Docker.",
            file=sys.stderr,
        )
        return
    print(f"==> Building frontend bundles in {frontend_dir}...")
    run(["node", "build.js"], cwd=frontend_dir)


def resolve_worktree(main_repo: Path, target: str) -> Path:
    if target == ".":
        return current_worktree_root()

    candidate = Path(target).expanduser()
    if candidate.is_dir() and (candidate / ".git").exists():
        return candidate.resolve()

    slug = slugify(target)
    worktrees = list_git_worktrees(main_repo)
    for wt in worktrees:
        wt_path = Path(wt["worktree"]).resolve()
        if wt_path == main_repo.resolve():
            continue
        env_vals = parse_env_file(wt_path / ".env")
        if env_vals.get("AGENT_WORKTREE_NAME") == slug:
            return wt_path
        if wt_path.name in (slug, f"{main_repo.name}-{slug}"):
            return wt_path

    raise SystemExit(
        f"Could not find worktree {target!r}. Run `scripts/worktree.py list` to see active worktrees."
    )


def compose_ps_summary(wt_path: Path) -> str:
    compose_path = wt_path / AGENT_COMPOSE_FILE
    env_vals = parse_env_file(wt_path / ".env")
    project = env_vals.get("COMPOSE_PROJECT_NAME")
    if not compose_path.is_file() or not project:
        return "main" if wt_path.resolve() == main_repo_root().resolve() else "unconfigured"
    res = run(
        ["docker", "compose", "-p", project, "-f", AGENT_COMPOSE_FILE, "ps", "--format", "json"],
        cwd=wt_path,
        capture=True,
        check=False,
    )
    if res.returncode != 0 or not res.stdout.strip():
        return "stopped"
    states: list[str] = []
    for line in res.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, list):
            for sub in item:
                states.append(f"{sub.get('Service', '?')}:{sub.get('State', '?')}")
        elif isinstance(item, dict):
            states.append(f"{item.get('Service', '?')}:{item.get('State', '?')}")
    return ", ".join(states) if states else "stopped"


def wait_for_health(url: str, timeout_s: int = 120) -> None:
    health_url = f"{url.rstrip('/')}/api/health"
    deadline = time.monotonic() + timeout_s
    attempt = 0
    while time.monotonic() < deadline:
        attempt += 1
        try:
            with urllib.request.urlopen(health_url, timeout=3) as resp:
                if 200 <= resp.status < 300:
                    print(f"==> Healthy at {health_url} (attempt {attempt})")
                    return
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        time.sleep(2)
    raise SystemExit(f"Timed out waiting for {health_url} after {timeout_s}s.")


def cmd_create(args: argparse.Namespace) -> None:
    repo = main_repo_root()
    name = slugify(args.name)
    branch = args.branch or f"agent/{name}"
    base_ref = args.base or current_branch(repo)
    wt_path = (
        Path(args.path).expanduser().resolve()
        if args.path
        else (repo.parent / f"{repo.name}-{name}").resolve()
    )

    if wt_path.exists():
        raise SystemExit(f"Target directory already exists: {wt_path}")

    slot = allocate_slot(repo, args.slot)

    branch_exists = (
        run(["git", "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"], cwd=repo, check=False).returncode
        == 0
    )
    if branch_exists:
        if not args.existing_branch:
            raise SystemExit(
                f"Branch {branch!r} already exists. Pass --existing-branch to attach a worktree to it, "
                "or choose another --branch name."
            )
        print(f"==> Creating worktree {wt_path} on existing branch {branch}...")
        run(["git", "worktree", "add", str(wt_path), branch], cwd=repo)
    else:
        print(f"==> Creating worktree {wt_path} on new branch {branch} from {base_ref}...")
        run(["git", "worktree", "add", "-b", branch, str(wt_path), base_ref], cwd=repo)

    env_vals = write_worktree_env(repo, wt_path, name=name, slot=slot)
    setup_node_modules(repo, wt_path, install_deps=args.install_deps)
    ensure_frontend_dist(wt_path, force=False)

    if args.start:
        up_cmd = ["docker", "compose", "-f", AGENT_COMPOSE_FILE, "up", "-d"]
        if args.build:
            up_cmd.append("--build")
        if args.mocks:
            up_cmd = ["docker", "compose", "-f", AGENT_COMPOSE_FILE, "--profile", "mocks", "up", "-d"]
            if args.build:
                up_cmd.append("--build")
        print(f"==> Starting Docker stack ({env_vals['COMPOSE_PROJECT_NAME']})...")
        run(up_cmd, cwd=wt_path)
        if args.wait:
            wait_for_health(env_vals["TEST_BASE_URL"])

    summary = {
        "name": name,
        "path": str(wt_path),
        "branch": branch,
        "base": base_ref,
        "slot": slot,
        "compose_project": env_vals["COMPOSE_PROJECT_NAME"],
        "compose_file": AGENT_COMPOSE_FILE,
        "frontend_url": env_vals["TEST_BASE_URL"],
        "api_url": f"http://localhost:{env_vals['API_PORT']}",
        "node_modules_mode": "installed" if args.install_deps else "symlinked",
    }

    if args.json:
        print(json.dumps(summary, indent=2))
        return

    print("\nWorktree ready:")
    print(f"  Path:            {summary['path']}")
    print(f"  Branch:          {summary['branch']} (from {summary['base']})")
    print(f"  Slot:            {summary['slot']}")
    print(f"  Compose project: {summary['compose_project']} ({AGENT_COMPOSE_FILE})")
    print(f"  Frontend URL:    {summary['frontend_url']}")
    print(f"  API URL:         {summary['api_url']}")
    print(f"  node_modules:    {summary['node_modules_mode']}")
    print("\nCommon commands inside the worktree:")
    print(f"  cd {summary['path']}")
    print("  docker compose up -d                 # starts isolated agent stack")
    print("  cd frontend && node build.js         # hot-reloads JS/CSS bundles immediately")
    print(
        f"  TEST_BASE_URL={summary['frontend_url']} TEST_COMPOSE_FILE={AGENT_COMPOSE_FILE} "
        f"COMPOSE_PROJECT_NAME={summary['compose_project']} npx playwright test ..."
    )


def cmd_up(args: argparse.Namespace) -> None:
    repo = main_repo_root()
    wt_path = resolve_worktree(repo, args.name)
    if wt_path.resolve() == repo.resolve():
        raise SystemExit("Refusing to run agent worktree `up` on the main checkout. Pass a worktree name.")
    ensure_frontend_dist(wt_path, force=args.rebuild_assets)
    env_vals = parse_env_file(wt_path / ".env")
    cmd = ["docker", "compose", "-f", AGENT_COMPOSE_FILE]
    if args.mocks:
        cmd.extend(["--profile", "mocks"])
    cmd.extend(["up", "-d"])
    if args.build:
        cmd.append("--build")
    run(cmd, cwd=wt_path)
    if args.wait and env_vals.get("TEST_BASE_URL"):
        wait_for_health(env_vals["TEST_BASE_URL"])


def cmd_down(args: argparse.Namespace) -> None:
    repo = main_repo_root()
    wt_path = resolve_worktree(repo, args.name)
    if wt_path.resolve() == repo.resolve():
        raise SystemExit("Refusing to run agent worktree `down` on the main checkout. Pass a worktree name.")
    cmd = ["docker", "compose", "-f", AGENT_COMPOSE_FILE, "--profile", "mocks", "down"]
    if args.volumes:
        cmd.append("-v")
    run(cmd, cwd=wt_path)


def cmd_rebuild_assets(args: argparse.Namespace) -> None:
    repo = main_repo_root()
    wt_path = resolve_worktree(repo, args.name)
    ensure_frontend_dist(wt_path, force=True)


def cmd_list(args: argparse.Namespace) -> None:
    repo = main_repo_root()
    rows: list[dict[str, object]] = []
    for wt in list_git_worktrees(repo):
        wt_path = Path(wt["worktree"]).resolve()
        branch = wt.get("branch", "").removeprefix("refs/heads/") or wt.get("HEAD", "")[:8]
        env_vals = parse_env_file(wt_path / ".env")
        is_main = wt_path == repo.resolve()
        rows.append(
            {
                "name": "main" if is_main else env_vals.get("AGENT_WORKTREE_NAME", wt_path.name),
                "path": str(wt_path),
                "branch": branch,
                "slot": 0 if is_main else env_vals.get("AGENT_WORKTREE_SLOT", "-"),
                "frontend_port": "4000" if is_main else env_vals.get("FRONTEND_PORT", "-"),
                "api_port": "8001" if is_main else env_vals.get("API_PORT", "-"),
                "project": "sempkm" if is_main else env_vals.get("COMPOSE_PROJECT_NAME", "-"),
                "docker": compose_ps_summary(wt_path) if not args.no_docker else "skipped",
            }
        )

    if args.json:
        print(json.dumps(rows, indent=2))
        return

    header = f"{'NAME':<20} {'SLOT':<5} {'FE':<6} {'API':<6} {'BRANCH':<32} {'DOCKER':<28} PATH"
    print(header)
    print("-" * len(header))
    for r in rows:
        print(
            f"{str(r['name']):<20} {str(r['slot']):<5} {str(r['frontend_port']):<6} "
            f"{str(r['api_port']):<6} {str(r['branch']):<32} {str(r['docker']):<28} {r['path']}"
        )


def cmd_remove(args: argparse.Namespace) -> None:
    repo = main_repo_root()
    wt_path = resolve_worktree(repo, args.name)
    if wt_path.resolve() == repo.resolve():
        raise SystemExit("Refusing to remove the main checkout.")

    branch = current_branch(wt_path)

    # Tear down isolated Docker stack and its project-scoped volumes first.
    if (wt_path / AGENT_COMPOSE_FILE).is_file() and (wt_path / ".env").is_file():
        print(f"==> Stopping and removing Docker containers/volumes for {wt_path.name}...")
        run(
            ["docker", "compose", "-f", AGENT_COMPOSE_FILE, "--profile", "mocks", "down", "-v"],
            cwd=wt_path,
            check=False,
        )

    # Remove symlinked node_modules so git worktree remove doesn't complain about untracked symlinks.
    for subdir in ("frontend", "e2e"):
        nm = wt_path / subdir / "node_modules"
        if nm.is_symlink():
            nm.unlink()

    rm_cmd = ["git", "worktree", "remove"]
    if args.force:
        rm_cmd.append("--force")
    rm_cmd.append(str(wt_path))
    print(f"==> Removing git worktree {wt_path}...")
    res = run(rm_cmd, cwd=repo, check=False)
    if res.returncode != 0:
        # Clean untracked .env / dist artifacts only if --force wasn't passed? No, tell the user clearly.
        raise SystemExit(
            "git worktree remove failed (likely due to untracked files such as `.env` or `frontend/dist`, "
            "or uncommitted changes). Re-run with `--force` once you've committed/stashed your changes."
        )

    if args.delete_branch and branch not in ("main", "master", "stage-1-foundation"):
        del_flag = "-D" if args.force else "-d"
        print(f"==> Deleting branch {branch}...")
        run(["git", "branch", del_flag, branch], cwd=repo, check=False)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Create and manage isolated git worktrees + Docker dev stacks for parallel SemPKM agents."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_create = sub.add_parser("create", help="Create a new worktree, branch, and isolated .env")
    p_create.add_argument("name", help="Short slug for the worktree (e.g. ui-modernization)")
    p_create.add_argument("--branch", help="Branch name (default: agent/<name>)")
    p_create.add_argument("--base", help="Base ref/branch to branch from (default: main checkout's current branch)")
    p_create.add_argument("--existing-branch", action="store_true", help="Attach to an existing local branch")
    p_create.add_argument("--slot", type=int, help="Explicit port slot 1..99 (default: auto-assigned)")
    p_create.add_argument("--path", help="Custom worktree directory (default: ../SemPKM-<name>)")
    p_create.add_argument(
        "--install-deps",
        action="store_true",
        help="Run `npm ci` inside the worktree instead of symlinking node_modules (use if editing package.json)",
    )
    p_create.add_argument("--start", action="store_true", help="Start the Docker stack immediately after creation")
    p_create.add_argument("--build", action="store_true", help="Pass --build when used with --start")
    p_create.add_argument("--mocks", action="store_true", help="Also start optional mock-llm sidecar with --start")
    p_create.add_argument("--wait", action="store_true", help="Wait for /api/health when used with --start")
    p_create.add_argument("--json", action="store_true", help="Output machine-readable JSON summary")
    p_create.set_defaults(func=cmd_create)

    p_up = sub.add_parser("up", help="Start a worktree's isolated Docker stack")
    p_up.add_argument("name", help="Worktree name, path, or `.` for the current worktree")
    p_up.add_argument("--build", action="store_true", help="Rebuild Docker images before starting")
    p_up.add_argument("--mocks", action="store_true", help="Include optional mock-llm sidecar")
    p_up.add_argument("--rebuild-assets", action="store_true", help="Force `node build.js` before starting")
    p_up.add_argument("--wait", action="store_true", help="Wait until /api/health returns 200")
    p_up.set_defaults(func=cmd_up)

    p_down = sub.add_parser("down", help="Stop a worktree's Docker stack")
    p_down.add_argument("name", help="Worktree name, path, or `.` for the current worktree")
    p_down.add_argument("-v", "--volumes", action="store_true", help="Also delete the worktree's isolated volumes")
    p_down.set_defaults(func=cmd_down)

    p_assets = sub.add_parser("rebuild-assets", help="Run `node build.js` inside a worktree (hot-reloads live stack)")
    p_assets.add_argument("name", help="Worktree name, path, or `.` for the current worktree")
    p_assets.set_defaults(func=cmd_rebuild_assets)

    p_list = sub.add_parser("list", aliases=["status"], help="List active worktrees, ports, and Docker status")
    p_list.add_argument("--no-docker", action="store_true", help="Skip querying `docker compose ps`")
    p_list.add_argument("--json", action="store_true", help="Output JSON")
    p_list.set_defaults(func=cmd_list)

    p_rm = sub.add_parser("remove", aliases=["rm"], help="Tear down Docker stack + volumes and remove a worktree")
    p_rm.add_argument("name", help="Worktree name or path")
    p_rm.add_argument("--delete-branch", action="store_true", help="Also delete the worktree's git branch")
    p_rm.add_argument("--force", action="store_true", help="Force removal even if untracked files exist")
    p_rm.set_defaults(func=cmd_remove)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
