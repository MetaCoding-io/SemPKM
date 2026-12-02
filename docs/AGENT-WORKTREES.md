# Parallel Agent Worktrees & Isolated Docker Stacks

SemPKM supports running multiple AI agent sessions in parallel against the same repository using **git worktrees** paired with an isolated, hot-reloading Docker Compose stack (`docker-compose.agent.yml`) managed by `scripts/worktree.py`.

> **Antigravity Integration:** Workspace rules in [`GEMINI.md`](../GEMINI.md) (always-on), the worker runbook [`.agents/skills/sempkm-agent-workflow/SKILL.md`](../.agents/skills/sempkm-agent-workflow/SKILL.md), and the project-manager skill [`.agents/skills/sempkm-project-manager/SKILL.md`](../.agents/skills/sempkm-project-manager/SKILL.md) automatically teach Antigravity agents this branching, port-claiming, seeding, backlog, documentation, and E2E workflow.

## Branching & Production Model (`develop` vs `main`)

| Branch | Purpose | Rule |
|---|---|---|
| `agent/<name>` (or feature branch) | Isolated per-session worktree branch | Branched from `develop`; **local branch kept** after merge to tie back to AI conversations |
| `develop` | Shared integration branch | All agent work merges into `develop` first and pushes to `origin/develop` |
| `main` | **Production (`colossus` home lab server)** | Never targeted directly by agent merges; updated only via explicit user-approved promotion (`develop` → `main`) paired with an annotated SemVer tag (`vX.Y.Z`) and GitHub Release |

## How Port Claiming & Isolation Work

Each agent worktree gets:
- **Isolated working tree & branch** in a sibling folder (default: `../SemPKM-<name>`, branch `agent/<name>` or `--branch <custom>`, defaulting to `--base develop`).
- **Auto-assigned port slot `N` (`1..99`)** that checks both existing worktree `.env` files and live listening sockets to avoid all collisions:

| Stack | Compose File | Project Name | Frontend Port | API Port | Volumes |
|---|---|---|---|---|---|
| Main Dev (slot 0) | `docker-compose.yml` | `sempkm` | `4000` | `8001` | External (`sempkm_rdf4j_data`, `sempkm_sempkm_data`) |
| Main E2E Test | `docker-compose.test.yml` | `sempkm-test` | `3901` | `8901` | Project-scoped |
| Demo / Federation | `docker-compose.demo.yml` / `federation-test.yml` | — | `3902` / `3911–3912` | — | Project-scoped |
| **Agent Worktree (slot `N`)** | **`docker-compose.agent.yml`** | **`sempkm-agent-<name>`** | **`4000 + 10*N`** (`4010`, `4020`, …) | **`8001 + 10*N`** (`8011`, `8021`, …) | **Project-scoped (never touches main DB)** |

- **Automatic Compose & E2E isolation via `.env`:** `scripts/worktree.py create` writes a gitignored `.env` inside the worktree containing:
  ```env
  AGENT_WORKTREE_NAME=<name>
  AGENT_WORKTREE_SLOT=1
  COMPOSE_PROJECT_NAME=sempkm-agent-<name>
  COMPOSE_FILE=docker-compose.agent.yml
  FRONTEND_PORT=4010
  API_PORT=8011
  TEST_BASE_URL=http://localhost:4010
  TEST_COMPOSE_FILE=docker-compose.agent.yml
  TEST_OWNER_EMAIL=admin@example.com
  OTEL_ENABLED=false
  RATE_LIMIT_ENABLED=false
  ```
  Because Docker Compose reads `COMPOSE_FILE` and `COMPOSE_PROJECT_NAME` from `.env` automatically, running plain `docker compose up -d`, `docker compose logs api`, or `docker compose down -v` **from inside the worktree** always targets that worktree's isolated stack and can never collide with port `4000` or main's external volumes.

- **Lightweight 3-container dev stack:** `docker-compose.agent.yml` runs only `triplestore` (`-Xmx512m`), `api` (`uvicorn --reload`), and `frontend` (`nginx`). Jaeger and the E2E mock sidecars are omitted by default (pass `--mocks` to include `mock-llm` for Copilot testing).

## Quickstart

### 1. Inspect active worktrees and claimed ports
```bash
./scripts/worktree.py list
```

### 2. Create a worktree, claim ports, start Docker, and seed data
```bash
# Starter seed (branches from develop, claims next free slot, claims owner admin@example.com,
# auto-installs basic-pkm, and seeds Getting Started dashboard + sample workflow):
./scripts/worktree.py create my-feature --seed

# Full 4-model demo seed (also installs crm, zettelkasten, research + cross-model edges & bodies):
./scripts/worktree.py create my-feature --seed-demo

# If this branch will modify frontend/package.json or e2e/package.json, install
# isolated node_modules instead of symlinking from the main checkout:
./scripts/worktree.py create my-feature --install-deps --seed
```

To re-seed an already-running worktree later (idempotent):
```bash
./scripts/worktree.py seed my-feature          # starter basic-pkm + owner + dashboard/workflow
./scripts/worktree.py seed my-feature --demo   # full 4-model demo dataset
```

### 3. Hot-reload workflow inside a worktree
- **Python (`backend/app/`) & Jinja2 templates:** Auto-reloads via `uvicorn --reload`.
- **Frontend JS/CSS bundles (`frontend/static/`, `frontend/src/`, `frontend/build.js`):**
  `docker-compose.agent.yml` bind-mounts `./frontend/dist` read-only into both `frontend` and `api`. Run:
  ```bash
  ./scripts/worktree.py rebuild-assets .
  # or: cd frontend && node build.js
  ```
  `api` hot-reloads `manifest.json` on the next request and `nginx` serves the new hashed bundles immediately — **no Docker image rebuild needed**.
