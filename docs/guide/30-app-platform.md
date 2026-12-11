# Chapter 30: App Platform

The **App Platform** lets you extend SemPKM with installable applications. Apps can add new pages to the workspace, contribute panels and views, override object renderers, run scheduled background tasks, and interact with the knowledge graph through a sandboxed SDK. The platform manages app lifecycle (install, start, stop, uninstall) and enforces a permissions model that limits what each app can access.

This chapter covers two perspectives: **managing apps** from the admin portal, and **building apps** with the SDK.

## Managing Apps

Apps are managed from the **Admin > Applications** page. This page lists all installed apps with their current status, and provides controls for installing, starting, stopping, and removing apps.

### The Applications Page

Navigate to **Admin > Applications** to see the apps management interface. The page shows:

- An **Install App** form at the top for adding new apps
- A card for each installed app showing its name, version, status badge, description, uptime, PID, and restart count
- Action buttons on each card for start, stop, and restart

### Installing an App

To install an app:

1. Enter either the app's **ID slug** (e.g., `my-app`) or its **absolute path** directly inside the platform's apps directory (e.g., `/app/apps/my-app`) in the install form.
2. Click **Install**.
3. The platform verifies directory containment (`AppManager.resolve_contained_app_dir`), validates that the directory contains a valid contained `manifest.yaml`, reads the manifest, prepares the app's virtual environment, registers the app, and starts it.

If validation fails (missing manifest, invalid fields, or a path outside the apps directory), a generic error message appears at the top of the page without exposing internal host filesystem paths.

#### Path Containment and Shared SDK Runtime

For multi-tenant and SaaS security as well as disk efficiency:

- **Strict directory & symlink containment:** Both `POST /admin/apps/install` and `AppManager.install()` enforce `resolve_contained_app_dir()`, ensuring the target directory is a direct child of the configured apps root (`/app/apps`). Path traversal (`../`), nested subdirectories, arbitrary paths outside `/app/apps` (such as `/app/data/...`), and symlinks on the app directory, `manifest.yaml`, or `backend.requirements` that escape the contained app directory are rejected.
- **Deduplicated per-app virtual environments:** Each installed app receives an isolated virtual environment created with `uv venv --system-site-packages` and `--no-cache` package installation. In container images (`backend/Dockerfile`), `sempkm-app-sdk` and shared platform dependencies (`fastapi`, `uvicorn`, `httpx`, `PyJWT`, `jinja2`) are pre-installed in `/app/.venv` and bridged into each app's venv via `_sempkm_platform.pth` in its `site-packages/` directory—eliminating ~78 MB of duplicate dependency copies per app while still installing any app-specific `requirements.txt` packages. In development environments without a pre-installed platform SDK, the installer automatically falls back to installing the local SDK into the app venv.

### App Status and Monitoring

Each app card displays a color-coded status badge:

| Status | Badge | Meaning |
|--------|-------|---------|
| Running | Green | App process is alive and responding to health checks |
| Stopped | Gray | App is installed but not running |
| Error | Red | App crashed or failed to start — check the error message |
| Installing | Blue | App is being set up (brief transitional state) |

The app detail page (click the app name) shows additional monitoring data:

- **PID** — the OS process ID of the running app
- **Uptime** — how long the app has been running since last start
- **Restart count** — how many times the platform has restarted the app (includes crash recovery restarts)
- **Error message** — if the app is in error state, the last error is displayed
- **Logs** — recent log output from the app process

### Starting, Stopping, and Restarting

From the app detail page:

- **Start** — available when the app is stopped or in error state. Launches the app process and runs the `on_startup` lifecycle hook.
- **Stop** — available when the app is running. Sends a shutdown signal, runs the `on_shutdown` hook, and terminates the process.
- **Restart** — available when the app is running. Stops and immediately restarts the app. Useful after configuration changes.

The platform includes automatic **crash recovery**: if a running app's process exits unexpectedly, the platform detects this and restarts it with exponential backoff (1s → 2s → 4s, up to a maximum).

### Task Monitoring

Apps can declare scheduled background tasks in their manifest. The app detail page shows a **Task History** section with:

- **Task configuration** — each declared task with its ID, description, default interval, and retry policy. You can override the interval or pause individual tasks from this panel.
- **Recent runs table** — a history of task executions showing task ID, start time, status (success/error/running), duration in milliseconds, and any error message.

