# SemPKM Spatial Canvas — UI, UX & Aesthetic Modernization

**Branch:** `showcase/spatial-canvas` (branched from `showcase/ui-modernization` at `bfd74e2b`)
**Isolated Live Preview Stack:** `http://localhost:4020` (`/home/james/Code/SemPKM-spatial-canvas`, project `sempkm-agent-spatial-canvas`, owner `admin@example.com`, 4 seeded Mental Models)

---

## 1. Executive Critique: Why Baseline Spatial Canvas Felt "Good, Not Great"

Reviewing the baseline Spatial Canvas both in code and across live `1440×900` dark and light browser captures revealed why the interface felt cluttered and rough around the edges despite rich underlying features:

1. **Chrome Crowding (25-Button Dock Wall):** The bottom dock stacked two full rows of text+icon pills (`Draft / Sticky / AI Convo / Frame / Shape / Arrow / Embed` over `Tidy / Arrange / Find / Outline / Shelf / Lenses / Edges / Layout / Structure / Formalize / Trails / Snapshots / Sources / Diagram / Clusters / Timeline / Ink`), while top-right header controls jammed zoom, minimap, and session switching next to Save/Export.
2. **Flat Graph-Paper Backdrop:** A single-scale minor line grid read as utilitarian engineering paper rather than a high-craft Spatial Studio surface.
3. **Inline Card Header Noise:** Every card permanently rendered five utility buttons (`chevron`, `expand`, `edit`, `flip`, `delete`) inside the header row, squeezing object titles and adding visual repetition across dense boards.
4. **Live Browser Rendering Defects Caught via Visual Inspection:**
   - **Pitch-black Vector Shapes & Card Rectangle Bleed:** `canvas-vocab.js` rendered shape SVGs with `.spatial-shape-svg-path`, while `canvas.css` only styled `.spatial-shape-outline` — leaving Diamond and Ellipse fills solid `#000000`, while dark-theme `.has-node-color` leaked rectangular card borders behind shapes.
   - **Pitch-black Selected Edge Handles:** `.spatial-edge-endpoint-handle`, `.spatial-edge-waypoint-handle`, and `.spatial-edge-add-wp-handle` lacked explicit CSS `fill`/`stroke`, rendering as solid black circles and sitting directly behind edge midpoint labels (`t = 0.28` -> shifted to `t = 0.16`).
   - **Squished Push Frame Headers & Ghost `— —` Pills:** `.spatial-frame-policy-pill` and `.spatial-frame-collapsed-count` declared `display: inline-flex` without `[hidden] { display: none; }`, exposing empty pills even when `[hidden]`, while unclipped `.spatial-frame-header-main` crushed `Ready for Sign-Off` and overlapped `.spatial-frame-layout-btn`; Push subtitles also displayed raw URIs like `urn:sempkm:model:basic-pkm:status`.
   - **Duplicate Live Block Title & Raw ISO Statuses:** `Graph Stats Card` repeated `.canvas-htmx-title` directly underneath the outer `.spatial-node-title`, and `loadCanvas` printed full ISO timestamps (`Loaded 2026-12-17T...`) beside task-list checkboxes that showed stray Markdown `<li>` bullet dots.
   - **Muddy Dark-Mode Stickies & Flat Nudge Pills:** Stickies fell back to opaque `--color-warning-bg` dark brown rather than warm translucent amber tokens.

---

## 2. How to Preview Live Right Now

The isolated Docker stack is running and seeded with `basic-pkm`, `crm`, `zettelkasten`, and `research` demo data:

1. Open **`http://localhost:4020/browser/`** and sign in (owner email: `admin@example.com`).
2. Open the **Spatial Canvas** tab from the workspace rail.
3. Try all six visual modes live via the bottom-left Theme / Aesthetic controls (`SemPKM.setTheme('dark'|'light')` and `SemPKM.setAesthetic('studio'|'ide'|'editorial')`):
   - **Studio Light / Dark** — cool precision slate (`#f4f6fa` / `#0b0e14`), `Inter Variable` typography, translucent frosted HUDs (`backdrop-filter: blur(14px)`), crisp depth shadows.
   - **Technical IDE Light / Dark** — tighter `8px` card geometry (`--canvas-card-radius: 8px`), higher-contrast hairline borders, monospace metadata rhythm.
   - **Warm Editorial Light / Dark** — warm paper/espresso canvas (`#f6f3ec` / `#13110f`), `14px` card corners, and `Newsreader Variable` serif card & Smart Frame headings.

*(All source modifications live in `/home/james/Code/SemPKM-spatial-canvas`; asset rebuilds run via `./scripts/worktree.py rebuild-assets .`.)*

