# SemPKM interface refresh — review and changes

Branch: `claude/epic-albattani-8dz62z` · Scope: the whole product except the spatial canvas · Both themes

This is an evolution, not a redesign. The layout, navigation and information
architecture are untouched. What changed is how the same structure is drawn:
typography, colour, depth, density and motion.

**Contents**

1. [The short version](#1-the-short-version)
2. [What the review found](#2-what-the-review-found)
3. [What changed](#3-what-changed)
4. [Decisions to confirm](#4-decisions-to-confirm) ← please read this one
5. [Not done: recommendations](#5-not-done-recommendations)
6. [How it was checked](#6-how-it-was-checked)
7. [File map](#7-file-map)

---

## 1. The short version

SemPKM looked "good but not great" for four reasons, in order of impact:

1. **No typeface of its own.** The UI used whatever system font the browser
   had, at one weight range, with no tracking adjustments. Nothing about the
   text said "designed".
2. **A 2016 editor palette.** The dark theme was One Dark: mid-grey text
   (`#abb2bf`) on mid-grey surfaces (`#282c34`). Headings, labels and body
   copy all sat at roughly the same brightness, so nothing led the eye.
3. **Chrome that shouts.** Uppercase letter-spaced labels on every header and
   every property, filled header bars, a divider under every row, zebra
   stripes, 5px splitter bars, teal pills for every relation. Each is small;
   together they made the content the quietest thing on screen.
4. **An object was a form, not a page.** Opening a project showed a toolbar
   and a striped grid. The title was a truncated 15px string (`SemPKM D…`),
   and at common pane widths the toolbar wrapped and the title collapsed to
   zero width.

The refresh addresses those four things and little else.

| Before | After |
|---|---|
| ![Object page before, dark](ui-refresh/before-object-dark.png) | ![Object page after, dark](ui-refresh/after-object-dark.png) |
| ![Object page before, light](ui-refresh/before-object-light.png) | ![Object page after, light](ui-refresh/after-object-light.png) |
| ![Workspace home before](ui-refresh/before-workspace-home-dark.png) | ![Workspace home after](ui-refresh/after-workspace-home-dark.png) |
| ![Dashboard before](ui-refresh/before-dashboard-light.png) | ![Dashboard after](ui-refresh/after-dashboard-light.png) |

Screens with no matching "before" capture (the published
`docs/screenshots/07-cards-view-dark.png` is the "before" for cards):

| | |
|---|---|
| ![Note reading view](ui-refresh/after-note-dark.png) | ![Editing in place](ui-refresh/after-edit-dark.png) |
| ![Cards view](ui-refresh/after-cards-dark.png) | ![Command palette](ui-refresh/after-palette-dark.png) |

---

## 2. What the review found

I ran the app locally with the four-model demo dataset and walked every
top-level screen in both themes, next to the published screenshots, the user
guide and the marketing site.

### Typography

- `--font-sans` was a system stack. On Windows that is Segoe UI, on macOS San
  Francisco, on Linux whatever is installed. The product had no consistent
  voice, and the marketing site (DM Sans) didn't match any of them.
- One tracking value for everything. Large headings looked loose; uppercase
  micro-labels looked cramped.
- Headings were the same colour as body text, so hierarchy relied on size
  alone.
- Numbers in counts and dates weren't tabular, so columns jittered.

### Colour and depth

- Dark theme text contrast was adequate for accessibility but flat: text,
  muted text and faint text were within a few percent of each other.
- Shadows were a single soft blur, which reads as a smudge rather than
  elevation, especially on dark.
- The accent was used as a fill for large areas (every relation pill, every
  relation link in the Details pane, active nav rows), so it stopped meaning
  "interactive" or "selected".

### Chrome and density

- Uppercase + letter-spacing on pane headers, explorer sections, Details
  sections, bottom-panel tabs, property labels, table headers and workspace
  home card titles.
- Explorer and Details section headers were filled bars with borders, so a
  collapsed list of sections looked like a stack of buttons.
- Pane splitters were 5px solid bars in the border colour.
- The explorer always showed a `Config name… / Save / Del` row under the
  Objects header, even when no saved configuration existed.

### Bugs found along the way

| Bug | Where | Status |
|---|---|---|
| Object toolbar wraps and the title collapses to 0px wide once the actions outgrow the pane (about 700px, the default with both side panes open). The type badge is clipped to a few pixels. | Object tab | Fixed |
| Card titles and snippets are clipped mid-glyph in the cards view. Visible in the published `07-cards-view-dark.png`. | Cards view | Fixed |
| Lucide icons inside dashboard page content never render on a full page load (only after an htmx swap), because the initial scan is scoped to the sidebar. | Any dashboard page | Fixed |
| `/health/` returns HTTP 500 on a direct load or refresh. The sidebar calls `app_version()` but the health view passes `app_version` as a string. | Health page | Fixed |
| On narrow viewports the Explorer and Details drawers both open on first load and cover the editor. | Workspace under 900px | Not fixed, see §5 |
| Command palette search results can show raw IRIs and `genid-…` identifiers as titles. | Command palette | Not fixed, see §5 |

---

## 3. What changed

### 3.1 Fonts

- **Inter** (variable, with the optical-size axis) for all UI and body text.
  **JetBrains Mono** (variable) for code, keyboard hints and identifiers; it
  is the same mono the marketing site already uses.
- Both are **self-hosted** under `frontend/static/fonts/` (SIL OFL 1.1,
  licences included). No request leaves the instance, so offline and
  air-gapped installs behave the same. Total added weight is about 330KB, of
  which only the 73KB Latin UI file is preloaded.
- `build.js` copies the fonts to `dist/fonts/`. `theme.css` references them
  by absolute URL (`/assets/fonts/…`) so the hashed bundle and the raw
  `/css/theme.css` used by the static login page both resolve them. No nginx
  or CSP change was needed.
- New type tokens in `theme.css`: tracking that tightens with size
  (`--tracking-body`, `-tight`, `-display`) and opens for caps
  (`--tracking-caps`), line-height tokens, a title size, and weight tokens.
- `--color-text-strong` is new: headings and titles are a step brighter than
  body text in both themes.
- Inter's `cv05` (an `l` with a tail) is on, which helps in IRIs and
  identifiers where `l`, `I` and `1` sit together. Tabular figures are on for
  tables, counts and timestamps.

### 3.2 Colour, depth, shape

| Token | Dark before → after | Light before → after |
|---|---|---|
| `--color-bg` | `#1e2127` → `#17181b` | `#fafafa` → `#fbfbfa` |
| `--color-surface` | `#282c34` → `#1c1d21` | `#ffffff` (unchanged) |
| `--color-text` | `#abb2bf` → `#dcdde2` | `#1a1a2e` → `#1f1f1c` |
| `--color-text-muted` | `#9aa4b4` → `#a1a3ad` | `#5c6370` → `#5f5e59` |
| `--color-border` | `#383e4c` → `#2d2f36` | `#dde2e9` → `#e4e4e0` |
| `--color-accent` | `#56b6c2` → `#3fcbb9` | `#0f766e` (unchanged) |

- Dark is now a deep neutral with a wider spread between text levels. Light
  moves from cool blue-greys to warm neutrals, closer to Notion.
- The dark accent shifts from One Dark cyan to a teal in the same family as
  the light theme's `#0f766e`, so the brand reads as one colour across themes.
- Shadows are layered (a tight contact shadow plus a wide ambient one). On
  dark, elevated surfaces also get a 1px light hairline.
- Radii go from 4/6/10 to 5/7/12.
- New motion tokens: `--dur-instant`, `--dur-slow`, `--ease-in-out`,
  `--ease-spring`.

Everything outside the files I edited picks these up through the existing
tokens, which is why settings, admin, the guide, agents, the file browser and
the canvas changed without being touched.

### 3.3 Workspace shell (`workspace-refresh.css`)

- **Pane headers** are sentence case, 40px, no bottom rule.
- **Splitters** are a 1px hairline with a 9px invisible grab area. The accent
  appears on hover and while dragging. `gutterSize` in `workspace.js` went
  from 5 to 1 to match.
- **Section headers** (Favorites, Objects, Views…, Relations, Lint, Comments)
  are transparent, sentence case, muted. The template text is still
  upper-case and is transformed in CSS, so `textContent` and the existing
  tests are unaffected.
- **Explorer tree** rows are inset, rounded, 28px. Type names are medium
  weight rather than bold, counts are plain muted numbers, the open object
  gets a neutral fill with an accent edge. Children fade in on expand.
- **Explorer config row**: the saved-view dropdown stays (it is the mode
  switcher), full width and quiet. The name field, Save and Del only appear
  while the builder panel is open or a configuration is active.
- **Tabs**: no dividers between tabs, medium-weight active label, the
  type-coloured underline is kept.
- **Bottom panel tabs** stay upper-case (several are acronyms) but smaller,
  lighter and properly tracked.

### 3.4 Object page

- **A real title.** `object_read.html` now renders a page header: the type as
  a small coloured kicker and the label as a 30px heading. This is the single
  most Notion-like change and the one that most alters the feel.
- **The toolbar is a slim action bar that never wraps.** The type badge moves
  to the left, the small title becomes a breadcrumb echo with a guaranteed
  minimum width, and secondary actions (Edit Properties, History) drop to
  icon-only below 860px of pane width instead of pushing things onto a second
  row. Every button, id and `data-testid` is unchanged.
- **Property list**: labels are sentence case and faint, values are full
  strength, zebra striping is gone, hairline row dividers stay.
- **Relation chips** are neutral (raised surface, text-coloured label, accent
  dot) and turn teal on hover. Tags are muted pills.
- **Editing in place**: the Markdown editor opens on the same 72ch measure
  and background as the read view, with no accent frame, so the text doesn't
  jump or change colour when you click into it.
- **Markdown**: brighter headings without underlines, faint list markers,
  quieter blockquotes and inline code.

### 3.5 Details pane

- Relation items are text-coloured, not teal, with no row rules; hover gives
  an inset highlight and the accent.
- Predicate groups have no dividers; Outbound/Inbound are small tracked caps.
- The AI suggestion card keeps its dashed edge (which means "proposed, not
  yours yet") but sits on a neutral raised surface instead of a filled amber
  box.

### 3.6 Collection views

- **Cards** go from 92px to 136px tall with real padding, so a title, two
  snippet lines and the footer fit without clipping. Titles are
  text-coloured, cards lift on hover.
- **Tables** lose zebra striping and upper-case headers; rows highlight on
  hover; the title link is strong text that turns teal on hover.
- Pagination's current page is a neutral chip rather than a filled accent
  block.

### 3.7 Command palette and workspace home

- Palette: borderless input at 16px, rounded inset selection, layered shadow,
  a short scale-and-fade on open.
- Workspace home: a 30px title, quieter shortcut chips, action tiles whose
  icons pick up the accent on hover, sentence-case section titles.

### 3.8 Global chrome (`style.css`)

- Sidebar rows are inset and rounded. The active row is a neutral fill with
  an accent icon rather than a teal block. The icon rail uses square 34×32
  targets.
- Buttons, cards and inputs get the new radii, a subtle top highlight on
  primary buttons, and a 3px focus ring on inputs.
- Thin, quiet scrollbars everywhere.
- Event log `Diff` / `Undo` buttons are neutral until the row is hovered;
  Undo only turns red when you point at it.
- The dashboard home has icons on its cards and a larger heading.

### 3.9 Feeling faster

Nothing here changes real load time. It changes what the user sees while
waiting.

- **Navigation progress bar**: a 2px bar at the top of the viewport during
  page-level htmx navigation. It only appears if the request is still pending
  after 120ms, so fast swaps stay instant and slow ones get immediate
  feedback. Background polling and fragment refreshes never trigger it.
- **Page-in**: content swapped into the app shell fades up 4px over 200ms.
- **Font preload** for the UI face, so first paint is already in Inter.
- Hover and selection transitions are 80–120ms; expand/collapse is 200ms on
  an ease-out curve. All of it is covered by the existing
  `prefers-reduced-motion` guard.

---

## 4. Decisions to confirm

These reverse or soften choices that were made deliberately before. I think
each is right, but they are yours to make.

1. **Row dividers in the explorer tree and the Relations list are hidden.**
   TOUR #23 added hairlines everywhere because "lists and panels blend
   together". I kept them on the property list, where they help, and replaced
   them in the tree and relations with inset rows and clearer hover and
   selection. The borders are still there structurally, drawn with a new
   `--list-divider` token that this layer sets to `transparent`. To bring
   them all back, change one line at the top of section 2 in
   `workspace-refresh.css` to `--list-divider: var(--color-border-subtle);`.
   One existing test (`wave6-polish.spec.ts`) asserts the tree row border is
   `solid`. It still passes because the border exists, but it no longer
   proves a visible line. If you keep this choice, that assertion should be
   rewritten or dropped.
2. **Zebra striping is gone** from the property list and tables (also TOUR
   #19/#23). Label and value are now distinguished by colour and the rows by
   hairlines and hover.
3. **Cards are 136px, not the "compact ~92px"** chosen in GH #94. At 92px the
   text physically didn't fit. The test's upper bound (under 140px) still
   holds.
4. **Fonts are bundled.** `theme.css` previously described its stacks as
   "self-hosted / offline-safe system stacks". They are still offline-safe,
   but the repo now carries about 330KB of font files.
5. **The dark accent hue changed** (`#56b6c2` → `#3fcbb9`). Anything that
   hard-codes the old cyan outside the token system would now be off; I found
   none in the CSS.
6. **Sentence case replaces upper case** on most labels.
7. **The object title now appears twice** on types whose first property is
   also the title (page heading, then a "Title" row). See §5.

---

## 5. Not done: recommendations

Roughly in the order I would do them.

### High value, small

1. **Regenerate the published screenshots.** `docs/screenshots/*`, the guide
   images and the marketing-site hero all show the old UI. The repo has a
   `screenshots` Playwright project for this. Until it is re-run, the site
   advertises a product that looks different from the one you install.
2. **Hide the title row when it duplicates the page heading**, or make the
   heading itself click-to-edit and drop the row. The second option is the
   Notion behaviour and removes a click from the most common edit.
3. **Human labels in command-palette search.** Results such as
   `urn:sempkm:model:basic-pkm:externalId — …` and `genid-1185…` should
   resolve through the label service or be filtered out. This is the most
   visible rough edge in an otherwise polished surface.
4. **Show Save only when there is something to save.** It is permanently
   primary-coloured in the toolbar, which makes every page look unsaved.
5. **Rename `— Select Config —`** to something a new user understands, such
   as "View: By type".
6. **Skeletons for object tabs and the Details pane** while they load,
   instead of blank space. `.sempkm-skeleton` already exists in `theme.css`.
7. **Narrow viewports**: open neither drawer by default under 900px.

### Brand

8. **The app and the site are two brands.** The site is orange on near-black
   in DM Sans; the app is teal in Inter. The logo is orange. Pick one. My
   suggestion: keep teal as the app's interactive colour, use the logo orange
   as a sparing brand accent (logo, onboarding, empty-state illustration),
   and move the site's headings to Inter so screenshots and chrome agree.
   This is a product decision, so I left both alone.
9. **Site**: the hero screenshot is small and fades out before the eye
   reaches the interesting part. A larger, tighter crop of the new object
   page would carry the "wow" better. The three "Where are you coming from?"
   cards use emoji while everything else uses line icons.

### Larger

10. **A reading-font setting** (Sans / Serif / Mono, as Notion offers) for
    Markdown bodies. The token (`--font-serif`) exists; it needs a setting and
    one more font file.
11. **View Transitions** for tab switches and read/edit, behind a feature
    check. htmx supports this natively and it would make navigation feel
    continuous.
12. **A density setting** (comfortable / compact) driven by two or three
    spacing tokens, so the people who asked for 92px cards can have them
    without clipping everyone else's text.
13. **Fold the refresh layer back into the base sheets.** `workspace.css` is
    224KB with several appended "passes", and `workspace-refresh.css` is
    another. Once the direction is agreed, the overridden rules should be
    deleted at source. That is mechanical but large, and I did not want to
    bury a design review inside a 5,000-line diff.
14. **Login and setup** are the first screens anyone sees and are still
    plain. They inherit the new fonts and tokens but deserve their own pass.

---

## 6. How it was checked

- Ran the app locally (API serving its own static assets, RDF4J in Docker,
  four-model demo seed) and captured every top-level screen in dark and light
  at 1440×900 before and after: workspace home, object read and edit, notes
  with Markdown, table, cards and graph views, command palette, bottom panel,
  settings, mental models, guide, shortcuts, agents, file browser, event
  console, dashboard home and login. The spatial canvas was opened once to
  confirm it still renders; it was not reviewed.
- Ran the project's Playwright suites against that instance in Chromium:
  `01-objects`, `02-views`, `03-navigation`, `06-settings`,
  `19-explorer-modes`, `20-favorites`, `61-workspace-home-capture`,
  `82-ui-tightening-pass` (179 specs). The first run had seven failures
  caused by this work: five from a toolbar title I had hidden at narrow
  widths, one from the removed tree divider, and one multi-value reference
  spec that passed on re-run. The first two causes were fixed and all seven
  specs now pass.
- Four specs in `03-navigation` fail in my environment for reasons unrelated
  to this branch. Three of them (`workspace-shell-polish.spec.ts:121`,
  `workspace-shell-w7.spec.ts:49` and `:161`) I re-ran against the unmodified
  code and they fail identically there: two look for `inbox` /
  `collaboration` Details panels my setup doesn't render, one can't reach a
  select in the edit form. The fourth (`workspace-shell-polish.spec.ts:204`)
  expects a `dev` build channel and my instance reports `release`; I did not
  re-run that one on the original code.

**Not checked:** Firefox and Safari; the full e2e suite (about 90
directories, most of them backend or integration features); the mobile app;
real nginx serving (the font path uses the existing `/assets/` location, but
I served assets through the API's static mode, not the container); and
high-contrast or forced-colours modes.

---

## 7. File map

| File | What |
|---|---|
| `frontend/static/fonts/*` | Inter and JetBrains Mono variable fonts plus licences |
| `frontend/build.js` | Copies fonts to `dist/fonts/` and keeps them through pruning |
| `frontend/static/css/theme.css` | `@font-face`, palettes, type, radius, shadow and motion tokens |
| `frontend/static/css/style.css` | Base typography, plus a "global chrome" refresh section at the end |
| `frontend/static/css/workspace-refresh.css` | New. The workspace layer, linked last in `workspace.html` |
| `frontend/static/css/context-indicator.css` | AI suggestion card surface |
| `frontend/static/js/ui-chrome.js` | Navigation progress bar |
| `frontend/static/js/workspace.js` | `gutterSize` 5 → 1 |
| `frontend/static/js/sidebar.js` | Icon scan for dashboard content on full page load |
| `backend/app/templates/base.html` | Font preload |
| `backend/app/templates/browser/workspace.html` | Links the refresh sheet; wraps three Details labels in a span |
| `backend/app/templates/browser/object_read.html` | Page header (kicker and title) |
| `backend/app/templates/dashboard.html` | Card icons |
| `backend/app/templates/components/_sidebar.html` | `/health/` 500 fix |

To try it: check out the branch, then
`docker compose build frontend && docker compose up -d frontend` (CSS, JS and
fonts go through the frontend build). Templates hot-reload.