- **`frontend/nginx.conf` changes:** `docker compose restart frontend` (from inside the worktree).
- **`pyproject.toml` or `Dockerfile` changes:** `./scripts/worktree.py up . --build --wait`.

### 4. Run Playwright / E2E tests against your worktree stack
`e2e/playwright.config.ts`, `e2e/fixtures/test-harness.ts`, and `e2e/fixtures/auth.ts` honor `TEST_BASE_URL`, `TEST_OWNER_EMAIL`, `TEST_COMPOSE_FILE`, and `COMPOSE_PROJECT_NAME`:
```bash
cd /home/james/Code/SemPKM-<name>
set -a && source .env && set +a
cd e2e && npx playwright test --project=chromium tests/62-csp-strict/strict-csp.spec.ts
```
For specs that require the external sync-app mock sidecars (`mock-linear`, `mock-github`, etc.), use the main `docker-compose.test.yml` stack instead.

### 5. Merge into `develop` and remove the worktree
```bash
# Merge verified branch into develop (NEVER main — main is colossus production)
cd /home/james/Code/SemPKM
git checkout develop
git pull --ff-only origin develop
git merge --no-ff agent/my-feature -m "Merge branch 'agent/my-feature' into develop"
git push origin develop

# Tear down containers + isolated volumes and remove the git worktree
# (Omit --delete-branch so the local branch stays tied to its AI conversation)
./scripts/worktree.py remove my-feature --force
```

### 6. Stop or wipe a worktree without removing it
```bash
# Stop containers (keep isolated DB/triplestore state)
./scripts/worktree.py down my-feature

# Stop containers and wipe this worktree's isolated DB/triplestore, then start fresh
./scripts/worktree.py down my-feature -v
./scripts/worktree.py up my-feature --seed
```

### 7. Promoting `develop` to `main` (Declarative PR Automation & Releases)
Release promotion is driven by `.meta/release.json` and two GitHub Actions workflows (so parallel worker branches never bump `_version.py` or `uv.lock`):

1. **Declare bump intent on `develop`** as waves/features land:
   ```bash
   python3 scripts/prepare_release.py --set-bump minor    # monotonic unless --force
   # or explicit milestone jump:
   python3 scripts/prepare_release.py --set-version 3.0.0
   ```
2. **Open a PR `develop` → `main` on GitHub:**
   - `.github/workflows/prepare-release.yml` resolves the next SemVer against `main`, runs `scripts/prepare_release.py --apply`, verifies `uv lock --check`, `render_backlog.py --check`, and tests, pushes `chore(release): prepare vX.Y.Z` to `develop` (avoiding `main` divergence), and updates a sticky PR preview comment.
   - *(On local `develop` and worktrees, `.githooks/post-*` and `scripts/worktree.py` run `scripts/stamp_build_meta.py` to display `vX.Y.Z-dev.<N>+<sha>` in the UI and `/api/health`.)*
3. **Merge the PR into `main`:**
   - `.github/workflows/publish-release.yml` automatically creates annotated tag `vX.Y.Z` on `main` and publishes the GitHub Release (`gh release create vX.Y.Z --generate-notes`).
4. *(Manual CLI fallback if releasing without GitHub Actions PR merge)*:
   ```bash
   python3 scripts/prepare_release.py --base-ref origin/main --apply
   git add backend/app/_version.py backend/pyproject.toml backend/uv.lock .meta/ && git commit -m "chore(release): prepare vX.Y.Z"
   git checkout main && git pull --ff-only origin main && git merge --no-ff develop -m "Release vX.Y.Z"
   git tag -a vX.Y.Z -m "SemPKM vX.Y.Z" && git push origin main --follow-tags
   gh release create vX.Y.Z --target main --title "SemPKM vX.Y.Z" --generate-notes
   git checkout develop
   ```

## Rules for Parallel Agents

1. **Always branch from `develop` and merge into `develop` first.** `main` is reserved for the `colossus` home lab server (production) and is only updated on explicit user promotion (`develop` → `main`).
2. **Keep local branches.** Do not pass `--delete-branch` unless explicitly instructed.
3. **Stay inside your assigned worktree directory.** Never edit files or run `git checkout` in the main checkout (`/home/james/Code/SemPKM`) while another session owns it.
4. **Always run `docker compose` from your worktree root** (or via `./scripts/worktree.py up|down|seed <name>`) so `.env` scopes `COMPOSE_FILE` and `COMPOSE_PROJECT_NAME`. Never run `docker-compose.yml` against main's external volumes from a worktree.
5. **Never touch `frontend/node_modules` when symlinked.** If your task updates npm dependencies in `package.json`, create the worktree with `--install-deps` (or remove the symlink and run `npm ci` inside your worktree).
6. **Keep lane boundaries clear.** Check [`.meta/MANAGER.md`](../.meta/MANAGER.md) or [`.meta/dashboard.html`](../.meta/dashboard.html) before dispatching parallel sessions and assign at most one active worktree per `lane`. Never edit `.meta/backlog.json`, `.meta/MANAGER.md`, or `.meta/dashboard.html` on worker branches — only the manager/merge step on `develop` updates them via `python3 scripts/render_backlog.py --sync-gh`.
7. **Verify `frontend/dist` exists before `docker compose up`.** Using `./scripts/worktree.py create` / `up` handles this automatically; if starting manually, run `cd frontend && node build.js` first so Docker doesn't create an empty root-owned `frontend/dist/` directory.
8. **Enforce the Docs + E2E Definition of Done.** Update applicable docs (`docs/guide/*.md`, `CODEBASE.md`, `TOUR.md`), create/update and run Playwright E2E specs + `pytest` guards against your worktree stack before merging into `develop`, and close your assigned GitHub issue with a structured summary.
