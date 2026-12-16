# Scripts

Utility scripts for managing a SemPKM instance.

## Available Scripts

### `worktree.py`

Creates and manages isolated git worktrees paired with hot-reloading Docker Compose stacks (`docker-compose.agent.yml`) so multiple agents or branches can run in parallel without port or database collisions.

```bash
./scripts/worktree.py create <name> --branch <branch> --start --wait
./scripts/worktree.py list
./scripts/worktree.py rebuild-assets <name>
./scripts/worktree.py down <name> -v
./scripts/worktree.py remove <name> --force
```

See [`docs/AGENT-WORKTREES.md`](../docs/AGENT-WORKTREES.md) for port allocation, hot-reload details, Playwright usage, and parallel-agent rules.

### `preview-docs.sh`

Serves the static `/docs` directory (marketing site, User Guide, and Walkthroughs) locally via Python's `http.server` so you can preview changes before merging into `main` (GitHub Pages).

```bash
./scripts/preview-docs.sh        # http://127.0.0.1:8099/
./scripts/preview-docs.sh 9000   # custom port
```

### `reset-instance.sh`

Resets the SemPKM instance to a clean first-run state. Wipes the auth database (users, sessions, invitations), the setup token, and the secret key. After restarting, the API enters setup mode and displays a new setup token in the terminal logs.

```bash
./scripts/reset-instance.sh
docker compose logs api   # see the new setup token
```

**What it deletes:**
- `/app/data/sempkm.db` — SQLite auth database
- `/app/data/.setup-token` — persisted setup token
- `/app/data/.secret-key` — auto-generated secret key

**What it preserves:**
- RDF4J triplestore data (knowledge graph is untouched)
- Installed models
- Docker volumes other than auth data
