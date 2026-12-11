# Chapter 15: System Health and Debugging

SemPKM provides built-in tools for monitoring system health, inspecting your data at the lowest level, and troubleshooting issues. This chapter covers the Health page, the API health endpoint, the SPARQL Console, the Commands page, and the Event Log -- everything you need to verify that the system is working correctly and to diagnose problems when it is not.

## Health Check

### The Health Page

The Health page gives you an at-a-glance overview of your SemPKM instance's operational status and running platform version. Access it by clicking the **`SemPKM v2.7.0` → Health** footer inside the lower-left User Menu popover (integration checkouts append `-dev.<N>+<sha>`, e.g., `SemPKM v2.7.0-dev.7+4c49de16`), by clicking **Health Check** in the Developer sidebar section (when Developer Mode is enabled), or by navigating directly to `/health/`.

<!-- Screenshot: Health page showing the header version badge, Service Status card, Data Stores card, and Email (SMTP) card -->

The header displays the running platform version badge (`SemPKM v2.7.0` on tagged `main` releases, or `SemPKM v2.7.0-dev.<N>+<sha>` on integration builds), and the page body is organized into three cards:

#### Service Status

This card queries the API health endpoint on page load and displays:

- **Overall status** -- "HEALTHY" (green) when all services are operational, or "DEGRADED" (amber) when one or more services are down.
- **Service list** -- Each service shows a colored status dot and its current state:
  - **api** -- Always "up" if you can see the page (since the page is served by the API).
  - **triplestore** -- "up" if the RDF4J triplestore responds to health probes, "down" if it cannot be reached.
- **Version** -- The live SemPKM build display version returned by `/api/health` (e.g., `v2.7.0` on `main`, or `v2.7.0-dev.<N>+<sha>` on `develop`).

#### Data Stores

This card shows static configuration information for the application and its two data backends:

**Application:**

| Field | Description |
|---|---|
| Version | Running SemPKM platform version (clean `v2.7.0` on `main` releases; `v2.7.0-dev.<N>+<sha>` on integration builds) |

**Auth Database:**

| Field | Description |
|---|---|
| Engine | The database engine: SQLite (default for local) or PostgreSQL (for production) |
| Path | The database file path or connection string |
| Sessions | Session expiry duration (default: 30 days) |

**RDF Triplestore:**

| Field | Description |
|---|---|
| URL | The RDF4J server URL (e.g., `http://triplestore:8080/rdf4j-server`) |
| Repository | The repository ID (default: `sempkm`) |
| Namespace | The base namespace for your data (e.g., `https://example.org/data/`) |

> **Tip:** If the triplestore shows "down" but SemPKM loaded the Health page, it means the API is running but cannot reach the triplestore. Check that the RDF4J container is running with `docker compose ps` and review the triplestore container logs for errors.

#### Email (SMTP)

This card shows the SMTP configuration status:

- **Configured** (green badge) -- SMTP environment variables are set. Shows the host, port, user, and from-email address.
- **Not configured** (amber badge) -- SMTP is not set up. The card displays a hint explaining that magic link tokens will be returned directly in the browser, and lists the environment variables needed to enable email delivery (`SMTP_HOST`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`).

### The API Health Endpoint

The health check is also available as a public JSON API endpoint for use by Docker healthchecks, load balancers, and monitoring systems:

```
GET /api/health
```

This endpoint requires **no authentication** -- it is intentionally public so that infrastructure tools that cannot provide session cookies can still probe the service.

**Example response (healthy):**

```json
{
  "status": "healthy",
  "services": {
    "api": "up",
    "triplestore": "up"
  },
  "version": "2.7.0"
}
```

**Example response (degraded):**

```json
{
  "status": "degraded",
  "services": {
    "api": "up",
    "triplestore": "down"
  },
  "version": "2.7.0"
}
```

The endpoint returns HTTP 200 in both cases. To use this with a Docker healthcheck, test the `status` field in the JSON response:

```yaml
healthcheck:
  test: ["CMD", "curl", "-sf", "http://localhost:8000/api/health"]
  interval: 30s
  timeout: 5s
  retries: 3
```

> **Note:** The health endpoint checks triplestore connectivity by issuing a lightweight probe to the RDF4J server. If the triplestore is starting up slowly (common on first launch when it initializes the repository), the health check may report "degraded" for the first few seconds until the triplestore is ready.

## Debug Tools

SemPKM ships with several debug tools that are useful for advanced users, developers, and anyone troubleshooting unexpected behavior. These tools are available to any authenticated user (owner or member).

### Commands Page

The Commands page lets you execute SemPKM commands directly, bypassing the normal UI forms. This is useful for testing, bulk operations, or understanding how the command system works.

Access it by navigating to `/commands`.

<!-- Screenshot: Commands page showing the Form tab with command type dropdown and fields, and the Raw JSON tab -->

The page has two modes, switchable with tabs at the top:

#### Form Mode

The **Form** tab provides a guided interface:

1. Select a **Command Type** from the dropdown:
   - `object.create` -- Create a new object with type, slug, and properties
   - `object.patch` -- Update properties on an existing object
   - `body.set` -- Set or replace the Markdown body of an object
   - `edge.create` -- Create a relationship edge between two objects
   - `edge.patch` -- Update properties on an existing edge

2. The form fields update dynamically based on the selected command type.

3. Fill in the required fields and click **Execute**.

The result (or error) appears below the form.

#### Raw JSON Mode

The **Raw JSON** tab provides a text area where you can paste a complete command JSON payload and execute it directly. This is useful when you have a command copied from the API documentation or from a script.

**Example raw command:**

```json
{
  "command": "object.create",
  "params": {
    "type": "Person",
    "slug": "alice",
    "properties": {
      "rdfs:label": "Alice Chen"
    }
  }
}
```

Click **Execute** to submit the JSON to the command API.

> **Tip:** The Commands page is a convenient way to test integrations or reproduce issues. If an object is not behaving as expected, try recreating the operation on the Commands page to see the raw API response, which often includes more detail than the UI shows.

### SPARQL Console

The SPARQL Console gives you direct read access to the RDF triplestore, letting you run arbitrary SPARQL queries against all your data. This is the most powerful exploration tool in SemPKM.

Access it via **Admin → SPARQL Console** in the sidebar (which opens `/browser/?panel=sparql`), or press `Alt+J` in the Object Browser and select the **SPARQL** tab. (Guest users do not have access to the SPARQL Console.)

<!-- Screenshot: SPARQL Console showing the query text area with a sample SELECT query, the Run Query and Add Prefixes buttons, and a results table below -->

#### Running a Query

1. The text area starts with a default query:

```sparql
SELECT ?s ?p ?o WHERE { ?s ?p ?o } LIMIT 20
```

2. Edit the query to match what you want to explore.

3. Click **Run Query** to execute.

4. Results appear in a table below the query box, with one column per SPARQL variable.

#### Adding Prefixes

Click **Add Prefixes** to inject common namespace prefixes (from your installed Mental Models) into the query text area. This saves you from having to remember or look up prefix declarations. For example, after clicking Add Prefixes, your query might gain:

```sparql
PREFIX bpkm: <https://example.org/models/basic-pkm/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX sempkm: <urn:sempkm:>
```

#### Common Exploration Queries

**List all object types and their counts:**

```sparql
SELECT ?type (COUNT(?s) AS ?count)
WHERE { ?s a ?type }
GROUP BY ?type
ORDER BY DESC(?count)
```

**Find all properties of a specific object:**

```sparql
SELECT ?p ?o
WHERE { <https://example.org/data/person/alice> ?p ?o }
```

**List all relationships (edges) for a Person:**

```sparql
PREFIX bpkm: <https://example.org/models/basic-pkm/>
SELECT ?predicate ?target ?targetLabel
WHERE {
  <https://example.org/data/person/alice> ?predicate ?target .
  OPTIONAL { ?target rdfs:label ?targetLabel }
  FILTER(isIRI(?target))
}
```

**Browse the Event Log via SPARQL:**

```sparql
PREFIX sempkm: <urn:sempkm:>
SELECT ?event ?timestamp ?opType
WHERE {
  GRAPH ?event {
    ?event a sempkm:Event ;
           sempkm:timestamp ?timestamp ;
           sempkm:operationType ?opType .
  }
  FILTER(STRSTARTS(STR(?event), "urn:sempkm:event:"))
}
ORDER BY DESC(?timestamp)
LIMIT 20
```

**Inspect webhook configurations:**

```sparql
SELECT ?webhook ?targetUrl ?event ?enabled
WHERE {
  GRAPH <urn:sempkm:webhooks> {
    ?webhook a <urn:sempkm:Webhook> ;
             <urn:sempkm:targetUrl> ?targetUrl ;
             <urn:sempkm:enabled> ?enabled .
    ?webhook <urn:sempkm:event> ?event .
  }
}
```

> **Warning:** The SPARQL Console executes read-only SELECT queries against the triplestore. Do not attempt UPDATE or DELETE operations through this console -- data modifications should go through the command API to ensure proper event logging, validation, and webhook dispatch.

### API Documentation

SemPKM is built on FastAPI, which automatically generates interactive API documentation. Access it at:

- **Swagger UI:** `/docs` -- An interactive interface where you can explore all API endpoints, see request/response schemas, and execute test requests directly from the browser.
- **ReDoc:** `/redoc` -- A read-only alternative view of the same API documentation, formatted for easier reading.

<!-- Screenshot: Swagger UI showing the list of API endpoint groups: auth, commands, health, models, sparql, validation -->

The API docs are especially useful for:

- Understanding the exact request format for each endpoint
- Testing API calls without writing code
- Discovering endpoints you might not have known about
- Verifying response schemas when building integrations

### Event Log

The Event Log is a built-in panel in the workspace that shows a chronological record of every data change in your SemPKM instance. While it is covered in depth in [Understanding the Event Log](16-event-log.md), it is also a critical debugging tool.

Access the Event Log from the workspace by opening the **Event Log** panel.

### Operations Log

The **Operations Log** records system-level administrative activities — model installs, model removals, model refreshes, inference runs, and validation runs. Unlike the Event Log (which tracks object-level data changes), the Operations Log tracks infrastructure operations that affect the system as a whole.

#### Accessing the Operations Log

Navigate to **Admin Portal > Operations Log**, or go directly to `/admin/ops-log`. The Operations Log requires the **owner** role.

#### What the Operations Log Shows

Each entry in the log displays:

- **Timestamp** — when the operation occurred
- **Activity description** — a human-readable summary of what happened (e.g., "Installed model 'basic-pkm'", "Refreshed artifacts for model 'basic-pkm'")
- **Activity type badge** — a color-coded badge indicating the category: Model Install, Model Removal, Model Refresh, Inference Run, or Validation Run
- **Actor** — the user who initiated the operation
- **Status** — whether the operation succeeded or failed, shown as a colored badge
- **Duration** — how long the operation took to complete

#### Failed Operations

When an operation fails, its status badge shows "failed" in red. Click the row to expand and reveal the **error details** — a description of what went wrong. This is especially useful for diagnosing model refresh failures or inference errors.

#### Filtering by Activity Type

A **filter dropdown** at the top of the log lets you narrow the view to a specific activity type. Select a type (e.g., "Model Refresh") to see only operations of that kind. Select "All" to reset the filter.

#### Pagination

The Operations Log uses **cursor-based pagination**. The page loads the most recent entries first. If more entries exist, a **"Load more"** button appears at the bottom. Click it to fetch the next page of older entries.

#### Technical Details

Internally, Operations Log entries are stored using the [PROV-O](https://www.w3.org/TR/prov-o/) (Provenance Ontology) vocabulary in the triplestore. Each entry is a `prov:Activity` with associated timestamps (`prov:startedAtTime`, `prov:endedAtTime`), agent (`prov:wasAssociatedWith`), and status metadata. This standards-based approach ensures that operational audit data is queryable via SPARQL alongside your knowledge base data.

> **Tip:** The Operations Log complements the Event Log. Use the Event Log to trace *what changed* in your data, and the Operations Log to trace *what system operations* were performed and by whom.

<!-- Screenshot: Event Log panel showing a timeline of events with operation badges, affected objects, users, and timestamps -->

#### What the Event Log Shows

Each event row displays:

- **Operation badge** -- Color-coded label showing the operation type (`object.create`, `object.patch`, `body.set`, `edge.create`, `edge.patch`)
- **Affected object** -- A clickable link to the object that was changed, with a count if multiple objects were affected
- **User** -- Who performed the operation (clickable to filter by user)
- **Timestamp** -- When the event occurred

#### Filtering Events

The Event Log provides three filters at the top:

- **Operation type** -- Dropdown to show only events of a specific type (e.g., only `object.patch` events)
- **Date range** -- Two date pickers (From and To) to narrow the timeline
- **Object filter** -- Click an object link in the event list to show only events affecting that object
- **User filter** -- Click a username to show only events by that user

Active filters appear as **chips** at the top of the panel. Click the "x" on any chip to remove that filter.

#### Diff and Undo

For patch and set operations, each event row includes:

- **Diff** button -- Click to expand a diff panel showing what changed. For property changes, it shows the before and after values. For body changes, it shows a unified diff with added lines highlighted in green and removed lines in red.
- **Undo** button -- Click to generate and execute a compensation command that reverses the change. This works for `object.patch`, `body.set`, `edge.create`, and `edge.patch` operations. The undo itself creates a new event in the log (it does not delete the original event).

> **Note:** The Event Log uses cursor-based pagination, loading 50 events at a time. Click **Load more** at the bottom to fetch the next page.

### Global Lint Dashboard

The Lint Dashboard gives you a bird's-eye view of every SHACL validation issue across your entire knowledge base. While the per-object Lint panel (see [Chapter 17: The Data Model](17-data-model.md)) shows violations for a single object, the Global Lint Dashboard aggregates all violations, warnings, and informational messages into one filterable table.

#### Accessing the Lint Dashboard

Open the bottom panel with **Alt+J**, then click the **Lint** tab. The dashboard loads the latest validation report automatically.

<!-- Screenshot: Lint Dashboard showing the filter toolbar, summary counts, and a table of violations -->

#### What the Dashboard Shows

The dashboard displays a table of all validation results from the most recent SHACL validation run. Each row includes:

- **Severity** -- Color-coded badge: red for **Violation**, amber for **Warning**, blue for **Info**
- **Object** -- The offending object, shown as a clickable link that opens it in the workspace
- **Object type** -- The RDF type of the object (e.g., Note, Person, Project)
- **Property** -- The specific property that triggered the validation result (e.g., `dcterms:title`, `foaf:name`)
- **Message** -- A human-readable description of what went wrong (e.g., "Less than 1 values" for a required property that is missing)

#### Filtering Results

The toolbar at the top of the dashboard provides four filters that work in combination:

- **Severity** dropdown -- Show only Violations, Warnings, or Info messages
- **Object type** dropdown -- Filter by type (e.g., show only Note violations). The dropdown is populated from your installed Mental Model shapes.
- **Search** text field -- Free-text search across violation messages. Useful for finding all instances of a specific constraint (e.g., search "minCount" to find all missing required properties).
- **Sort** -- Order results by severity, object, or message

Filters apply immediately via htmx -- no page reload needed.

#### Understanding Violations

SHACL violations come from the constraints defined in your Mental Model shapes. Each shape describes the expected structure for an object type. Common violations include:

| Violation | Meaning | How to Fix |
|-----------|---------|------------|
| "Less than 1 values" | A required property is missing | Open the object and fill in the property |
| "More than 1 values" | A property that allows only one value has multiple | Remove the extra values |
| "Value does not have datatype" | A property value has the wrong type (e.g., text instead of date) | Edit the property and enter a value of the correct type |
| "Value does not have class" | A relationship points to an object of the wrong type | Update the relationship to point to an object of the expected type |

#### Using the Dashboard for Data Cleanup

The Lint Dashboard is most useful as a data cleanup tool. A typical workflow:

1. Open the Lint Dashboard and filter to **Violations** only
2. Sort by **Object type** to work through one type at a time
3. Click an object link to open it in the workspace
4. Fix the issue in the edit form
5. Save -- the object's lint status updates on the next validation run
6. Return to the Lint Dashboard to continue with the next violation

> **Validation Report Storage:** Each SHACL validation run persists a summary in `<urn:sempkm:validations>`, structured lint results in `<urn:sempkm:lint-run:<uuid>>`, and the full `pyshacl` validation report graph in `<urn:sempkm:validation:<uuid>>` via RDF4J's Graph Store protocol (`Content-Type: text/turtle; charset=utf-8`). You can inspect stored reports directly in the SPARQL Console by querying `GRAPH <urn:sempkm:validations>`.

> **For Advanced Users:** The SHACL shapes that drive lint validation are defined in your Mental Model's shapes file. You can add custom SHACL constraints to produce custom lint rules. For example, adding a `sh:pattern` constraint to a property shape will flag objects whose property values do not match the regex pattern. Custom shapes are installed alongside the model -- see [Chapter 17: The Data Model](17-data-model.md) for details on how shapes work.

### Data Quality Rules

In addition to structural SHACL shapes (which validate object structure -- required fields, data types, cardinality), SemPKM ships **data quality rules** with its Mental Models. These rules detect common data hygiene issues and report them at **Warning** or **Info** severity.

#### Severity Levels

The Lint Dashboard uses three severity levels:

- **Violation** (red) -- Structural constraint violations from SHACL shapes. These indicate that an object's data doesn't match the model's required structure (e.g., a missing required field, a value of the wrong type). Violations always need attention.
- **Warning** (amber) -- Data quality issues that likely indicate a problem. For example, a tag that contains commas (suggesting it should have been entered as separate tags) or a task not linked to any project.
- **Info** (blue) -- Advisory findings that highlight potential improvements. For example, a note with no body content, or an object with zero connections to other objects. These may be intentional and can safely be ignored.

Data quality rules produce only Warning and Info results -- never Violations. Violations come exclusively from structural SHACL shapes.

#### Built-in Data Quality Rules

The following rules are included with SemPKM's Mental Models. They run automatically during validation (triggered after every save operation) alongside the structural shapes.

| Rule | Severity | Model | What It Detects | How to Fix |
|------|----------|-------|-----------------|------------|
| CommaInTagsValidation | Warning | Basic PKM | Tags containing commas (likely intended as separate tags) | Remove the commas and enter each tag as a separate value |
| TitlelessObjectValidation | Warning | Basic PKM | Objects with no title set | Add a `dcterms:title` value |
| EmptyBodyValidation | Info | Basic PKM | Notes or Concepts with no body content | Add body content via the editor |
| ConceptNoDefinitionValidation | Info | Basic PKM | Concepts missing a `skos:definition` | Add a definition to the Concept |
| OrphanObjectValidation | Info | Basic PKM | Objects with zero connections to other objects | Add relationships (edges) to connect the object to related items |
| DuplicateUrlValidation | Info | Basic PKM | Multiple objects of the same type sharing a URL | Merge the duplicates or differentiate their URLs |
| EmptyBodyValidation | Info | Zettelkasten+ | Fleeting, Literature, Permanent, or Structure Notes with no body | Add note content |
| StaleProjectValidation | Info | PPV | Projects that have never been modified since creation | Edit or archive stale projects |
| ActionItemNoProjectValidation | Warning | PPV | Action items not linked to any project | Link the action item to a project |
| ProjectNoGoalValidation | Warning | PPV | Projects not linked to any goal outcome | Link the project to a goal |
| ClaimNoRationaleValidation | Info | Research | Claims with no rationale provided | Add a rationale explaining the basis for the claim |

> **Note:** Not all rules appear for every user -- you only see results for rules belonging to Mental Models you have installed. If you only use Basic PKM, you will not see results from the Zettelkasten+, PPV, or Research rules.

### Suppressing Rule Types

If a data quality rule is noisy or irrelevant to your workflow, you can **suppress** the entire rule type. Suppressing hides all results for that rule across every object.

**To suppress a rule:**

1. Open the Lint Dashboard (**Alt+J**, then the **Lint** tab)
2. Find any row for the rule you want to suppress
3. Click the **eye-off** (👁‍🗨) button on the rule's row
4. All results for that rule immediately disappear from the dashboard

**What happens after suppressing:**

- The rule's results are hidden from the Lint Dashboard and per-object Lint panels
- A **"N rules suppressed"** badge appears in the dashboard sidebar, showing how many rule types are currently hidden
- Validation still runs the suppressed rule internally -- suppression only hides the results, it doesn't disable the rule
- Suppression is per-user and does not affect other users

**To un-suppress a rule:**

Go to **Lint Settings** (see below) to view and remove individual suppressions.

> **When to use suppression:** Suppress a rule when it's consistently not useful for your workflow. For example, if you intentionally keep notes without body content (using them as link hubs), suppress the EmptyBodyValidation rule to declutter your dashboard.

### Dismissing Individual Results

Sometimes a specific lint finding is intentionally not applicable to a single object, even though the rule is useful overall. In that case, you can **dismiss** the individual result rather than suppressing the whole rule.

**To dismiss a result:**

1. Open the per-object **Lint Panel** in the workspace (right side panel) or view results in the Lint Dashboard
2. Find the specific warning or info result you want to dismiss
3. Click the **×** button on that result
4. The result disappears for that object only

**Key behaviors:**

- Only **Warning** and **Info** results can be dismissed. **Violations** cannot be dismissed -- they represent structural issues that must be resolved by fixing the data.
- Dismissing a result for one object does not affect other objects with the same issue. If three Notes trigger EmptyBodyValidation, dismissing it on one Note leaves the other two visible.
- A **"N dismissed"** indicator shows the count of dismissed results
- Dismissed results persist across validation runs -- if a dismissed result would reappear after re-validation, it stays hidden

**To un-dismiss a result:**

Go to **Lint Settings** (see below) to view and remove individual dismissals, or clear all dismissals at once.

> **When to use dismissal:** Dismiss a result when you've reviewed the finding and determined it's intentionally not applicable to that specific object. For example, a Project with no goal might be a sandbox project that deliberately has no goal -- dismiss the ProjectNoGoalValidation for that object while keeping the rule active for others.

### Filter Presets

If you switch between different review contexts (e.g., "data cleanup mode" where you see everything vs. "daily review" where you suppress noisy rules), you can save your current filter configuration as a **preset** and switch between presets instantly.

**To save a preset:**

1. Configure your suppressions the way you want them (suppress the rules you want hidden)
2. In the Lint Dashboard sidebar, click the **"Save Current"** button
3. Enter a name for the preset (e.g., "Daily Review" or "Full Audit")
4. The preset saves all currently suppressed rules

**To apply a preset:**

1. In the Lint Dashboard sidebar, use the **preset dropdown** to select a saved preset
2. The preset's suppressions replace your current ones immediately
3. Select **"No preset"** to clear all suppressions and start fresh

**Managing presets:**

Presets can be renamed, deleted, and applied from the **Lint Settings** page (see below). Applying a preset replaces all current suppressions with the preset's saved configuration.

> **Workflow example:** Save a "Full Audit" preset with no suppressions for monthly data reviews, and a "Daily Focus" preset that suppresses OrphanObjectValidation and EmptyBodyValidation for everyday use. Switch between them as needed.

### Lint Settings

The **Lint Settings** page is the management hub for all lint filter state -- suppressions, dismissals, and presets.

**Accessing Lint Settings:**

Click the **"Manage Filters"** link in the Lint Dashboard sidebar, or navigate directly to the settings page from the lint area.

**The page has three sections:**

#### Suppressions

Lists all currently suppressed rule types. From here you can:

- **Remove** an individual suppression to make that rule's results visible again
- **Clear all** suppressions to reset to a fully unfiltered view

#### Dismissals

Lists all dismissed results, grouped by object. Each dismissal shows the rule name and the affected object. From here you can:

- **Remove** an individual dismissal to make that specific result visible again
- **Clear all** dismissals to un-dismiss everything at once

#### Presets

Lists all saved filter presets. From here you can:

- **Apply** a preset to replace your current suppressions with the preset's saved configuration
- **Rename** a preset to change its display name
- **Delete** a preset to remove it permanently

> **Tip:** If your Lint Dashboard feels cluttered after installing a new Mental Model (with its own data quality rules), visit Lint Settings to see which rules are active, suppress any that aren't relevant, and save the configuration as a preset for easy restoration.

## Admin Performance & Resource Telemetry

Instance owners can monitor container capacity, host resource utilization, and endpoint timing percentiles from **Admin Portal > Performance** (`/admin/performance`).

### Container & Host Resource Gauges

The top of the Performance Dashboard displays live **CPU**, **Memory**, and **Storage** gauges with source pills (`cgroup v2` vs `host`) and status badges (`ok`, `warning`, `critical`):

- **CPU** — Reads cgroup v2 `cpu.max` (quota/period) to compute allocated vCPUs and `cpu.stat` (`usage_usec`, `nr_periods`, `nr_throttled`) to calculate non-blocking delta CPU utilization and throttling ratio. When running without a cgroup CPU quota (`max`) or outside cgroups, it falls back to `os.cpu_count()` (`host`).
- **Memory** — Reads cgroup v2 `memory.current`, `memory.max`, and `memory.events` (`oom`, `oom_kill`, `high`). When `memory.max` is `max` or cgroup files are unavailable, it falls back to `/proc/meminfo` (`MemTotal`, `MemAvailable`) (`host`).
- **Storage** — Calls `os.statvfs()` on the SemPKM data directory (`/app/data` or `./data`) so container volume limits and ZFS `refquota` allocations are reported accurately instead of the underlying host storage pool. Each gauge also shows a bounded breakdown of SQLite database files (`sempkm.db*`), installed app virtual environments (`apps/`), and the RDF4J triplestore triple count (when reachable).

### Headroom Status Thresholds & Upgrade CTA

Each resource gauge is classified using standard utilization thresholds:

| Status | Utilization | Behavior |
|---|---|---|
| `ok` | `< 80%` | Normal operation |
| `warning` | `80% – 89.9%` | Triggers the dashboard headroom warning banner |
| `critical` | `>= 90%` | Triggers the dashboard headroom warning banner |

The `headroom_warning` banner is also raised if cgroup memory reports any `oom_kill` events (`> 0`) or if CPU throttling exceeds `10%` of periods.

For managed cloud deployments, setting the `CLOUD_UPGRADE_URL` environment variable (to a valid `http://` or `https://` URL; unsafe schemes such as `javascript:` or `data:` are ignored) displays a **"Request More Headroom (Upgrade CPU / RAM / Storage)"** action button on the Performance Dashboard. When `CLOUD_UPGRADE_URL` is unset (the default for self-hosted deployments), no upgrade button is shown.

### Resource Telemetry API (`GET /api/admin/resources`)

The same telemetry snapshot is exposed as an owner-only JSON endpoint:

```
GET /api/admin/resources
```

Requires an authenticated **owner** session (unauthenticated callers receive `401`; non-owners receive `403`). Returns a JSON object containing `cpu`, `memory`, `storage`, `headroom_warning`, `upgrade_url`, and `collected_at`.

## Troubleshooting Common Issues

### Triplestore Shows "Down"

1. Check that the RDF4J container is running: `docker compose ps`
2. Check triplestore logs: `docker compose logs triplestore`
3. Verify the `TRIPLESTORE_URL` environment variable points to the correct host and port.
4. On first launch, the triplestore may take 10-30 seconds to initialize the repository. Wait and refresh the Health page.

### Session Expired Unexpectedly

Sessions expire after 30 days of inactivity (configurable via `SESSION_DURATION_DAYS`). If you are actively using SemPKM and still getting logged out:

1. Check the Health page to confirm the Auth Database is accessible.
2. Verify that your browser is not blocking or clearing cookies (especially `sempkm_session`).
3. Check if another admin has revoked your sessions.

### Webhooks Not Firing

1. Verify the webhook is **Enabled** on the Admin > Webhooks page.
2. Confirm the target URL is reachable from the SemPKM container (remember, `localhost` inside Docker does not reach the host machine).
3. Check the server logs for webhook dispatch warnings.
4. Verify you have selected the correct event types for the changes you are making.

### SPARQL Queries Return Empty Results

1. Verify that objects exist by checking the navigation tree in the workspace.
2. Ensure your query uses correct prefix declarations (use the **Add Prefixes** button).
3. Check for typos in IRIs -- they are case-sensitive.
4. If querying event graphs, ensure the graph filter matches: `STRSTARTS(STR(?event), "urn:sempkm:event:")`.

---

**Previous:** [Chapter 14: Settings](14-settings.md) | **Next:** [Chapter 16: Understanding the Event Log](16-event-log.md)
