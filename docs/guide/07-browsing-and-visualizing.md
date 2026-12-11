# Chapter 7: Browsing and Visualizing Data

SemPKM provides several ways to browse your knowledge base: **Table View** for structured scanning and sorting, **Card View** for visual overviews, **Graph View** for exploring how objects connect in 2D, **3D Graph View** for interactive WebGL 3D graph exploration, **Kanban View** for status-based workflows, **Calendar View** for time-based planning, **Timeline/Gantt View** for dependency-aware scheduling, and **Map View** for geographic data. Each view is defined by a view specification shipped with a Mental Model, so the views you see depend on which models you have installed. The Basic PKM model includes table, card, and graph views for all four types -- Notes, Concepts, Projects, and People.

This chapter covers how to open views, what each renderer offers, the view toolbar with scope binding and variant selection, and how to manage saved views and multiple view instances.

## Opening Views

There are three ways to open a view in SemPKM.

### From the Views Explorer Sidebar

The left sidebar contains a **VIEWS** Explorer section that lists the generic views (Table View, Cards View, Graph View, 3D Graph View, Kanban View, Calendar View, Timeline View, Map View, and any saved or app-contributed views). Click any view name to open it as a new tab in the editor area.

### From the View Menu

Open the full **View Menu** by using the command palette (`Alt+K`) and selecting "Open View Menu", or by clicking the view menu button in the toolbar. The View Menu shows all views from all installed models, grouped by their source model. Each entry displays the view label, its target type, and a renderer type indicator.


### From the Command Palette

Press `Alt+K` to open the command palette. All available views are registered as palette commands with the format "Browse: Table: Projects Table" or "Browse: Graph: People Graph". Start typing the view name to filter, then press Enter to open it.

> **Tip:** The command palette is the fastest way to switch between views. Press `Alt+K`, type a few letters of the view name, and hit Enter.

### View Tabs

Each view opens as a tab in the editor area, just like object tabs. You can have multiple views open simultaneously, switch between them by clicking their tabs, and close them with the tab close button or `Alt+W`. View tabs persist across sessions alongside your object tabs.

## View Toolbar

Every generic view tab displays a **view toolbar** at the top of the content area. The toolbar provides filtering, scope binding, variant selection, and a save button.

### Model-Declared View Variants

When a type is selected in the toolbar's **Type** dropdown (`All Types` `<select>`, e.g., selecting "Project"), a **View Variants** dropdown appears in the toolbar when model-declared variants exist for that type — for example, "Projects Table" or "Projects Graph". Selecting a variant switches the current tab to that view without opening a new tab.

### Saved Query Scope

The right side of the toolbar includes a **Scope** dropdown that lets you filter the current view by a saved SPARQL query. The dropdown groups queries into two sections:

- **My Queries** — SPARQL queries you have saved from the SPARQL Console.
- **Model Queries** — Queries bundled with the installed Mental Model.

Select a query to scope the view to only objects matching that query's results. Select "All Objects" to remove the scope and show everything.

### Save View Button

The **Save View** button (bookmark-plus icon) in the toolbar saves the current view configuration — including the renderer type, type filter, and scope query — as a named saved view. Clicking the button prompts for a name, then stores the configuration. Saved views appear in the Explorer sidebar's VIEWS section for quick re-access.

## Kanban View

Kanban View renders objects as draggable cards organized into status-based columns. It is designed for types that have a status property with discrete values — for example, a Task type with statuses like "todo", "in-progress", and "done".

### Opening the Kanban View

Open Kanban View from the **Views Explorer** sidebar by clicking the "Kanban View" entry. You can also open it via the command palette (`Alt+K`) by searching for "Kanban".

### Selecting a Type

The kanban board requires a type with status properties. Select a type using the **Type** dropdown at the top of the view. SemPKM detects status fields automatically using SHACL shape definitions — any property that has `sh:in` (a list of allowed values) is treated as a potential status field.

For example, if your Mental Model defines a Task type with a `status` property constrained to `sh:in ("todo" "in-progress" "done")`, the kanban board creates three columns: **todo**, **in-progress**, and **done**.

### Working with Kanban Cards

- Each card displays the object's label. Click a card title to open that object in an editor tab.
- **Drag and drop** cards between columns to change their status value. The status property is updated automatically when a card is dropped into a new column.
- Each column header shows the column title and a count of items in that column.

> **Tip:** Kanban View works best with types that have a clearly defined status lifecycle. If you select a type with no status properties, the view displays a message: "Select a type with status values to use Kanban View."

## Calendar View