### Uninstalling an App

Click the red **Uninstall** button on the app detail page. A confirmation dialog appears warning that the app will be stopped and its data removed. Confirm to proceed.

Uninstalling stops the running process, calls the `on_uninstall` lifecycle hook (if the app defines one), and removes the app's registration from the platform.

### Permissions Display

The app detail page shows a **Permissions** section listing commands, network domains, SPARQL access, and background task status.

### Platform-Rendered App Settings

Apps that declare a `settings` list in `manifest.yaml` (and `permissions.settings: true`) automatically receive a platform-rendered configuration UI and JSON API — no bespoke settings HTML routes are needed:

- **Settings UI:** Navigate to `/admin/apps/{app_id}/settings` to view and edit every declared `AppSettingDef` (`text`, `password`, `toggle`, `select`, and `number` inputs, pre-filled with saved values or manifest `default`s, plus a **Reset to Defaults** button).
- **JSON API:** `GET /api/apps/{app_id}/settings` returns the setting definitions, effective values, and stored overrides; `PUT` / `POST` / `PATCH /api/apps/{app_id}/settings` validates and updates one or more settings.
- **State Storage Alignment:** Settings are persisted to the app's state graph (`urn:sempkm:app:{app_id}:state` under `urn:sempkm:state:settings:{key}`), so values saved in the platform UI are immediately visible via `ctx.settings.get(key)`.
- **Change Hooks:** Updating or resetting settings invokes the app's `settings-changed` lifecycle hook (`@app.on_settings_changed`, if registered and the app is running) and dispatches an `app.settings.changed` webhook event (with `password` fields redacted).

## Building Apps with the SDK

The SemPKM App SDK (`sempkm_app_sdk`) provides the framework for building apps. Apps are Python packages with a manifest file, an entry point that defines handlers, and optional frontend assets.

### App Directory Structure

A typical app directory looks like this:

```
my-app/
├── manifest.yaml           # App metadata, permissions, UI declarations
├── app.py                  # Python entry point with App instance
├── requirements.txt        # Python dependencies (optional)
└── frontend/
    ├── static/
    │   ├── styles.css      # App-specific CSS
    │   └── app.js          # App-specific JavaScript
    └── templates/
        ├── main.html       # Jinja2 templates for fragment routes
        └── right-pane.html
```

### The Manifest File (manifest.yaml)

The manifest declares your app's identity, permissions, tasks, and UI integration points. Here is a condensed example based on the test app (see `apps/test-app/manifest.yaml` for the full version):

```yaml
appId: "test-app"
name: "Test Application"
version: "1.0.0"
description: "Comprehensive test app exercising all SDK features"

permissions:
  commands: ["object.create"]
  sparql: { read: true }
  backgroundTasks: true
  network: []

backend:
  entrypoint: "app:test_app"

tasks:
  - id: "heartbeat"
    description: "Periodic heartbeat check"
    interval: "5m"
    retryPolicy: { maxRetries: 1, maxBackoff: "10s" }

frontend:
  staticDir: "frontend/static"
  css: ["styles.css"]
  js: ["app.js"]

ui:
  pages:
    - id: "main"
      path: "/main"
      label: "Test App"
      icon: "flask-conical"
      nav: "apps"
      fragment: "main"
  contributions:
    rightPane:
      - id: "test-info"
        label: "Test Info"
        icon: "info"
        fragment: "right-pane"
        targetTypes: ["*"]
        priority: 50
    views:
      - id: "test-view"
        label: "Test View"
        icon: "test-tubes"
        fragment: "test-view"
    commandPalette:
      - id: "test-command"
        label: "Test App Command"
        keywords: ["test", "demo"]
        actionType: "dialog"
        fragment: "command-dialog"
  objectRenderers:
    - type: "urn:sempkm:test:TestRenderedType"
      modes: { read: "read-renderer" }
```

Key manifest fields:

| Field | Description |
|-------|-------------|
| `appId` | Unique identifier for the app (used in IRI prefixes, API paths) |
| `name` / `version` | Display name and semantic version |
| `permissions` | What the app is allowed to access (see Permissions section) |
| `backend.entrypoint` | Python `module:attribute` path to the `App` instance |
| `tasks` | Scheduled background tasks with interval and retry config |
| `frontend` | Static asset directory and CSS/JS files to inject |
| `ui.pages` | Standalone pages registered in the workspace navigation |
| `ui.contributions` | Panels, views, and command palette entries |
| `ui.objectRenderers` | Custom renderers for specific RDF types |
| `settings` | User-configurable app settings (requires `permissions.settings: true`). Each setting's `key` matches `^[a-zA-Z][a-zA-Z0-9_]*$` (1–64 chars, allowing camelCase and `snake_case`, unified with Mental Model settings), `label` is 1–200 chars, `inputType` is `text \| password \| toggle \| select \| number` (`select` requires non-empty `options`). |

### The App Class and Decorators

Create an `App` instance and register handlers using decorators:

```python
from sempkm_app_sdk import App, AppContext
from starlette.requests import Request
from starlette.responses import HTMLResponse

app = App("my-app")

@app.on_startup
def on_startup(ctx: AppContext):
    print(f"App started: {ctx.app_id}")

@app.on_shutdown
def on_shutdown(ctx: AppContext):
    print(f"App stopped: {ctx.app_id}")

@app.route("/_fragments/main")
async def main_page(request: Request):
    ctx = request.app.state.ctx
    return HTMLResponse(ctx.render_template("main.html"))

@app.task("heartbeat")
def heartbeat(ctx: AppContext):
    return {"status": "alive"}
```

Available decorators:

| Decorator | Signature | When it runs |
|-----------|-----------|-------------|
| `@app.on_install` | `fn(ctx: AppContext)` | Once, when the app is first installed |
| `@app.on_startup` | `fn(ctx: AppContext)` | Each time the app process starts |
| `@app.on_shutdown` | `fn(ctx: AppContext)` | Each time the app process stops |
| `@app.on_uninstall` | `fn(ctx: AppContext)` | Once, when the app is removed |
| `@app.on_settings_changed` | `fn(ctx: AppContext[, changed: dict])` | Whenever platform-managed app settings are updated or reset |
| `@app.route(path)` | `async fn(request: Request)` | On each HTTP request to the path |
| `@app.task(task_id)` | `fn(ctx: AppContext)` | On schedule, per manifest interval |

### AppContext and SDK Clients

Every handler receives an `AppContext` instance that provides scoped access to platform services. The context is available as `ctx` in lifecycle/task handlers, and as `request.app.state.ctx` in route handlers.

**Properties:**