---

## 3. Architecture of the 4-Zone Spatial Studio HUD

Without breaking any existing `data-role`, `data-action`, `data-canvas-op`, or Playwright automation contracts, [`canvas_page.html`](backend/app/templates/browser/canvas_page.html) and [`canvas.css`](frontend/static/css/canvas.css) reorganize all canvas controls into four calm, collision-free zones:

- **Zone 1 — Top Document & Panel Ribbon (`.canvas-page-toolbar`, `40px`):** Inline layout icon + **Spatial Canvas** title, wide session switcher (`max-width: 245px`), autosave status pill, `Undo`/`Redo`, and panel toggles (**Find**, **Outline**, **Shelf** mounted in `[data-role="canvas-panel-toggles-slot"]`) on the left; **Save**, **Save as…**, **Export**, and **overflow menu** on the right.
- **Zone 2 — Left Frosted Inspector Rail (`.canvas-inspector-rail`):** Vertically centered `30×28px` frosted glass icon rail for canvas tools (**Tidy**, **Arrange**, **Lenses**, **Edges**, **Layout**, **Structure**, **Formalize**, **Trails**, **Snapshots**, **Sources**, **Diagram**, **Clusters**, **Timeline**, **Ink**) with instant right-projecting hover tooltips (`.canvas-tb-label`) that automatically shift right (`left: 294px`) when the Outline panel is open and anchor popovers cleanly rightward (`rect.right + 10`).
- **Zone 3 — Single-Row Bottom-Center Creation Capsule (`.canvas-floating-dock`):** Dedicated to content creation (**Draft**, **Sticky**, **AI Convo**, **Frame**, **Shape**, **Arrow**, **Ink**, **Embed**) with upward-opening popovers. Inside split-pane containers (`@container (max-width: 980px)`), creation buttons compress gracefully to icon-only tiles with upward hover tooltips so the capsule never collides with the bottom-right camera pod.
- **Zone 4 — Unified Bottom-Right Camera & Minimap Pod (`.spatial-camera-hud`):** Stacks the frosted `.spatial-minimap` (`204×122px`) directly above `.spatial-camera-bar` (**Macro / Meso / Micro**, `-`, `100%`, `+`, **Fit**, and **Minimap toggle**), shifting left when the right Shelf drawer opens.
- **Floating Whisper Status Pill & Presentation Cinema Mode:** `#spatial-canvas-status` renders as a minimal bottom-left pill (`Loaded · updated just now` / `Saved just now`), auto-moves to top-right when a Lens Legend occupies bottom-left, clears top-right proposal/find banners, and during active Trail Presentation playback (`.spatial-trail-player`), the inspector rail, creation capsule, status pill, and camera HUD fade out cleanly.

---

## 4. Surface Craft, Card Polish & Live Bug Fixes

- **Dual-Scale Adaptive Dot-Matrix Stage (`canvas-viewport.js`, `theme.css`, `canvas.css`):** Subtle ambient radial teal wash (`--canvas-ambient-wash`) over dual-scale minor (`24px`) and major (`96px`) dots synchronized with pan/zoom transforms, progressively fading minor dots smoothly between `42%` and `75%` zoom (`--canvas-minor-dot-opacity`).
- **Tactile Cards & Floating Top-Right Hover Action Capsule (`canvas.css`):** `.spatial-node` cards elevate cleanly on hover (`--canvas-card-shadow-hover`) with crisp type-accented framing and **0** inline header action clutter; hovering, focusing, or selecting a card reveals a frosted `.spatial-node-actions` capsule floating `top: -34px` with an invisible `12px` `::after` hover bridge.
- **Fixed Visual Defects:**
  - `.spatial-shape-outline` and `.spatial-shape-svg-path` both receive `--node-color` / `--lens-fill` SVG fill, stroke, and drop shadows, while `.spatial-node.spatial-node-shape` overrides dark-mode `.has-node-color` / `.has-lens-fill` rectangular backgrounds (`background: transparent; border: none;`).
  - `.spatial-edge-endpoint-handle`, `.spatial-edge-waypoint-handle`, and `.spatial-edge-add-wp-handle` explicitly use `--color-surface-elevated` fills with `--color-accent` rings (inverting on hover), and `.spatial-edge-add-wp-handle` offsets to `t = 0.16` on labeled edges (`canvas-edges.js`).
  - Smart Frame headers add `overflow: hidden` on `.spatial-frame-header-main`, `[hidden] { display: none; }` on policy/collapsed pills, hide pull-only refresh buttons on `group`/`push` frames, and humanize Push property IRIs in `buildFrameSubtitle` (`canvas-frames.js`).
  - Stickies use warm light/dark gradient tokens (`--canvas-sticky-*`); task-list checkboxes drop Markdown `<li>` bullets and use `--color-accent`; duplicate `.canvas-htmx-title` inside Live Blocks is hidden; Trail Player controls use crisp inline Lucide/Feather SVGs (`canvas-formalize.js`).