Calendar View displays objects with date properties on an interactive monthly, weekly, or daily calendar. It is powered by FullCalendar and designed for time-based planning -- you can drag events to reschedule them, resize events to change their duration, click empty slots to create new tasks, and even drop items from other views onto the calendar.

### How Types Qualify for Calendar View

SemPKM automatically detects whether a type has date properties suitable for calendar display. The detection uses two heuristics:

1. **SHACL datatype check** -- any property declared with `sh:datatype xsd:date` or `xsd:dateTime` in the model's shapes file qualifies.
2. **Well-known path matching** -- property paths containing well-known date terms (`scheduledStart`, `startDate`, `dueDate`, `endDate`, `targetDate`, `completedDate`, `scheduledEnd`) are recognized even if no explicit datatype is declared.

If no date properties are found for the selected type, the calendar displays a message: "Select a type with date properties to use Calendar View."

The start date field is chosen by priority: `scheduledStart` is preferred (for task time-blocking), followed by `startDate`, `dueDate`, `targetDate`, and finally `created`. If the type also has an end date property (`scheduledEnd` or `endDate`), events are rendered with duration bars rather than single-day markers.

### Opening the Calendar View

Open Calendar View from the **Views Explorer** sidebar, the command palette (`Alt+K` → search "Calendar"), or the view menu. Like other views, you can select a type using the **Type** dropdown at the top of the view.

### Calendar Modes

The calendar toolbar provides three viewing modes:

- **Month** (default) -- a standard monthly grid showing events as colored bars on their scheduled dates.
- **Week** -- an hourly grid for a single week, useful for detailed time-blocking.
- **Day** -- an hourly grid for a single day.

Switch between modes using the **Month**, **Week**, and **Day** buttons in the upper-right corner of the calendar. Use the **Previous** and **Next** arrows to navigate between periods, and click **Today** to jump back to the current date.

### Color Coding

Events are color-coded by their source type:

- **Task events** receive a distinct task color class, making them visually distinguishable from other types.
- **Event-type objects** (if your model defines an Event type) use a different color class.
- **Recurring event instances** are visually marked with a recurring indicator so you can tell them apart from single occurrences.

### Drag to Reschedule

Click and drag any event to a different date (or time slot in week/day mode) to reschedule it. SemPKM saves the new date immediately via an optimistic update -- the event moves on screen right away, and the change is persisted to the triplestore in the background. If the save fails (for example, due to a network error), the event snaps back to its original position and a toast message reports the failure.

### Resize to Change Duration

In week and day modes, grab the bottom edge of an event and drag to resize it. This changes the event's end date or time. The same optimistic update applies: the change is saved immediately, and reverted if the save fails.

### Click to Create a Task

Click (or click-and-drag to select a range) on an empty calendar slot to create a new task. SemPKM opens the task creation form with the selected date range pre-filled in the `scheduledStart` and `scheduledEnd` fields. Fill in the remaining fields and save to add the task to both the triplestore and the calendar.

### Recurring Tasks and the Recurrence Editor

Tasks with a recurrence rule (`bpkm:recurrenceRule`) appear on the calendar as **virtual instances** -- one event per occurrence within the visible date range. Virtual instances are visually distinguished from regular events by a recurring indicator style.

Clicking a virtual instance opens the **master task** (the original recurring task) in an editor tab, where you can modify the recurrence pattern or edit the task details.

#### Setting Up Recurrence

When editing a task that has a `recurrenceRule` field, a **recurrence editor** button (↻) appears next to the field. Click it to open the recurrence popover, which offers:

- **Quick presets** -- Daily, Weekdays (Mon–Fri), Weekly, Biweekly, and Monthly. Select a preset to apply the corresponding RRULE immediately.
- **Custom mode** -- for full control, select "Custom" to configure:
  - **Frequency** -- Daily, Weekly, Monthly, or Yearly.
  - **Interval** -- repeat every N periods (e.g., every 2 weeks).
  - **Day selection** (weekly only) -- choose specific days of the week (Mon, Tue, Wed, etc.).
  - **End condition** -- Never (repeats indefinitely), After N times, or On a specific date.

The editor displays a human-readable summary of the current rule (e.g., "Every 2 weeks on Monday, Friday") alongside the raw RRULE string. You can edit the raw string directly if you prefer, or use the visual controls.

#### Exception Dates (EXDATE)

If the task has an `exceptionDates` field, a separate **exception date editor** button (✕) appears. Use it to exclude specific dates from the recurrence pattern -- for example, to skip a recurring meeting on a holiday. The editor shows the current exception list and lets you add or remove dates with a date picker.

