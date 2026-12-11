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

## Step 6 — Promoting `develop` to `main` (`colossus` Production, PR Release Automation & GitHub Release)

Only perform or initiate a release to `main` / `colossus` when explicitly requested by the user.

### Automated PR Workflow (Preferred)
1. **Declare bump intent on `develop`** (before or as waves finish):
   ```bash
   python3 scripts/prepare_release.py --set-bump minor    # monotonic: major > minor > patch
   # or set an explicit target (e.g., Spatial Canvas v3.0):
   python3 scripts/prepare_release.py --set-version 3.0.0
   ```
   *(Meanwhile `scripts/stamp_build_meta.py` keeps local `develop` / worktrees stamped as `vX.Y.Z-dev.<N>+<sha>` via `.githooks/post-*` and `scripts/worktree.py`, without dirtying tracked files.)*
2. **Push `develop` and open/update the `develop` -> `main` PR:**
   - `.github/workflows/prepare-release.yml` runs `scripts/prepare_release.py --base-ref origin/main --apply`, verifies `uv lock --check` + `render_backlog.py --check` + unit tests, commits any `chore(release): prepare vX.Y.Z` update onto `develop`, and posts a sticky release-preview comment on the PR.
3. **Merge the PR into `main` on GitHub:**
   - `.github/workflows/publish-release.yml` idempotently cuts annotated git tag `vX.Y.Z` on `main` and publishes the GitHub Release (`gh release create --generate-notes`).
   - Then update `.meta/backlog.json` `release` (`last_git_tag`, `github_releases_published`) on `develop` and run `python3 scripts/render_backlog.py`.

### Manual CLI Fallback (Local Release Without GitHub PR)
```bash
cd /home/james/Code/SemPKM
python3 scripts/prepare_release.py --base-ref origin/main --apply
git checkout main && git pull --ff-only origin main
git merge --no-ff develop -m "Release vX.Y.Z: promote develop to main for colossus"
git tag -a vX.Y.Z -m "SemPKM vX.Y.Z"
git push origin main --follow-tags
gh release create vX.Y.Z --target main --title "SemPKM vX.Y.Z" --generate-notes
git checkout develop
```
