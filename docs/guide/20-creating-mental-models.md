# Chapter 20: Creating Mental Models

This chapter walks you through creating your own Mental Model from scratch. By the end, you will understand the bundle format, know how to write an ontology, SHACL shapes, view specs, and seed data, and be able to test and package your model for installation.

We will use the built-in "Basic PKM" model as a running example throughout, pointing to its actual files so you can study a working reference alongside this guide.

## The Bundle Format

A Mental Model is a directory with a fixed structure. At the top level sits a `manifest.yaml` file, and below it are subdirectories for each artifact type:

```
my-research/
  manifest.yaml
  README.md
  ontology/
    my-research.jsonld
  shapes/
    my-research.jsonld
  views/
    my-research.jsonld
  seed/
    my-research.jsonld
  migrations/
    2.0.0.yaml
```

Each subdirectory contains a single JSON-LD file (named after the model ID by convention). The manifest tells SemPKM where to find each file and provides metadata about the model. The `README.md` is the model's human-readable documentation -- SemPKM renders it in the admin portal (see [Documentation](#documentation) below).

> **Note:** All JSON-LD files must use inline `@context` mappings. Remote `@context` URLs (like `https://schema.org/`) are rejected because the Docker containers may not have internet access. Define all prefixes directly in each file.

### Required Artifacts

| Directory    | File              | Purpose                                      | Required |
|-------------|-------------------|----------------------------------------------|----------|
| (root)      | `manifest.yaml`   | Model metadata, prefixes, entrypoints, icons | Yes      |
| `ontology/` | `{modelId}.jsonld` | OWL classes and properties                   | Yes      |
| `shapes/`   | `{modelId}.jsonld` | SHACL shapes for forms and validation        | Yes      |
| `views/`    | `{modelId}.jsonld` | View specifications (table, card, graph)     | Yes      |
| `seed/`     | `{modelId}.jsonld` | Starter objects loaded on first install      | No       |
| (root)      | `README.md`       | Markdown documentation rendered in the admin portal | Recommended |
| `migrations/` | `{version}.yaml` | Data migrations run when users upgrade to that version | No |

## The Manifest

The manifest is the entry point for your model. SemPKM reads it first, validates it against a strict schema, and uses it to locate all other files.

Here is the complete manifest from the Basic PKM model:

```yaml
modelId: basic-pkm
version: "1.0.0"
name: "Basic PKM"
description: "Personal knowledge management with Projects, People, Notes, and Concepts."
namespace: "urn:sempkm:model:basic-pkm:"
prefixes:
  bpkm: "urn:sempkm:model:basic-pkm:"
entrypoints:
  ontology: "ontology/basic-pkm.jsonld"
  shapes: "shapes/basic-pkm.jsonld"
  views: "views/basic-pkm.jsonld"
  seed: "seed/basic-pkm.jsonld"
  docs: "README.md"
icons:
  - type: "bpkm:Note"
    icon: "file-text"
    color: "#4e79a7"
    tree:
      icon: "file-text"
      color: "#4e79a7"
      size: 16
    tab:
      icon: "file-text"
      color: "#4e79a7"
      size: 14
    graph:
      icon: "file-text"
      color: "#4e79a7"
  - type: "bpkm:Concept"
    icon: "lightbulb"
    color: "#f28e2b"
    tree:
      icon: "lightbulb"
      color: "#f28e2b"
      size: 16
    tab:
      icon: "lightbulb"
      color: "#f28e2b"
      size: 14
    graph:
      icon: "lightbulb"
      color: "#f28e2b"
```

### Required Fields

| Field         | Type              | Rules                                                     |
|--------------|-------------------|-----------------------------------------------------------|
| `modelId`    | string            | Lowercase letters, digits, hyphens. 2--64 characters. Pattern: `^[a-z][a-z0-9-]*$` |
| `version`    | string            | Semantic versioning: `MAJOR.MINOR.PATCH` (e.g., `"1.0.0"`) |
| `name`       | string            | Human-readable display name. 1--200 characters.            |
| `description`| string            | Optional. Up to 2000 characters.                           |
| `namespace`  | string            | Must follow the pattern `urn:sempkm:model:{modelId}:` exactly. |
| `prefixes`   | map[string,string] | Prefix-to-namespace mappings. At minimum, include your model prefix. |
| `entrypoints`| object            | Paths to artifact files, relative to the model root directory. |

### Entrypoints

The `entrypoints` section maps artifact types to file paths. If you omit entrypoints, SemPKM uses defaults based on the `{modelId}` placeholder:

| Entrypoint  | Default Value                   | Required |
|-------------|--------------------------------|----------|
| `ontology`  | `ontology/{modelId}.jsonld`    | Yes      |
| `shapes`    | `shapes/{modelId}.jsonld`      | Yes      |
| `views`     | `views/{modelId}.jsonld`       | Yes      |
| `seed`      | `seed/{modelId}.jsonld`        | No       |
| `rules`     | *(none)*                       | No       |
| `dashboards`| *(none)*                       | No       |
| `workflows` | *(none)*                       | No       |
| `docs`      | *(none; `README.md` is picked up by convention)* | No |
| `migrations`| *(none)*                       | No       |

The `{modelId}` placeholder is resolved automatically from the manifest. You can also specify explicit paths if you prefer a different naming convention.