### Cross-View Drag (Kanban → Calendar)

You can drag a task card from a **Kanban View** and drop it onto the calendar to schedule it. When a kanban card is dropped on a calendar date:

1. The task's `scheduledStart` is set to the drop date.
2. A default 1-hour duration is applied for the `scheduledEnd`.
3. The task appears on the calendar immediately.
4. A toast notification confirms: "Task scheduled."

This cross-view drag works because kanban cards carry `data-iri` and `data-title` attributes that the calendar's external drop handler reads. You can also drag items from the **Explorer sidebar** onto the calendar using the same mechanism.

### Composable Planning: Calendar + Kanban Side by Side

A powerful pattern for task planning is to open a **Calendar View** and a **Kanban View** side by side in the dockview panel layout. This gives you a combined view of your task pipeline:

- The **kanban** shows your backlog organized by status (todo, in-progress, done).
- The **calendar** shows when tasks are scheduled in time.

Drag unscheduled tasks from the kanban "todo" column onto the calendar to assign them to specific dates. Both views update in real time through the `sempkm:command-executed` event -- when you schedule a task on the calendar, the kanban reflects any status changes, and vice versa.

### Scope Synchronization

When you change the scope query on the calendar toolbar (or on a sibling view's toolbar), the calendar automatically re-fetches its events to match the new scope. This means two side-by-side views sharing the same scope stay in sync -- filtering to a specific project in the kanban also filters the calendar to that project's tasks.

## Timeline / Gantt View

Timeline View renders tasks as horizontal bars on a Gantt chart, powered by Frappe Gantt. It is designed for visualizing task schedules with dependencies -- you can see which tasks overlap, which block others, and how the overall timeline flows. Like the calendar, it supports drag-to-reschedule for quick re-planning.

### How Types Qualify for Timeline View

Timeline View uses the same date field detection as Calendar View (see "How Types Qualify for Calendar View" above). If the selected type has at least one date property recognized by the detection heuristics, the timeline renders. Otherwise, it displays: "Select a type with date properties to use Timeline View."

### Opening the Timeline View

Open Timeline View from the **Views Explorer** sidebar, the command palette (`Alt+K` → search "Timeline"), or the view menu. Select a type using the type filter pills to see tasks of that type.

### Zoom Levels

The Gantt chart includes a built-in **view mode selector** that lets you zoom between different time scales:

- **Quarter Day** -- four slots per day, for fine-grained hour-level scheduling.
- **Half Day** -- two slots per day.
- **Day** -- one slot per day (useful for short-term sprints).
- **Week** (default) -- one slot per week, good for multi-week project views.
- **Month** -- one slot per month, for high-level quarterly planning.
- **Year** -- one slot per year, for long-horizon roadmaps.

The chart also includes a **Today** button to scroll the viewport to the current date.

### Task Bars

Each task is rendered as a horizontal bar whose left edge corresponds to the start date and right edge to the end date. The bar height is fixed for readability. Each bar displays the task name as a label.

Hovering over a bar displays a summary tooltip popup, and clicking a bar opens the corresponding object in an editor tab while refreshing the right-hand Details pane (`Relations` and `Lint`) — matching Calendar View interaction.

### Dependencies

If your objects have dependency relationships (e.g., task A must complete before task B can start), the timeline renders **dependency arrows** connecting the dependent task bars. Arrows are drawn as curved lines from the end of the predecessor bar to the start of the successor bar.

Dependencies are extracted from the task data returned by the backend. The timeline logs the total dependency count on initialization for diagnostic visibility.

### Drag to Reschedule

Click and drag a task bar to move it to a new date range. When you release the bar, the new start and end dates are persisted via the same calendar patch endpoint used by Calendar View. A toast notification confirms "Task rescheduled" on success.

> **Note:** Dragging a task does not automatically move its dependents. If you reschedule a predecessor, you may want to check whether downstream tasks still have valid dates.

### Recurring Tasks in Timeline

Recurring tasks appear as separate bars for each virtual instance within the visible date range, just as they do in Calendar View. Each bar is labeled with the task name and positioned according to its computed occurrence date.

## Map View

Map View displays objects with geographic coordinates on an interactive map, powered by Leaflet with MarkerCluster. It is designed for types that include latitude and longitude properties -- for example, places, locations, or geotagged notes.

### How Types Qualify for Map View

SemPKM detects geographic fields using a two-pass heuristic:

1. **Well-known IRI match** (highest priority) -- properties with IRIs from the WGS84 or Schema.org vocabularies are recognized automatically:
   - `wgs84:lat` / `wgs84:long` (W3C Basic Geo)
   - `schema:latitude` / `schema:longitude` (Schema.org)

2. **Local-name heuristic** -- if no well-known IRI match is found, SemPKM checks property local names for terms like `lat`, `latitude`, `long`, `longitude`, or `lng`.

Both a latitude and a longitude field must be detected -- if only one is found, the map view is not available for that type. When no geo fields are found, the view displays a help message explaining which property patterns are supported.

### Opening the Map View

Open Map View from the **Views Explorer** sidebar, the command palette (`Alt+K` → search "Map"), or the view menu. Select a type using the **Type** dropdown to see objects of that type on the map.

The **Basic PKM** model includes `wgs84:lat` and `wgs84:long` coordinates on **Event** (`bpkm:Event`) objects and provides sample seed coordinates on starter events, so selecting **Event** renders real map pins out of the box.

### The Map Interface

The map displays an OpenStreetMap tile layer with standard pan-and-zoom controls:

- **Pan** by clicking and dragging the map surface.
- **Zoom** with the scroll wheel or the +/− buttons in the upper-left corner.
- The map initially fits its bounds to show all markers with a small padding, so you see the full extent of your data without manual zooming.

### Markers and Clusters

Each object with valid latitude and longitude values is placed on the map as a **marker**. When many markers are close together, they are grouped into **clusters** -- colored circles that show a count of how many objects are in that area. Zoom in to break clusters apart into individual markers.

Click a marker to see a **popup** showing the object's title. Clicking the marker also opens the corresponding object in an editor tab for viewing or editing.

Clustering uses **chunked loading** for performance -- markers are added to the cluster layer progressively, so large datasets (hundreds of markers) don't freeze the browser.

### Responsive Resizing

The map automatically adjusts when its containing panel is resized (e.g., when you drag a dockview panel divider). A ResizeObserver watches the map container and calls Leaflet's `invalidateSize()` to ensure tiles and markers are positioned correctly after resize.

## Saved Views

Saved Views let you bookmark a particular view configuration for quick access later.

### Saving a View

From any generic view tab, click the **Save View** button (bookmark-plus icon) in the view toolbar. Enter a name for the saved view in the prompt. The saved view captures the current renderer type, type filter, and scope query.

### Accessing Saved Views

Saved views appear in the Explorer sidebar under the **VIEWS** section. Click a saved view name to reopen it with the exact configuration you saved — the same renderer, type filter, and scope query are restored.

### Managing Saved Views

To remove a saved view, right-click it in the Explorer sidebar or use the remove button. Deleted saved views are removed from the sidebar immediately.

## Multiple View Instances

You can open multiple tabs of the same view type simultaneously — for example, two Table Views with different scopes, or a Table View and a Kanban View of the same type side by side.

### How Tab Deduplication Works

- **Scoped tabs** (views with a saved query scope applied) deduplicate: if you open the same view with the same scope query, SemPKM activates the existing tab instead of creating a new one.
- **Unscoped tabs** always create a fresh instance, even if an identical unscoped tab already exists.

### Tab Labels

Tab labels differentiate between multiple instances of the same view:

- **Scoped tabs** display the query name alongside the view name, so you can tell them apart at a glance.
- **Unscoped duplicate tabs** receive numeric suffixes (e.g., "Table View (2)", "Table View (3)") to distinguish them.

## Saved Queries in Explorer

The **QUERIES** section in the Explorer sidebar lists all saved SPARQL queries — both your personal queries and queries bundled with the Mental Model.

### Opening a Scoped View from a Query

Click any query in the QUERIES section to open a **scoped Table View** filtered by that query's results. This is a quick way to jump from a saved query directly into a browsable view of its matching objects.

### Drag to Spatial Canvas

Drag a query from the Explorer sidebar onto the **Spatial Canvas** to create an embedded view widget. The widget displays the query's results inline on the canvas, where you can position and resize it alongside other canvas elements. See [Chapter 28: Spatial Canvas](28-spatial-canvas.md) for more on canvas interactions.

## Table View

Table View renders your objects as sortable, filterable rows with configurable columns. It is best suited for scanning large collections, comparing properties across objects, and finding specific items.

![Table view with sortable columns showing project data](images/06-table-view.png)

### Sorting

Click any column header to sort the table by that column. Click the same header again to toggle between ascending and descending order. The current sort column and direction are indicated visually in the header.

Each table view has a default sort column defined by the view specification. For example, the **Projects Table** sorts by title by default, while the **Notes Table** sorts by creation date. If you do not click any column header, the default sort is applied automatically.

### Filtering

Use the **filter text box** in the view toolbar to search within the table. Filtering performs a case-insensitive regex match against the first column of the view (typically the title or name). As you type, the table updates to show only matching rows.

For example, in the Notes Table, typing "architecture" in the filter box shows only notes whose title contains "architecture". In the People Table, typing "chen" matches "Alice Chen".

> **Note:** Filtering works against the first column defined in the view specification. For the Projects Table, that is the "title" column. For the People Table, it is the "name" column.

### Pagination

Tables are paginated to keep the interface responsive. The default page size is 25 rows. Navigation controls at the bottom of the table let you move between pages and see the total number of results.

You can adjust the page size using the page size selector if available, with options ranging from 1 to 100 rows per page.

### Column Preferences

Not every column is relevant all the time. SemPKM lets you customize which columns are visible and their display order through the **Column Preferences** panel.

1. Click the gear icon in the view toolbar to open the **Column Visibility** dropdown.
2. Each column is listed with a checkbox. Uncheck a column to hide it; check it to show it.
3. Use the up/down arrow buttons next to each column name to reorder columns.
4. Changes take effect immediately and are saved to your browser's local storage, so your preferences persist across sessions.


Column preferences are saved per type, so your preferences for the Projects Table are independent of your preferences for the People Table.

> **Tip:** If you have hidden columns and want to reset, open the Column Preferences dropdown and re-check all columns.

### Clicking Rows

Each row in a table view is clickable. Click the first column (the object's title or name) to open that object in a new tab in the editor area. This lets you quickly drill into an item from a table scan.

## Card View

Card View presents your objects as visual cards arranged in a responsive grid layout. Each card shows a title, a subtitle, and a content snippet on its front face, with full property details and relationship links available on the back face via a flip animation.

![Card view rendering objects as visual cards in a grid](images/07-cards-view.png)

### When to Use Cards Over Tables

Card View works well when:

- You want a visual overview of a collection rather than a dense table.
- Body content or descriptions are important -- cards show text snippets that tables would truncate.
- You are working with a smaller set of objects (up to a few dozen) where spatial arrangement helps.
- You want to see relationships alongside properties at a glance.

Table View is better when you have many objects (50+) and need to sort, compare, or scan a specific property across all of them.

### Card Anatomy

**Front face (compact layout):**
- **Type chip** -- colored Lucide icon and human-readable object type label.
- **Title** -- the object's primary label (e.g., a Person's name, a Note's title).
- **Snippet** -- a 2-line truncated body or description excerpt.
- **Metadata footer** -- compact pills for **tags**, formatted **modified date**, and total **relation count** (outbound + inbound links).

**Back face** (revealed by clicking or hovering to flip):
- **Properties** -- all literal properties of the object with human-readable labels.
- **Outbound relationships** -- links from this object to others (e.g., a Project's participants).
- **Inbound relationships** -- links from other objects to this one (e.g., notes related to a Project).

Each relationship is a clickable link that opens the related object in a new tab.

### Filtering and Pagination

Card View supports the same filter text box as Table View. Type in the filter to narrow the displayed cards by a case-insensitive match on the first column (typically title or name).

Cards are paginated with a default page size of 12 cards per page. Page navigation controls appear at the bottom of the view.

### Grouping

Card View supports optional **grouping** by any property. When grouping is active, cards are organized under group headers based on the selected property's values. For example, grouping People Cards by "Organization" places all people from "SemPKM Labs" under one header and those from "Knowledge Institute" under another.

If an object has no value for the grouping property, it appears under a "(No value)" group.

## Graph View

Graph View provides an interactive 2D visualization of objects and their relationships, powered by Cytoscape.js. It shows nodes for objects and directed edges for relationships, making it the ideal view for exploring the network structure of your knowledge base.

![Interactive graph visualization with typed and colored nodes](images/08-graph-view.png)

### Node Colors and Labels by Type

Each object type is colored consistently with its Explorer sidebar icon color so you can recognize object types across the workspace, and node labels are positioned cleanly beside nodes with high-contrast text halos:

| Type | Color | Node Shape |
|------|-------|------------|
| Note | Blue (`#4e79a7`) | Rectangle |
| Concept | Orange (`#f28e2b`) | Diamond |
| Project | Green (`#59a14f`) | Rounded Rectangle |
| Person | Teal (`#76b7b2`) | Ellipse |

These colors are defined in each Mental Model's manifest (`icons.graph` / `icons.tree`) and applied consistently across the Explorer and Graph View. If a type does not declare a color, SemPKM auto-assigns one from the Tableau 10 palette based on the type's identifier. On initial load (and after switching layouts), the viewport automatically runs **Fit** so all visible nodes start centered and legible.

### Edge Styles

Edges are drawn as bezier curves with directional arrows pointing from the source to the target. To keep dense graphs clean, edge relationship labels stay hidden at rest and appear cleanly with a readable text halo when you hover an edge, select or hover a connected node, or zoom in during inspection.

Inferred edges are drawn dashed, mirrored federated edges are drawn dotted teal, and **Research** stance edges use distinct styling:

- **Support edges** (`supports`, `supportedBy`, `corroborates`) render as solid emerald-green arrows and highlight supporting Evidence nodes.
- **Refute edges** (`refutes`, `refutedBy`, `contradicts`) render as dashed crimson-red arrows and highlight refuting Evidence nodes.

### Interacting with the Graph

**Panning and zooming:**
- Click and drag on empty space to pan.
- Scroll the mouse wheel to zoom in and out. Zoom is capped between 0.1x and 5x.
- Click **Fit** in the toolbar at any time to re-center all visible nodes.

**Selecting nodes:**
- Click a node to select it. The selected node gets a thicker border highlight (blue in light theme, teal in dark theme) and highlights labels on its connected edges.
- Selecting a node also loads its relations and lint status in the right panel.

**Node popovers:**
- Hover over a node for 250 milliseconds to see a rich popover showing:
  - The node's label and type pill.
  - A two-column aligned property table (left-aligned property names, aligned values, subtle row separators and zebra striping) with literal values truncated at 120 characters.
  - An **Open** button that opens the object in a new editor tab.
- The popover stays visible while your mouse is over it, and disappears when you move away.

**Edge popovers:**
- Hover over an edge to reveal its label on the canvas and view a tooltip showing the relationship label and full predicate IRI.

**Expanding nodes:**
- Double-click any node to **expand** it -- this fetches all of the node's neighbors (both outbound and inbound relationships) from the triplestore and adds them to the graph. New nodes appear near the expanded node with an animated layout.
- Expansion is additive: nodes and edges already present in the graph are not duplicated.

> **Tip:** Start with a focused view like the "Projects Graph", then double-click a project node to see its participants and notes. Double-click a participant to see their other projects. This progressive exploration is one of the most powerful ways to discover connections in your knowledge base.

### Layout Algorithms

The graph toolbar includes a **layout selector** with built-in layout algorithms:

- **Force-Directed** (`fcose`) -- the default for general graphs. Positions nodes by simulating physical forces, where connected nodes attract and unconnected nodes repel.
- **Hierarchical** (`dagre`) -- arranges nodes in a top-to-bottom tree structure based on edge direction.
- **Radial** (`concentric`) -- arranges nodes in concentric circles based on connectivity.
- **Isometric 2.5D** (`isometric`) -- applies an oblique 2.5D perspective over the force-directed layout.
- **Claims / Evidence Hierarchy** (`argument`) -- automatically activates when **Research** model objects (`Paper`, `Claim`, `Evidence`) are in view (and can be selected manually from the layout dropdown). Arranges nodes top-to-bottom as `Research Question -> Argument -> Paper -> Claim -> Support / Refute Evidence`, grouping supporting evidence on the left, mixed evidence in the center, and refuting evidence on the right with a corner legend.

Select a layout from the dropdown and the graph animates smoothly to the new arrangement and fits all nodes into view.

Mental Models can also contribute custom layout configurations, which appear alongside the built-in options.

### Filtering the Graph

Use the filter text box in the graph toolbar to filter nodes by label. Nodes whose labels do not match the filter text are faded to near-invisibility (8% opacity) and become non-interactive. Edges connected to filtered-out nodes are also faded. Clear the filter to restore all elements.

### Theme Support

Graph View adapts to light and dark themes automatically. When you switch themes, the graph updates its color scheme -- node borders, edge colors, label colors, and backgrounds all adjust without losing your current graph state or layout positions.

## 3D Graph View

![3D Graph View in dark mode](images/28-graph-3d-dark.png)

3D Graph View renders your knowledge graph as an interactive WebGL 3D force-directed network powered by `3d-force-graph` and Three.js. It shares the same server-side CONSTRUCT query, type color resolution, label precedence, and inferred/mirrored edge semantics as the 2D Graph View, while letting you orbit and inspect dense graphs in three dimensions.

The 3D renderer bundle (`vendor-graph-3d`) is self-hosted and loaded lazily on demand when you first open a 3D Graph View, so workspace startup stays fast and works offline under strict Content-Security-Policy rules.

### Opening the 3D Graph View

Open **3D Graph View** from the **VIEWS** section in the Explorer sidebar. Like other generic views, you can narrow results using the **Type** dropdown, scope by a saved SPARQL query, save the configuration with **Save View**, or drag **3D Graph View** from the Explorer onto a **Spatial Canvas** to embed it.

### Controls and Interaction

- **Orbit:** Left-click and drag to rotate the camera around the graph.
- **Pan:** Right-click and drag on empty space to pan.
- **Zoom:** Scroll the mouse wheel to zoom in and out.
- **Inspect a node:** Click a node to load its relations, lint status, and comments in the right Details pane. Hover over any node to display its label and type tooltip.
- **Expand neighbors:** Right-click a node to fetch and merge its connected neighbors from the triplestore into the 3D scene.
- **Layout physics:** Switch between **Force-Directed 3D** (`d3-force-3d`) and the tighter **ngraph 3D** force tuning from the **Layout** selector in the graph toolbar.
- **Fit to view:** Click **Fit** to smoothly animate the camera so all visible nodes fit inside the viewport.
- **Filter:** Type in the toolbar filter box to show only nodes whose labels match your query and edges connecting matching nodes.
- **Theme sync:** Switching between light and dark mode automatically updates the 3D canvas background, link colors, and floating sprite labels.

## Zettel Tree View (Trains of Thought)

![Zettel Tree View showing Folgezettel trains of thought](images/30-zettel-tree.png)

Zettel Tree View displays Zettelkasten permanent notes (`zk:PermanentNote` or any type declaring `zk:sequenceId`) as a branching Folgezettel tree ordered by Luhmann-style sequence IDs (`4 → 4.1 → 4.1b → 4.1b1 → 4.1b1a1`). The **Zettelkasten+** model ships a default **Trains of Thought** tree view (`zk:view-trains-of-thought`).

### Layout and Section Scoping

- **Pure-CSS branching tree:** On desktop viewports (`>= 768px`), children hang below parents with orthogonal elbow connectors. Below `768px`, the same tree automatically switches to an indented outline layout without horizontal overflow.
- **Section selector:** Scope the forest to a single integer prefix (`Section 4`), view all sections (collapsed by default at depth 2), or scope to a curated **Structure Note** via its `zk:includes` list.
- **Orphans & `followsFrom` fallback:** Notes whose derived parent ID has no object appear under a synthetic **Unattached** root in their section with a **no parent** badge. Notes without a `sequenceId` fall back to `zk:followsFrom` links (with cycle detection so loops never drop notes).
- **Density & branch controls:** Toggle **Excerpt** to preview the first 100 characters of each note body, or use **Expand** / **Collapse** to adjust tree depth.

### Selection, Train Mode & Detail Pane

- **Chain highlighting:** Clicking a card selects it, appends `?selected=<uri>` to the URL for reload persistence, highlights the selected note, its ancestors, and its descendants (`.on-chain`), and dims unrelated branches.
- **Detail Pane:** Selecting a note opens a right-hand detail pane containing the embedded note preview, **Chain** (nearest ancestor first, with a `previous` badge), **See** (outgoing `zk:*` links grouped by predicate), **Linked from** (backlinks grouped by predicate), plus **Zoom**, **Train**, **Open**, and **Close** actions.
- **Train focus mode:** Click **Train** (or press `T`) to re-root the canvas on the selected note and its fully expanded descendants, collapsing ancestors into a clickable breadcrumb row (`4 › 4.1 › 4.1b`).
- **Keyboard navigation:** With focus in the tree, use `↑` (parent), `↓` (first child), `←` / `→` (previous/next sibling), `Enter` (open note as a workspace tab), `T` (toggle Train mode), and `Esc` (clear selection and close the detail pane).

### Structural Editing & Chain Validation

- **Reparent by drag:** Drag any tree card onto another sequenced card to move it (and its entire subtree) to become the last child of the target. SemPKM re-numbers the dragged subtree's `zk:sequenceId` values (`4.1b2*` → `4.1a1*`) in a single atomic `POST /api/commands` batch of `object.patch` commands, updates `zk:followsFrom` on the moved root while leaving descendants' `followsFrom` untouched, and lets you undo the move via the **Undo** button in the tree toolbar or toast notification.
- **Quick-create (`+ child` / `+ sibling`):** Hovering or focusing any card reveals **+ child** and **+ sibling** buttons. Clicking either opens the `PermanentNote` create form pre-filled with the next free `zk:sequenceId` (for example, on `4.1b` with children `4.1b1` and `4.1b2`, `+ child` pre-fills `4.1b3` and `+ sibling` pre-fills `4.1c`) and `zk:followsFrom` set to the parent note.
- **Chain/ID disagreement lint warning:** A SHACL-AF warning rule (`zk:ChainSequenceMismatchValidationShape`) flags any `PermanentNote` whose `zk:followsFrom` points at a note that is not the parent derived from its `zk:sequenceId`.

## View Specifications

Each view you see in SemPKM is backed by a **view specification** stored as part of a Mental Model. A view specification defines:

- **Target class** -- what type of object the view displays (e.g., `bpkm:Project`).
- **Renderer type** -- how to render the data: `table`, `card`, `graph`, `graph-3d`, `tree`, or Mental Model custom renderers (`quadrant`, `bmc`, `okr`, `decision-matrix`).
- **SPARQL query** -- the query used to fetch data. Table and card views use SELECT queries; graph views use CONSTRUCT queries.
- **Columns** -- for table views, the ordered list of SPARQL variables to display as columns.
- **Sort default** -- for table views, which column to sort by initially.
- **Card title/subtitle** -- for card views, which properties map to the card's title and subtitle.

You do not need to write view specifications yourself -- they come pre-packaged with Mental Models. The Basic PKM model includes 12 view specifications: a table, card, and graph view for each of its four types (Note, Concept, Project, Person). Specialized models also provide dedicated custom renderers such as the interactive 9-block **Business Model Canvas**:

![Business Model Canvas view](images/32-business-planning-bmc.png)

For a deeper look at what Mental Models contain and how they shape your experience, see [Understanding Mental Models](09-understanding-mental-models.md).

> **Looking for freeform exploration?** The views described in this chapter show pre-defined collections of objects. If you want to build a custom visual map by hand -- dragging objects onto a canvas, expanding neighborhoods, and saving named sessions -- see [Chapter 28: Spatial Canvas](28-spatial-canvas.md).

## Holons, Lenses, and the Object-Tab View Picker

SemPKM supports **Holon-style scoping** so any container object (such as a Project, Initiative, or Note collection) can act both as an inspectable object and as a temporary **workspace lens**.

### Stackable Workspace Lenses

When an object either belongs to a type marked `sempkm:focusable true` in its Mental Model or already has incoming `dcterms:isPartOf` children, its object tab toolbar displays a **Focus** button (`aperture` icon):

1. Click **Focus** to push that object onto your persisted **Workspace Lens** stack (`UserSetting`: `workspace.lens_stack`).
2. A compact breadcrumb bar (`Home › Parent › Active Focus`) appears above the editor tabs. Click any ancestor crumb to jump back up the stack, click **Exit lens**, or press **Escape** (when no modal, sheet, or text editor has focus) to pop the top lens.
3. While a lens `<iri>` is active:
   - The **Explorer** (By Type, Hierarchy, By Tag, and custom explorer configurations) filters counts and objects to the transitive `dcterms:isPartOf*` closure under the active lens.
   - **Command-palette Search (`Alt+K`)** scopes full-text results to `&lens=<iri>` unless you toggle **Search everywhere ON** in the palette.
   - **New Object forms** automatically pre-fill `dcterms:isPartOf` with the active lens IRI when the target type accepts it.
   - Open object tabs whose IRI falls outside the active lens closure display an **Outside lens** badge pill so cross-context tabs stay visible without ambiguity.

### Parameterized Views & Object-Tab View Picker

Saved queries and `ViewSpec` definitions can declare named parameters via `sempkm:parameter` (such as `"focus"` or `"lens"`) and reference `?focus` / `?lens` inside their SPARQL text. All view renderers and data endpoints forward `?focus=<iri>` and `?lens=<iri>` query parameters (validated with `safe_iri()`) and preserve them across sorting and pagination.

Every object tab toolbar also includes a **View Picker** dropdown beside the **Edit** toggle:

- **Markdown / Properties** (default) shows the object's reading/editing surface and SHACL properties.
- Any compatible parameterized `ViewSpec` (whose `targetClass` matches the object's type or is untyped and declares `focus`) renders inline inside a sibling lens container via `?focus=<object-iri>`, leaving your open Markdown editor state untouched when you switch back.

---

**Previous:** [Chapter 6: Edges and Relationships](06-edges-and-relationships.md) | **Next:** [Chapter 8: Keyboard Shortcuts and Command Palette](08-keyboard-shortcuts.md)
