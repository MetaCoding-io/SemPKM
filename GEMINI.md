# SemPKM — Antigravity Workspace Rules

These rules apply automatically to every Antigravity session working in SemPKM (including isolated agent worktrees). For the full step-by-step worktree, port-claiming, seeding, testing, and merge runbook, activate **`sempkm-agent-workflow`** (`.agents/skills/sempkm-agent-workflow/SKILL.md`) or read [`docs/AGENT-WORKTREES.md`](docs/AGENT-WORKTREES.md). For backlog triage, parallel lane dispatch, and GitHub issue lifecycle management, activate **`sempkm-project-manager`** (`.agents/skills/sempkm-project-manager/SKILL.md`) and consult [`.meta/MANAGER.md`](.meta/MANAGER.md) / [`.meta/dashboard.html`](.meta/dashboard.html).

## 1. Git Branching, Versioning & Production Release Policy (`develop` vs `main`)

- **`main` is production for the `colossus` home lab server.**
  - **NEVER** commit directly to `main`, merge feature/agent branches directly into `main`, or push `main` unless the user explicitly asks for a production release (`develop` -> `main`).
- **`develop` is the default integration branch.**
  - All new agent worktrees and feature branches MUST branch from `develop` (default in `scripts/worktree.py create`) and merge into `develop` first.
- **Single-source SemVer versioning (`vX.Y.Z`) & live `develop` build stamp:**
  - Currently `2.7.0` (`v2.6` was tagged at `M042`; `v3.0.0` is reserved for Spatial Canvas v3.0 + Self-Adapting UI).
  - Single source of truth: `backend/app/_version.py` (`__version__`) imported by `backend/app/config.py` (`Settings.app_version`), mirrored in `backend/pyproject.toml` and synced into `backend/uv.lock` (`cd backend && uv lock`).
  - Live `develop` / feature-branch stacks automatically stamp gitignored `backend/app/_build_meta.json` via `scripts/stamp_build_meta.py` (git hooks + `scripts/worktree.py`), so `get_build_info()` surfaces `vX.Y.Z-dev.<N>+<sha>` in the UI/API while keeping `Settings.app_version` strict SemVer (`vX.Y.Z` on `main`).
- **Declarative PR Release Promotion (`develop` -> `main`):**
  - Release bump intent lives in `.meta/release.json` (`"bump": "patch"|"minor"|"major"`, optional `"target_version": null|"X.Y.Z"`). Update via `python3 scripts/prepare_release.py --set-bump minor` (monotonic unless `--force`) or `--set-version X.Y.Z` when landing feature/breaking waves on `develop`.
  - Opening or updating a `develop` -> `main` PR runs `.github/workflows/prepare-release.yml` (`scripts/prepare_release.py --apply`), which bumps `_version.py`, `pyproject.toml`, `uv.lock`, resets `.meta/release.json`, updates `.meta/backlog.json` + `.meta/MANAGER.md`, commits `chore(release): prepare vX.Y.Z` to `develop`, and posts a sticky release preview comment.
  - Merging that PR into `main` triggers `.github/workflows/publish-release.yml`, which automatically creates annotated tag `vX.Y.Z` and publishes the GitHub Release (`gh release create --generate-notes`). See [`sempkm-agent-workflow`](.agents/skills/sempkm-agent-workflow/SKILL.md) Step 6.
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

## 4. Project Management, Unified Backlog & Parallel Lanes

- **Focal point:** [`.meta/backlog.json`](.meta/backlog.json) is the single source of truth for outstanding SemPKM work (post-OpenGSD). [`.meta/MANAGER.md`](.meta/MANAGER.md) and [`.meta/dashboard.html`](.meta/dashboard.html) are generated views — regenerate them on `develop` with:
  ```bash
  python3 scripts/render_backlog.py --sync-gh
  ```
- **Parallel-safe rule (zero backlog merge conflicts):**
  - Worker agents in isolated worktrees (`../SemPKM-<slug>`) MUST **NOT** edit `.meta/backlog.json`, `.meta/MANAGER.md`, or `.meta/dashboard.html` on their feature branch.
  - Only the manager / merge step on `develop` updates `.meta/backlog.json` and re-renders `MANAGER.md` + `dashboard.html`.
- **Lane discipline:** Each backlog item belongs to a `lane` (`setup-infra`, `app-sdk`, `backend-rdf`, `shacl-forms`, `workspace-shell`, `views-graph`, `research-pkm`, `vfs-sync`, `agents-ai`, `docs-hygiene`, `beta-community`, `cloud-readiness`). Run at most **one active agent worktree per lane** at a time so parallel sessions never collide on shared files.
- **Just-in-time GitHub Issues:**
  - Before starting work on an unfiled backlog item, open a GitHub issue (`gh issue create`), link its issue number in `.meta/backlog.json` on `develop`, and mark the issue `status:in-progress` with a comment naming the worktree/branch (`agent/<slug>`).
  - After merging verified work into `develop`, close the GitHub issue with a structured summary (**What changed**, **Branch & merge commit**, **Docs updated**, **Tests & E2E verification**).

## 5. Mandatory Definition of Done (Documentation + E2E Gate)

No feature, bug fix, or UX change is ready to merge into `develop` until **both** gates are explicitly satisfied:

1. **Documentation Sync (Required):** Inspect and update all applicable documentation in the same branch:
   - **User Guide (`docs/guide/*.md`):** Update relevant chapter(s) whenever UI flows, settings, models, commands, or APIs change.
   - **Marketing / Walkthroughs (`docs/index.html`, `docs/walkthroughs/`):** Update if headline user journeys or capabilities change.
   - **Developer / Architecture Docs (`CODEBASE.md`, `docs/AGENT-WORKTREES.md`):** Update when files, scripts, or subsystems are added/moved.
   - **Feature Tour (`TOUR.md`):** Check off verified items or log fixed bugs in the Bug & Issue Log when resolved.
   - If truly no documentation applies (e.g., an internal-only refactor), explicitly state `Docs: N/A (<reason>)` in the GitHub issue closing summary.
2. **Automated Tests & Playwright E2E (Required):**
   - Add or update backend `pytest` unit tests covering backend logic/APIs.
   - **Create or update Playwright E2E specs** under `e2e/tests/` covering any new or changed user-facing behavior.
   - Run all core regression guards (`test_no_inline_handlers.py`, `test_csp_middleware.py`, `test_css_tokens.py`, `strict-csp.spec.ts`) **plus** the new/affected Playwright E2E specs against your isolated worktree stack (`source .env`) and confirm all pass before merging.
