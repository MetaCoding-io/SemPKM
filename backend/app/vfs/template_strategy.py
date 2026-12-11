"""Pluggable and template-driven VFS mount strategy engine.

Provides:
- A pluggable strategy registry (``STRATEGY_REGISTRY``, ``register_strategy``,
  ``get_registered_strategy``, ``list_registered_strategies``) covering the 5
  built-in enum strategies plus ``template`` (and custom plugin strategies).
- Strict path-template validation & path-traversal sanitization
  (``validate_path_template``, ``sanitize_path_segment``,
  ``validate_request_path_segments``).
- Template expansion & tree builder (``build_template_tree``) mapping RDF
  objects to arbitrary multi-level directory/filename hierarchies with
  per-directory collision deduplication and WebDAV write-back resolution.
"""

from __future__ import annotations

import hashlib
import itertools
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from app.rdf.namespaces import CURRENT_GRAPH

logger = logging.getLogger(__name__)

TEMPLATE_STRATEGY_NAME = "template"
TEMPLATE_STRATEGY_PREFIX = "template:"

_ALLOWED_SIMPLE_VARS = frozenset({
    "type",
    "year",
    "month",
    "day",
    "date",
    "slug",
    "label",
    "title",
    "id",
    "tag",
})

_COMMON_PREFIXES: dict[str, str] = {
    "dcterms": "http://purl.org/dc/terms/",
    "dc": "http://purl.org/dc/elements/1.1/",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "skos": "http://www.w3.org/2004/02/skos/core#",
    "foaf": "http://xmlns.com/foaf/0.1/",
    "schema": "https://schema.org/",
    "bpkm": "urn:sempkm:model:basic-pkm:",
    "zk": "urn:sempkm:model:zettelkasten:",
    "res": "urn:sempkm:model:research:",
    "crm": "urn:sempkm:model:crm:",
    "ppv": "urn:sempkm:model:ppv:",
}

