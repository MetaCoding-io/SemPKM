# Parallel Agent Worktrees & Isolated Docker Stacks

SemPKM supports running multiple AI agent sessions in parallel against the same repository using **git worktrees** paired with an isolated, hot-reloading Docker Compose stack (`docker-compose.agent.yml`) managed by `scripts/worktree.py`.

## How It Works

Each agent worktree gets:
- **Isolated working tree & branch** in a sibling folder (default: `../SemPKM-<name>`, branch `agent/<name>` or `--branch <custom>`).
- **Auto-assigned port slot `N` (`1..99`)** that avoids all reserved SemPKM ports:

| Stack | Compose File | Project Name | Frontend Port | API Port | Volumes |
|---|---|---|---|---|---|
| Main Dev (slot 0) | `docker-compose.yml` | `sempkm` | `4000` | `8001` | External (`sempkm_rdf4j_data`, `sempkm_sempkm_data`) |
| Main E2E Test | `docker-compose.test.yml` | `sempkm-test` | `3901` | `8901` | Project-scoped |
| Demo / Federation | `docker-compose.demo.yml` / `federation-test.yml` | — | `3902` / `3911–3912` | — | Project-scoped |
| **Agent Worktree (slot `N`)** | **`docker-compose.agent.yml`** | **`sempkm-agent-<name>`** | **`4000 + 10*N`** (`4010`, `4020`, …) | **`8001 + 10*N`** (`8011`, `8021`, …) | **Project-scoped (never touches main DB)** |

- **Automatic Compose isolation via `.env`:** `scripts/worktree.py create` writes a gitignored `.env` inside the worktree containing:
  ```env
  COMPOSE_PROJECT_NAME=sempkm-agent-<name>
  COMPOSE_FILE=docker-compose.agent.yml
  FRONTEND_PORT=4010
  API_PORT=8011
  TEST_BASE_URL=http://localhost:4010
  TEST_COMPOSE_FILE=docker-compose.agent.yml
  OTEL_ENABLED=false
  RATE_LIMIT_ENABLED=false
  ```
  Because Docker Compose reads `COMPOSE_FILE` and `COMPOSE_PROJECT_NAME` from `.env` automatically, running plain `docker compose up -d`, `docker compose logs api`, or `docker compose down -v` **from inside the worktree** always targets that worktree's isolated stack and can never collide with port `4000` or main's external volumes.

- **Lightweight 3-container dev stack:** `docker-compose.agent.yml` runs only `triplestore` (`-Xmx512m`), `api` (`uvicorn --reload`), and `frontend` (`nginx`). Jaeger and the 10 E2E mock sidecars are omitted by default (pass `--mocks` to include `mock-llm` for Copilot testing).

## Quickstart

### 1. Create a worktree (and optionally start Docker)
```bash
# Default: branches from main checkout's current branch, symlinks node_modules
./scripts/worktree.py create ui-modernization --branch stage-2-ui-modernization --start --wait

# If this branch will modify frontend/package.json or e2e/package.json, install
# isolated node_modules instead of symlinking from the main checkout:
./scripts/worktree.py create ui-modernization --branch stage-2-ui-modernization --install-deps --start --wait
```

### 2. Inspect active worktrees and ports
```bash
./scripts/worktree.py list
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
`e2e/playwright.config.ts`, `e2e/fixtures/test-harness.ts`, and `e2e/fixtures/auth.ts` honor `TEST_BASE_URL`, `TEST_COMPOSE_FILE`, and `COMPOSE_PROJECT_NAME`:
```bash
cd /home/james/Code/SemPKM-<name>
set -a && source .env && set +a
npx playwright test --project=chromium e2e/tests/...
```
For specs that require the external sync-app mock sidecars (`mock-linear`, `mock-github`, etc.), use the main `docker-compose.test.yml` stack instead.

### 5. Stop or remove a worktree
```bash
# Stop containers (keep isolated DB/triplestore state)
./scripts/worktree.py down ui-modernization

# Stop containers and wipe this worktree's isolated DB/triplestore
./scripts/worktree.py down ui-modernization -v

# Tear down containers + isolated volumes and remove the git worktree
./scripts/worktree.py remove ui-modernization --force
# Add --delete-branch after merging if you also want the local branch removed
```

## Rules for Parallel Agents

1. **Stay inside your assigned worktree directory.** Never edit files or run `git checkout` in the main checkout (`/home/james/Code/SemPKM`) while another session owns it.
2. **Always run `docker compose` from your worktree root** (or via `./scripts/worktree.py up|down <name>`) so `.env` scopes `COMPOSE_FILE` and `COMPOSE_PROJECT_NAME`. Never run `docker-compose.yml` against main's external volumes from a worktree.
3. **Never touch `frontend/node_modules` when symlinked.** If your task updates npm dependencies in `package.json`, create the worktree with `--install-deps` (or remove the symlink and run `npm ci` inside your worktree).
4. **Keep lane boundaries clear.** Agree up front on feature ownership (e.g. one session owns Spatial Canvas files, another owns general workspace modernization) and avoid overlapping edits in shared files (`workspace.css`, `base.html`, `theme.css`) until merge time.
5. **Verify `frontend/dist` exists before `docker compose up`.** Using `./scripts/worktree.py create` / `up` handles this automatically; if starting manually, run `cd frontend && node build.js` first so Docker doesn't create an empty root-owned `frontend/dist/` directory.
