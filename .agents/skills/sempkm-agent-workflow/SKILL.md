---
name: sempkm-agent-workflow
description: >-
  Use this skill whenever starting a coding task, spinning up a local SemPKM dev
  stack, claiming host ports, seeding test/demo data, running Playwright E2E tests,
  merging agent work into develop, or promoting develop to main (colossus production).
---

# SemPKM Parallel Agent Workflow Runbook

Follow this lifecycle for every agent-driven task in SemPKM so parallel sessions never collide on git state, ports, or Docker volumes, and `main` stays production-safe for the **`colossus`** home lab server.

## Branch & Release Model

| Branch | Role | Who Merges / Pushes |
|---|---|---|
| `agent/<slug>` (or custom feature branch) | Isolated per-task branch in `../SemPKM-<slug>` | Agent creates from `develop`, commits work, **keeps local branch** |
| `develop` | Shared integration & verification branch | Agent merges verified work here (`--no-ff`), pushes `origin/develop` |
| `main` | **Production (`colossus` home lab server)** | **User-approved release promotion only** (`develop` -> `main`) |

**Hard rules:**
1. Never commit to, merge into, or push `main` unless the user explicitly asks to release to `main` / `colossus`.
2. Never delete local feature/agent branches (omit `--delete-branch` on `scripts/worktree.py remove`) unless explicitly asked.
3. Never edit `.meta/backlog.json`, `.meta/MANAGER.md`, or `.meta/dashboard.html` on a worker branch — only the manager/merge step on `develop` updates those files (prevents parallel merge conflicts).

---

## Step 1 — Claim a Worktree, Port Slot & Seeded Stack

First inspect active worktrees and ports:

```bash
./scripts/worktree.py list
```

Create your isolated worktree (branches from `develop` by default) and claim the next collision-free port slot `N` (`1..99`):

```bash
# Standard dev & E2E stack (basic-pkm starter model + owner admin@example.com + dashboard/workflow):
./scripts/worktree.py create <slug> --seed

# Rich multi-model stack (basic-pkm + crm + zettelkasten + research + cross-model edges + bodies):
./scripts/worktree.py create <slug> --seed-demo

# Optional flags:
#   --branch <custom-name>   Custom branch name (default: agent/<slug>)
#   --slot <N>               Explicit slot 1..99 (default: first free slot not in use)
#   --install-deps           Run `npm ci` instead of symlinking node_modules (required if editing package.json)
#   --mocks                  Also start the mock-llm sidecar for Copilot tests
#   --owner-email <email>    Override owner email (default: admin@example.com)
```

### Port Allocation Map

| Stack | Compose File | Project Name | Frontend Port | API Port | Volumes |
|---|---|---|---|---|---|
| Primary Dev (slot 0) | `docker-compose.yml` | `sempkm` | `4000` | `8001` | External (`sempkm_rdf4j_data`, `sempkm_sempkm_data`) |
| Main E2E Test | `docker-compose.test.yml` | `sempkm-test` | `3901` | `8901` | Project-scoped |
| Demo / Federation | `docker-compose.demo.yml` / `federation-test.yml` | — | `3902` / `3911-3912` | — | Project-scoped |
| **Agent Worktree (slot `N`)** | **`docker-compose.agent.yml`** | **`sempkm-agent-<slug>`** | **`4000 + 10*N`** (`4010`, `4020`, …) | **`8001 + 10*N`** (`8011`, `8021`, …) | **Project-scoped (isolated)** |

`scripts/worktree.py create` writes a gitignored `.env` inside `../SemPKM-<slug>` containing `COMPOSE_PROJECT_NAME`, `COMPOSE_FILE=docker-compose.agent.yml`, `FRONTEND_PORT`, `API_PORT`, `TEST_BASE_URL`, `TEST_COMPOSE_FILE`, and `TEST_OWNER_EMAIL`. Always run `docker compose` from inside your worktree so it targets only your isolated stack.

---

## Step 2 — Re-Seeding or Resetting a Worktree Stack

To re-seed an already-running worktree (idempotent):

```bash
./scripts/worktree.py seed <slug>           # starter basic-pkm + owner + dashboard/workflow
./scripts/worktree.py seed <slug> --demo    # also runs scripts/seed-demo-data.py (4 models + edges + bodies)
```

To wipe a worktree's isolated DB/triplestore and start completely fresh:

```bash
./scripts/worktree.py down <slug> -v
./scripts/worktree.py up <slug> --seed      # or --seed-demo
```

---

## Step 3 — Hot-Reload Dev Loop (Inside `../SemPKM-<slug>`)

- **Backend Python (`backend/app/`) & Jinja2 templates:** Hot-reloaded automatically by `uvicorn --reload`.
- **Frontend JS/CSS (`frontend/static/`, `frontend/src/`, `frontend/build.js`):**
  ```bash
  ./scripts/worktree.py rebuild-assets .
  # equivalent to: cd frontend && node build.js
  ```
  `docker-compose.agent.yml` bind-mounts `./frontend/dist` into both `frontend` and `api` — no container rebuild needed.
- **`frontend/nginx.conf` changes:** `docker compose restart frontend` (from inside the worktree).
- **`pyproject.toml` or `Dockerfile` changes:** `./scripts/worktree.py up . --build --wait`.

---

## Step 3b — Mandatory Documentation Sync & E2E Test Authoring