---

## 5. Perceived Speed & Interaction Polish

- **Discrete Camera Glide (`240ms` GPU transition):** `triggerCameraGlide(state)` (`canvas-viewport.js`) adds `.is-camera-gliding` only for discrete camera actions (`zoomIn`, `zoomOut`, `zoomToTier`, `fitView`, `zoomToNodes`), animating layer transforms with `cubic-bezier(0.16, 1, 0.3, 1)` while keeping drag, wheel zoom, and pan at **zero transition latency** (`0ms`).
- **`requestAnimationFrame`-Coalesced Minimap Updates:** After the initial synchronous render, `updateLodAndMinimap()` batches minimap SVG redraws into `requestAnimationFrame` frames to avoid redundant SVG DOM churn during rapid panning or zooming.
- **Async Mount/Selection Races Resolved (`canvas-engine.js`, `canvas-sources-ai.js`):**
  - `_stateSeq` monotonic sequence guards in `loadSessionList()`, `loadCanvas()`, `importState()`, and `commitMutation()` prevent initial mount fetches from clobbering programmatic `importState()` documents, while `importState()` resets `state.nodeMetaRequested = {}` so freshly loaded RDF cards always hydrate type badges and accent colors.
  - `state.minimapEl` forwards `contextmenu` events alongside `viewport`, selected edges render above `.spatial-canvas-layer` without unselected invisible action-bar interception, and automatic `< 0.35` macro-clustering pauses while an edge (`state.selectedEdgeId`) is selected so its upgrade pill remains interactive.

---

## 6. Before vs. After Showcase Gallery (`1440×900`)

Captured directly against `http://localhost:4020` via [`spatial-canvas-showcase.spec.ts`](e2e/tests/99-spatial-canvas-showcase/spatial-canvas-showcase.spec.ts):

| Scene | Before | After |
| :--- | :--- | :--- |
| Empty Canvas (Dark) | [before/01-empty-canvas-dark.png](docs/spatial-canvas-showcase/before/01-empty-canvas-dark.png) | [after/01-empty-canvas-dark.png](docs/spatial-canvas-showcase/after/01-empty-canvas-dark.png) |
| Empty Canvas (Light) | [before/01-empty-canvas-light.png](docs/spatial-canvas-showcase/before/01-empty-canvas-light.png) | [after/01-empty-canvas-light.png](docs/spatial-canvas-showcase/after/01-empty-canvas-light.png) |
| Mind-Map, Shapes & Stickies (Dark) | [before/02-mindmap-shapes-stickies-dark.png](docs/spatial-canvas-showcase/before/02-mindmap-shapes-stickies-dark.png) | [after/02-mindmap-shapes-stickies-dark.png](docs/spatial-canvas-showcase/after/02-mindmap-shapes-stickies-dark.png) |
| Mind-Map, Shapes & Stickies (Light) | [before/02-mindmap-shapes-stickies-light.png](docs/spatial-canvas-showcase/before/02-mindmap-shapes-stickies-light.png) | [after/02-mindmap-shapes-stickies-light.png](docs/spatial-canvas-showcase/after/02-mindmap-shapes-stickies-light.png) |
| Smart Frames, Lenses & Kanban (Dark) | [before/03-smart-frames-lenses-kanban-dark.png](docs/spatial-canvas-showcase/before/03-smart-frames-lenses-kanban-dark.png) | [after/03-smart-frames-lenses-kanban-dark.png](docs/spatial-canvas-showcase/after/03-smart-frames-lenses-kanban-dark.png) |
| Smart Frames, Lenses & Kanban (Light) | [before/03-smart-frames-lenses-kanban-light.png](docs/spatial-canvas-showcase/before/03-smart-frames-lenses-kanban-light.png) | [after/03-smart-frames-lenses-kanban-light.png](docs/spatial-canvas-showcase/after/03-smart-frames-lenses-kanban-light.png) |
| Card Flip, AI Synthesis & Portals (Dark) | [before/04-card-flip-ai-portals-dark.png](docs/spatial-canvas-showcase/before/04-card-flip-ai-portals-dark.png) | [after/04-card-flip-ai-portals-dark.png](docs/spatial-canvas-showcase/after/04-card-flip-ai-portals-dark.png) |
| Trail Presentation Player (Dark) | [before/05-trail-presentation-player-dark.png](docs/spatial-canvas-showcase/before/05-trail-presentation-player-dark.png) | [after/05-trail-presentation-player-dark.png](docs/spatial-canvas-showcase/after/05-trail-presentation-player-dark.png) |
| Studio Feel (Dark / Light) | — | [after/06-feel-studio-dark.png](docs/spatial-canvas-showcase/after/06-feel-studio-dark.png) · [after/06-feel-studio-light.png](docs/spatial-canvas-showcase/after/06-feel-studio-light.png) |
| Technical IDE Feel (Dark / Light) | — | [after/07-feel-ide-dark.png](docs/spatial-canvas-showcase/after/07-feel-ide-dark.png) · [after/07-feel-ide-light.png](docs/spatial-canvas-showcase/after/07-feel-ide-light.png) |
| Warm Editorial Feel (Dark / Light) | — | [after/08-feel-editorial-dark.png](docs/spatial-canvas-showcase/after/08-feel-editorial-dark.png) · [after/08-feel-editorial-light.png](docs/spatial-canvas-showcase/after/08-feel-editorial-light.png) |
| Inspector Rail & Lenses Popover | — | [after/09-inspector-rail-and-lenses-popover.png](docs/spatial-canvas-showcase/after/09-inspector-rail-and-lenses-popover.png) |

