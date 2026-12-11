# SemPKM — Claude Coding Guide

Project-specific conventions and hard-won patterns. Follow these to avoid known pitfalls.

## Branching, Versioning & Parallel Agent Worktrees (`develop` vs `main`)

- **`main` is production (`colossus` home lab server).** Never commit directly to, merge into, or push `main` unless explicitly asked to promote `develop` → `main`.
- **`develop` is the default integration branch.** Branch worktrees from `develop` and merge verified work into `develop` first.
- **Single-source SemVer, Dev Build Stamps & PR Releases:** `backend/app/_version.py` (`__version__`, currently `2.7.0`) feeds `Settings.app_version` and `get_build_info()` (showing `vX.Y.Z-dev.<N>+<sha>` on `develop` via gitignored `_build_meta.json`, and clean `vX.Y.Z` on `main`); keep `backend/pyproject.toml` and `backend/uv.lock` in sync. Set release intent in `.meta/release.json` (`python3 scripts/prepare_release.py --set-bump minor` or `--set-version X.Y.Z`); opening a `develop` → `main` PR triggers `.github/workflows/prepare-release.yml` to commit the bump on `develop`, and merging triggers `.github/workflows/publish-release.yml` to tag `vX.Y.Z` and publish the GitHub Release.
- **Keep local branches** after merging (do not pass `--delete-branch`) so branches map back to AI sessions.
- **Isolated worktrees, ports & seed data:** Run `./scripts/worktree.py list` then `./scripts/worktree.py create <slug> --seed` (or `--seed-demo` for all 4 models). See [`GEMINI.md`](GEMINI.md) and [`docs/AGENT-WORKTREES.md`](docs/AGENT-WORKTREES.md).

### Code Intelligence

Prefer LSP over Grep/Glob/Read for code navigation:
- `goToDefinition` / `goToImplementation` to jump to source
- `findReferences` to see all usages across the codebase
- `workspaceSymbol` to find where something is defined
- `documentSymbol` to list all symbols in a file
- `hover` for type info without reading the file
- `incomingCalls` / `outgoingCalls` for call hierarchy

Before renaming or changing a function signature, use
`findReferences` to find all call sites first.

Use Grep/Glob only for text/pattern searches (comments,
strings, config values) where LSP doesn't help.

After writing or editing code, check LSP diagnostics before
moving on. Fix any type errors or missing imports immediately.


## Tooling for shell interactions 

Is it about finding FILES? use 'fd' 
Is it about finding TEXT/strings? use 'rg' 
Is it about finding CODE STRUCTURE? use 'ast-grep'
Is it about SELECTING from multiple results? pipe to 'fzf' 
Is it about interacting with JSON? use 'jq' 
Is it about interacting with YAML or XML? use 'yq'

## Codebase

The [`CODEBASE.md`](CODEBASE.md) file has all that you want with respect to code organization and how the repository is organized.


## Frontend: Lucide Icons in Flex Containers

**Problem:** Lucide SVGs shrink to 0 width when placed inside a `display:flex` button without `flex-shrink: 0`.

Lucide replaces `<i data-lucide="...">` with an `<svg>`. SVG elements are flex items when inside a flex container. Without an explicit `min-width` or `flex-shrink: 0`, the browser can compress their rendered width to 0px even if an inline `style="width:Xpx"` is set — making the icon completely invisible.

**Rule:** Always size Lucide icons via CSS, not inline HTML styles. Add `flex-shrink: 0` when the SVG is a child of a flex container.

```css
/* Good — CSS rule, explicit size, flex-safe */
.my-btn svg {
    width: 16px;
    height: 16px;
    flex-shrink: 0;
    stroke: currentColor;
}
```

```html
<!-- Good — no inline size, CSS handles it -->
<button class="my-btn"><i data-lucide="x"></i></button>

<!-- Bad — inline style gets overridden by flex layout, icon goes invisible -->
<button class="my-btn"><i data-lucide="x" style="width:14px;height:14px;"></i></button>
```

**Affected file:** `frontend/static/css/workspace.css` — `.panel-btn svg` block is the reference implementation.

---

## Frontend: SVG Icon Stroke Inheritance

