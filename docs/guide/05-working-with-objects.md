# Chapter 5: Working with Objects

Objects are the fundamental units of knowledge in SemPKM. A Note, a Concept, a Person, a Project -- each is an object with a type, a set of structured properties defined by its Mental Model's SHACL shapes, and an optional Markdown body for free-form content. This chapter covers the full lifecycle: creating, reading, editing, saving, and understanding validation.

---

## Creating an Object

### Step 1: Open the Type Picker

To create a new object, use any of these methods:

- Press `Alt+K` to open the command palette, then select **New Object**
- Use the keyboard shortcut `Alt+N`

The **Type Picker** loads in the editor area, presenting a grid of cards for each available object type from your installed Mental Models. Each card shows the type name (e.g., "Note", "Person", "Project", "Concept") and a brief description.

![Type picker showing available object types as cards](images/04-type-picker.png)

> **Note:** The types available in the type picker come from the SHACL NodeShapes defined in your installed Mental Models. If you see "No object types available," you need to install a Mental Model first. See [Managing Mental Models](10-managing-mental-models.md).

### Step 2: Select a Type

Click a type card to load the **Create Form** for that type. The form is automatically generated from the SHACL shape definition associated with the type.

### Step 3: Fill in the Form

The create form is organized into sections:

1. **Required fields** appear first at the top of the form, outside of any collapsible group. Required fields are marked with a red asterisk (*) next to their label. For example, a Note in the Basic PKM model might require a "Title" field.

2. **Grouped fields** appear in collapsible sections defined by the Mental Model, with uppercase section headers and subtle horizontal separators. Click a section header to expand or collapse a group. Use the expand/collapse toggle button in the form title row to open or close all sections at once.

3. **Advanced fields** (optional, ungrouped properties) are collected into a collapsible "Advanced" section at the bottom of the form. These typically include fields like description, tags, or other metadata that are not required for creation.

![Create form for a new Note with required Title field](images/05-create-note-form.png)

**Field types are determined by the SHACL shape definition:**

| SHACL Constraint | Form Widget | Example |
|-----------------|-------------|---------|
| `xsd:string` (or no datatype) | Text input | Title, Name |
| `xsd:date` | Date picker | Birth Date |
| `xsd:dateTime` | Datetime picker | Created, Modified |
| `xsd:boolean` | Yes/No dropdown | Is Active |
| `xsd:integer` | Number input (step 1) | Priority |
| `xsd:decimal` / `xsd:float` | Number input (step 0.01) | Score |
| `xsd:anyURI` | URL input | Website |
| `sh:in [...]` | Dropdown select | Status (Draft, Published) |
| `sh:class` (reference) | Search-as-you-type | Author (references a Person) |
| Multi-valued (`sh:maxCount` > 1 or unset) | List with Add/Remove buttons | Tags, Contributors |

**Reference fields** deserve special attention. When a property has a `sh:class` constraint (e.g., "Author" references a Person), the form renders a search field instead of a plain text input. As you type, SemPKM queries the triplestore for matching instances of the target type and displays them in a dropdown. Select a suggestion to set the reference. The actual IRI is stored in a hidden field while the search input shows the human-readable label.

> **Tip:** If the object you want to reference does not exist yet, you will need to create it first, then return to this form. Reference search filters by the target type defined in the SHACL shape.

### Step 4: Submit

Click the **Create** button at the bottom of the form. SemPKM dispatches an `object.create` command through the Event Store, which:

1. Mints a new IRI for the object based on its type and a UUID
2. Creates RDF triples for the type assertion and all property values
3. Records the creation as an immutable event in the event log
4. Triggers asynchronous SHACL validation

After successful creation, the form reloads in **edit mode** with a success message, and the new object opens in its own editor tab. The tab shows the object's resolved label.

### Starter Markdown Body Templates

When creating an object whose Mental Model shape defines a `sempkm:bodyTemplate` (or a `sh:defaultValue` on its body `PropertyShape`), or when you have saved a personal **Default Body Template** override for that type, SemPKM pre-populates the Markdown body field in the **Create** form and expands safe placeholders automatically:

- `{{date}}` — today's UTC date (`YYYY-MM-DD`)
- `{{datetime}}` — current UTC date and time (`YYYY-MM-DD HH:MM`)
- `{{iso_datetime}}` — full UTC ISO-8601 timestamp
- `{{title}}` — the object's initial title/label (or an empty string if omitted)
- `{{type}}` — the selected type's human-readable label