_PLACEHOLDER_RE = re.compile(r"\{([^{}]+)\}")
_INVALID_LITERAL_CHAR_RE = re.compile(r'[\x00-\x1f\x7f\\:*?"<>|;]')
_UNSAFE_SEGMENT_CHAR_RE = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]')
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_DATE_RE = re.compile(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?")


# ── Pluggable Strategy Registry ──────────────────────────────────────

@dataclass(frozen=True)
class MountStrategyDescriptor:
    """Metadata and optional handler for a registered mount strategy."""

    name: str
    description: str
    requires_template: bool = False
    allow_in_chain: bool = True
    handler: Callable[..., Any] | None = None


STRATEGY_REGISTRY: dict[str, MountStrategyDescriptor] = {}


def register_strategy(
    name: str,
    description: str = "",
    *,
    requires_template: bool = False,
    allow_in_chain: bool = True,
    handler: Callable[..., Any] | None = None,
) -> MountStrategyDescriptor:
    """Register a VFS mount strategy in the global pluggable registry."""
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("Strategy name cannot be empty.")
    descriptor = MountStrategyDescriptor(
        name=clean_name,
        description=description,
        requires_template=requires_template,
        allow_in_chain=allow_in_chain,
        handler=handler,
    )
    STRATEGY_REGISTRY[clean_name] = descriptor
    return descriptor


def get_registered_strategy(name: str) -> MountStrategyDescriptor | None:
    """Look up a registered strategy descriptor by name (supports ``template:...``)."""
    if name.startswith(TEMPLATE_STRATEGY_PREFIX):
        return STRATEGY_REGISTRY.get(TEMPLATE_STRATEGY_NAME)
    return STRATEGY_REGISTRY.get(name)


def list_registered_strategies() -> list[MountStrategyDescriptor]:
    """Return all registered mount strategies in deterministic order."""
    return list(STRATEGY_REGISTRY.values())


# Register built-in strategies
register_strategy("flat", "All objects in a single directory")
register_strategy("by-type", "One folder per RDF type")
register_strategy("by-date", "Year/Month hierarchy based on a date property")
register_strategy("by-tag", "One folder per distinct tag/keyword value")
register_strategy("by-property", "One folder per distinct value of an arbitrary property")
register_strategy(
    TEMPLATE_STRATEGY_NAME,
    "User-defined path template (e.g. {type}/{year}/{slug}.md)",
    requires_template=True,
    allow_in_chain=False,
)
register_strategy(
    "multi-subtree",
    "Multi-subtree mount combining ordered filter-driven subtrees",
    requires_template=False,
    allow_in_chain=False,
)


# ── Slug & Sanitization Helpers ──────────────────────────────────────

def slugify_segment(text: str) -> str:
    """Convert text to a lowercase URL/filesystem-safe slug."""
    slug = text.lower()
    slug = re.sub(r"[^a-z0-9]+", "-", slug)
    slug = re.sub(r"-{2,}", "-", slug)
    slug = slug.strip("-")
    return slug or "untitled"


def sanitize_path_segment(
    value: str,
    *,
    fallback: str = "_uncategorized",
    slugify_mode: bool = False,
) -> str:
    """Sanitize a single path segment produced by template expansion.

    Guarantees the returned segment:
    - Contains no null bytes, control chars, slashes, backslashes, or ``..``.
    - Is never ``""``, ``"."``, or ``".."``.
    - Does not start or end with a dot, hyphen, or whitespace (prevents hidden files,
      dot-segments, and ``..`` when extensions like ``.md`` are appended).
    """
    if not value:
        return fallback
    if slugify_mode:
        return slugify_segment(value)

    cleaned = _UNSAFE_SEGMENT_CHAR_RE.sub("-", str(value))
    # Eliminate any parent-directory traversal sequence
    while ".." in cleaned:
        cleaned = cleaned.replace("..", "-")
    cleaned = re.sub(r"-{2,}", "-", cleaned)
    cleaned = cleaned.strip()
    while cleaned and (cleaned[0] in (".", "-") or cleaned[0].isspace()):
        cleaned = cleaned[1:]
    while cleaned and (cleaned[-1] in (".", "-") or cleaned[-1].isspace()):
        cleaned = cleaned[:-1]
    if not cleaned or cleaned in (".", "..") or ".." in cleaned:
        return fallback
    return cleaned


def validate_request_path_segments(parts: list[str]) -> bool:
    """Return True iff every WebDAV request path segment is safe."""
    for part in parts:
        if not part or part in (".", ".."):
            return False
        if "\x00" in part or "\\" in part or ".." in part or "/" in part:
            return False
    return True


# ── Path Template Validation ─────────────────────────────────────────

def _validate_placeholder(token: str) -> None:
    """Validate a single ``{...}`` placeholder expression."""
    if not token or not token.strip():
        raise ValueError("Empty placeholder '{}' is not allowed in path_template.")
    if token != token.strip():
        raise ValueError(f"Placeholder '{{{token}}}' must not contain leading/trailing whitespace.")
    if token in _ALLOWED_SIMPLE_VARS:
        return
    if token.startswith("property:"):
        prop_spec = token[len("property:"):]
        if not prop_spec or any(c.isspace() for c in prop_spec):
            raise ValueError(
                f"Invalid property placeholder '{{{token}}}': property name must be non-empty without spaces."
            )
        if "\x00" in prop_spec or ".." in prop_spec or "\\" in prop_spec:
            raise ValueError(f"Unsafe characters in property placeholder '{{{token}}}'.")
        return
    raise ValueError(
        f"Unknown template placeholder '{{{token}}}'. "
        f"Allowed: {', '.join(sorted(_ALLOWED_SIMPLE_VARS))} or property:<name>."
    )


def validate_path_template(template: str | None) -> str:
    """Validate and normalize a user-defined VFS path template.

    Rejects:
    - Empty/whitespace-only templates
    - Null bytes (raw ``\\x00`` or ``%00``)
    - Backslashes (``\\``) or Windows drive prefixes (``C:``)
    - Absolute paths (leading ``/``)
    - Path traversal segments (``.``, ``..``, or ``..`` anywhere in literal text)
    - Empty path segments (``//`` or trailing ``/``)
    - Invalid literal segment characters (``* ? " < > | : ;`` or control chars)
    - Unbalanced braces or unknown template placeholders

    Returns the normalized template (appending ``.md`` if the final segment has
    no extension). Raises ``ValueError`` with a descriptive message on failure.
    """
    if template is None or not isinstance(template, str):
        raise ValueError("Template strategy requires a non-empty path_template.")

    raw = template.strip()
    if not raw:
        raise ValueError("Template strategy requires a non-empty path_template.")

    if "\x00" in raw or "%00" in raw.lower():
        raise ValueError("path_template must not contain null bytes.")

    if "\\" in raw:
        raise ValueError("path_template must use forward slashes ('/'), not backslashes.")

    if raw.startswith("/") or _WINDOWS_DRIVE_RE.match(raw):
        raise ValueError("path_template must be a relative path (no leading '/' or drive prefix).")

    if raw.endswith("/"):
        raise ValueError("path_template must include a filename and cannot end with '/'.")

    segments = raw.split("/")
    if any(seg == "" for seg in segments):
        raise ValueError("path_template must not contain empty path segments ('//').")

    for idx, seg in enumerate(segments):
        if seg in (".", "..") or ".." in seg:
            raise ValueError(f"path_template segment '{seg}' contains disallowed path traversal.")

        # Validate balanced braces and placeholders inside this segment
        pos = 0
        literal_parts: list[str] = []
        n = len(seg)
        while pos < n:
            open_idx = seg.find("{", pos)
            close_idx = seg.find("}", pos)
            if close_idx != -1 and (open_idx == -1 or close_idx < open_idx):
                raise ValueError(f"Unmatched '}}' in path_template segment '{seg}'.")
            if open_idx == -1:
                literal_parts.append(seg[pos:])
                break
            literal_parts.append(seg[pos:open_idx])
            end_idx = seg.find("}", open_idx + 1)
            if end_idx == -1:
                raise ValueError(f"Unclosed '{{' in path_template segment '{seg}'.")
            inner = seg[open_idx + 1 : end_idx]
            if "{" in inner:
                raise ValueError(f"Nested '{{' is not allowed in path_template segment '{seg}'.")
            _validate_placeholder(inner)
            pos = end_idx + 1

        for lit in literal_parts:
            if _INVALID_LITERAL_CHAR_RE.search(lit):
                raise ValueError(
                    f"path_template segment '{seg}' contains invalid filesystem characters."
                )

        # Reject leading dot in folder segments (e.g. ".hidden")
        if idx < len(segments) - 1 and seg.startswith("."):
            raise ValueError(f"path_template folder segment '{seg}' must not start with '.'.")

    last_seg = segments[-1]
    if last_seg.startswith(".") and not last_seg.endswith(".md"):
        raise ValueError(f"path_template filename '{last_seg}' must not start with '.'.")

    if not last_seg.endswith(".md"):
        # Allow omitting '.md' only if no other extension was specified
        stripped_placeholders = _PLACEHOLDER_RE.sub("x", last_seg)
        if "." in stripped_placeholders:
            raise ValueError("path_template filename must end with '.md'.")
        segments[-1] = f"{last_seg}.md"

    return "/".join(segments)


def parse_strategy_and_template(
    strategy: str,
    path_template: str | None = None,
) -> tuple[str, str | None]:
    """Parse and validate strategy + optional path_template.

    Supports:
    - ``strategy="template"`` with ``path_template="..."``
    - ``strategy="template:<pattern>"`` (extracts ``path_template``)
    - Any registered strategy or 1..3 level ``|`` chain of chainable strategies.
    """
    if not isinstance(strategy, str) or not strategy.strip():
        raise ValueError("Strategy must be a non-empty string.")

    clean_strategy = strategy.strip()

    if clean_strategy == TEMPLATE_STRATEGY_NAME:
        normalized_tpl = validate_path_template(path_template)
        return TEMPLATE_STRATEGY_NAME, normalized_tpl

    if clean_strategy.startswith(TEMPLATE_STRATEGY_PREFIX):
        inline_tpl = clean_strategy[len(TEMPLATE_STRATEGY_PREFIX):]
        normalized_tpl = validate_path_template(path_template or inline_tpl)
        return TEMPLATE_STRATEGY_NAME, normalized_tpl

    # Validate single or pipe-delimited chain against STRATEGY_REGISTRY
    segments = clean_strategy.split("|")
    if len(segments) > 3:
        raise ValueError(
            f"Strategy chain too long ({len(segments)} levels). "
            f"Maximum is 3 levels. Got: '{clean_strategy}'"
        )
    for i, raw_seg in enumerate(segments):
        seg = raw_seg.strip()
        if not seg:
            raise ValueError(
                f"Empty strategy segment at position {i + 1} in chain '{clean_strategy}'."
            )
        desc = STRATEGY_REGISTRY.get(seg)
        if desc is None:
            valid = ", ".join(sorted(STRATEGY_REGISTRY.keys()))
            raise ValueError(
                f"Invalid strategy '{seg}' at position {i + 1} in chain '{clean_strategy}'. "
                f"Must be one of: {valid}"
            )
        if len(segments) > 1 and not desc.allow_in_chain:
            raise ValueError(
                f"Strategy '{seg}' cannot be combined in a multi-level chain."
            )

    if path_template:
        # Reject stray path_template on non-template strategies unless cleared
        validate_path_template(path_template)

    return clean_strategy, path_template


def is_template_strategy(strategy: str | None) -> bool:
    """Return True if the strategy string represents a template mount."""
    if not strategy:
        return False
    return strategy == TEMPLATE_STRATEGY_NAME or strategy.startswith(TEMPLATE_STRATEGY_PREFIX)


def extract_template_property_specs(template: str) -> list[str]:
    """Return all ``<prop>`` specs from ``{property:<prop>}`` placeholders."""
    specs: list[str] = []
    for match in _PLACEHOLDER_RE.finditer(template):
        token = match.group(1)
        if token.startswith("property:"):
            spec = token[len("property:"):]
            if spec not in specs:
                specs.append(spec)
    return specs


def template_uses_tag(template: str) -> bool:
    """Return True if template references ``{tag}``."""
    return any(m.group(1) == "tag" for m in _PLACEHOLDER_RE.finditer(template))


# ── SPARQL Query Builders for Template Mounts ────────────────────────

_LABEL_OPTIONALS = """
  OPTIONAL { ?iri <http://purl.org/dc/terms/title> ?t }
  OPTIONAL { ?iri <http://www.w3.org/2000/01/rdf-schema#label> ?r }
  OPTIONAL { ?iri <http://www.w3.org/2004/02/skos/core#prefLabel> ?s }
  OPTIONAL { ?iri <https://schema.org/name> ?sn }
  OPTIONAL { ?iri <http://xmlns.com/foaf/0.1/name> ?f }
"""

_LABEL_COALESCE = 'COALESCE(?t, ?r, ?s, ?sn, ?f, REPLACE(STR(?iri), ".*[/:#]", ""))'


def query_template_objects(scope_filter: str, date_property: str | None = None) -> str:
    """Build SPARQL query fetching scoped objects and core template metadata."""
    date_opt = ""
    date_select = ""
    if date_property:
        date_select = " ?dateVal"
        date_opt = f"\n  OPTIONAL {{ ?iri <{date_property}> ?dateVal }}"

    return f"""
SELECT DISTINCT ?iri ?label ?typeIri ?created{date_select}
FROM <{CURRENT_GRAPH}>
WHERE {{
  ?iri a ?typeIri .
  {_LABEL_OPTIONALS}
  BIND({_LABEL_COALESCE} AS ?label)
  OPTIONAL {{ ?iri <http://purl.org/dc/terms/created> ?created }}
  {date_opt}
  {scope_filter}
  FILTER(?typeIri != <http://www.w3.org/2000/01/rdf-schema#Resource>)
}}
ORDER BY ?label
"""


def query_template_object_properties(iris: list[str]) -> str:
    """Batch-fetch all predicate values (+ IRI labels) for template resolution."""
    values = " ".join(f"<{iri}>" for iri in iris)
    return f"""
SELECT ?iri ?p ?o ?oLabel
FROM <{CURRENT_GRAPH}>
WHERE {{
  VALUES ?iri {{ {values} }}
  ?iri ?p ?o .
  OPTIONAL {{ ?o <http://purl.org/dc/terms/title> ?ot }}
  OPTIONAL {{ ?o <http://www.w3.org/2000/01/rdf-schema#label> ?or }}
  OPTIONAL {{ ?o <http://www.w3.org/2004/02/skos/core#prefLabel> ?os }}
  OPTIONAL {{ ?o <http://xmlns.com/foaf/0.1/name> ?of }}
  BIND(COALESCE(?ot, ?or, ?os, ?of) AS ?oLabel)
}}
"""


def query_shape_name_to_predicate_map() -> str:
    """Query SHACL sh:name -> sh:path mappings across installed model shapes."""
    return """
PREFIX sh: <http://www.w3.org/ns/shacl#>
SELECT DISTINCT ?propPath ?propName
WHERE {
  GRAPH ?g {
    ?shape sh:property ?propNode .
    ?propNode sh:path ?propPath .
    OPTIONAL { ?propNode sh:name ?propName }
  }
  FILTER(STRSTARTS(STR(?g), "urn:sempkm:model:") && STRENDS(STR(?g), ":shapes"))
}
"""


# ── Template Expansion & Tree Construction ───────────────────────────

def _extract_local_name(iri: str) -> str:
    if not iri:
        return ""
    return iri.rsplit("/", 1)[-1].rsplit("#", 1)[-1].rsplit(":", 1)[-1]


def _resolve_property_values(
    prop_spec: str,
    obj_preds: dict[str, list[str]],
    shape_name_map: dict[str, set[str]] | None = None,
) -> list[str]:
    """Resolve values for ``{property:<prop_spec>}`` from an object's predicates."""
    if not obj_preds:
        return []

    # 1. Exact IRI match
    if prop_spec in obj_preds:
        return obj_preds[prop_spec]

    # 2. Expanded CURIE prefix match (e.g. dcterms:created, bpkm:status)
    if ":" in prop_spec and not prop_spec.startswith(("http://", "https://", "urn:")):
        prefix, local = prop_spec.split(":", 1)
        ns = _COMMON_PREFIXES.get(prefix)
        if ns:
            expanded = f"{ns}{local}"
            if expanded in obj_preds:
                return obj_preds[expanded]

    # 3. SHACL sh:name match (case-insensitive)
    spec_lower = prop_spec.lower()
    if shape_name_map and spec_lower in shape_name_map:
        matched: list[str] = []
        for pred_iri in shape_name_map[spec_lower]:
            matched.extend(obj_preds.get(pred_iri, []))
        if matched:
            return matched

    # 4. Predicate local name match (exact first, then case-insensitive)
    for pred_iri, vals in obj_preds.items():
        if _extract_local_name(pred_iri) == prop_spec:
            return vals
    for pred_iri, vals in obj_preds.items():
        if _extract_local_name(pred_iri).lower() == spec_lower:
            return vals

    return []


def _parse_date_parts(date_str: str) -> tuple[str, str, str, str]:
    """Extract (year, month, day, YYYY-MM-DD) from an ISO/XSD date string."""
    if not date_str:
        return "undated", "undated", "undated", "undated"
    m = _DATE_RE.match(date_str.strip())
    if not m:
        return "undated", "undated", "undated", "undated"
    year = m.group(1) or "undated"
    month = m.group(2) or "01"
    day = m.group(3) or "01"
    date_full = f"{year}-{month}-{day}" if m.group(2) else year
    return year, month, day, date_full


@dataclass
class TemplateTree:
    """Resolved virtual directory/file tree for a template-driven mount."""

    template: str
    folders_by_dir: dict[tuple[str, ...], list[str]] = field(default_factory=dict)
    files_by_dir: dict[tuple[str, ...], dict[str, dict]] = field(default_factory=dict)
    file_by_relpath: dict[tuple[str, ...], dict] = field(default_factory=dict)

    def get_member_names(self, dir_tuple: tuple[str, ...] = ()) -> list[str]:
        """Return sorted subfolders followed by filenames at ``dir_tuple``."""
        subfolders = list(self.folders_by_dir.get(dir_tuple, []))
        files = list(self.files_by_dir.get(dir_tuple, {}).keys())
        return subfolders + files

    def is_folder(self, dir_tuple: tuple[str, ...]) -> bool:
        """Return True if ``dir_tuple`` exists as a directory in this tree."""
        return dir_tuple in self.folders_by_dir or dir_tuple in self.files_by_dir

    def get_file(self, rel_parts: tuple[str, ...]) -> dict | None:
        """Return object metadata dict for a relative file path tuple."""
        return self.file_by_relpath.get(rel_parts)

    def to_preview_directories(self, max_depth: int = 3) -> list[dict]:
        """Build nested directory preview dicts for ``POST /api/vfs/mounts/preview``."""
        def _count_total_files(dt: tuple[str, ...]) -> int:
            total = len(self.files_by_dir.get(dt, {}))
            for sub in self.folders_by_dir.get(dt, []):
                total += _count_total_files(dt + (sub,))
            return total

        def _build_children(dt: tuple[str, ...], depth: int) -> list[dict]:
            if depth >= max_depth:
                return []
            items: list[dict] = []
            for sub in self.folders_by_dir.get(dt, [])[:50]:
                child_dt = dt + (sub,)
                sub_children = _build_children(child_dt, depth + 1)
                entry: dict[str, Any] = {
                    "name": sub,
                    "file_count": min(_count_total_files(child_dt), 100),
                }
                if sub_children:
                    entry["children"] = sub_children[:20]
                items.append(entry)
            return items

        root_folders = _build_children((), 0)
        root_files = self.files_by_dir.get((), {})
        if root_files and not root_folders:
            return [{"name": "(all files)", "file_count": min(len(root_files), 100)}]
        if root_files:
            root_folders.append({"name": "(root files)", "file_count": min(len(root_files), 100)})
        return root_folders


def expand_template_for_object(
    template: str,
    *,
    iri: str,
    label: str,
    type_iri: str = "",
    created: str = "",
    date_value: str = "",
    obj_preds: dict[str, list[str]] | None = None,
    group_by_property: str | None = None,
    shape_name_map: dict[str, set[str]] | None = None,
) -> list[tuple[tuple[str, ...], str]]:
    """Expand a validated path template for a single RDF object.

    Returns a list of ``(dir_segments_tuple, filename_stem)`` pairs (without
    the ``.md`` suffix on ``filename_stem`` so collision dedup can append
    ``--{iri_hash6}.md`` cleanly).
    """
    normalized = validate_path_template(template)
    segments = normalized.split("/")
    dir_templates = segments[:-1]
    file_template = segments[-1][:-3]  # strip trailing .md

    type_label = _extract_local_name(type_iri) or "unknown"
    year, month, day, date_str = _parse_date_parts(date_value or created)
    slug = slugify_segment(label)
    short_id = hashlib.sha256(iri.encode()).hexdigest()[:8]
    safe_label = sanitize_path_segment(label, fallback="untitled")

    preds = obj_preds or {}

    def _resolve_token_choices(token: str, *, is_filename: bool) -> list[str]:
        if token == "type":
            return [sanitize_path_segment(type_label, fallback="unknown", slugify_mode=False)]
        if token == "year":
            return [sanitize_path_segment(year, fallback="undated")]
        if token == "month":
            return [sanitize_path_segment(month, fallback="undated")]
        if token == "day":
            return [sanitize_path_segment(day, fallback="undated")]
        if token == "date":
            return [sanitize_path_segment(date_str, fallback="undated")]
        if token == "slug":
            return [slug]
        if token in ("label", "title"):
            return [safe_label]
        if token == "id":
            return [short_id]
        if token == "tag":
            tag_vals: list[str] = []
            if group_by_property and group_by_property in preds:
                tag_vals = preds[group_by_property]
            else:
                tag_vals = _resolve_property_values("tags", preds, shape_name_map)
                if not tag_vals:
                    tag_vals = _resolve_property_values("keywords", preds, shape_name_map)
            if not tag_vals:
                return ["_uncategorized"]
            return [
                sanitize_path_segment(v, fallback="_uncategorized")
                for v in tag_vals[:10]
            ]
        if token.startswith("property:"):
            spec = token[len("property:"):]
            prop_vals = _resolve_property_values(spec, preds, shape_name_map)
            if not prop_vals:
                return ["_uncategorized"]
            return [
                sanitize_path_segment(v, fallback="_uncategorized")
                for v in prop_vals[:10]
            ]
        return ["_uncategorized"]

    def _expand_segment(seg_tpl: str, *, is_filename: bool) -> list[str]:
        matches = list(_PLACEHOLDER_RE.finditer(seg_tpl))
        if not matches:
            fallback = "untitled" if is_filename else "_uncategorized"
            return [sanitize_path_segment(seg_tpl, fallback=fallback)]

        choice_lists: list[list[str]] = []
        static_parts: list[str] = []
        last_pos = 0
        for m in matches:
            static_parts.append(seg_tpl[last_pos:m.start()])
            choice_lists.append(_resolve_token_choices(m.group(1), is_filename=is_filename))
            last_pos = m.end()
        static_parts.append(seg_tpl[last_pos:])

        expanded: list[str] = []
        for combo in itertools.product(*choice_lists):
            buf = [static_parts[0]]
            for val, suffix in zip(combo, static_parts[1:]):
                buf.append(val)
                buf.append(suffix)
            joined = "".join(buf)
            fallback = "untitled" if is_filename else "_uncategorized"
            safe_seg = sanitize_path_segment(joined, fallback=fallback)
            if safe_seg not in expanded:
                expanded.append(safe_seg)
        return expanded or [("untitled" if is_filename else "_uncategorized")]

    dir_choices = [_expand_segment(seg, is_filename=False) for seg in dir_templates]
    file_choices = _expand_segment(file_template, is_filename=True)

    results: list[tuple[tuple[str, ...], str]] = []
    if dir_choices:
        for dir_combo in itertools.product(*dir_choices):
            for fname_stem in file_choices:
                results.append((tuple(dir_combo), fname_stem))
    else:
        for fname_stem in file_choices:
            results.append(((), fname_stem))
    return results


def build_template_tree(
    template: str,
    bindings: list[dict],
    *,
    object_properties: dict[str, dict[str, list[str]]] | None = None,
    group_by_property: str | None = None,
    shape_name_map: dict[str, set[str]] | None = None,
) -> TemplateTree:
    """Build a complete ``TemplateTree`` from SPARQL object bindings."""
    normalized = validate_path_template(template)
    tree = TemplateTree(template=normalized)
    props_map = object_properties or {}

    # Deduplicate same object IRI landing in the same directory with same stem
    per_dir_entries: dict[tuple[str, ...], list[dict]] = {}
    seen_iri_per_dir_stem: set[tuple[tuple[str, ...], str, str]] = set()
    stem_counts_per_dir: dict[tuple[str, ...], dict[str, int]] = {}

    for b in bindings:
        iri = b["iri"]["value"]
        label = b.get("label", {}).get("value") or _extract_local_name(iri) or "untitled"
        type_iri = b.get("typeIri", {}).get("value", "")
        created = b.get("created", {}).get("value", "")
        date_value = b.get("dateVal", {}).get("value", "")

        expansions = expand_template_for_object(
            normalized,
            iri=iri,
            label=label,
            type_iri=type_iri,
            created=created,
            date_value=date_value,
            obj_preds=props_map.get(iri),
            group_by_property=group_by_property,
            shape_name_map=shape_name_map,
        )

        for dir_tuple, stem in expansions:
            dedup_key = (dir_tuple, iri, stem)
            if dedup_key in seen_iri_per_dir_stem:
                continue
            seen_iri_per_dir_stem.add(dedup_key)

            per_dir_entries.setdefault(dir_tuple, []).append({
                "iri": iri,
                "label": label,
                "type_iri": type_iri,
                "stem": stem,
            })
            counts = stem_counts_per_dir.setdefault(dir_tuple, {})
            counts[stem] = counts.get(stem, 0) + 1

            # Register all ancestor directories
            for depth in range(len(dir_tuple)):
                parent_dt = dir_tuple[:depth]
                child_name = dir_tuple[depth]
                folder_list = tree.folders_by_dir.setdefault(parent_dt, [])
                if child_name not in folder_list:
                    folder_list.append(child_name)
            tree.folders_by_dir.setdefault(dir_tuple, [])

    # Sort folder names deterministically
    for dt in tree.folders_by_dir:
        tree.folders_by_dir[dt].sort()

    # Second pass: assign final .md filenames with collision dedup
    for dir_tuple, entries in per_dir_entries.items():
        counts = stem_counts_per_dir[dir_tuple]
        file_map: dict[str, dict] = {}
        for entry in entries:
            stem = entry["stem"]
            if counts[stem] > 1:
                iri_hash = hashlib.sha256(entry["iri"].encode()).hexdigest()[:6]
                filename = f"{stem}--{iri_hash}.md"
            else:
                filename = f"{stem}.md"
            obj_info = {
                "iri": entry["iri"],
                "label": entry["label"],
                "type_iri": entry["type_iri"],
            }
            file_map[filename] = obj_info
            tree.file_by_relpath[dir_tuple + (filename,)] = obj_info
        tree.files_by_dir[dir_tuple] = dict(sorted(file_map.items()))

    return tree


def load_template_tree_sync(mount: Any, sync_client: Any, scope_filter: str) -> TemplateTree:
    """Query triplestore synchronously and build ``TemplateTree`` for WebDAV."""
    from app.vfs.cache import listing_cache, _cache_lock

    tpl = mount.effective_path_template
    if not tpl:
        return TemplateTree(template="")

    cache_key = f"mount:{mount.id}:template_tree"
    cached = listing_cache.get(cache_key)
    if cached is not None:
        return cached

    sparql = query_template_objects(scope_filter, date_property=mount.date_property)
    result = sync_client.query(sparql)
    bindings = result.get("results", {}).get("bindings", [])

    prop_specs = extract_template_property_specs(tpl)
    needs_props = bool(prop_specs) or template_uses_tag(tpl)

    obj_props: dict[str, dict[str, list[str]]] = {}
    shape_name_map: dict[str, set[str]] = {}

    if needs_props and bindings:
        iris = list({b["iri"]["value"] for b in bindings})
        for i in range(0, len(iris), 100):
            chunk = iris[i : i + 100]
            p_res = sync_client.query(query_template_object_properties(chunk))
            for pb in p_res.get("results", {}).get("bindings", []):
                o_iri = pb["iri"]["value"]
                pred = pb["p"]["value"]
                o_node = pb["o"]
                o_label = pb.get("oLabel", {}).get("value")
                if o_label:
                    val = o_label
                elif o_node.get("type") == "uri":
                    val = _extract_local_name(o_node["value"])
                else:
                    val = o_node["value"]
                obj_props.setdefault(o_iri, {}).setdefault(pred, []).append(val)

        s_res = sync_client.query(query_shape_name_to_predicate_map())
        for sb in s_res.get("results", {}).get("bindings", []):
            p_path = sb["propPath"]["value"]
            p_name = sb.get("propName", {}).get("value")
            if p_name:
                shape_name_map.setdefault(p_name.lower(), set()).add(p_path)

    tree = build_template_tree(
        tpl,
        bindings,
        object_properties=obj_props,
        group_by_property=mount.group_by_property,
        shape_name_map=shape_name_map,
    )
    with _cache_lock:
        listing_cache[cache_key] = tree
    return tree


async def load_template_tree_async(mount: Any, client: Any, scope_filter: str) -> TemplateTree:
    """Query triplestore asynchronously and build ``TemplateTree`` for API/UI."""
    tpl = mount.effective_path_template
    if not tpl:
        return TemplateTree(template="")

    sparql = query_template_objects(scope_filter, date_property=mount.date_property)
    result = await client.query(sparql)
    bindings = result.get("results", {}).get("bindings", [])

    prop_specs = extract_template_property_specs(tpl)
    needs_props = bool(prop_specs) or template_uses_tag(tpl)

    obj_props: dict[str, dict[str, list[str]]] = {}
    shape_name_map: dict[str, set[str]] = {}

    if needs_props and bindings:
        iris = list({b["iri"]["value"] for b in bindings})
        for i in range(0, len(iris), 100):
            chunk = iris[i : i + 100]
            p_res = await client.query(query_template_object_properties(chunk))
            for pb in p_res.get("results", {}).get("bindings", []):
                o_iri = pb["iri"]["value"]
                pred = pb["p"]["value"]
                o_node = pb["o"]
                o_label = pb.get("oLabel", {}).get("value")
                if o_label:
                    val = o_label
                elif o_node.get("type") == "uri":
                    val = _extract_local_name(o_node["value"])
                else:
                    val = o_node["value"]
                obj_props.setdefault(o_iri, {}).setdefault(pred, []).append(val)

        s_res = await client.query(query_shape_name_to_predicate_map())
        for sb in s_res.get("results", {}).get("bindings", []):
            p_path = sb["propPath"]["value"]
            p_name = sb.get("propName", {}).get("value")
            if p_name:
                shape_name_map.setdefault(p_name.lower(), set()).add(p_path)

    return build_template_tree(
        tpl,
        bindings,
        object_properties=obj_props,
        group_by_property=mount.group_by_property,
        shape_name_map=shape_name_map,
    )
