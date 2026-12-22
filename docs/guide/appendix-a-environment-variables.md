# Appendix A: Environment Variable Reference

This appendix lists every environment variable recognized by SemPKM, drawn directly from the application configuration in `backend/app/config.py`. All variables can be set in the `environment` section of `docker-compose.yml`, in a `.env` file, or as shell environment variables.

## Complete Variable Reference

| Variable | Description | Default | Required |
|----------|-------------|---------|----------|
| `TRIPLESTORE_URL` | URL of the RDF4J triplestore server. The API connects to this endpoint for all SPARQL operations. | `http://triplestore:8080/rdf4j-server` | No |
| `REPOSITORY_ID` | Name of the RDF4J repository to use. Created automatically on first run if it does not exist. | `sempkm` | No |
| `BASE_NAMESPACE` | Base IRI namespace for user-created objects. All minted object IRIs start with this prefix. | `https://example.org/data/` | No |
| `APP_VERSION` | Application version string, exposed via the `/api/health` endpoint. | `0.1.0` | No |
| `DATABASE_URL` | SQLAlchemy-compatible connection string for the authentication and metadata database. Use `sqlite+aiosqlite:///` for SQLite or `postgresql+asyncpg://` for PostgreSQL. | `sqlite+aiosqlite:///./data/sempkm.db` | No |
| `SECRET_KEY` | Secret key for signing session cookies and authentication tokens. If empty, a random key is auto-generated on first run and saved to `SECRET_KEY_PATH`. | (empty -- auto-generated) | Recommended for production |
| `SECRET_KEY_PATH` | File path where the auto-generated secret key is stored. Only used when `SECRET_KEY` is not set. | `./data/.secret-key` | No |
| `SETUP_TOKEN_PATH` | File path where the first-run setup token is written. The owner checks this file (or the API logs) to retrieve the token during initial setup. | `./data/.setup-token` | No |
| `SESSION_DURATION_DAYS` | Number of days a session cookie remains valid before requiring re-authentication. | `30` | No |
| `SMTP_HOST` | SMTP server hostname for sending magic link emails and invitation emails. When empty, email sending is disabled and tokens are shown in the browser or API logs instead. | (empty -- disabled) | For multi-user deployments |
| `SMTP_PORT` | SMTP server port. Common values: 587 (STARTTLS), 465 (SSL), 25 (unencrypted). | `587` | No |
| `SMTP_USER` | Username for SMTP authentication. | (empty) | When SMTP is enabled |
| `SMTP_PASSWORD` | Password for SMTP authentication. | (empty) | When SMTP is enabled |
| `SMTP_FROM_EMAIL` | The "From" email address used in outgoing emails (magic links, invitations). | (empty) | When SMTP is enabled |
| `APP_BASE_URL` | Public base URL for the application (e.g., `https://app.example.com`). Used to generate WebID profile URIs and email links. When empty, derived from incoming request headers. | (empty -- derived from request) | For WebID / IndieAuth |
| `CORS_ORIGINS` | Comma-separated list of allowed CORS origins (e.g., `https://app.example.com,https://admin.example.com`). When empty, defaults to wildcard (no credentials). | (empty -- wildcard) | No |
| `COOKIE_SECURE` | Whether session cookies require HTTPS. Set to `false` for local HTTP development. Must be `true` in production behind HTTPS. | `true` | No |
| `SENTRY_DSN` | Enables error reporting for the backend and the browser. Accepts any Sentry-protocol DSN: sentry.io, a self-hosted Sentry, GlitchTip or Bugsink. When empty, nothing is loaded or sent. See [Error reporting](#error-reporting-sentry-protocol) below. | (empty -- disabled) | No |
| `SENTRY_ENVIRONMENT` | Environment name attached to reported errors (e.g., `production`, `staging`). | (empty) | No |
| `SENTRY_REPLAY_SESSION_SAMPLE_RATE` | Fraction (`0.0`-`1.0`) of browser sessions recorded as a session replay. Needs a collector that supports replays (Sentry itself; GlitchTip and Bugsink do not). | `0.0` | No |
| `SENTRY_REPLAY_ON_ERROR_SAMPLE_RATE` | Fraction (`0.0`-`1.0`) of sessions *with an error* for which the minute leading up to the error is sent as a replay. | `0.0` | No |
| `SENTRY_REPLAY_MASK_ALL` | When `true`, replays mask all text and inputs and block images/media, so they show layout and interaction but not your notes. Set to `false` to record pages exactly as the user saw them. | `true` | No |
| `DEMO_MODE` | Enable Mode A hosted demo mode. Returns a synthetic guest user, bypasses the setup wizard, enforces FastAPI read-only middleware (allowlisting safe SPARQL/canvas queries and rate-limited LLM endpoints), pauses background app polling, and enables the Demo Tour + CTA banner. Works identically in `docker-compose.demo.yml` and single-container `Dockerfile.cloud` / SemPKMCloud pods. | `false` | No |
| `DEMO_LLM_API_BASE_URL` | Optional OpenAI-compatible LLM base URL automatically synced into `InstanceConfig` when `DEMO_MODE=true` or `python -m app.demo.seed` runs. | (empty) | No |
| `DEMO_LLM_API_KEY` | Optional LLM API key encrypted and stored in `InstanceConfig` alongside `DEMO_LLM_API_BASE_URL`. | (empty) | No |
| `DEMO_LLM_DEFAULT_MODEL` | Optional default LLM model name synced into `InstanceConfig` for demo Copilot and Spatial Canvas AI Convo. | (empty) | No |
| `DEMO_LLM_RATE_LIMIT_PER_MINUTE` | Per-IP per-minute request cap for allowlisted LLM endpoints in Mode A (`0` disables). | `10` | No |
| `DEMO_LLM_DAILY_LIMIT` | Global UTC-daily request cap across all visitors for allowlisted LLM endpoints in Mode A (`0` disables). | `200` | No |
| `DEBUG` | Enable debug mode. When `true`, produces verbose logging and enables development-only features. Do not enable in production. | `false` | No |
| `CLOUD_SSO_PUBLIC_KEY` | Ed25519 public key (PEM or 32-byte base64/hex) enabling opt-in `GET /api/auth/cloud-sso` JWT handoff. When empty, `/api/auth/cloud-sso` returns `404`. | (empty -- disabled) | No |
| `CLOUD_UPGRADE_URL` | Optional HTTPS/HTTP upgrade CTA URL shown on the Admin Performance dashboard when configured. | (empty -- hidden) | No |
| `SERVE_STATIC_ASSETS` | Serve built frontend `/assets/*`, `/css/*`, `/js/*`, `/app-static/*`, and static auth pages directly from the FastAPI process (used by `Dockerfile.cloud`). | `false` | No |
| `SSE_MAX_IDLE_SECONDS` | Close idle `/api/events/stream` SSE connections after this many seconds without domain events by emitting `server:idle-close` (`0` keeps connections open with periodic `: keepalive`). | `0` | No |
| `FEDERATION_ALLOWED_ENDPOINTS` | Comma-separated allowlist of external SPARQL endpoints permitted for federated `SERVICE` queries and mirroring. Empty disables remote endpoints. | (empty -- none allowed) | No |
| `RATE_LIMIT_ENABLED` | Enable or disable `slowapi` rate limiting across auth and API endpoints. Set to `false` in automated E2E test environments. | `true` | No |
| `FIREBASE_CREDENTIALS_PATH` | Path to a Firebase Cloud Messaging service account JSON file. Empty disables push notifications. | (empty -- disabled) | No |
| `MARKETPLACE_REGISTRY_URL` | Base URL for a remote Mental Model marketplace registry. Empty disables the remote marketplace. | (empty -- disabled) | No |
| `MARKETPLACE_MODELS_DIR` | Filesystem directory where marketplace-installed Mental Model archives are stored. | `/app/data/models` | No |
| `OTEL_ENABLED` | Enable OpenTelemetry distributed tracing export. | `false` | No |
| `OTEL_EXPORTER_ENDPOINT` | OTLP HTTP endpoint for OpenTelemetry trace export when `OTEL_ENABLED=true`. | `http://jaeger:4318/v1/traces` | No |

## Storage, Rate-Limit, Research & Component Overrides

The following environment variables are read directly by backend subsystem modules (`os.environ.get(...)`) rather than `Settings` in `config.py`:

| Variable | Description | Default | Module |
|----------|-------------|---------|--------|
| `SEMPKM_BLOBS_DIR` | Root directory for content-addressed SHA-256 binary blobs (`bpkm:File` WebDAV ingest and `/api/vfs/blobs/*`). When unset, falls back to `/app/data/blobs` (if writable), `/data/blobs` (if writable), or `./data/blobs`. | Auto-detected (`/app/data/blobs` or `./data/blobs`) | `app/vfs/blobs.py` |
| `SEMPKM_APPROVED_COMPONENT_MODELS` | Comma-separated list of Mental Model IDs approved to serve Web Component ES modules (`.js`) when a non-bundled model requests component trust elevation. | (empty) | `app/services/models.py` |
| `SEMPKM_ATTACHMENTS_DIR` | Directory where uploaded object file attachments are stored and included in VFS ZIP exports. | `./data/attachments` | `app/browser/attachments.py` |
| `SEMPKM_CANVAS_ATTACHMENTS_DIR` | Directory where Spatial Canvas uploaded image attachments are stored. | `./data/canvas-attachments` | `app/canvas/service.py` |
| `SEMPKM_RESEARCH_PDF_DIR` | Directory where Research Workflow uploaded paper PDFs and their SHA-256 index (`index.json`) are stored. | `./data/research_pdfs` | `app/browser/research.py` |
| `SEMPKM_CROSSREF_API_URL` | Override the Crossref `/works` base URL used by Research Workflow DOI import previews (useful for offline mirrors or test mocks). | `https://api.crossref.org/works` | `app/browser/research.py` |
| `SEMPKM_ARXIV_API_URL` | Override the arXiv Atom query URL used by Research Workflow arXiv import previews. | `https://export.arxiv.org/api/query` | `app/browser/research.py` |
| `SEMPKM_SESSION_RATE_LIMIT` | Override `slowapi` rate limit string for cookie-authenticated browser sessions. | `120/minute` | `app/auth/rate_limit.py` |
| `SEMPKM_API_RATE_LIMIT` | Override `slowapi` rate limit string for personal human API Bearer tokens and anonymous callers. | `20/minute` | `app/auth/rate_limit.py` |
| `SEMPKM_SERVICE_RATE_LIMIT` | Override `slowapi` rate limit string for authenticated agent/service principals (also falls back to `SERVICE_RATE_LIMIT`). | `120/minute` | `app/auth/rate_limit.py` |
| `SEMPKM_URL` | Target SemPKM base URL used by the `python -m app.mcp.stdio` MCP stdio bridge. | `http://localhost:8000` | `app/mcp/stdio.py` |
| `SEMPKM_API_TOKEN` | Bearer API token used by `app.mcp.stdio` when forwarding JSON-RPC requests to `{SEMPKM_URL}/api/mcp`. | (empty) | `app/mcp/stdio.py` |
| `SEMPKM_MCP_TIMEOUT` | Request timeout in seconds for the `app.mcp.stdio` HTTP bridge. | `30.0` | `app/mcp/stdio.py` |
| `SEMPKM_CHANNEL` | Override the build channel reported by version metadata (e.g., `release`, `dev`). | `release` | `app/_version.py` |
| `SEMPKM_GIT_SHA` | Override the Git commit SHA reported by version metadata. | (from `.meta` / empty) | `app/_version.py` |
| `SEMPKM_COMMITS_AHEAD` | Override the commits-ahead count reported by version metadata. | (from `.meta` / empty) | `app/_version.py` |
| `ASSET_MANIFEST_PATH` | Override the built frontend `manifest.json` path used to resolve hashed `/assets/*` URLs. | (auto-detected) | `app/template_helpers.py` |
| `APP_PLATFORM_URL` | Override the platform base URL passed to sandboxed App Platform subprocesses. | (empty -- derived) | `app/apps/manager.py` |

## Docker Compose Variables

The following variables are used by `docker-compose.yml` to configure the triplestore container, but are not part of the Python application settings:

| Variable | Description | Default | Service |
|----------|-------------|---------|---------|
| `JAVA_OPTS` | JVM options for the RDF4J triplestore. Controls heap memory allocation. | `-Xmx1g` | `triplestore` |

## App-Specific Variables

The following variables configure individual sync apps. They are set in the `environment` section of `docker-compose.yml` on the `api` service.

| Variable | Description | Default | App |
|----------|-------------|---------|-----|
| `GITHUB_API_URL` | Override the GitHub REST API base URL. Used for GitHub Enterprise or testing with a mock server. | `https://api.github.com` | GitHub Sync |
| `JIRA_API_URL` | Override the Jira REST API base URL. Used for testing with a mock server. | Uses the site URL from the app's stored credentials | Jira Sync |
| `MONDAY_API_URL` | Override the Monday.com GraphQL API URL. Used for testing with a mock server. | `https://api.monday.com/v2` | Monday.com Sync |

## Error reporting (Sentry protocol)

Error reporting is off unless `SENTRY_DSN` is set. When it is set:

- **Backend:** unhandled exceptions and `ERROR`-level log records are reported.
- **Browser:** uncaught JavaScript errors are reported. The browser SDK is only downloaded when a DSN is configured, and it posts to SemPKM itself (`/api/monitoring/envelope`), which forwards to your collector. Browsers never contact the collector directly, so the collector only has to be reachable from the SemPKM API container.

Because a knowledge base is private, reports are scrubbed before they leave SemPKM: no cookies or auth headers, no request bodies, no URL query strings, no local variable values, no console output and no log lines as breadcrumbs. Exception messages and stack traces are sent as they are, so an error message that quotes your data will include it.

Session replay is a separate opt-in (`SENTRY_REPLAY_*`) and only works with collectors that implement it. With the default `SENTRY_REPLAY_MASK_ALL=true` a replay contains page structure and clicks but masked text; it still records the address of each page visited. Set it to `false` only on instances where whoever reads the replays is allowed to read the content.

Example for a self-hosted collector:

```bash
SENTRY_DSN=https://<public-key>@errors.example.com/1
SENTRY_ENVIRONMENT=production
# Optional: keep a replay of the minute before each browser error
SENTRY_REPLAY_ON_ERROR_SAMPLE_RATE=1.0
```

> **Upgrading from 2.10 or earlier:** the `POSTHOG_ENABLED`, `POSTHOG_API_KEY` and `POSTHOG_HOST` variables were removed along with the PostHog integration. They are ignored if still present.

## Configuration Precedence

SemPKM uses Pydantic Settings for configuration loading. Values are resolved in this order (highest priority first):

1. **Shell environment variables** -- set directly in the container environment
2. **Docker Compose `environment` section** -- defined in `docker-compose.yml`
3. **`.env` file** -- loaded automatically if present in the working directory
4. **Default values** -- hardcoded in `config.py`

## Examples

### Minimal Production Configuration

```env
SECRET_KEY=your-64-char-random-string
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_USER=sempkm@example.com
SMTP_PASSWORD=your-smtp-password
SMTP_FROM_EMAIL=sempkm@example.com
```

### PostgreSQL with Custom Namespace

```env
DATABASE_URL=postgresql+asyncpg://sempkm:password@db:5432/sempkm
BASE_NAMESPACE=https://knowledge.example.com/data/
SECRET_KEY=your-64-char-random-string
```

### Extended Session Duration

```env
SESSION_DURATION_DAYS=90
```

## See Also

- [Production Deployment](21-production-deployment.md) -- full deployment guide
- [Installation and Setup](03-installation-and-setup.md) -- first-run configuration

---

**Previous:** [Chapter 49: IndieAuth](49-indieauth.md) | **Next:** [Appendix B: Keyboard Shortcut Reference](appendix-b-keyboard-shortcuts.md)