`rules` points at a SHACL-AF Turtle file (inference rules and validation constraints). `dashboards` and `workflows` are JSON files that v2 manifests use to ship dashboards and guided workflows (see [Chapter 29](29-dashboards-and-workflows.md)). `docs` is described in the next section, and `migrations` under [Evolving a Model](#evolving-a-model).

### Documentation

Every model should ship human-readable documentation: what the types mean, how they relate, which views and rules the model provides, and recommended workflows. Put it in a Markdown file inside the archive and, optionally, declare it in the manifest:

```yaml
entrypoints:
  docs: "README.md"
```

How SemPKM resolves the file:

1. If `entrypoints.docs` is declared, that file is used. It **must exist** -- install and refresh fail with an `Archive loading error` if it is missing, so a broken declaration is caught before anything is written to the triplestore.
2. If `entrypoints.docs` is not declared but a `README.md` sits at the archive root, it is used automatically.
3. If neither exists, the model installs with a `missing-docs` warning and the Documentation tab shows an empty state.

Rules for the file:

- It must be a relative path inside the archive with a `.md` extension. Absolute paths and `..` segments are rejected at manifest validation.
- It may be at most 1 MB.
- It is rendered client-side with the same Markdown pipeline as the user guide (marked + DOMPurify), so headings, tables, fenced code blocks, and links all work. Raw HTML is sanitized.
- Blockquotes that open with a bold label render as colored callouts: `> **Warning:**` (also Important, Caution, Danger) is red with an exclamation icon, `> **Tip:**` is green with a lightbulb, and `> **Note:**` or any other bold label is blue with an info icon.
- Relative links to other files in the archive are not resolved -- link to the user guide or external URLs instead.

Where it appears:

- **Admin > Models > *model* > Documentation** tab, rendered as HTML.
- `GET /api/models/{modelId}/docs` returns the raw Markdown (`text/markdown`) for scripts and other clients.

Because the file lives inside the archive, it is versioned with the model: a marketplace update or a **Refresh** picks up the new text immediately. The bundled models each ship a `README.md` -- `models/basic-pkm/README.md` is a good template, covering types with field tables, relationships, views and saved queries, rules, seed data, and recommended dashboards.

> **Contributing a bundled model?** The READMEs of the models that ship with SemPKM are also mirrored into this guide's **Mental Model Reference** section. The mirrors are generated: run `python3 scripts/sync-model-docs.py` after editing a bundled README, and list the new `model-{modelId}.md` page in the three chapter lists (`docs/guide/index.html`, `docs/guide/README.md`, and `GUIDE_SECTIONS` in the shell router). The pre-commit hook and the test suite both reject stale mirrors.

### Icons

The `icons` array assigns Lucide icon names and colors to each type your model defines. Each entry supports per-context overrides for the **Explorer tree**, **editor tabs**, and **graph nodes**:

```yaml
icons:
  - type: "bpkm:Project"        # Type IRI (compact form using model prefixes)
    icon: "folder-kanban"         # Default Lucide icon name
    color: "#59a14f"              # Default color (hex)
    tree:                         # Override for Explorer tree
      icon: "folder-kanban"
      color: "#59a14f"
      size: 16                    # Icon size in pixels
    tab:                          # Override for editor tabs
      icon: "folder-kanban"
      color: "#59a14f"
      size: 14
    graph:                        # Override for graph nodes
      icon: "folder-kanban"
      color: "#59a14f"
```

The `type` field uses compact IRI notation (e.g., `bpkm:Project`), which is expanded against the `prefixes` defined in your manifest.

> **Tip:** Browse the Lucide icon library at [lucide.dev](https://lucide.dev) to find icon names. Use distinct colors per type so they are easy to distinguish in the Explorer tree and graph views.

### Settings

Models can contribute custom settings that appear in the **Settings** tab. Each setting definition includes a key, label, input type, and default value:

```yaml
settings:
  - key: "defaultNoteType"
    label: "Default Note Type"
    description: "The note type pre-selected when creating a new Note"
    input_type: "select"
    options: ["observation", "idea", "reference", "meeting-note", "journal"]
    default: "observation"
  - key: "enableAutoTags"
    label: "Auto-tagging"
    input_type: "toggle"
    default: "false"
```

Supported input types: `text`, `select`, `toggle`, `color`.

### Entailment Defaults

Models can declare default OWL 2 RL / SHACL-AF inference toggles in `manifest.yaml` under `entailment_defaults`:

```yaml
entailment_defaults:
  owl_inverseOf: true
  rdfs_subClassOf: false
  rdfs_subPropertyOf: false
  owl_TransitiveProperty: false
  rdfs_domain_range: false
  shacl_rules: true
```

Values must be booleans (`true` or `false`). Unknown keys emit a warning during manifest parsing without blocking installation so forward-compatible manifests continue to load cleanly.

### Derived Properties

A model can have the server keep one property up to date from others. This is useful when
your class is a kind of another model's class and that model reads a different status:

```yaml
derived_properties:
  - target_class: "my:Errand"
    property: "bpkm:taskStatus"
    rules:                          # the first rule whose conditions all hold wins
      - when: {"my:finished": "true"}
        value: "done"
    default: "todo"
```

The value is updated in the same transaction as every change, so it is never out of date and
direct edits to it have no lasting effect. Values are text. Inference rules, by
contrast, run in the background a few seconds after a change. Declare every prefix you use under `prefixes`, and set
the value in your seed data and migrations too.

### Object Pages

`entrypoints.object_dashboards` names a JSON file with the pages shown when an object of a
type is opened. Lists on a page can be limited with `match`, for example
`{"in": ["<property>"]}`, `{"out": [...]}` or `{"linked": true}` for anything linked in either
direction. The format is described at the top of `backend/app/dashboard/object_pages.py`.

## Defining an Ontology

The ontology file declares the types (classes) and properties that your model introduces. It is written as JSON-LD using OWL vocabulary.

### File Structure

```json
{
  "@context": {
    "owl": "http://www.w3.org/2002/07/owl#",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
    "schema": "https://schema.org/",
    "dcterms": "http://purl.org/dc/terms/",
    "foaf": "http://xmlns.com/foaf/0.1/",
    "skos": "http://www.w3.org/2004/02/skos/core#",
    "bpkm": "urn:sempkm:model:basic-pkm:"
  },
  "@graph": [
    ...
  ]
}
```

The `@context` block maps short prefixes to full namespace URIs. The `@graph` array contains all your type and property declarations.

### Declaring Types

Each type is an `owl:Class` with a label and description:

```json
{
  "@id": "bpkm:Project",
  "@type": "owl:Class",
  "rdfs:label": "Project",
  "rdfs:comment": "A project or initiative being tracked"
}
```

The `@id` uses your model's namespace prefix. The `rdfs:label` is what users see in the type picker and Explorer tree.

### Declaring Properties

Properties come in two kinds:

**Datatype properties** hold literal values (strings, dates, numbers):

```json
{
  "@id": "bpkm:status",
  "@type": "owl:DatatypeProperty",
  "rdfs:label": "Status",
  "rdfs:comment": "Status of a project (active, completed, on-hold, cancelled)",
  "rdfs:domain": { "@id": "bpkm:Project" },
  "rdfs:range": { "@id": "xsd:string" }
}
```

**Object properties** link to other objects:

```json
{
  "@id": "bpkm:hasParticipant",
  "@type": "owl:ObjectProperty",
  "rdfs:label": "Has Participant",
  "rdfs:comment": "People involved in a project",
  "rdfs:domain": { "@id": "bpkm:Project" },
  "rdfs:range": { "@id": "bpkm:Person" }
}
```

### Using Standard Vocabularies

A key best practice is to reuse well-known vocabularies instead of inventing your own properties for common concepts. The Basic PKM model demonstrates this:

| Vocabulary   | Prefix     | Used For                                |
|-------------|-----------|------------------------------------------|
| Dublin Core  | `dcterms:` | `title`, `description`, `created`, `modified`, `source` |
| FOAF         | `foaf:`    | `name`, `mbox` (email), `phone`          |
| Schema.org   | `schema:`  | `jobTitle`, `worksFor`, `startDate`, `endDate`, `url` |
| SKOS         | `skos:`    | `prefLabel`, `altLabel`, `definition`, `broader`, `narrower`, `related` |

By using `dcterms:title` instead of `bpkm:title`, your data becomes interoperable with any system that understands Dublin Core -- which is virtually every knowledge management tool on the web.

> **Tip:** Only create model-specific properties when no standard vocabulary covers your concept. For example, `bpkm:status` and `bpkm:noteType` are model-specific because there is no widely adopted standard property for project status dropdowns.

### Inverse Properties

You can declare inverse relationships using `owl:inverseOf`. This tells SemPKM that two properties are mirror images of each other:

```json
{
  "@id": "bpkm:participatesIn",
  "@type": "owl:ObjectProperty",
  "rdfs:label": "Participates In",
  "rdfs:domain": { "@id": "bpkm:Person" },
  "rdfs:range": { "@id": "bpkm:Project" },
  "owl:inverseOf": { "@id": "bpkm:hasParticipant" }
}
```

When a Person participates in a Project, the inverse relationship (Project has participant) is understood automatically.

### Building on Another Model

Make your class a kind of another model's class with `rdfs:subClassOf`, and name the gist
class as well so that it still has a parent when the other model is not installed:

```json
"rdfs:subClassOf": [{ "@id": "bpkm:Task" }, { "@id": "gist:Task" }]
```

Link pickers, views, wikilinks and validation then accept your class wherever the parent is
expected. The explorer still lists your objects only under your own type.

- Use the parent's properties instead of your own copies. Your shape may narrow the parent's
  allowed values, but not add to them.
- When you need people, notes or topics from any model, use the gist class (such as
  `gist:Person`) in `sh:class` or in a view query.

## Writing SHACL Shapes

SHACL shapes are the heart of automatic form generation in SemPKM. Each shape describes the expected structure of a type -- which properties it should have, their data types, cardinality, display order, and grouping. SemPKM reads these shapes and generates form fields, validation rules, and editor layouts from them.

### Node Shapes

A node shape targets an OWL class and lists its property constraints:

```json
{
  "@id": "bpkm:ProjectShape",
  "@type": "sh:NodeShape",
  "sh:targetClass": { "@id": "bpkm:Project" },
  "rdfs:label": "Project Shape",
  "sh:property": [
    ...
  ]
}
```

The `sh:targetClass` connects this shape to the corresponding OWL class. All objects of that type will be validated against this shape and rendered using its property list.

### Property Constraints

Each entry in the `sh:property` array describes one form field. Here is a complete example with all commonly used attributes:

```json
{
  "sh:path": { "@id": "bpkm:status" },
  "sh:name": "Status",
  "sh:datatype": { "@id": "xsd:string" },
  "sh:in": { "@list": ["active", "completed", "on-hold", "cancelled"] },
  "sh:defaultValue": "active",
  "sh:minCount": 0,
  "sh:maxCount": 1,
  "sh:order": 3,
  "sh:group": { "@id": "bpkm:ProjectBasicInfoGroup" }
}
```

### Shape Attribute Reference

| Attribute        | Purpose                                      | Example                                            |
|-----------------|----------------------------------------------|----------------------------------------------------|
| `sh:path`       | The RDF property this constraint applies to  | `{ "@id": "dcterms:title" }`                       |
| `sh:name`       | Display label shown in the form              | `"Title"`                                           |
| `sh:datatype`   | Expected data type for literal values        | `{ "@id": "xsd:string" }`, `{ "@id": "xsd:date" }` |
| `sh:class`      | Expected type for object references          | `{ "@id": "bpkm:Person" }`                         |
| `sh:nodeKind`   | Expected RDF node kind (`sh:IRI`, `sh:Literal`) | `{ "@id": "sh:IRI" }`                           |
| `sh:minCount`   | Minimum number of values (1 = required)      | `1`                                                 |
| `sh:maxCount`   | Maximum number of values (1 = single-value)  | `1`                                                 |
| `sh:order`      | Display order within the form (lower = first)| `1`, `2`, `3`                                       |
| `sh:group`      | Property group for visual grouping in form   | `{ "@id": "bpkm:ProjectBasicInfoGroup" }`           |
| `sh:in`         | Allowed values list (renders as dropdown)    | `{ "@list": ["low", "medium", "high"] }`            |
| `sh:defaultValue`| Pre-filled value for new objects             | `"active"`                                          |
| `sempkm:bodyTemplate` | Starter Markdown body template on NodeShape or body PropertyShape (supports `{{date}}`, `{{datetime}}`, `{{title}}`, `{{type}}`) | `"## Summary\\n\\nDate: {{date}}\\n"` |

#### Starter Markdown Body Templates (`sempkm:bodyTemplate`)

Shapes can supply a starter Markdown body for newly created objects via `sempkm:bodyTemplate` (placed either directly on the `sh:NodeShape` or on its body `sh:PropertyShape`), with `sh:defaultValue` on the body `sh:PropertyShape` serving as a fallback. Precedence order is: per-user custom template override > `sh:NodeShape` `sempkm:bodyTemplate` > body `sh:PropertyShape` `sempkm:bodyTemplate` > body `sh:PropertyShape` `sh:defaultValue`. Safe placeholders `{{date}}`, `{{datetime}}`, `{{iso_datetime}}`, `{{title}}`, and `{{type}}` are expanded automatically on form load (`GET /browser/objects/new`) and when creating objects (`POST /browser/objects`) without an explicit body.

### Supported Data Types

| XSD Type         | Form Widget     | Notes                        |
|-----------------|----------------|-------------------------------|
| `xsd:string`    | Text input      | Single-line text field        |
| `xsd:date`      | Date picker     | ISO 8601 date (YYYY-MM-DD)   |
| `xsd:dateTime`  | DateTime picker | ISO 8601 datetime             |
| `xsd:integer`   | Number input    | Whole numbers                 |
| `xsd:decimal`   | Number input    | Decimal numbers               |
| `xsd:boolean`   | Checkbox        | True/false toggle             |
| `xsd:anyURI`    | URL input       | Rendered as clickable link    |

#### How SHACL Write Typing Works

When objects or edges are written through the Command API (`POST /api/commands` or `POST /api/commands/bulk`), the command dispatcher queries `ShapesService` for the target class's `PropertyShape` definitions and coerces incoming JSON/string values to the declared RDF terms before materializing triples:

- **`sh:class` or `sh:nodeKind sh:IRI`**: Coerced to an RDF IRI (`URIRef`), even for non-`http(s):` / `urn:` schemes.
- **`xsd:boolean`**: Accepts booleans as well as `"true"`, `"false"`, `"1"`, and `"0"` (case-insensitive) and stores an `xsd:boolean` literal.
- **`xsd:integer`** (and integer subtypes `xsd:int`, `xsd:long`, `xsd:nonNegativeInteger`, `xsd:positiveInteger`): Parses integers/numeric strings into typed integer literals (rejecting booleans).
- **`xsd:decimal`**: Emits an exact `xsd:decimal` literal (never `xsd:double`).
- **`xsd:double` / `xsd:float`**: Emits typed floating-point literals.
- **`xsd:date` / `xsd:dateTime`**: Validates ISO 8601 strings and emits typed date/datetime literals (normalizing 16-character HTML `datetime-local` values like `2026-11-30T10:30` with `:00` seconds).
- **`xsd:anyURI`**: Stored as a typed `xsd:anyURI` literal (not a `URIRef`, matching SHACL `sh:datatype xsd:anyURI` validation).
- **`xsd:string`** (and `rdf:langString`, `xsd:normalizedString`, `xsd:token`): Always stored as a string literal — URL-like text such as `"https://example.org"` is **not** converted into an IRI.
- **Untyped / custom properties** (including `sh:in` lists without `sh:datatype`): Preserve fallback value sniffing (`http(s)://`/`urn:` IRIs, ISO date/datetime strings, or plain literals).

### Dropdown Fields with sh:in

When you provide an `sh:in` list, SemPKM renders the field as a dropdown select instead of a free-text input:

```json
{
  "sh:path": { "@id": "bpkm:priority" },
  "sh:name": "Priority",
  "sh:datatype": { "@id": "xsd:string" },
  "sh:in": { "@list": ["low", "medium", "high", "critical"] },
  "sh:defaultValue": "medium",
  "sh:maxCount": 1,
  "sh:order": 4,
  "sh:group": { "@id": "bpkm:ProjectBasicInfoGroup" }
}
```

This produces a dropdown with four options, defaulting to "medium" for new Projects.

### Object References with sh:class

To create a field that links to another object, use `sh:class` instead of `sh:datatype`:

```json
{
  "sh:path": { "@id": "bpkm:hasParticipant" },
  "sh:name": "Participants",
  "sh:class": { "@id": "bpkm:Person" },
  "sh:order": 8,
  "sh:group": { "@id": "bpkm:ProjectRelationshipsGroup" }
}
```

Notice there is no `sh:maxCount` here -- omitting it means the field accepts multiple values (a Project can have many participants). SemPKM renders this as a multi-select reference picker filtered to objects of type `bpkm:Person`.

For single-value references, add `sh:maxCount: 1`:

```json
{
  "sh:path": { "@id": "bpkm:relatedProject" },
  "sh:name": "Related Project",
  "sh:class": { "@id": "bpkm:Project" },
  "sh:maxCount": 1,
  "sh:order": 5,
  "sh:group": { "@id": "bpkm:NoteRelationshipsGroup" }
}
```

### Cardinality Rules

| `sh:minCount` | `sh:maxCount` | Meaning                                | Form Behavior               |
|--------------|--------------|----------------------------------------|-----------------------------|
| 0 (or omit)  | 1            | Optional, single value                 | Optional field              |
| 1            | 1            | Required, single value                 | Required field with marker  |
| 0 (or omit)  | (omit)       | Optional, multiple values              | Multi-value field           |
| 1            | (omit)       | At least one required, multiple values | Required multi-value field  |

### Property Groups

Groups organize form fields into collapsible sections. Define groups as separate nodes in your shapes file:

```json
{
  "@id": "bpkm:ProjectBasicInfoGroup",
  "@type": "sh:PropertyGroup",
  "rdfs:label": "Basic Info",
  "sh:order": 1
},
{
  "@id": "bpkm:ProjectDatesGroup",
  "@type": "sh:PropertyGroup",
  "rdfs:label": "Dates",
  "sh:order": 2
},
{
  "@id": "bpkm:ProjectRelationshipsGroup",
  "@type": "sh:PropertyGroup",
  "rdfs:label": "Relationships",
  "sh:order": 3
}
```

The `sh:order` on groups controls the top-level section order. Within each group, individual property `sh:order` values control field order.

> **Tip:** Use a consistent naming convention for group IDs: `{ModelPrefix}:{TypeName}{GroupName}Group`. For example, `bpkm:ProjectDatesGroup`, `bpkm:PersonContactGroup`.

## Defining Views

Views tell SemPKM how to display collections of objects. Each view is a combination of a SPARQL query (that fetches the data) and a renderer type (that controls the visual layout).

### View Spec Structure

Each view is a node of type `sempkm:ViewSpec`:

```json
{
  "@id": "bpkm:view-project-table",
  "@type": "sempkm:ViewSpec",
  "rdfs:label": "Projects Table",
  "sempkm:targetClass": { "@id": "bpkm:Project" },
  "sempkm:rendererType": "table",
  "sempkm:sparqlQuery": "SELECT ?s ?title ?status ?priority ?startDate WHERE { ... }",
  "sempkm:columns": "title,status,priority,startDate",
  "sempkm:sortDefault": "title"
}
```

### View Attributes

| Attribute              | Purpose                                        | Required |
|-----------------------|------------------------------------------------|----------|
| `rdfs:label`          | Display name shown in the Views menu           | Yes      |
| `sempkm:targetClass`  | The type this view applies to                  | Yes      |
| `sempkm:rendererType` | Renderer: `table`, `card`, or `graph`          | Yes      |
| `sempkm:sparqlQuery`  | SPARQL query that fetches view data            | Yes      |
| `sempkm:columns`      | Comma-separated column list (table renderer)   | Table only |
| `sempkm:sortDefault`  | Default sort column (table renderer)           | No       |
| `sempkm:cardTitle`    | Property IRI used as card title (card renderer)| Card only |
| `sempkm:cardSubtitle` | Property IRI used as card subtitle             | No       |

### Table Views

Table views use a `SELECT` query. The `?s` variable must bind to the object IRI (used for row click-through). Additional variables become column values:

```sparql
SELECT ?s ?title ?status ?priority ?startDate
WHERE {
  ?s a <urn:sempkm:model:basic-pkm:Project> ;
     <http://purl.org/dc/terms/title> ?title .
  OPTIONAL { ?s <urn:sempkm:model:basic-pkm:status> ?status } .
  OPTIONAL { ?s <urn:sempkm:model:basic-pkm:priority> ?priority } .
  OPTIONAL { ?s <https://schema.org/startDate> ?startDate } .
}
```

The `sempkm:columns` attribute maps to the SPARQL variable names (without the `?` prefix). The column order in the `columns` string determines the display order.

> **Warning:** SPARQL queries in view specs must use full IRIs, not prefixed names. The query is sent directly to the triplestore, which does not have access to your model's prefix mappings within the query string itself.

### Card Views

Card views also use `SELECT` queries but render each result as a visual card:

```json
{
  "@id": "bpkm:view-project-card",
  "@type": "sempkm:ViewSpec",
  "rdfs:label": "Projects Cards",
  "sempkm:targetClass": { "@id": "bpkm:Project" },
  "sempkm:rendererType": "card",
  "sempkm:sparqlQuery": "SELECT ?s ?title ?description ?status ?priority WHERE { ... }",
  "sempkm:cardTitle": "http://purl.org/dc/terms/title",
  "sempkm:cardSubtitle": "urn:sempkm:model:basic-pkm:status"
}
```

The `cardTitle` and `cardSubtitle` values are full property IRIs that match variables in your query. They control which fields are displayed prominently on each card.

### Graph Views

Graph views use `CONSTRUCT` queries that return a sub-graph of triples. The graph renderer visualizes nodes and edges from this sub-graph:

```sparql
CONSTRUCT {
  ?s a <urn:sempkm:model:basic-pkm:Project> ;
     <http://purl.org/dc/terms/title> ?title ;
     <urn:sempkm:model:basic-pkm:hasParticipant> ?person ;
     <urn:sempkm:model:basic-pkm:hasNote> ?note .
  ?person <http://xmlns.com/foaf/0.1/name> ?pname .
  ?note <http://purl.org/dc/terms/title> ?ntitle
}
WHERE {
  ?s a <urn:sempkm:model:basic-pkm:Project> ;
     <http://purl.org/dc/terms/title> ?title .
  OPTIONAL {
    ?s <urn:sempkm:model:basic-pkm:hasParticipant> ?person .
    ?person <http://xmlns.com/foaf/0.1/name> ?pname
  } .
  OPTIONAL {
    ?s <urn:sempkm:model:basic-pkm:hasNote> ?note .
    ?note <http://purl.org/dc/terms/title> ?ntitle
  }
}
```

The `CONSTRUCT` template defines which triples are included in the graph visualization. Each subject becomes a node; each object property becomes an edge. Include label properties (`dcterms:title`, `foaf:name`, `skos:prefLabel`) so nodes display readable names instead of raw IRIs.

### View Naming Convention

For consistency with the Basic PKM model, name your views as `{prefix}:view-{type}-{renderer}`:

- `bpkm:view-project-table`
- `bpkm:view-project-card`
- `bpkm:view-project-graph`
- `bpkm:view-person-table`

## Custom Web Components and Renderers

Mental Models can ship custom frontend UI components -- light-DOM Custom Elements (`.js`), component stylesheets (`.css`), and custom view renderer bindings -- alongside their ontology, shapes, and views.

### Manifest Declaration

Add an optional `components:` section to `manifest.yaml`:

```yaml
components:
  trust_level: trusted
  modules:
    - path: "components/zettel-card-deck.js"
      elements:
        - tag: "sempkm-zettel-card-deck"
          description: "Interactive card deck of Zettelkasten notes"
  styles:
    - "components/zettel-card-deck.css"
  renderers:
    - type: "zettel-deck"
      element: "sempkm-zettel-card-deck"
```

| Field | Rules |
|-------|-------|
| `trust_level` | `"trusted"` or `"untrusted"`. Defaults to `"untrusted"` for unknown user archives and `"trusted"` for bundled core models. |
| `modules[].path` | Relative `.js` ES module path contained inside `components/` (e.g. `components/my-view.js`). |
| `modules[].elements[].tag` | Custom Element tag name. **Must** start with `sempkm-` and contain only lowercase `[a-z0-9-]`. |
| `styles[]` | Relative `.css` stylesheet path contained inside `components/`. |
| `renderers[].type` | Custom renderer identifier (`^[a-z][a-z0-9-]*$`) referenced by `sempkm:rendererType` in `views/{modelId}.jsonld`. |
| `renderers[].element` | Optional `sempkm-*` Custom Element tag rendered inside `browser/custom_element_view.html`. |
| `renderers[].template` | Optional relative `.html` Jinja2 template inside the model directory (for server-side rendering, including untrusted models). |

### Authoring Contract (Light DOM + Strict CSP)

SemPKM enforces a strict Content Security Policy (`script-src 'self' 'nonce-...'`, no `'unsafe-inline'`) and an htmx-first DOM architecture:

1. **Use Light DOM only -- never Shadow DOM.** Render directly into `this.innerHTML` and call `window.htmx.process(this)` after updating the DOM so `hx-get`, `hx-target`, and `hx-swap` attributes participate in htmx swaps and inherit SemPKM's theme CSS tokens (`var(--color-surface)`, `var(--color-accent)`, etc.). Calling `attachShadow(` is rejected during archive validation.
2. **Zero inline handlers.** Never emit `onclick=`, `onchange=`, `hx-on:*`, or inline `<script>` tags inside rendered HTML. Attach delegated listeners in `connectedCallback()` (and clean them up in `disconnectedCallback()`), or use SemPKM's delegated `data-action="open-tab"` attributes.
3. **Register via `window.SemPKMComponents.register(tag, cls)`.** SemPKM loads `frontend/static/js/model-components.js` in the shell, fetches `GET /api/models/components`, injects declared stylesheets once, and dynamically imports trusted ES modules from `/api/models/{model_id}/components/...` (with `X-Content-Type-Options: nosniff`). Calling `SemPKMComponents.register` enforces the `sempkm-` prefix and safely guards against duplicate registration.
4. **Consume view attributes.** When a ViewSpec with `sempkm:rendererType` matches a registered custom renderer, `/browser/views/{renderer}/{spec_iri}` renders `browser/custom_element_view.html` with these attributes on your element:
   - `data-type-iri` -- the ViewSpec's `sempkm:targetClass` IRI
   - `data-view-spec` -- the ViewSpec IRI
   - `data-model-id` -- the owning model ID
   - `data-query` -- the ViewSpec SPARQL query string
   - `data-bindings` -- JSON-encoded array of SPARQL result row objects
   - `data-data-url` -- JSON endpoint `/browser/views/{renderer}/{spec_iri}/data` for lazy or refreshed reads
   - `data-filter` -- current toolbar filter query string

See `models/zettelkasten/components/zettel-card-deck.js` and `models/zettelkasten/components/zettel-card-deck.css` for the bundled reference implementation (`<sempkm-zettel-card-deck>`).

### Trust Model and Security Policy

Because model ES modules run in the user's browser origin, SemPKM enforces defense-in-depth at archive validation, install, and asset-serving time:

- **Trust levels:** Bundled core models and explicitly approved models may execute client-side ES `modules`. Unknown user-uploaded archives default to `untrusted` (even if a manifest claims `trust_level: trusted`, runtime checks require bundled/approved provenance) and may only contribute server-side Jinja `renderers[].template` views and CSS `styles` -- client-side JS `modules` are rejected on install and blocked (`403`) on asset fetch.
- **Path containment:** All `modules[].path` and `styles[]` entries must be relative paths inside `components/` with `.js` or `.css` extensions. Absolute paths, `..` traversal, backslashes, and symlinks escaping the model's `components/` directory are rejected.
- **Static JS scan:** All component JS modules are scanned and rejected if they contain `eval(`, `new Function(`, `document.cookie`, or `attachShadow(`.

## Seed Data

Seed data is an optional JSON-LD file containing starter objects that are loaded when the model is first installed. This gives new users something to explore immediately instead of staring at an empty workspace.

### Structure

The seed file uses the same JSON-LD structure as the ontology, with objects in the `@graph` array:

```json
{
  "@context": {
    "bpkm": "urn:sempkm:model:basic-pkm:",
    "dcterms": "http://purl.org/dc/terms/",
    "foaf": "http://xmlns.com/foaf/0.1/",
    "schema": "https://schema.org/",
    "skos": "http://www.w3.org/2004/02/skos/core#",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#"
  },
  "@graph": [
    {
      "@id": "bpkm:seed-project-sempkm",
      "@type": "bpkm:Project",
      "dcterms:title": "SemPKM Development",
      "dcterms:description": "Building a semantic PKM system.",
      "bpkm:status": "active",
      "bpkm:priority": "high",
      "schema:startDate": { "@value": "2026-01-15", "@type": "xsd:date" },
      "bpkm:tags": "semantic-web,knowledge-management,rdf",
      "dcterms:created": { "@value": "2026-01-15T09:00:00Z", "@type": "xsd:dateTime" },
      "bpkm:hasParticipant": [
        { "@id": "bpkm:seed-person-alice" },
        { "@id": "bpkm:seed-person-bob" }
      ]
    },
    {
      "@id": "bpkm:seed-person-alice",
      "@type": "bpkm:Person",
      "foaf:name": "Alice Chen",
      "foaf:mbox": "alice@example.com",
      "schema:jobTitle": "Lead Developer",
      "schema:worksFor": "SemPKM Labs"
    }
  ]
}
```

### Best Practices for Seed Data

- Use descriptive IRI slugs prefixed with `seed-` (e.g., `bpkm:seed-project-sempkm`) so seed objects are easily identifiable.
- Include cross-references between seed objects to demonstrate relationships in the graph view.
- Provide typed values for dates and URIs using the `{ "@value": "...", "@type": "xsd:..." }` syntax.
- Keep seed data modest -- 5 to 15 objects is enough to illustrate the model without overwhelming new users.
- Seed data is loaded once on model installation. Users can edit or delete seed objects freely.

## Testing Your Model

Before distributing your model, test it thoroughly in a local SemPKM instance.

### Install from Local Directory

Copy your model directory into the `models/` directory of your SemPKM installation:

```bash
cp -r my-research/ /path/to/SemPKM/models/my-research/
```

Then restart the API container:

```bash
docker compose restart api
```

SemPKM auto-detects and installs models from the `models/` directory on startup.

### Validate the Manifest

Check the API logs for manifest validation errors:

```bash
docker compose logs api | grep -i "manifest\|model\|error"
```

Common manifest issues:

- **modelId format**: Must be lowercase with hyphens only. No underscores, uppercase, or spaces.
- **namespace mismatch**: The `namespace` field must exactly match `urn:sempkm:model:{modelId}:`.
- **missing files**: All required entrypoint files must exist at the specified paths. A declared `docs` file must exist too.
- **remote @context**: JSON-LD files must not reference remote context URLs.
- **missing-docs warning**: The archive has neither `entrypoints.docs` nor a root `README.md`. Installation still succeeds, but add documentation before distributing the model.

### Check the Documentation Tab

Open **Admin > Models**, click your model, and switch to the **Documentation** tab. Your README should render as HTML with headings and tables. If the tab shows "This model ships no documentation", check the file name and the `entrypoints.docs` path in your manifest.

### Check Forms

After installation, create a new object of each type your model defines. Verify that:

- All expected form fields appear in the correct order and groups.
- Required fields show the required marker.
- Dropdown fields (`sh:in`) display the correct options.
- Reference fields (`sh:class`) filter to the correct target type.
- Default values (`sh:defaultValue`) are pre-filled on new objects.

<!-- Screenshot: form fields generated from SHACL shapes -->

### Check Views

Open each view from the **Views** menu and verify:

- Table views show the expected columns with correct data.
- Card views display the correct title and subtitle.
- Graph views render nodes and edges with correct labels and icons.

<!-- Screenshot: table, card, and graph views side by side -->

### Check Validation

Create an object with intentionally invalid data (e.g., leave a required field empty, enter an invalid dropdown value) and check the **Lint Panel** in the right pane. SHACL validation results should appear after a brief delay.

## Evolving a Model

Bumping a model's `version` swaps its ontology, shapes, views and rules. It does
nothing at all to the objects your users have already created. If release 3.0.0
renames a class or a property, every existing object keeps the old name and
quietly falls out of its forms and views.

Migrations close that gap. A migration is a declarative description of how to
rewrite instance data, shipped inside the archive and named for the version it
upgrades **to**:

```
my-research/
  manifest.yaml          # version: "3.0.0"
  migrations/
    2.1.0.yaml
    3.0.0.yaml
```

Declare the directory in the manifest:

```yaml
entrypoints:
  migrations: "migrations"
```

When a user upgrades, SemPKM runs every migration whose version is greater than
their installed version and less than or equal to the version on disk, in
semver order. A release that changes no instance data simply ships no migration
file; gaps are expected and are not an error.

### Writing a Migration

```yaml
version: "3.0.0"
description: Split Note into Note and Bookmark
steps:
  - id: retype-url-notes
    kind: rename_class
    from: rsx:Note
    to: rsx:Bookmark
    where: "?s <urn:sempkm:model:my-research:noteUrl> ?url ."

  - id: rename-url-property
    kind: rename_property
    from: rsx:noteUrl
    to: rsx:bookmarkUrl

  - id: backfill-status
    kind: set_default
    class: rsx:Task
    property: rsx:status
    value: todo
```

The `version` key must match the filename. Every step needs a unique `id`,
which is what the preview and the event log identify it by. Class and property
references are CURIEs expanded against the manifest's `prefixes`, or absolute
IRIs.

### Step Kinds

| Kind              | Required            | Optional                                  | Effect |
|-------------------|---------------------|-------------------------------------------|--------|
| `rename_class`    | `from`, `to`        | `where`                                   | Retypes every instance of `from` to `to` |
| `rename_property` | `from`, `to`        | `where`                                   | Moves every value of `from` onto `to` |
| `drop_property`   | `property`          | `where`                                   | Removes every value of the property |
| `set_default`     | `class`, `property` | `value` or `value_iri`, `datatype`, `lang`, `where` | Fills the property only on instances that lack it |
| `sparql`          | `where`             | `delete`, `insert`                        | Escape hatch: bind a pattern, rewrite the matches |

The optional `where` on the first four kinds is a SPARQL group-graph-pattern
fragment that narrows which subjects the step touches. The `sparql` kind takes
the same fragment plus triple-pattern templates that are instantiated once per
binding:

```yaml
  - id: move-legacy-field
    kind: sparql
    where: "?s <urn:sempkm:model:my-research:oldField> ?v ."
    delete: ["?s <urn:sempkm:model:my-research:oldField> ?v"]
    insert: ["?s <urn:sempkm:model:my-research:newField> ?v"]
```

Fragments are read-only patterns scoped to the current-state graph. The
keywords that would break either of those properties -- `GRAPH`, `SERVICE`,
`INSERT`, `DELETE`, `LOAD`, `CLEAR`, `DROP`, `CREATE`, `ADD`, `MOVE`, `COPY`,
`WITH`, `USING` -- are rejected when the migration is parsed.

### How Migrations Run

Every step compiles to a **concrete delta** before anything is written. SemPKM
runs a `SELECT` that enumerates the exact triples the step would remove and
add, and only then commits them. That is what makes the preview exact rather
than an estimate, what keeps a migration inside the event log like any other
change, and what lets a migration be rolled back afterwards.

Three consequences worth designing around:

- **Migrations are recorded once.** Each applied version is written to the
  model's ledger, so an upgrade interrupted halfway resumes instead of
  re-running the steps that already landed. Write each step to be correct
  once, not to be idempotent.
- **Later migrations see earlier ones.** Within a chain, each migration is
  compiled against the state its predecessor left behind, so 3.0.0 can rely on
  2.1.0 having run.
- **There is a size cap.** A single step may match at most 50,000 rows and one
  migration file at most 100,000 triples. A step that exceeds either fails the
  whole migration rather than applying part of it. Narrow it with `where`, or
  split it across files.
- **Each migration is reversible on its own, newest first.** The delta is
  journalled, and an operator can roll the most recent migration back from the
  model detail page. They cannot reverse an older one while newer ones sit on
  top of it, since your later migration may have rewritten the same triples.
  Prefer one coherent migration per release over a long tail of small ones an
  operator would have to unwind in order.

A fresh install records the archive's whole migration history as already
applied, since there is no legacy data to rewrite. Seed data is never migrated;
it is model-authored content and is replaced when the artifacts reload.

### Testing a Migration

Install the previous version, create objects of the affected types, drop the
new archive in place, and preview the upgrade from the admin portal
(**Mental Models** &rarr; **Upgrade to v…**). The preview names each step, the
number of triples it removes and adds, and a few example rows, without writing
anything. Chapter 10 covers the operator side.

## Packaging

For distribution, Mental Models are packaged as `.sempkm-model` archives. This is a ZIP file containing the model directory:

```bash
cd my-research/
zip -r ../my-research.sempkm-model .
```

The archive should contain the `manifest.yaml` at the root level (not nested inside a subdirectory):

```
my-research.sempkm-model
  manifest.yaml
  README.md
  ontology/
    my-research.jsonld
  shapes/
    my-research.jsonld
  views/
    my-research.jsonld
  seed/
    my-research.jsonld
  migrations/
    3.0.0.yaml
```

Include the `README.md` (or whatever file `entrypoints.docs` names) in the archive -- if the manifest declares it and the archive omits it, installation is rejected.

> **Warning:** Ensure the ZIP archive does not contain a wrapping directory. The `manifest.yaml` file should be at the top level inside the archive, not inside a `my-research/` subdirectory.

## Complete Walkthrough: A Research Model

To tie everything together, here is a minimal but complete example of a custom Mental Model for tracking research papers.

### manifest.yaml

```yaml
modelId: research
version: "1.0.0"
name: "Research Tracker"
description: "Track papers, authors, and research topics."
namespace: "urn:sempkm:model:research:"
prefixes:
  res: "urn:sempkm:model:research:"
entrypoints:
  ontology: "ontology/research.jsonld"
  shapes: "shapes/research.jsonld"
  views: "views/research.jsonld"
  seed: "seed/research.jsonld"
  docs: "README.md"
icons:
  - type: "res:Paper"
    icon: "book-open"
    color: "#e15759"
    tree:
      icon: "book-open"
      color: "#e15759"
      size: 16
    tab:
      icon: "book-open"
      color: "#e15759"
      size: 14
    graph:
      icon: "book-open"
      color: "#e15759"
```

### ontology/research.jsonld (excerpt)

```json
{
  "@context": {
    "owl": "http://www.w3.org/2002/07/owl#",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
    "dcterms": "http://purl.org/dc/terms/",
    "res": "urn:sempkm:model:research:"
  },
  "@graph": [
    {
      "@id": "res:Paper",
      "@type": "owl:Class",
      "rdfs:label": "Paper",
      "rdfs:comment": "A research paper or publication"
    },
    {
      "@id": "res:venue",
      "@type": "owl:DatatypeProperty",
      "rdfs:label": "Venue",
      "rdfs:comment": "Conference or journal where the paper was published",
      "rdfs:domain": { "@id": "res:Paper" },
      "rdfs:range": { "@id": "xsd:string" }
    }
  ]
}
```

### README.md (excerpt)

```markdown
# Research Tracker

**Model ID:** `research` · **Namespace:** `urn:sempkm:model:research:`

Track papers, authors, and research topics.

## Types

### Paper

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| Title | string | ✓ | Full title of the paper |
| Authors | string | | Comma-separated author names |
| Year | gYear | | Publication year |
```

From here, you would create matching shapes (with `sh:targetClass` pointing to `res:Paper`), views (with SPARQL queries using the full `urn:sempkm:model:research:Paper` IRI), and optional seed data following the patterns shown throughout this chapter. Finish the README as you add types so the Documentation tab stays in step with the schema.

---

**Previous:** [Chapter 19: The SPARQL Endpoint](19-sparql-endpoint.md) | **Next:** [Chapter 21: Production Deployment](21-production-deployment.md)