Lucide SVGs use `stroke` (not `fill`) for rendering. Setting `color` on the parent button is not enough — you must forward it via `stroke: currentColor` on the SVG or its container.

```css
.my-btn {
    color: var(--color-text-muted); /* sets color token */
}
.my-btn svg {
    stroke: currentColor; /* forwards color to SVG strokes */
}
```

---

## Frontend: CSS 3D Card Flip Animation

**Problem:** Card flip animations flash/flicker when JS `setTimeout` is used to swap face visibility at a hardcoded midpoint (e.g. 300ms into a 600ms transition). The timeout races against the CSS animation — if the browser's main thread is even slightly busy, both faces become invisible for a few frames.

**Rule:** Let `backface-visibility: hidden` handle the visual midpoint. Toggle `visibility` with correct sequencing — never with a hardcoded `setTimeout`.

**How CSS 3D flip works:**
1. Two faces are stacked, the back face pre-rotated `rotateY(180deg)`
2. Both faces have `backface-visibility: hidden` — the browser automatically hides whichever face points away from the viewer
3. The parent `.flip-inner` rotates `rotateY(180deg)` via a CSS transition
4. At exactly 90°, the GPU compositor swaps which face is visible — frame-perfect, no JS needed

**The correct JS sequencing pattern:**
```javascript
// Flipping to show the back face:
backFace.classList.add('face-visible');    // visibility:visible BEFORE animation
flipInner.classList.add('flipped');        // start CSS transition
flipInner.addEventListener('transitionend', function handler(e) {
    if (e.propertyName !== 'transform') return;
    flipInner.removeEventListener('transitionend', handler);
    frontFace.classList.add('face-hidden'); // visibility:hidden AFTER animation
});
```

**Why this order matters:**
- Incoming face must be `visibility: visible` **before** the transition starts, so `backface-visibility` can reveal it at 90°. If it's still `visibility: hidden` at the 90° mark, both faces are invisible → black flash.
- Outgoing face gets `visibility: hidden` **after** `transitionend` for accessibility (removes from tab order, screen readers) — not for visual purposes.

**Required CSS properties on every face element:**
```css
.my-face {
    backface-visibility: hidden;
    -webkit-backface-visibility: hidden;  /* Safari */
}
```

**Anti-patterns (do NOT do):**
```javascript
// BAD — hardcoded timeout races against CSS animation
setTimeout(function() {
    frontFace.classList.add('face-hidden');
    backFace.classList.add('face-visible');
}, 300);
```

**Implementations in codebase:**
- Cards grid view: `views.css` (`.flip-card-*`) — pure CSS, simplest, reference pattern
- Object tab editor: `workspace.css` (`.object-face-*`) + `workspace.js` (`toggleObjectMode`)
- Admin model detail: `style.css` (`.type-flip-*`) + `model_detail.html` (`flipCard`)

---

## Docker Dev Workflow

See memory/MEMORY.md for full details. Short version:

- **No rebuild needed:** Python code, templates, migrations, docs — hot-reloaded via volume mounts
- **Frontend rebuild needed:** `frontend/static/css/*.css` and `frontend/static/js/*.js` — run `docker compose build frontend && docker compose up -d frontend`
- **Rebuild needed:** `pyproject.toml` (deps), `Dockerfile` changes
- **nginx.conf changes:** `docker compose restart frontend` (no rebuild)

**Why CSS/JS need a rebuild:** `frontend/build.js` minifies every file in `static/css/` and `static/js/` into content-hashed files (`workspace-7cd7ff1e.min.css`) plus a `manifest.json`. Templates reference assets through the `asset_url` filter (`{{ 'workspace.css' | asset_url }}`), which resolves to `/assets/<hashed-file>` whenever the manifest lists that name — so the volume-mounted source file is never served to templated pages. The frontend entrypoint copies the build output into the shared `/srv/built-assets` volume on start, and the API hot-reloads the manifest. Only files referenced by raw paths (e.g. `/css/style.css` in the static `login.html`/`setup.html`/`invite.html`, `/js/favicon-active.js`) and top-level static files (favicons) are served straight from the mount.

