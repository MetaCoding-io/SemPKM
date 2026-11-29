# SemPKM — Antigravity Workspace Rules

These rules apply automatically to every Antigravity session working in SemPKM (including isolated agent worktrees). For the full step-by-step worktree, port-claiming, seeding, testing, and merge runbook, activate the workspace skill **`sempkm-agent-workflow`** (`.agents/skills/sempkm-agent-workflow/SKILL.md`) or read [`docs/AGENT-WORKTREES.md`](docs/AGENT-WORKTREES.md).

## 1. Git Branching & Production Policy (`develop` vs `main`)

- **`main` is production for the `colossus` home lab server.**
  - **NEVER** commit directly to `main`, merge feature/agent branches directly into `main`, or push `main` unless the user explicitly asks for a production release (`develop` -> `main`).
- **`develop` is the default integration branch.**
  - All new agent worktrees and feature branches MUST branch from `develop` (default in `scripts/worktree.py create`) and merge into `develop` first.
- **Keep local branches.**
  - Do **NOT** delete local feature/agent branches after merging (never pass `--delete-branch` to `scripts/worktree.py remove` and never run `git branch -d/-D`) unless the user explicitly asks. Local branches are kept to tie history back to AI conversations.
- **Never touch user-owned local files.**
  - Do not revert, overwrite, or stage pre-existing local files such as `.gsd/*`, `.mcp.json`, `docker-compose.test-ollama.yml`, `.codex/`, or untracked `AGENTS.md`.

## 2. Mandatory Isolated Worktree, Port Claiming & Seeding

When implementing features, bug fixes, refactors, or browser/E2E verification:

1. **Check active worktrees & ports first:**
   ```bash
   ./scripts/worktree.py list
   ```
2. **Claim your own worktree, branch, port slot, and seeded Docker stack:**
   ```bash
   # Starter seed (basic-pkm + owner admin@example.com + Getting Started dashboard/workflow):
   ./scripts/worktree.py create <task-slug> --seed

   # Or full 4-model demo seed (basic-pkm + crm + zettelkasten + research + cross-model edges):
   ./scripts/worktree.py create <task-slug> --seed-demo
   ```
   - `scripts/worktree.py create` automatically branches from `develop`, claims the next free slot `N` (`1..99`) with collision-free host ports (`FRONTEND_PORT = 4000 + 10*N`, `API_PORT = 8001 + 10*N`), and writes a gitignored `.env` inside `../SemPKM-<task-slug>` pinning `COMPOSE_FILE=docker-compose.agent.yml` and `COMPOSE_PROJECT_NAME=sempkm-agent-<task-slug>`.
   - **Never** run `docker-compose.yml` from inside a worktree or touch slot 0 (`4000`/`8001`, main's external volumes).
   - If your task edits `frontend/package.json` or `e2e/package.json`, pass `--install-deps` so `node_modules` is isolated instead of symlinked.
3. **Work strictly inside your worktree directory** (`../SemPKM-<task-slug>`) until ready to merge into `develop`.
4. **Teardown after merging into `develop`:**
   ```bash
   ./scripts/worktree.py remove <task-slug> --force
   ```
   (Notice: omit `--delete-branch` so the local branch stays available.)

## 3. Hot-Reload & Frontend Engineering Guardrails

- **Python (`backend/app/`) & Jinja2 templates:** Auto-reload via `uvicorn --reload` inside `docker-compose.agent.yml`.
- **Frontend JS/CSS (`frontend/static/`, `frontend/src/`, `frontend/build.js`):** Run `./scripts/worktree.py rebuild-assets .` (or `cd frontend && node build.js`) from inside the worktree. `docker-compose.agent.yml` bind-mounts `./frontend/dist` read-only into both `frontend` and `api` for instant reload without rebuilding Docker images. (On the primary `docker-compose.yml` stack, rebuild with `docker compose up -d --build frontend`.)
- **Strict CSP (`script-src 'self' 'nonce-...'`, zero `'unsafe-inline'`):**
  - Never add inline `on*=` (`onclick=`, `onchange=`, etc.) or `hx-on::*` attributes to templates, static HTML, JS HTML builders, or Python HTML strings.
  - Route UI actions through delegated `data-action` handlers in `frontend/static/js/actions.js`.
  - Run `backend/.venv/bin/pytest backend/tests/test_no_inline_handlers.py backend/tests/test_csp_middleware.py` before merging.
- **Lucide Icons:** Size `<i data-lucide="...">` SVGs in CSS with `flex-shrink: 0; stroke: currentColor;` — never inline `style=`.
- **Merge Hygiene (before merging into `develop`):**
  1. Zero conflict markers (`rg -n '^<<<<<<< ' backend/ frontend/ e2e/`).
  2. Clean CSS tokens (`python3 scripts/check-css-tokens.py`).
  3. Clean Python AST parse across `backend/`.
  4. Relevant `pytest` + Playwright E2E tests passing against your worktree stack (`source .env`).