Before moving to final verification, complete both gates in your worktree branch:

1. **Documentation Sync (check every applicable file):**
   - **`docs/guide/*.md`** — update user guide chapters for any new/changed UI flow, model, setting, command, or API behavior.
   - **`docs/index.html` & `docs/walkthroughs/`** — update if user-facing headline capabilities or walkthrough scenes changed.
   - **`CODEBASE.md` & `docs/AGENT-WORKTREES.md`** — update if new modules, scripts, or workflows were added.
   - **`TOUR.md`** — check off verified walkthrough items or record resolved bugs in the Bug & Issue Log.
   - *(If no documentation applies — e.g. pure internal refactor — note `Docs: N/A (<reason>)` for the GitHub issue closeout summary.)*
2. **Author / Update Automated Tests:**
   - Add or update `backend/tests/test_*.py` unit tests for backend logic, endpoints, or command handlers.
   - **Create or update Playwright E2E specs** under `e2e/tests/` verifying the new or fixed user-facing behavior end-to-end.

---

## Step 4 — Verification Before Merging into `develop`

Run all checks from inside your worktree (`../SemPKM-<slug>`):

```bash
# 1. Hygiene & static guards
python3 scripts/check-css-tokens.py
python3 -c "import ast, pathlib; [ast.parse(p.read_text(encoding='utf-8')) for p in pathlib.Path('backend').rglob('*.py') if '.venv' not in p.parts]"
! rg -n '^<<<<<<< ' backend/ frontend/ e2e/ --glob '*.{py,html,js,css,ts}'

# 2. Backend unit tests (including strict CSP & inline handler guards + your new/modified tests)
cd backend && /home/james/Code/SemPKM/backend/.venv/bin/pytest \
  tests/test_no_inline_handlers.py \
  tests/test_csp_middleware.py \
  tests/test_stage1_bundles.py \
  tests/test_stage1_sse_and_labels.py \
  tests/test_css_tokens.py \
  -q

# 3. Playwright E2E tests against your worktree's claimed port (strict CSP + your new/affected specs)
cd ../e2e
set -a && source ../.env && set +a
npx playwright test tests/62-csp-strict/strict-csp.spec.ts --project=chromium --retries=0
npx playwright test <path-to-new-or-affected-spec.spec.ts> --project=chromium --retries=0
```

---

## Step 5 — Merge into `develop`, Close GitHub Issue & Tear Down Worktree

1. Commit cleanly on your worktree branch (do **not** stage `.env`, `.meta/backlog.*`, or unrelated dirty files).
2. In the primary checkout (`/home/james/Code/SemPKM`), ensure you are on **`develop`** (NOT `main`), pull/fast-forward `origin/develop`, and merge:
   ```bash
   cd /home/james/Code/SemPKM
   git checkout develop
   git pull --ff-only origin develop
   git merge --no-ff agent/<slug> -m "Merge branch 'agent/<slug>' into develop"
   git push origin develop
   ```
3. Tear down the worktree directory and its isolated Docker containers/volumes **while keeping the local branch**:
   ```bash
   ./scripts/worktree.py remove <slug> --force
   ```
   Do **NOT** pass `--delete-branch` unless the user explicitly requests branch deletion.
4. **Close the assigned GitHub Issue with a structured summary** (and refresh the manager dashboard on `develop`):
   ```bash
   gh issue close <N> --comment "Summary of changes, branch/commit, docs updated (or N/A reason), and pytest + Playwright E2E results."
   gh issue edit <N> --remove-label "status:in-progress"
   python3 scripts/render_backlog.py --sync-gh
   ```

---

## Step 6 — Promoting `develop` to `main` (`colossus` Production, Tagging & GitHub Release)

Only perform this step when the user explicitly requests a release to `main` / `colossus`:

1. **Bump SemVer on `develop` first** (skip if already bumped for this release):
   - Update `backend/app/_version.py` (`__version__ = "X.Y.Z"` — currently `2.7.0`; `v3.0.0` reserved for Spatial Canvas v3.0 + Self-Adapting UI) and `backend/pyproject.toml` (`version = "X.Y.Z"`).
   - Sync lockfile & verify tests: `cd backend && /home/james/.local/bin/uv lock && /home/james/.local/bin/uv lock --check` and run `tests/test_version_consistency.py`.
   - Update `.meta/backlog.json` (`release.current_version`, `release.last_git_tag`, `release.github_releases_published`, `release.next_release_action`), run `python3 scripts/render_backlog.py`, and commit/push `develop`.
2. **Merge `develop` into `main`, tag `vX.Y.Z`, and push:**
   ```bash
   cd /home/james/Code/SemPKM
   git checkout main
   git pull --ff-only origin main
   git merge --no-ff develop -m "Release vX.Y.Z: promote develop to main for colossus"
   git tag -a vX.Y.Z -m "SemPKM vX.Y.Z"
   git push origin main --follow-tags
   ```
3. **Publish GitHub Release on `MetaCoding-io/SemPKM`:**
   ```bash
   gh release create vX.Y.Z --target main \
     --title "SemPKM vX.Y.Z — <headline>" \
     --generate-notes
   ```
   Include curated wave/milestone highlights above or alongside generated notes, then update `.meta/backlog.json` on `develop` (`last_git_tag`, `github_releases_published`), re-render `.meta/`, and return cleanly:
   ```bash
   git checkout develop
   ```
