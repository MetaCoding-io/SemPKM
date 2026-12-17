# Spatial Canvas UI refresh ("Chrome v4")

A UI, UX and visual review of the Spatial Canvas, with the changes built on this branch.

- **Branch:** `claude/funny-keller-zqsm4x`, based on `develop` at `89b9e2e` (v2.9.7)
- **Scope:** the Spatial Canvas only. No features were added or removed; every control that existed before still exists and does the same thing.
- **Direction:** bold on the canvas's own chrome, with tldraw and Lucidchart as reference points. Dark theme first, both themes checked.

## Before and after

Same board, same data, same window size (1440 × 900).

| | Before (`develop`) | After (this branch) |
|---|---|---|
| Dark | ![Before, dark](img/before-dark.jpg) | ![After, dark](img/after-dark.jpg) |
| Light | ![Before, light](img/before-light.jpg) | ![After, light](img/after-light.jpg) |

More views are at the [end of this document](#more-screenshots).

## How to look at it

```bash
git fetch origin claude/funny-keller-zqsm4x
./scripts/worktree.py create canvas-refresh --branch claude/funny-keller-zqsm4x --seed-demo
# open the printed URL, then Explorer → CANVASES → New Canvas (or Alt+K → "Spatial Canvas")
```

CSS and JS changed, so a running stack needs its assets rebuilt (`./scripts/worktree.py rebuild-assets <name>`, or `docker compose up -d --build frontend` on the main stack).

## What was wrong

The canvas had a strong feature set and decent building blocks, but the chrome around the board worked against it.

1. **Boxes inside boxes.** A bordered toolbar sat above a bordered board inside a padded page, with a status line beneath. The board, which is the product here, got the least emphasis.
2. **The dock had become a wall of text.** Sixteen unlabelled-by-icon text buttons (`Tidy`, `Arrange`, `Find`, … `Timeline`) wrapped onto two or three rows at the bottom centre and sat on top of the content. There was no visual grouping, so finding `Lenses` meant reading every word.
3. **Menus opened in the wrong direction.** Every popover was positioned below its button. For buttons in a bottom dock that meant they opened off the bottom of the screen or over the dock (the shape picker was cut off entirely).
4. **Controls had no icons or shortcuts.** `-`, `+` and `Fit` were literal text; tooltips were the browser's native ones, a second late.
5. **Cards looked like a form, not an object.** A hard left border in the type colour, a pill badge, a rule between header and body, and six-pixel corners. Drafts and stickies had the same construction with dashed or orange borders.
6. **Graph paper.** The background was a line grid, which reads as a spreadsheet and competes with edges.
7. **Zoom jumped.** `Fit`, `+`/`−` and the Macro/Meso/Micro buttons teleported the camera, so you lost your place every time.
8. **Things landed on top of each other.** Suggestion pills sat over the top-left frame; toasts sat over the top of the board; frames used a blurred glass effect that is expensive on large areas.

## What changed

### 1. Full-bleed board with floating islands

The board now runs edge to edge. Controls float above it on translucent "islands", each in a fixed, predictable place:

| Where | What |
|---|---|
| Top left | Canvas name (the session switcher, styled as a title), save state, undo/redo |
| Top right | Save, Save as, Export, More |
| Left rail | Tools, grouped: **navigate** (Find, Outline, Shelf) · **arrange** (Tidy, Arrange, Layout) · **lens** (Lenses, Edges, Structure, Clusters) · **formalize** (Formalize, Sources, Diagram) · **time** (Trails, Snapshots, Timeline) |
| Bottom centre | Creation dock: Draft, Sticky, Shape, Arrow, Frame, Embed, Ink, AI Convo |
| Bottom right | Minimap toggle, zoom, fit, Macro/Meso/Micro; the minimap sits above it |

The sixteen text buttons became a single 40-pixel icon rail with dividers between groups. The creation dock is one row of icons. The permanent status row is gone: status messages appear as a small note at the bottom left and fade after a few seconds (errors stay).

In narrow editor groups (both sidebars open on a laptop) the zoom island becomes a slim vertical column on the right edge and the dock scrolls rather than wrapping.

### 2. Icons, tooltips and menus that open the right way

- Every tool has an icon. Hovering or keyboard-focusing a button shows a tooltip with its name, a one-line description and its shortcut. After the first tooltip, neighbours appear instantly so you can scan a rail.
- Popovers open **away** from their island: up from the dock, right from the rail, down from the top bar. They stay inside the window and keep hugging their button when their content loads late.
- Popovers, menus, the find bar and the side panels share one look: 12-pixel corners, a layered shadow instead of a border, and a 150 ms scale-in. Tabs inside popovers are segmented controls, matching the zoom tiers.

### 3. Board surface, cards, frames

- **Dot grid** instead of lines, one dot per 24-pixel snap point. It thins out as you zoom away so it never turns to noise.
- **Cards:** 10-pixel corners, a hairline edge and a two-layer shadow that deepens on hover. The type colour moved from a full-height border to an inset "spine" plus a tinted icon chip. The type is a small-caps label instead of a pill. The rule between header and body is gone. Titles use the display face at 13.5 px with tighter tracking.
- **Drafts** keep a dashed hairline and have no spine, so "not yet in the graph" is obvious at a glance. **Stickies** are flat paper: a solid warm fill, squared corners, no border. **AI Convo** cards get a violet-to-teal spine and a soft halo.
- **Selection** is a crisp 1.5-pixel accent outline with a faint glow (it was a 2-pixel outline offset from the card).
- **Frames** are flat tinted regions with a hairline edge. Their controls float in at the right of the header on hover, so the title is no longer squeezed by five permanent buttons. The backdrop blur is removed.
- **Suggestions** ("nudges") rest as one chip, `● 2 suggestions`, under the top-right island, and open on click.
- **Toasts** rise from just above the dock.

### 4. Motion and feel

- `Fit`, zoom in/out, the Macro/Meso/Micro tiers and "zoom to selection" now glide to their target in 240 ms. Wheel, pinch, drag and minimap scrubbing stay instant and cancel any glide in progress.
- `Fit` frames content inside the area the islands leave free, rather than centring it underneath them.
- A canvas that never recorded a camera position (new, imported, or created through the API) opens fitted to its content. Canvases with a saved view open exactly where you left them.
- Dragging a card lifts it (larger shadow, 1.8 % scale); it settles when dropped.
- New cards fade and scale in once. Cards re-mounted by off-screen culling while you pan do not re-animate.
- Everything above respects *reduce motion*.

## Bugs found and fixed along the way

These exist on `develop` today.

1. **Arrowheads were missing on asserted (RDF) edges in the workspace.** A leftover "M0 prototype" block of canvas CSS in `workspace.css` set `marker-end: url(#spatial-edge-arrow)`. The engine now gives each canvas its own marker ids, so that rule pointed at nothing and overrode the real marker. Arrows drew correctly only in the embed view, which does not load `workspace.css`. I removed the 609-line block; `canvas.css` already defined everything in it.
2. **Unstyled shapes rendered solid black.** The JavaScript emits `.spatial-shape-svg-path`; the stylesheet only styled `.spatial-shape-outline`. The shape picker and every default shape fell back to SVG's black fill.
3. **Wikilink edges shot off the board at Macro zoom.** The anchor was measured from a link element that is hidden at that zoom level (an all-zero rectangle).
4. The same prototype block leaked a border onto the board, a rule into every card body, and a dark-theme card background that overrode the newer tokens.

## Things that behave differently (please confirm)

These are judgement calls rather than pure restyling. Say the word and I will revert any of them.

| Change | Why | Risk |
|---|---|---|
| Dock and rail are icon-only | Sixteen words could not be grouped or scanned | New users must hover to learn the rail. Tooltips appear in about a third of a second. |
| Suggestions collapse into a chip | Expanded, they covered cards, frame controls and banners. The walkthrough capture scripts already dismiss them for that reason. | Slightly less discoverable. |
| Untouched canvases open fitted to content | Their first cards would otherwise sit under the top-left island | Canvases saved before anyone panned open zoomed to fit instead of at 100 %. |
| Asserted edges show arrowheads | Bug fix (see above) | Boards look slightly busier, but direction is now visible. |
| Toasts moved to bottom centre | Top centre covered the board and is now between two islands | — |
| Stickies with a colour fill with that colour | They are paper, not bordered cards | Earlier feedback asked for stronger separators in lists; this goes the other way for stickies only. |
| Frame blur removed | Cost on large areas while panning | Frames look flatter. |

## Not done, and what I would do next

Larger ideas, written up rather than built:

1. **A real "select / hand" tool pair and a contextual selection toolbar.** tldraw's strongest pattern is a small toolbar that appears above the selection (colour, lock, duplicate, more). The card header actions and right-click menu could consolidate there.
2. **Icons in context menus and the slash palette.** Both are restyled but still text-only. The tool metadata table in `canvas-chrome.js` is the natural source.
3. **A proper canvas switcher.** The session control is still a native `<select>` dressed as a title. A popover with search, recents, rename and delete would replace three separate surfaces.
4. **Collapse the rail's rarely used groups.** `formalize` and `time` could sit behind one "more tools" button for new users, expanded for power users.
5. **Macro zoom readability.** At the Macro tier, card titles are still too small to read; cards should counter-scale their titles the way frame titles already do.
6. **Edge routing polish.** Labels on short edges overlap the cards (`works on` in the screenshots). A minimum edge length before showing a label, or labels that sit beside the line, would fix it.
7. **Minimap** as a hover-to-expand thumbnail, hidden by default on narrow panes.
8. **Consolidate popover positioning.** About fifteen call sites each compute a position. `canvas-chrome.js` corrects them after the fact; they should call one helper.
9. **Fonts.** The canvas uses the same system stack as the rest of the app. If the wider UI review adopts a display face, the card titles, frame titles and popover titles already use `--font-display` and will pick it up.

## Screenshots and walkthroughs left alone

As agreed, none were re-captured. These now show the old canvas chrome:

- User guide: `docs/guide/images/23-spatial-canvas-overview.png` through `27-spatial-canvas-dark.png` (chapter 28, and one reference in chapter 36)
- Website: `docs/screenshots/05-canvas-dark.png` (the Spatial Canvas feature tab on `docs/index.html`)
- Walkthrough clips: `elena-1`, `elena-6`, `devon-1`, `devon-2`, `devon-6`, `maya-4`

The capture scripts (`e2e/tests/screenshots/canvas-v2-capture.spec.ts`, `walkthrough-elena.spec.ts`, `walkthrough-devon.spec.ts`) drive the canvas through `data-role` attributes and the `SemPKMCanvas` API, which are unchanged. I have not run them against this branch.

The guide **text** for the toolbar and dock (chapter 28) is updated to describe the new layout.

## Files

| File | Change |
|---|---|
| `backend/app/templates/browser/canvas_page.html` | Restructured into islands; same `data-role` hooks |
| `frontend/static/js/canvas/canvas-chrome.js` | **New.** Tool metadata (icon, label, shortcut, group), tooltips, popover placement, fit insets, transient status |
| `frontend/static/js/canvas/canvas-viewport.js` | Eased camera moves; fit respects chrome insets; dot grid steps with zoom |
| `frontend/static/js/canvas/canvas-engine.js` | Mounts the chrome module; fits untouched canvases on load |
| `frontend/static/js/canvas/canvas-nodes.js` | One-shot entrance animation for new cards |
| `frontend/static/js/canvas/canvas-edges.js` | Wikilink anchor fix |
| `frontend/static/js/canvas/canvas-sources-ai.js` | Collapsible suggestions chip |
| `frontend/static/js/canvas/canvas-embeds.js` | Embed picker re-anchors on each open |
| `frontend/static/css/canvas.css` | Chrome, surface, cards, frames, popovers, panels |
| `frontend/static/css/theme.css` | New canvas tokens for both themes |
| `frontend/static/css/workspace.css` | Removed the leftover prototype canvas block |
| `frontend/build.js`, `frontend/static/js/canvas.js` | Register the new module |
| `docs/guide/28-spatial-canvas.md`, `CODEBASE.md` | Text updated |
| `backend/tests/test_stage3_canvas_modules.py`, `test_stage4_canvas_modules.py` | Module list includes `canvas-chrome.js` |
| `e2e/tests/…` (3 specs) | Three selectors/coordinates that assumed the old layout |

## Verification

Run in a cloud container against two isolated Docker stacks with the 4-model demo data: this branch, and an unmodified `develop` as a baseline.

| Check | Result |
|---|---|
| CSS token check (`scripts/check-css-tokens.py`) | Pass |
| Backend tests, whole suite | 7,591 pass, 129 fail. The same 129 fail on `develop`; the two failure lists are identical. |
| Backend canvas, CSP and inline-handler suites (175 tests, including the Node-driven engine tests) | All pass |
| Canvas end-to-end suites, one full run (36 tests in `17`, `73`, `81`, `85`, `88`, `92`, `95`, `96`) | 31 pass on this branch; 30 pass on `develop` |
| The 9 tests that failed in either full run, re-run one at a time from a clean slate | `develop`: 3 pass, 6 fail. This branch: 7 pass, 2 fail. |

The two that still fail here (`73-canvas-v3-hardening` and `85-canvas-v3-vocab`) fail on `develop` at the same line with the same error, so they are not caused by this work. I did not investigate them further. In a full run, a failing test leaves a saved canvas behind, and later tests that open the default canvas can then load it; that is why full-run numbers are lower than the one-at-a-time numbers on both branches.

Four tests that fail on `develop` in this environment pass on this branch. In each case the old three-row dock was covering the button the test needed to click in a narrow pane.

Not verified:

- Firefox and Safari. Everything was checked in Chromium only. The changes use `color-mix()`, container queries, `:has()` and the standalone `scale`/`translate` properties, all of which the existing stylesheet or current browsers already rely on.
- Touch devices.
- The screenshot and walkthrough capture scripts.
- The read-only embed page (`/browser/canvas/{id}/embed`) was not opened in a browser; it has no islands and keeps the previous bar, with the new card, frame and edge styling.

Test files I changed: two backend tests that assert the exact module list, and three end-to-end specs (a `title` selector, a click that assumed the top-left corner was empty, and a step that now opens the suggestions chip first).

## More screenshots

| | |
|---|---|
| Tool rail with a tooltip | ![Rail tooltip](img/after-rail-tooltip.jpg) |
| A rail menu opens to the right of its button | ![Lens panel](img/after-lens-panel.jpg) |
| A dock menu opens upward (it used to run off the bottom) | ![Shape picker](img/after-shape-picker.jpg) |
| Selected card, Micro zoom | ![Selected card](img/after-selected.jpg) |
| Narrow pane (1280 px window, both sidebars open) | ![Narrow](img/after-narrow.jpg) |
| Empty canvas | ![Empty](img/after-empty.jpg) |