| Property | Client | Description |
|----------|--------|-------------|
| `ctx.commands` | `CommandClient` | Execute platform commands via `execute(command_type, params)` (posts `{"command": ..., "params": ...}` to `POST /api/commands`) or `bulk()` (`POST /api/commands/bulk`), including `object.create` (with optional deterministic `iri`), `object.upsert`, `object.patch`, `object.delete`, `body.set`, `body.diff`, `edge.create`, and `edge.patch`. Also provides `get_body_hash(iri)` (`GET /api/commands/body-hash`), `set_body(iri, body, expected_hash=..., if_match=...)`, `compute_body_hash(body)`, and raises `BodyConflictError` (`409 Conflict`) on stale-hash optimistic concurrency failures. Enforces the `permissions.commands` whitelist and app IRI prefix policy. |
| `ctx.graph` | `GraphClient` | Run SPARQL SELECT queries against the knowledge graph (`await ctx.graph.query(sparql)`). Gated by `permissions.sparql.read` (`sparql: { read: true }` in `manifest.yaml`). |
| `ctx.state` | `StateClient` | Key-value storage scoped to `urn:sempkm:app:{appId}:state` via the dedicated `/api/apps/{appId}/state` endpoint (authenticated with the app's per-app JWT). Persists across restarts. |
| `ctx.settings` | `SettingsClient` | App settings (delegates to `StateClient` with a `settings:` key prefix). |
| `ctx.http` | `HttpClient` | Make external HTTP requests. Restricted to domains listed in `permissions.network`. |

**Template rendering:**

```python
html = ctx.render_template("my-template.html", title="Hello", items=data)
```

Templates are loaded from `{app_dir}/frontend/templates/` using Jinja2 with autoescape enabled. Static CSS and JS assets listed under `frontend.css` / `frontend.js` are copied from `frontend.staticDir` on install and served by nginx at `/app-static/{appId}/...`.

### Fragment Routes and Templates

Apps serve HTML fragments that the platform loads via htmx. Each route returns an HTML snippet (not a full page) that gets injected into the workspace. The `fragment` field in manifest UI declarations maps to these route paths — e.g., a page with `fragment: "main"` loads `/_fragments/main` from the app.

```python
@app.route("/_fragments/right-pane")
async def right_pane(request: Request):
    iri = request.query_params.get("iri", "unknown")
    ctx = request.app.state.ctx
    return HTMLResponse(ctx.render_template("right-pane.html", iri=iri))
```

> **Tip:** Fragment routes receive the current object IRI as a query parameter (`?iri=...`) when used in contributions like right-pane panels or object renderers.

### Task Handlers

Task handlers are decorated with `@app.task(task_id)` where `task_id` matches a manifest `tasks` entry. They receive `AppContext` directly and return a dict with status information. The platform records results in the task history. If the handler raises an exception, the run is marked as failed and the manifest retry policy applies.

### Frontend Integration Levels

Apps can integrate with the workspace UI at three levels, from simplest to most deeply embedded:

#### Level 1: Standalone Pages

Declare a page under `ui.pages`. It appears in the workspace navigation and loads your fragment route in a full workspace tab. This is the simplest integration — your app gets its own page.

#### Level 2: Workspace Contributions

Contributions add content to existing workspace areas:

- **`rightPane`** — a tab in the right sidebar panel, showing contextual info about the selected object (receives `?iri=...`).
- **`views`** — a custom view type in the explorer's view list.
- **`commandPalette`** — entries in the command palette (`Alt+K` / `F1`) that open dialogs, trigger actions, or navigate to app pages (`navigate` entries whose `path` matches a declared `ui.pages` entry include `appId`/`pageId` and open directly in a workspace tab).

#### Level 3: Object Renderer Overrides

Your app replaces the default read and/or edit renderer for specific RDF types. When a user opens an object of that type, your fragment renders instead of the built-in editor. Renderer assignments can be managed from the app detail page in the admin portal.

### Permissions

The app sandbox enforces permissions declared in the manifest both in the SDK and server-side on platform APIs (`/api/sparql`, `/api/commands`, `/api/commands/bulk`). Running app subprocesses authenticate with a per-app HS256 JWT (`sub: "app:{appId}"`), receive `member`-role SPARQL scoping (`urn:sempkm:current` only; `GRAPH`/`FROM`/`SERVICE` clauses are rejected), and are granted `sparql:read` / `commands:execute` scopes matching `manifest.permissions` alongside the service rate-limit tier (`120/minute` default). `POST /api/commands` and `POST /api/commands/bulk` also enforce `permissions.commands` server-side — and when an app is registered as an `AgentPrincipal` with a `CommandGrant` under `/api/commands/grants`, full SHACL target-class/predicate/budget constraints and `prov:actedOnBehalfOf` / `prov:hadPlan` provenance apply automatically. An app cannot exceed its declared permissions or grant at runtime.

| Permission | Manifest Field | What It Controls |
|------------|---------------|-----------------|
| **Commands** | `permissions.commands` | Whitelist of platform commands the app can invoke. Any command not listed is rejected. |
| **IRI Prefix** | (automatic) | All IRIs created by the app are scoped to `urn:sempkm:app:{appId}:`. The SDK enforces this prefix. |
| **SPARQL Read** | `permissions.sparql.read` | Whether the app can query the knowledge graph. Set to `true` to enable. |
| **Network** | `permissions.network` | List of allowed external domains. An empty list (`[]`) means no external network access. |
| **Background Tasks** | `permissions.backgroundTasks` | Whether the app can run scheduled tasks. |

> **Tip:** Start with minimal permissions and add more as needed. The admin portal's Permissions section on the app detail page shows exactly what each app can access.

## See Also

- The `apps/test-app/` directory in the SemPKM repository is a complete working example exercising all SDK features.

---

**Previous:** [Chapter 29: Dashboards and Workflows](29-dashboards-and-workflows.md) | **Next:** [Chapter 31: RSS Reader](31-rss-reader.md)