Expand the **Default Body Template** panel in the Create form (`GET /browser/objects/new`) to view whether the active starter comes from a **Model** shape or a **Custom** personal override, edit the template for that type, **Save Default**, or **Reset to Model Default**. Even if you leave the body untouched on submit (or if the shape has no inline body field), SemPKM applies the effective template on creation whenever no explicit body text is supplied.

---

## Reading an Object (Read Mode)

When you open an object from the Explorer tree, the command palette, or a reference link, it loads in **read mode** by default. Read mode presents the object in a markdown-first layout optimized for reading.

![Project object in read-only mode showing properties](images/02-object-read-project.png)

### The Object Toolbar

At the top of every object tab is a toolbar showing:

- The **object label** (resolved from the object's `rdfs:label` or equivalent property)
- A **type badge** showing the object type (e.g., "Note"). Click the badge to copy the object's IRI to your clipboard.
- On **Daily Notes** (`bpkm:noteType = "journal"` with `dcterms:date`), a compact **Daily Note navigation bar** (`< YYYY-MM-DD >`) to jump to or create the previous or next day's note.
- On **Research Papers** (`res:Paper` when the `research` Mental Model is installed), a **Paper Reader** toggle button opens the side-by-side **Split-Pane Paper Reader** with inline `res:Claim` and `res:Evidence` extraction (see [Research Workflow](model-research.md)).
- A **Show/Hide N properties** badge to expand or collapse the inline read-only property summary above the body.
- An **Edit Properties** button to open the slide-over **Properties** sheet for structured SHACL metadata editing.
- A **History** button to open the slide-over **History** sheet showing every event affecting this object, property/body diffs, and one-click **Restore** actions.
- An **Edit** button (secondary/ghost action) to switch the Markdown body to inline editing, toggling to **Cancel** while editing.
- A **Save** button (filled primary action, hidden in read mode, visible while editing the Markdown body).
- A **Delete** button (trash icon, destructive action).

![Split-pane PDF Paper Reader with inline Claim extraction](images/31-research-paper-reader.png)

### Markdown Body (Primary Content)

The read view is **markdown-first**: the object's Markdown body content is rendered prominently as styled HTML at the top of the view. This puts your free-form writing front and center. The rendering supports full Markdown syntax including:

- Headings, paragraphs, bold, italic
- Code blocks with syntax highlighting
- Block quotes, tables, images
- Ordered and unordered lists
- Links (rendered as clickable)
- **`[[wikilinks]]`** — Type `[[` in the Markdown editor for live object suggestions (with a **Create Note** option when no exact match exists). Clicking a resolved link opens the target object; clicking an unresolved link offers a **Create Note** popover to mint the note and link it immediately. Hovering over a resolved wikilink or reference pill displays a preview popover with the object's type, label, ~200-character body/description excerpt, and properties.
- **`![[embeds]]`** — Inline note transclusion renders the target object's Markdown body inside a sanitized embed card, with built-in cycle detection (`A → A`, `A → B → A`) and a maximum nesting depth of 3.
- **Heading Outline / Table of Contents** — When a rendered Markdown body contains two or more `h1`–`h4` headings, a collapsible **Outline** card appears above the prose (automatically hidden when fewer than 2 headings exist). Click any outline entry to scroll smoothly to that heading's anchor.

The body section is only displayed when the object has body content. If there is no body, the view leads with the property table instead.

> **Tip:** The body is stored using a configurable predicate. The Basic PKM model uses a dedicated body property, but SemPKM also supports the canonical `urn:sempkm:body` predicate. This is handled transparently -- you don't need to worry about the underlying predicate.

### Property Table

Below the body (or at the top if there is no body), a collapsible **Properties** section displays the object's structured data in a two-column grid layout with hairline row separators (property name on the left, value on the right). Long property values, tags, and reference pills wrap cleanly inside the grid without clipping inline **inferred** or **mirrored** badges. The property table uses type-aware formatting:

- **Text values** are displayed as plain text
- **Dates** are formatted as human-readable strings (e.g., "Feb 23, 2026")
- **Booleans** show a green checkmark for true or a red X for false
- **URIs** are rendered as clickable links that open in a new browser tab
- **References** appear as colored **pill badges**. Each pill shows the referenced object's label and a colored dot. Click a pill to open the referenced object in a new tab. Hover over a pill to see a popover preview showing the referenced object's type, label, and first few properties.

You can collapse the Properties section by clicking the "Properties" toggle header.

> **Tags:** If an object has tags (via `schema:keywords`), they appear as colored pills below the object properties. Each tag is clickable and filters the explorer to show other objects with the same tag.

Here is another example showing a Person object:

![Person object in read-only mode](images/17-object-read-person.png)

---

## Editing an Object (Click-to-Edit & Properties Sheet)

SemPKM uses a **Click-to-Edit Object View** that separates immediate free-form writing from structured metadata editing, with zero mode-flipping overlays:

### Inline Markdown Body Click-to-Edit

Enter inline body editing using any of these methods:

- **Click normal prose** anywhere in the rendered Markdown body (or click the empty-body placeholder)
- Click the **Edit** button in the object toolbar
- Press `Alt+E` (or open the Command Palette with `Alt+K` and select **Toggle Edit Mode**)

Clicking interactive elements inside the Markdown body — external links, `[[wikilinks]]`, reference pills, `![[embed]]` transclusion cards, buttons, or dragging to highlight text — preserves normal navigation and selection without entering edit mode.

The Markdown body transitions cleanly in place to the **CodeMirror 6** editor right below any expanded property summary or inline Business Planning visual, while the toolbar button changes from **Edit** to **Cancel** and the **Save** button appears.

### Editing Structured Properties (Properties Sheet)

To edit an object's structured SHACL properties without leaving your reading or writing context:

1. Click **Edit Properties** in the object toolbar.
2. A slide-over **Properties** sheet opens on the right edge of the tab, rendering the full SHACL-driven property form (identical in structure to the create form and pre-populated with the object's current values).
3. Edit any fields, then click **Save** (filled primary Teal button) to commit changes and close the sheet, or **Cancel** (ghost button) / `Escape` to close without saving. If you have unsaved property edits, a confirmation dialog protects against accidental discard.

![Slide-over Properties sheet](images/29-properties-sheet.png)

### SHACL Helptext

The **Properties** sheet displays **contextual help text** to guide you through each field:

- **Form-level guide:** If the Mental Model defines a helptext description on the SHACL NodeShape, a calm inline **Form Guide** toggle link appears near the top of the form (marked with a help-circle icon). Click it to expand and read guidance about how to fill out the form. The guide content supports Markdown formatting.

- **Field-level help:** Individual properties can also have help text (defined via `sh:description` or a custom helptext predicate in the SHACL shape). When a field has help text, a small help icon button appears next to the field label. Click it to toggle an inline help panel below the field that explains what the field is for, what values are expected, or provides examples.

Helptext is automatic -- it appears whenever the Mental Model's SHACL shapes include descriptions. Model authors can add descriptions to any property shape to improve the editing experience for their users.

### Property Form Features

The property form inside the **Properties** sheet works the same as the create form described above. Fields use type-aware widgets (text inputs, date pickers, dropdowns, reference search). Changes are tracked: modifying any field marks the tab as **dirty**, indicated by a colored dot on the tab.

#### Tag Autocomplete

When editing an object with tag properties (`schema:keywords` or model-specific tag fields), an **autocomplete dropdown** appears as you type in the tag input. Suggestions are drawn from all tags already in use across your knowledge base, ordered by frequency — the most commonly used tags appear first, with up to 30 results shown.

Click a suggestion to fill the input with that tag value. If no suggestion matches what you need, simply type your new tag value freely — tags are not limited to existing values. The **"+ Add"** button below the tag inputs creates additional tag fields, each with its own autocomplete.

> **Tip:** Tag autocomplete helps maintain consistent naming across your objects. Before creating a new tag, check the suggestions to see if a similar tag already exists — this avoids near-duplicates like "research" and "Research" that fragment your tag tree.

Required fields validate on blur: if you leave a required field empty, a red error message appears below it immediately. This is client-side feedback; full SHACL validation runs asynchronously after saving.

### The Markdown Editor

The inline body editor is built on **CodeMirror 6** as a distraction-free writing surface with Markdown syntax highlighting and a Lucide-icon formatting toolbar. The toolbar provides quick-access buttons for:

- **Bold** (`Ctrl+B` within the editor)
- **Italic** (`Ctrl+I` within the editor)
- **Heading** -- wraps selected text in `## ` prefix
- **Bullet list** -- inserts a `- ` list item
- **Numbered list** -- inserts a `1. ` ordered list item
- **Blockquote** -- prefixes selected lines with `> `
- **Inline code** -- wraps selected text in backticks
- **Insert link** -- wraps selected text in `[text](url)` syntax
- **Link to object** (`[[`) -- inserts `[[` (or `[[selected]]`) to trigger wikilink autocomplete for linking internal SemPKM objects

The editor supports both **dark and light themes**, automatically matching the workspace theme, displays a **live word and character count** indicator in the right side of the editor toolbar (`N words · M chars`), and provides standard CodeMirror keybindings (`Ctrl+S`/`Cmd+S` to save in place, `Escape` to return to read view).

#### `/` Slash Commands (Tier 1)

Type `/` at the start of a line or after whitespace in the CodeMirror 6 Markdown editor to open the keyboard-navigable **Slash Command Palette** (`ArrowUp`/`ArrowDown` to move, `Enter`/`Tab` to select, `Escape` to dismiss or go back). Slash triggers are automatically suppressed inside fenced code blocks, inline code spans, HTML tags, URLs, and active `[[wikilinks]]`.

| Command | Action |
|---------|--------|
| `/link` | Inserts `[[` and opens `[[wikilink]]` object autocomplete immediately |
| `/type` | Picks an object type and inserts a link to an existing object or creates a new typed object stub |
| `/tag` | Picks or enters a tag, inserts `#tag`, and patches `bpkm:tags` on the current object |
| `/template` | Loads and inserts the effective per-type starter body template from `/browser/objects/body-template` |
| `/callout` | Inserts a `> [!NOTE]`, `> [!TIP]`, or `> [!WARNING]` callout blockquote |
| `/date` | Inserts today's ISO date (`YYYY-MM-DD`) or a `[[Daily Note — YYYY-MM-DD]]` wikilink |

You can also **drag and drop** or **paste** `PNG`, `JPEG`, `GIF`, or `WebP` images (up to `10 MB`) directly into the Markdown editor to upload and embed them inline — see [Chapter 4: The Workspace Interface](04-workspace-interface.md#inline-markdown-editing--image-attachments) and [Chapter 26: Obsidian Import](26-obsidian-onboarding.md).

> **Note:** If CodeMirror fails to load (e.g., due to a network issue with the ESM module), the editor falls back to a plain `<textarea>` with a notice. Your content is never lost -- the fallback editor supports the same save workflow.

### Saving

Save your changes using any of these methods:

- Press `Ctrl+S` / `Cmd+S` inside the inline Markdown editor to save the body in place without leaving the editor
- Click **Save** in the **Properties** sheet footer to save structured property changes and update the read view
- Press `Alt+S` or click the **Save** button in the object toolbar while editing

The two save paths stay cleanly decoupled:

1. **Property save** -- form data is submitted via htmx to `/browser/objects/{iri}/save`, dispatching an `object.patch` command only for changed properties and updating `dcterms:modified`.
2. **Body save** -- Markdown content is sent as `text/plain` to `/browser/objects/{iri}/body`, dispatching `body.set` or `body.diff` and automatically syncing resolved `[[wikilinks]]` to deduplicated typed RDF edges (`sh:class`-matched SHACL predicate or `dcterms:references`).

Both operations create immutable events in the event log. After a successful save:

- The tab's dirty indicator is cleared
- A brief "Saved" status appears in the editor toolbar (or a toast notification for Properties)
- Asynchronous SHACL validation is triggered (results appear in the Lint panel in real time)

### Exiting Inline Body Edit

To return from inline body editing to the rendered Markdown read view:

- Press `Escape` inside the editor (when the `[[wikilink]]` autocomplete popup is closed)
- Click the **Cancel** button in the object toolbar
- Press `Alt+E` again

If you have unsaved body edits, a confirmation dialog asks: "Discard unsaved changes?" Choose **Discard** to revert and return to read view, or **Cancel** to stay in the editor. When exiting after saving, the read view refreshes cleanly with the latest rendered Markdown, `[[wikilinks]]`, and `![[embeds]]`.

---

## Understanding Validation

SemPKM validates objects against their SHACL shape constraints after every save. Validation is **asynchronous** -- it does not block the save operation itself. Instead, results appear in the **Lint** section of the Details panel.

### How Validation Works

1. You save an object (properties, body, or both)
2. The save operation commits to the triplestore and records an event
3. The event triggers the **AsyncValidationQueue**, which schedules a validation pass
4. The validation engine evaluates all SHACL shapes against the current state graph
5. Results are written to a validation report graph in the triplestore
6. The Lint panel fetches results for the active object and displays them

The Lint panel auto-refreshes every 10 seconds, so results appear shortly after saving even without manual action.

### Severity Levels

Validation results use three severity levels from the SHACL specification:

| Severity | Icon | Meaning |
|----------|------|---------|
| **Violation** | Red circle | A `sh:Violation` -- the object fails a mandatory constraint. Violations block export. |
| **Warning** | Amber triangle | A `sh:Warning` -- an advisory issue. Warnings do not block any operations. |
| **Info** | Blue circle | A `sh:Info` -- informational feedback for best practices. |

### The Lint Panel

The Lint panel displays:

- A **summary line** with counts of violations and warnings
- A **conformance notice**: either a red "Export blocked" message (if violations exist) or a green "Object conforms to all constraints" confirmation
- A **results list** where each item shows the validation message and the property path that triggered it

![Lint panel showing SHACL validation results](images/16-lint-panel.png)

**Clicking a result** in the lint panel automatically opens the **Properties** sheet (if closed), expands any collapsed property group, and jumps directly to the offending field:

1. The field scrolls into view with smooth scrolling
2. A yellow highlight flashes on the field for 2 seconds
3. The input within the field receives focus
4. If the field has a validation message slot, it shows "Constraint violation on this field"

This makes it fast to find and fix validation issues without manually searching through the form.

### Guidance, Not Enforcement

An important design principle: validation provides **guidance, not enforcement**. You can always save an object, even if it has violations. The lint panel tells you what needs attention, but it does not prevent you from working. Only export operations check conformance status.

> **Warning:** While saving always succeeds regardless of validation results, objects with violations are flagged as non-conforming. If your workflow includes data export or integration with external systems, resolve violations before exporting.

---

## Per-Object History & Restore

Every edit to an object's properties or Markdown body is recorded in SemPKM's immutable event log. To inspect or revert past changes on a specific object:

1. Click the **History** button in the object toolbar.
2. A slide-over **History** sheet opens on the right edge of the tab, listing events filtered to that object IRI in reverse chronological order with humanized operation verbs (e.g., *Created object*, *Updated properties*, *Edited body*), author/actor, and timestamp.
3. Expandable diff blocks show:
   - **Property changes**: before/after values per predicate.
   - **Body diffs**: line-by-line Markdown `body_diff` (`+` added / `-` removed lines) for incremental body saves.
4. Click **Restore** on any reversible event to commit a compensating `Operation` through the Event Store and refresh the object's read view, inline editor, and properties sheet.

---

## Quick Reference

| Task | How |
|------|-----|
| Create an object | `Alt+K` then "New Object", or `Alt+N` |
| Configure per-type body template | Expand **Default Body Template** in the Create form |
| Open Today's Daily Note | `Alt+D`, Explorer calendar button, Workspace Home **Today's Note**, or `Alt+K` |
| Import a Research Paper | `Alt+K` → **Import Paper (DOI / arXiv / PDF)**, or Explorer **Import Paper** button |
| Open Split-Pane Paper Reader | Open a `res:Paper` tab and click **Paper Reader** in the toolbar |
| Navigate adjacent Daily Notes | `<` / `>` buttons in the Daily Note toolbar, or `Alt+K` → Previous/Next Day |
| Link or transclude another note | Type `[[Title]]` (with **Create Note** for missing targets) or `![[Title]]` in the Markdown body |
| Use `/` slash commands in editor | Type `/` at line start or after whitespace for `/link`, `/type`, `/tag`, `/template`, `/callout`, `/date` |
| Embed an image in Markdown | Drag and drop or paste a `PNG`/`JPEG`/`GIF`/`WebP` image into the body editor (see [Chapter 4: The Workspace Interface](04-workspace-interface.md#inline-markdown-editing--image-attachments)) |
| Open an object | Click in Explorer tree, or `Alt+K` and search by name |
| Edit Markdown body inline | Click normal Markdown prose (or placeholder), press `Alt+E`, or click **Edit** |
| Edit structured properties | Click **Edit Properties** in the object toolbar |
| Inspect object history or restore | Click **History** in the object toolbar, then **Restore** on a reversible event |
| Save changes | `Ctrl+S` / `Cmd+S` in body editor, **Save** in Properties sheet, or `Alt+S` |
| Exit inline body edit | `Escape` inside editor, `Alt+E`, or click **Cancel** |
| Close an object tab | `Alt+W` or click the tab close button |
| Run validation | Save the object (validation runs automatically) |
| Jump to a lint result | Click the result in the Lint panel |

---

**Previous:** [Chapter 4: The Workspace Interface](04-workspace-interface.md) | **Next:** [Chapter 6: Edges and Relationships](06-edges-and-relationships.md)