---

## 7. Changed Files & Verification Results

### Modified & Added Files
- **Styles & Tokens:** [`frontend/static/css/theme.css`](frontend/static/css/theme.css), [`frontend/static/css/canvas.css`](frontend/static/css/canvas.css)
- **Templates:** [`backend/app/templates/browser/canvas_page.html`](backend/app/templates/browser/canvas_page.html)
- **Canvas Frontend Modules:** [`canvas-engine.js`](frontend/static/js/canvas/canvas-engine.js), [`canvas-viewport.js`](frontend/static/js/canvas/canvas-viewport.js), [`canvas-edges.js`](frontend/static/js/canvas/canvas-edges.js), [`canvas-frames.js`](frontend/static/js/canvas/canvas-frames.js), [`canvas-embeds.js`](frontend/static/js/canvas/canvas-embeds.js), [`canvas-craft.js`](frontend/static/js/canvas/canvas-craft.js), [`canvas-vocab.js`](frontend/static/js/canvas/canvas-vocab.js), [`canvas-lens.js`](frontend/static/js/canvas/canvas-lens.js), [`canvas-formalize.js`](frontend/static/js/canvas/canvas-formalize.js), [`canvas-sources-ai.js`](frontend/static/js/canvas/canvas-sources-ai.js)
- **Showcase Spec & Captures:** [`e2e/tests/99-spatial-canvas-showcase/spatial-canvas-showcase.spec.ts`](e2e/tests/99-spatial-canvas-showcase/spatial-canvas-showcase.spec.ts), `docs/spatial-canvas-showcase/{before,after}/*.png`

### Verification Runs (All Observed Passing After Final Edit)
- **Conflict markers (`rg -n '^<<<<<<< '` across `backend/app`, `backend/tests`, `frontend/static`, `frontend/src`, `e2e/tests`):** `0` matches (`exit 1`)
- **CSS token validation (`python3 scripts/check-css-tokens.py`):** `OK: 0 undefined CSS tokens across 23 files (6705 var() references verified)`
- **Python AST parse (`backend/app` + `backend/tests`):** `AST OK (597 files)`
- **Frontend production asset bundle (`./scripts/worktree.py rebuild-assets .`):** `188` files built in `frontend/dist/` (`94` manifest entries, zero warnings)
- **Backend pytest (`test_no_inline_handlers.py`, `test_csp_middleware.py`, `test_css_tokens.py`, `test_workspace_shell_polish.py`, `test_stage2_canvas_frontend.py`, `test_stage3_canvas_modules.py`, `test_stage4_canvas_modules.py`, `test_canvas_*.py`):** `177 passed in 18.19s`
- **Playwright E2E (`http://localhost:4020`, `--project=chromium --retries=0`):** `22 passed (3.2m)` across `62-csp-strict`, `96-canvas-ux-regressions`, `17-spatial-canvas` (`canvas-v2-semantic`, `canvas-property-flip`, `canvas-resize`), `81-canvas-v3-craft`, `85-canvas-v3-vocab`, `88-canvas-v3-lens`, `92-canvas-v3-formalize`, `95-canvas-v3-sources-ai`, and `99-spatial-canvas-showcase`