**Verify a CSS/JS change is live:** check the hashed name changed and the rule is in it:
```bash
f=$(docker compose exec -T api python -c "from app.template_helpers import asset_url; print(asset_url('workspace.css'))" | tr -d '\r')
curl -s localhost:4000$f | grep -o '.my-selector{[^}]*}'
```

**Volume mounts (docker-compose.yml):**
- `./backend/app:/app/app` — Python application code
- `./backend/migrations:/app/migrations` — Alembic migrations
- `./models:/app/models:ro` — Mental Model archives
- `./backend/ontologies:/app/ontologies:ro` — Bundled ontologies (gist)
- `./frontend/static:/usr/share/nginx/html:ro` — JS, CSS, static assets
- `./docs:/app/docs:ro` — User documentation

---

## Git Merge Hygiene

**Problem:** From M002/S03 through M005/S01 (17 consecutive squash merges), conflict markers were committed to main without resolution — 130+ markers across 51 files. The app appeared to work because Docker volume-mounts served clean branch code, hiding the broken main.

**Rule:** After every squash merge to the integration branch, verify:

1. `grep -rn "^<<<<<<< " backend/ frontend/ e2e/ --include="*.py" --include="*.html" --include="*.js" --include="*.css" --include="*.ts"` — must return zero results
2. `python3 -c "import ast; ast.parse(open(f).read())"` on every `.py` file — must not raise `SyntaxError`

**Safeguard:** A pre-commit hook at `.githooks/pre-commit` rejects commits containing conflict markers. Configured via `git config core.hooksPath .githooks` (repo-local, not global).

---

## Frontend: CSS 3D Flip Card (Object Read/Edit)

**Problem:** The object view uses a CSS 3D flip card to switch between read and edit modes. `backface-visibility: hidden` is the standard CSS approach but is unreliable -- it has caused content bleed-through bugs 3 times due to browser/GPU rendering differences.

**Rule:** Always use the two-layer defense:
1. `backface-visibility: hidden` on `.object-face` (works during animation)
2. `display: none` via `.face-hidden` class (bulletproof after animation completes)
3. Before starting any flip animation, set `style.display = ''` on the target face
4. Wait for the FULL animation duration (600ms) before toggling face classes -- never use a midpoint timeout

**Affected files:**
- `frontend/static/css/workspace.css` -- `.object-face`, `.face-hidden`, `.face-visible` rules
- `frontend/static/js/workspace.js` -- `toggleObjectMode()` function

**Anti-pattern:** Do NOT rely solely on `backface-visibility: hidden` or `visibility: hidden`. These are CSS hints that browsers can ignore under certain compositing conditions. `display: none` is the only guaranteed way to remove an element from the rendering tree.

---

## Browser Testing: Click Targeting

**Problem:** When using `browser_click` with a CSS selector that doesn't match any DOM element, the tool silently falls back to getByRole/text-content heuristics. This frequently resolves to the wrong element — especially the `#explorer-mode-select` dropdown in the explorer pane, which contains generic text like "By Type" and sits in a high-z-index area.

**Symptoms:** Action reports `SOFT-FAIL (no observable state change)`, and `focus` jumps to `select#explorer-mode-select` instead of the intended target.

**Rules for browser_click in this codebase:**

1. **Always use `browser_find` first** to discover the actual selector before clicking. Never guess class names.
2. **Prefer specific selectors** like `details.form-advanced summary` over invented ones like `.form-advanced-toggle`.
3. **If a click reports focus on `select#explorer-mode-select`**, the click missed — the selector didn't match. Re-discover the element with `browser_find` and retry.
4. **For elements inside the editor area**, scope finds with `browser_find` using `selector=".group-editor-area"` to avoid matching explorer pane elements.

---

## Architecture Notes

- htmx drives most DOM updates; avoid full-page JS frameworks
- Workspace custom events: `sempkm:tab-activated` (detail: `{isObjectTab: bool}`), `sempkm:tabs-empty`
- Panel drag-drop: `[data-panel-name]` + `[data-drop-zone]`, positions in localStorage `sempkm_panel_positions`
- RDF label precedence: `dcterms:title > rdfs:label > skos:prefLabel > schema:name > foaf:name > QName`
