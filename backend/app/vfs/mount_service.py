"""MountSpec CRUD service for managing mount definitions stored as RDF.

Mount definitions are RDF resources in the urn:sempkm:mounts named graph.
Each mount specifies a directory strategy (flat, by-type, by-date, by-tag,
by-property) and optional scope filtering via saved SPARQL queries.

Uses SyncTriplestoreClient for WebDAV (WSGI) thread compatibility.
The async mount router uses TriplestoreClient directly with the same
SPARQL query patterns.
"""

import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from app.sparql.builder import safe_iri, sparql_escape_string

from app.triplestore.sync_client import SyncTriplestoreClient
from app.rdf.namespaces import COMMON_PREFIXES, MOUNTS_GRAPH
GRAPH_MOUNTS = MOUNTS_GRAPH

# ── RDF Vocabulary Constants ────────────────────────────────────────

NS_SEMPKM = "urn:sempkm:"
NS_MOUNT = "urn:sempkm:mount:"

# Predicate IRIs for MountSpec properties
MOUNT_NAME = f"{NS_SEMPKM}mountName"
MOUNT_PATH = f"{NS_SEMPKM}mountPath"
DIRECTORY_STRATEGY = f"{NS_SEMPKM}directoryStrategy"
GROUP_BY_PROPERTY = f"{NS_SEMPKM}groupByProperty"
DATE_PROPERTY = f"{NS_SEMPKM}dateProperty"
SPARQL_SCOPE = f"{NS_SEMPKM}sparqlScope"
SCOPE_QUERY = f"{NS_SEMPKM}scopeQuery"
TYPE_FILTER = f"{NS_SEMPKM}typeFilter"
FILENAME_TEMPLATE = f"{NS_SEMPKM}filenameTemplate"
PATH_TEMPLATE = f"{NS_SEMPKM}pathTemplate"
READ_ONLY = f"{NS_SEMPKM}readOnly"
SUBTREES_JSON = f"{NS_SEMPKM}subtreesJson"
WRITE_THROUGH = f"{NS_SEMPKM}writeThrough"
CREATED_BY = f"{NS_SEMPKM}createdBy"
VISIBILITY = f"{NS_SEMPKM}visibility"
CREATED_AT = f"{NS_SEMPKM}createdAt"

# Valid base enum strategies (kept for backward compatibility)
VALID_STRATEGIES = {"flat", "by-type", "by-date", "by-tag", "by-property"}
VALID_ACCEPTS = frozenset({"markdown", "blob"})
VALID_FRONTMATTER_MODES = frozenset({"strict", "passthrough", "promote"})

_BPKM_NS = "urn:sempkm:model:basic-pkm:"

# Path validation regex: lowercase letters, digits, hyphens; must start with letter or digit
_PATH_REGEX = re.compile(r"^[a-z0-9][a-z0-9-]*$")

# Reserved path names that cannot be used as mount prefixes
_RESERVED_PATHS = {"_uncategorized"}


# ── SubtreeSpec & Filter Satisfiability ─────────────────────────────

_DATE_TOKENS = frozenset({"YYYY", "MM", "DD", "YYYY-MM-DD", "year", "month", "day", "date"})
_SUBTREE_PLACEHOLDER_RE = re.compile(r"\{([^{}]+)\}")
_WITHIN_RE = re.compile(
    r"^([a-zA-Z0-9_:-]+)\s+within\s+(\d+)\s*([dhwmDHWM])$"
)
_TEMPORAL_CMP_RE = re.compile(
    r"^([a-zA-Z0-9_:-]+)\s+(?:after|before|since)\s+(.+)$",
    re.IGNORECASE,
)
_REGEX_OP_RE = re.compile(
    r"^([a-zA-Z0-9_:-]+)\s+(?:matches|contains|like|regex)\s+(.+)$",
    re.IGNORECASE,
)
_KV_RE = re.compile(r"^([a-zA-Z0-9_.:/-]+)\s*=\s*(.+)$")


def _resolve_filter_type_iri(value: str) -> str:
    raw = value.strip().strip("\"'")
    if "://" in raw or raw.startswith("urn:"):
        return raw
    if ":" in raw:
        prefix, local = raw.split(":", 1)
        ns = COMMON_PREFIXES.get(prefix)
        if ns:
            return f"{ns}{local}"
        if prefix == "bpkm":
            return f"{_BPKM_NS}{local}"
    return f"{_BPKM_NS}{raw}"


def _resolve_filter_prop_iri(key: str) -> str:
    raw = key.strip()
    low = raw.lower()
    if low in ("tag", "tags", "keywords"):
        return f"{_BPKM_NS}tags"
    if low == "title":
        return "http://purl.org/dc/terms/title"
    if low == "description":
        return "http://purl.org/dc/terms/description"
    if low == "created":
        return "http://purl.org/dc/terms/created"
    if low == "modified":
        return "http://purl.org/dc/terms/modified"
    if "://" in raw or raw.startswith("urn:"):
        return raw
    if ":" in raw:
        prefix, local = raw.split(":", 1)
        ns = COMMON_PREFIXES.get(prefix)
        if ns:
            return f"{ns}{local}"
        if prefix == "bpkm":
            return f"{_BPKM_NS}{local}"
    return f"{_BPKM_NS}{raw}"


def _split_conjunction_clauses(filter_expr: str) -> list[str]:
    """Split conjunction clauses on ``AND``, ``&&``, or unquoted ``,``."""
    # First protect quoted strings
    tokens: list[str] = []
    cur: list[str] = []
    in_quote: str | None = None
    i = 0
    s = filter_expr.strip()
    while i < len(s):
        ch = s[i]
        if in_quote:
            cur.append(ch)
            if ch == in_quote and (i == 0 or s[i - 1] != "\\"):
                in_quote = None
            i += 1
            continue
        if ch in ('"', "'"):
            in_quote = ch
            cur.append(ch)
            i += 1
            continue
        if ch == ",":
            part = "".join(cur).strip()
            if part:
                tokens.append(part)
            cur = []
            i += 1
            continue
        if s[i : i + 2] == "&&":
            part = "".join(cur).strip()
            if part:
                tokens.append(part)
            cur = []
            i += 2
            continue
        if (
            s[i : i + 3].upper() == "AND"
            and (i == 0 or s[i - 1].isspace())
            and (i + 3 == len(s) or s[i + 3].isspace())
        ):
            part = "".join(cur).strip()
            if part:
                tokens.append(part)
            cur = []
            i += 3
            continue
        cur.append(ch)
        i += 1
    tail = "".join(cur).strip()
    if tail:
        tokens.append(tail)
    return tokens


@dataclass
class FilterSatisfiabilityResult:
    """Result of checking whether a subtree filter allows object creation."""

    satisfiable: bool
    reason: str
    derived_type: str | None = None
    derived_properties: dict[str, Any] = field(default_factory=dict)
    clauses: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "satisfiable": self.satisfiable,
            "reason": self.reason,
            "derived_type": self.derived_type,
            "derived_properties": dict(self.derived_properties),
        }


def check_filter_satisfiability(
    filter_expr: str | None,
    *,
    default_type: str | None = None,
    read_only: bool = False,
) -> FilterSatisfiabilityResult:
    """Determine whether ``filter_expr`` is satisfiable by property assignment.

    Satisfiable examples:
    - ``"*"`` / ``""`` -> satisfiable (uses ``default_type``)
    - ``"type=Task"`` -> satisfiable (sets ``rdf:type=Task``)
    - ``"type=Task AND priority=high"`` -> satisfiable (sets type + priority)
    - ``"tag=urgent"`` -> satisfiable (sets ``bpkm:tags=["urgent"]``)

    Non-satisfiable (read-only 403 on PUT-create) examples:
    - ``"modified within 7d"`` -> temporal predicate
    - ``"body matches ^TODO"`` -> regex predicate
    - ``"type=Task OR type=Note"`` -> disjunction
    - ``"type!=Task"`` -> negation
    - Raw SPARQL fragments (``{ ?iri ... }``)
    """
    resolved_default_type = (
        _resolve_filter_type_iri(default_type) if default_type else None
    )
    if resolved_default_type:
        safe_iri(resolved_default_type)

    if read_only:
        return FilterSatisfiabilityResult(
            satisfiable=False,
            reason="Subtree is configured as read-only.",
            derived_type=resolved_default_type,
        )

    raw = (filter_expr or "").strip()
    if not raw or raw in ("*", "all"):
        return FilterSatisfiabilityResult(
            satisfiable=True,
            reason="Wildcard filter accepts new objects with default type.",
            derived_type=resolved_default_type,
        )

    # Raw SPARQL fragment check
    if "{" in raw or "}" in raw or "?iri" in raw or "?s " in raw or re.search(r"\b(SELECT|FILTER|EXISTS)\b", raw, re.IGNORECASE):
        return FilterSatisfiabilityResult(
            satisfiable=False,
            reason="Raw SPARQL filter is read-only (cannot infer creation properties).",
            derived_type=resolved_default_type,
        )

    # Disjunction check
    if re.search(r"(?:^|\s)OR(?:\s|$)", raw, re.IGNORECASE) or "||" in raw:
        return FilterSatisfiabilityResult(
            satisfiable=False,
            reason="Disjunctive (OR) filter cannot uniquely determine creation properties.",
            derived_type=resolved_default_type,
        )

    clauses = _split_conjunction_clauses(raw)
    if not clauses:
        return FilterSatisfiabilityResult(
            satisfiable=True,
            reason="Empty filter accepts new objects.",
            derived_type=resolved_default_type,
        )

    derived_type: str | None = resolved_default_type
    explicit_types: set[str] = set()
    derived_props: dict[str, Any] = {}
    parsed_clauses: list[dict[str, Any]] = []

    for clause in clauses:
        if re.search(r"(?:^|\s)NOT(?:\s|$)", clause, re.IGNORECASE) or "!=" in clause:
            return FilterSatisfiabilityResult(
                satisfiable=False,
                reason=f"Negated predicate '{clause}' cannot be satisfied by property assignment.",
                derived_type=resolved_default_type,
            )

        within_m = _WITHIN_RE.match(clause)
        if within_m:
            safe_iri(_resolve_filter_prop_iri(within_m.group(1)))
            return FilterSatisfiabilityResult(
                satisfiable=False,
                reason=f"Temporal or range predicate '{clause}' is not a property assignment.",
                derived_type=resolved_default_type,
            )

        if _TEMPORAL_CMP_RE.match(clause):
            return FilterSatisfiabilityResult(
                satisfiable=False,
                reason=f"Temporal or range predicate '{clause}' is not a property assignment.",
                derived_type=resolved_default_type,
            )

        regex_m = _REGEX_OP_RE.match(clause)
        if regex_m or "~=" in clause:
            if regex_m and regex_m.group(1).strip().lower() != "body":
                safe_iri(_resolve_filter_prop_iri(regex_m.group(1)))
            return FilterSatisfiabilityResult(
                satisfiable=False,
                reason=f"Pattern-matching predicate '{clause}' is not a property assignment.",
                derived_type=resolved_default_type,
            )

        kv = _KV_RE.match(clause)
        if not kv:
            if any(op in clause for op in ("<=", ">=", "<", ">")):
                return FilterSatisfiabilityResult(
                    satisfiable=False,
                    reason=f"Temporal or range predicate '{clause}' is not a property assignment.",
                    derived_type=resolved_default_type,
                )
            return FilterSatisfiabilityResult(
                satisfiable=False,
                reason=f"Unsupported filter predicate '{clause}' is read-only.",
                derived_type=resolved_default_type,
            )

        key = kv.group(1).strip()
        val = kv.group(2).strip().strip("\"'")
        if key.lower() in ("type", "rdf:type", "a"):
            t_iri = _resolve_filter_type_iri(val)
            safe_iri(t_iri)
        else:
            pred_iri = _resolve_filter_prop_iri(key)
            safe_iri(pred_iri)

        if any(op in clause for op in ("<=", ">=", "<", ">")):
            return FilterSatisfiabilityResult(
                satisfiable=False,
                reason=f"Temporal or range predicate '{clause}' is not a property assignment.",
                derived_type=resolved_default_type,
            )

        if not val:
            return FilterSatisfiabilityResult(
                satisfiable=False,
                reason=f"Empty value in predicate '{clause}'.",
                derived_type=resolved_default_type,
            )

        if key.lower() in ("type", "rdf:type", "a"):
            explicit_types.add(t_iri)
            if len(explicit_types) > 1:
                return FilterSatisfiabilityResult(
                    satisfiable=False,
                    reason="Conflicting type constraints in filter.",
                    derived_type=None,
                )
            derived_type = t_iri
            parsed_clauses.append({"kind": "type", "value": t_iri, "raw": val})
        else:
            pred_iri = _resolve_filter_prop_iri(key)
            if key.lower() in ("tag", "tags", "keywords"):
                existing = derived_props.get(pred_iri)
                if isinstance(existing, list):
                    if val not in existing:
                        existing.append(val)
                else:
                    derived_props[pred_iri] = [val]
            else:
                derived_props[pred_iri] = val
            parsed_clauses.append({"kind": "prop", "predicate": pred_iri, "key": key, "value": val})

    return FilterSatisfiabilityResult(
        satisfiable=True,
        reason=(
            f"Creation enabled — new files get type {derived_type.rsplit('/', 1)[-1].rsplit(':', 1)[-1]}"
            if derived_type
            else "Creation enabled via property assignment."
        ),
        derived_type=derived_type,
        derived_properties=derived_props,
        clauses=parsed_clauses,
    )


_MUTATING_SPARQL_RE = re.compile(
    r"\b(INSERT|DELETE|DROP|CLEAR|LOAD|CREATE|COPY|MOVE|ADD|WITH|USING)\b",
    re.IGNORECASE,
)


def _validate_raw_sparql_fragment(raw: str) -> None:
    """Validate raw SPARQL fragment: balanced braces, valid IRIs, read-only only."""
    depth = 0
    in_quote: str | None = None
    in_iri = False
    i = 0
    while i < len(raw):
        ch = raw[i]
        if in_quote:
            if ch == "\\" and i + 1 < len(raw):
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
            i += 1
            continue
        if in_iri:
            if ch == ">":
                in_iri = False
            elif ch in ("\n", "\r", " ", "\t", "<", "{", "}"):
                raise ValueError("Invalid IRI inside raw SPARQL filter fragment.")
            i += 1
            continue
        if ch in ('"', "'"):
            in_quote = ch
        elif ch == "<":
            in_iri = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                raise ValueError("Unbalanced braces in raw SPARQL filter fragment.")
        i += 1
    if in_quote or in_iri or depth != 0:
        raise ValueError("Unbalanced braces or unclosed string/IRI in raw SPARQL filter fragment.")

    stripped = re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|<[^>]*>', " ", raw)
    m = _MUTATING_SPARQL_RE.search(stripped)
    if m:
        raise ValueError(f"Mutating SPARQL keyword '{m.group(1)}' is not permitted in filter.")


def compile_filter_to_sparql(
    filter_expr: str | None,
    *,
    allow_raw_sparql: bool = False,
) -> str:
    """Compile a subtree ``filter`` expression into a SPARQL WHERE fragment binding ``?iri``."""
    raw = (filter_expr or "").strip()
    if not raw or raw in ("*", "all"):
        return ""

    # Raw SPARQL passthrough (rejected in untrusted/preview flows; validated if enabled)
    if "{" in raw or "}" in raw or "?iri" in raw or "?s " in raw or "?s." in raw:
        if not allow_raw_sparql:
            raise ValueError("Raw SPARQL fragments are not permitted in filter expressions.")
        _validate_raw_sparql_fragment(raw)
        body = raw.replace("?s ", "?iri ").replace("?s.", "?iri.")
        return f"{{ SELECT ?iri WHERE {{ {body} }} }}"

    clauses = _split_conjunction_clauses(raw)
    fragments: list[str] = []
    for idx, clause in enumerate(clauses):
        within_m = _WITHIN_RE.match(clause)
        if within_m:
            prop_key, amount_str, unit = within_m.groups()
            amount = int(amount_str)
            unit_l = unit.lower()
            if unit_l == "h":
                delta = timedelta(hours=amount)
            elif unit_l == "w":
                delta = timedelta(weeks=amount)
            elif unit_l == "m":
                delta = timedelta(days=amount * 30)
            else:
                delta = timedelta(days=amount)
            cutoff = (datetime.now(UTC) - delta).isoformat()
            safe_pred = safe_iri(_resolve_filter_prop_iri(prop_key))
            fragments.append(
                f'?iri {safe_pred} ?_wDate{idx} .\n'
                f'  FILTER(STR(?_wDate{idx}) >= "{sparql_escape_string(cutoff)}")'
            )
            continue

        regex_m = _REGEX_OP_RE.match(clause)
        if regex_m:
            prop_key, pattern = regex_m.groups()
            pat = pattern.strip().strip("\"'")
            if prop_key.lower() == "body":
                fragments.append(
                    f'?iri ?_bPred{idx} ?_bVal{idx} .\n'
                    f'  FILTER((STRENDS(STR(?_bPred{idx}), ":body") || STR(?_bPred{idx}) = "urn:sempkm:body") '
                    f'&& REGEX(STR(?_bVal{idx}), "{sparql_escape_string(pat)}", "i"))'
                )
            else:
                safe_pred = safe_iri(_resolve_filter_prop_iri(prop_key))
                fragments.append(
                    f'?iri {safe_pred} ?_rVal{idx} .\n'
                    f'  FILTER(REGEX(STR(?_rVal{idx}), "{sparql_escape_string(pat)}", "i"))'
                )
            continue

        kv_m = _KV_RE.match(clause)
        if kv_m:
            key, val = kv_m.group(1).strip(), kv_m.group(2).strip().strip("\"'")
            if key.lower() in ("type", "rdf:type", "a"):
                t_iri = _resolve_filter_type_iri(val)
                safe_t = safe_iri(t_iri)
                short = val.rsplit("/", 1)[-1].rsplit("#", 1)[-1].rsplit(":", 1)[-1]
                fragments.append(
                    f'?iri a ?_fType{idx} .\n'
                    f'  FILTER(?_fType{idx} = {safe_t} || REPLACE(STR(?_fType{idx}), ".*[/:#]", "") = "{sparql_escape_string(short)}")'
                )
            elif key.lower() in ("tag", "tags", "keywords"):
                fragments.append(
                    f'?iri ?_tPred{idx} ?_tVal{idx} .\n'
                    f'  VALUES ?_tPred{idx} {{ <{_BPKM_NS}tags> <https://schema.org/keywords> }}\n'
                    f'  FILTER(LCASE(STR(?_tVal{idx})) = "{sparql_escape_string(val.lower())}")'
                )
            else:
                safe_pred = safe_iri(_resolve_filter_prop_iri(key))
                fragments.append(
                    f'?iri {safe_pred} ?_pVal{idx} .\n'
                    f'  FILTER(LCASE(STR(?_pVal{idx})) = "{sparql_escape_string(val.lower())}")'
                )
            continue

    return "\n  ".join(fragments)


def match_object_against_filter(
    obj_data: dict[str, Any],
    filter_expr: str | None,
) -> bool:
    """Evaluate an in-memory object dict (types + properties + body) against a filter."""
    raw = (filter_expr or "").strip()
    if not raw or raw in ("*", "all"):
        return True
    if re.search(r"(?:^|\s)OR(?:\s|$)", raw, re.IGNORECASE) or "||" in raw:
        parts = re.split(r"\s+OR\s+|\|\|", raw, flags=re.IGNORECASE)
        return any(match_object_against_filter(obj_data, p) for p in parts)

    types = [str(t) for t in (obj_data.get("types") or ([obj_data["type_iri"]] if obj_data.get("type_iri") else []))]
    props = obj_data.get("properties") or {}

    for clause in _split_conjunction_clauses(raw):
        kv_m = _KV_RE.match(clause)
        if kv_m:
            key, val = kv_m.group(1).strip(), kv_m.group(2).strip().strip("\"'")
            if key.lower() in ("type", "rdf:type", "a"):
                t_iri = _resolve_filter_type_iri(val)
                short = val.rsplit("/", 1)[-1].rsplit("#", 1)[-1].rsplit(":", 1)[-1].lower()
                if not any(
                    t == t_iri or t.rsplit("/", 1)[-1].rsplit("#", 1)[-1].rsplit(":", 1)[-1].lower() == short
                    for t in types
                ):
                    return False
            else:
                pred_iri = _resolve_filter_prop_iri(key)
                vals = props.get(pred_iri) or props.get(key) or []
                if not isinstance(vals, list):
                    vals = [vals]
                if not any(str(v).strip().lower() == val.lower() for v in vals):
                    return False
            continue

        within_m = _WITHIN_RE.match(clause)
        if within_m:
            prop_key, amount_str, unit = within_m.groups()
            amount = int(amount_str)
            unit_l = unit.lower()
            delta = (
                timedelta(hours=amount)
                if unit_l == "h"
                else timedelta(weeks=amount)
                if unit_l == "w"
                else timedelta(days=amount * 30)
                if unit_l == "m"
                else timedelta(days=amount)
            )
            cutoff = (datetime.now(UTC) - delta).isoformat()
            pred_iri = _resolve_filter_prop_iri(prop_key)
            vals = props.get(pred_iri) or props.get(prop_key) or []
            if not isinstance(vals, list):
                vals = [vals]
            if not any(str(v) >= cutoff for v in vals):
                return False
            continue

        regex_m = _REGEX_OP_RE.match(clause)
        if regex_m:
            prop_key, pat = regex_m.groups()
            pat = pat.strip().strip("\"'")
            if prop_key.lower() == "body":
                text = str(obj_data.get("body") or "")
                if not re.search(pat, text, re.IGNORECASE):
                    return False
            else:
                pred_iri = _resolve_filter_prop_iri(prop_key)
                vals = props.get(pred_iri) or props.get(prop_key) or []
                if not isinstance(vals, list):
                    vals = [vals]
                if not any(re.search(pat, str(v), re.IGNORECASE) for v in vals):
                    return False
            continue

        return False

    return True


def _validate_subtree_path_pattern(path_pattern: str) -> str:
    """Validate and normalize a SubtreeSpec ``path_pattern`` safely."""
    if not isinstance(path_pattern, str) or not path_pattern.strip():
        raise ValueError("Subtree path_pattern must be a non-empty string.")
    raw = path_pattern.strip()
    if "\x00" in raw or "%00" in raw.lower() or "\\" in raw:
        raise ValueError(f"Invalid characters in path_pattern: {path_pattern!r}")
    segs = [s for s in raw.split("/") if s]
    for seg in segs:
        if seg in (".", "..") or ".." in seg:
            raise ValueError(f"Path traversal not permitted in path_pattern: {path_pattern!r}")
    return "/" + "/".join(segs) + ("/" if raw.endswith("/") or not segs else "") if segs else "/"


@dataclass
class SubtreeSpec:
    """Configuration for one subtree inside a multi-subtree MountSpec."""

    name: str
    path_pattern: str
    filter: str = "*"
    default_type: str | None = None
    accepts: list[str] = field(default_factory=lambda: ["markdown"])
    frontmatter_mode: str = "passthrough"
    allow_arbitrary_typing: bool = False
    read_only: bool = False
    date_property: str | None = None
    tag_property: str | None = None

    def __post_init__(self) -> None:
        self.name = (self.name or "").strip()
        if not self.name:
            raise ValueError("Subtree name cannot be empty.")
        self.path_pattern = _validate_subtree_path_pattern(self.path_pattern)
        self.filter = (self.filter or "*").strip() or "*"

        if isinstance(self.accepts, str):
            self.accepts = [self.accepts]
        norm_accepts: list[str] = []
        for a in (self.accepts or ["markdown"]):
            val = str(a).strip().lower()
            if val in ("md", "markdown"):
                val = "markdown"
            elif val in ("blob", "blobs", "binary", "file"):
                val = "blob"
            else:
                raise ValueError(
                    f"Invalid accepts value '{a}' in subtree '{self.name}'. "
                    "Must be 'markdown' or 'blob'."
                )
            if val not in norm_accepts:
                norm_accepts.append(val)
        if not norm_accepts:
            raise ValueError(f"Subtree '{self.name}' accepts list cannot be empty.")
        self.accepts = norm_accepts

        fm_mode = (self.frontmatter_mode or "passthrough").strip().lower()
        if fm_mode not in VALID_FRONTMATTER_MODES:
            raise ValueError(
                f"Invalid frontmatter_mode '{self.frontmatter_mode}' in subtree '{self.name}'. "
                f"Must be one of: {', '.join(sorted(VALID_FRONTMATTER_MODES))}."
            )
        self.frontmatter_mode = fm_mode
        self.allow_arbitrary_typing = bool(self.allow_arbitrary_typing)
        self.read_only = bool(self.read_only)

    @property
    def static_prefix(self) -> tuple[str, ...]:
        """Leading non-placeholder path segments (e.g. ('Tasks',) or ('Views', 'HighPriority'))."""
        segs = [s for s in self.path_pattern.strip("/").split("/") if s]
        prefix: list[str] = []
        for seg in segs:
            if "{" in seg or "}" in seg or seg.endswith(".md"):
                break
            prefix.append(seg)
        return tuple(prefix)

    @property
    def dynamic_pattern(self) -> str:
        """Portion of ``path_pattern`` after ``static_prefix`` (e.g. '{YYYY}/{MM}/')."""
        segs = [s for s in self.path_pattern.strip("/").split("/") if s]
        rem = segs[len(self.static_prefix) :]
        # Strip {...} wildcard placeholder if used as shorthand like /Tasks/{...}
        rem = [s for s in rem if s != "{...}"]
        return "/".join(rem)

    @property
    def is_date_subtree(self) -> bool:
        """True if this subtree organizes objects by date placeholders."""
        for m in _SUBTREE_PLACEHOLDER_RE.finditer(self.path_pattern):
            if m.group(1) in _DATE_TOKENS:
                return True
        return False

    @property
    def effective_date_property(self) -> str:
        return self.date_property or "http://purl.org/dc/terms/created"

    @property
    def effective_tag_property(self) -> str:
        return self.tag_property or f"{_BPKM_NS}tags"

    def check_satisfiability(self) -> FilterSatisfiabilityResult:
        return check_filter_satisfiability(
            self.filter,
            default_type=self.default_type,
            read_only=self.read_only,
        )

    def to_dict(self) -> dict[str, Any]:
        sat = self.check_satisfiability()
        return {
            "name": self.name,
            "path_pattern": self.path_pattern,
            "filter": self.filter,
            "default_type": self.default_type,
            "accepts": list(self.accepts),
            "frontmatter_mode": self.frontmatter_mode,
            "allow_arbitrary_typing": self.allow_arbitrary_typing,
            "read_only": self.read_only,
            "date_property": self.date_property,
            "tag_property": self.tag_property,
            "is_date_subtree": self.is_date_subtree,
            "satisfiable": sat.satisfiable,
            "satisfiability_reason": sat.reason,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SubtreeSpec":
        return cls(
            name=data["name"],
            path_pattern=data["path_pattern"],
            filter=data.get("filter", "*"),
            default_type=data.get("default_type"),
            accepts=data.get("accepts", ["markdown"]),
            frontmatter_mode=data.get("frontmatter_mode", "passthrough"),
            allow_arbitrary_typing=bool(data.get("allow_arbitrary_typing", False)),
            read_only=bool(data.get("read_only", False)),
            date_property=data.get("date_property"),
            tag_property=data.get("tag_property"),
        )


def parse_subtrees_json(raw_json: str | None) -> list[SubtreeSpec]:
    """Deserialize ``subtreesJson`` RDF literal into a list of ``SubtreeSpec``."""
    if not raw_json:
        return []
    try:
        items = json.loads(raw_json)
    except Exception:
        return []
    if not isinstance(items, list):
        return []
    result: list[SubtreeSpec] = []
    for item in items:
        if isinstance(item, dict):
            try:
                result.append(SubtreeSpec.from_dict(item))
            except Exception:
                continue
    return result


# ── Data Class ──────────────────────────────────────────────────────

@dataclass
class MountDefinition:
    """Represents a single mount definition."""

    id: str  # UUID string
    name: str
    path: str  # URL-safe prefix for the mount directory
    strategy: str  # registered strategy name, pipe-chain, "template", or "multi-subtree"
    group_by_property: str | None = None
    date_property: str | None = None
    sparql_scope: str = "all"
    scope_query: str | None = None
    type_filter: list[str] | None = None
    filename_template: str | None = None
    path_template: str | None = None
    read_only: bool = False
    created_by: str = ""  # user URN (urn:sempkm:user:{uuid})
    visibility: str = "personal"  # "shared" or "personal"
    created_at: str = ""  # ISO datetime string
    subtrees: list[SubtreeSpec] = field(default_factory=list)
    write_through: bool = False

    @property
    def has_subtrees(self) -> bool:
        """True if this mount defines explicit SubtreeSpec entries."""
        return bool(self.subtrees)

    @property
    def is_write_through(self) -> bool:
        """True if v3 write-through lifecycle (create/delete/move/blobs) is enabled."""
        return bool(self.subtrees) or bool(self.write_through)

    def effective_subtrees(self) -> list[SubtreeSpec]:
        """Return explicit subtrees, or synthesize an equivalent single SubtreeSpec."""
        if self.subtrees:
            return list(self.subtrees)
        # Synthesize backward-compatible view of a legacy single-strategy mount
        filter_parts: list[str] = []
        if self.type_filter and len(self.type_filter) == 1:
            filter_parts.append(f"type={self.type_filter[0]}")
        elif self.sparql_scope and self.sparql_scope != "all":
            filter_parts.append(self.sparql_scope)
        filter_expr = " AND ".join(filter_parts) if filter_parts else "*"

        if self.is_template and self.effective_path_template:
            pattern = "/" + self.effective_path_template.lstrip("/")
        elif self.strategy == "by-date":
            pattern = "/{YYYY}/{MM}/"
        elif self.strategy == "by-type":
            pattern = "/{type}/"
        elif self.strategy == "by-tag":
            pattern = "/{tag}/"
        elif self.strategy == "by-property":
            pattern = "/{property:value}/"
        else:
            pattern = "/"

        return [
            SubtreeSpec(
                name=self.name or self.path,
                path_pattern=pattern,
                filter=filter_expr,
                default_type=self.type_filter[0] if self.type_filter else None,
                accepts=["markdown"],
                frontmatter_mode="passthrough",
                read_only=self.read_only,
                date_property=self.date_property,
                tag_property=self.group_by_property,
            )
        ]

    @property
    def is_template(self) -> bool:
        """True if this mount uses a template-driven path strategy."""
        return self.strategy == "template" or self.strategy.startswith("template:")

    @property
    def effective_path_template(self) -> str | None:
        """Return the effective path template for template-driven mounts."""
        if self.path_template:
            return self.path_template
        if self.strategy.startswith("template:"):
            return self.strategy[len("template:"):]
        return None

    @property
    def strategy_chain(self) -> list[str]:
        """Parse strategy into ordered list. Single = ['by-tag'], chain = ['by-tag', 'by-date']."""
        if self.is_template or self.has_subtrees:
            return [self.strategy]
        return self.strategy.split("|")

    @property
    def is_chain(self) -> bool:
        """True if strategy is a multi-level chain."""
        return "|" in self.strategy and not self.is_template and not self.has_subtrees

    def to_dict(self) -> dict:
        """Serialize to JSON-compatible dict."""
        result: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "path": self.path,
            "strategy": self.strategy,
            "group_by_property": self.group_by_property,
            "date_property": self.date_property,
            "sparql_scope": self.sparql_scope,
            "scope_query": self.scope_query,
            "type_filter": self.type_filter,
            "filename_template": self.filename_template,
            "path_template": self.effective_path_template,
            "read_only": self.read_only,
            "write_through": self.is_write_through,
            "created_by": self.created_by,
            "visibility": self.visibility,
            "created_at": self.created_at,
        }
        if self.subtrees:
            result["subtrees"] = [st.to_dict() for st in self.subtrees]
        chain = self.strategy_chain
        if len(chain) > 1:
            result["strategy_chain"] = chain
        return result


# ── Chain & Strategy Validation Helper ──────────────────────────────

def _validate_strategy_chain(strategy: str, path_template: str | None = None) -> None:
    """Validate a strategy string, including pipe-delimited chains and templates.

    Rules:
    - Accepts registered strategies (``flat``, ``by-type``, ``by-date``,
      ``by-tag``, ``by-property``, ``template``, or ``template:<pattern>``)
    - Maximum 3 levels in a chain; no empty segments
    - Template strategy requires a valid, traversal-safe ``path_template``

    Raises ValueError with a descriptive message on failure.
    """
    from app.vfs.template_strategy import parse_strategy_and_template

    parse_strategy_and_template(strategy, path_template)


# ── Path Validation Helper ───────────────────────────────────────────

def _validate_mount_path(
    path: str,
    client: SyncTriplestoreClient,
    exclude_id: str | None = None,
) -> None:
    """Validate a mount path prefix.

    Checks:
    1. Regex: must match [a-z0-9][a-z0-9-]*
    2. Reserved names: reject _uncategorized and dot-prefixed names
    3. Model conflict: reject if path matches any installed model ID
    4. Uniqueness: reject if another mount already uses this path

    Raises ValueError with a descriptive message on failure.
    """
    # 1. Regex check
    if not _PATH_REGEX.match(path):
        raise ValueError(
            f"Mount path '{path}' is invalid. "
            "Use only lowercase letters, digits, and hyphens. "
            "Must start with a letter or digit."
        )

    # 2. Reserved names
    if path in _RESERVED_PATHS or path.startswith("."):
        raise ValueError(f"Mount path '{path}' is reserved and cannot be used.")

    # 3. Model conflict check: query installed model IDs
    result = client.query(
        """
        SELECT DISTINCT ?modelId FROM <urn:sempkm:models>
        WHERE {
          ?model a <urn:sempkm:MentalModel> ;
                 <urn:sempkm:modelId> ?modelId .
        }
        """
    )
    model_ids = {b["modelId"]["value"] for b in result["results"]["bindings"]}
    if path in model_ids:
        raise ValueError(
            f"Mount path '{path}' conflicts with installed model '{path}'. "
            "Choose a different path prefix."
        )

    # 4. Uniqueness check: query existing mounts for same path
    exclude_filter = ""
    if exclude_id:
        exclude_filter = f"FILTER(?mount != <{NS_MOUNT}{exclude_id}>)"
    result = client.query(
        f"""
        SELECT ?mount FROM <{GRAPH_MOUNTS}>
        WHERE {{
          ?mount <{MOUNT_PATH}> "{path}" .
          {exclude_filter}
        }}
        LIMIT 1
        """
    )
    if result["results"]["bindings"]:
        raise ValueError(
            f"Mount path '{path}' is already in use by another mount."
        )


# ── Sync Mount Service ──────────────────────────────────────────────

class SyncMountService:
    """Synchronous CRUD operations for mount definitions in the triplestore.

    All methods use SyncTriplestoreClient for WSGI thread compatibility.
    """

    def __init__(self, client: SyncTriplestoreClient) -> None:
        self._client = client

    def list_mounts(self, user_iri: str) -> list[MountDefinition]:
        """List all mounts visible to the given user.

        Returns shared mounts plus personal mounts owned by the user.
        """
        result = self._client.query(
            f"""
            SELECT ?mount ?name ?path ?strategy ?groupByProp ?dateProp
                   ?scope ?scopeQuery ?createdBy ?visibility ?createdAt
                   ?filenameTemplate ?pathTemplate ?readOnly ?subtreesJson ?writeThrough
            FROM <{GRAPH_MOUNTS}>
            WHERE {{
              ?mount a <{NS_SEMPKM}MountSpec> ;
                     <{MOUNT_NAME}> ?name ;
                     <{MOUNT_PATH}> ?path ;
                     <{DIRECTORY_STRATEGY}> ?strategy ;
                     <{CREATED_BY}> ?createdBy ;
                     <{VISIBILITY}> ?visibility .
              OPTIONAL {{ ?mount <{GROUP_BY_PROPERTY}> ?groupByProp }}
              OPTIONAL {{ ?mount <{DATE_PROPERTY}> ?dateProp }}
              OPTIONAL {{ ?mount <{SPARQL_SCOPE}> ?scope }}
              OPTIONAL {{ ?mount <{SCOPE_QUERY}> ?scopeQuery }}
              OPTIONAL {{ ?mount <{CREATED_AT}> ?createdAt }}
              OPTIONAL {{ ?mount <{FILENAME_TEMPLATE}> ?filenameTemplate }}
              OPTIONAL {{ ?mount <{PATH_TEMPLATE}> ?pathTemplate }}
              OPTIONAL {{ ?mount <{READ_ONLY}> ?readOnly }}
              OPTIONAL {{ ?mount <{SUBTREES_JSON}> ?subtreesJson }}
              OPTIONAL {{ ?mount <{WRITE_THROUGH}> ?writeThrough }}
              FILTER(
                ?visibility = "shared" ||
                ?createdBy = <{user_iri}>
              )
            }}
            ORDER BY ?name
            """
        )

        # Fetch type_filter triples for all mounts in one query
        tf_result = self._client.query(
            f"""
            SELECT ?mount ?tf
            FROM <{GRAPH_MOUNTS}>
            WHERE {{ ?mount <{TYPE_FILTER}> ?tf }}
            """
        )
        type_filters_map: dict[str, list[str]] = {}
        for tf_b in tf_result["results"]["bindings"]:
            m_iri = tf_b["mount"]["value"]
            type_filters_map.setdefault(m_iri, []).append(tf_b["tf"]["value"])

        mounts = []
        for b in result["results"]["bindings"]:
            mount = self._binding_to_mount(b)
            mount_iri = b["mount"]["value"]
            mount.type_filter = type_filters_map.get(mount_iri) or None
            mounts.append(mount)
        return mounts

    def get_mount_by_id(self, mount_id: str) -> MountDefinition | None:
        """Get a single mount definition by its UUID."""
        mount_iri = f"{NS_MOUNT}{mount_id}"
        result = self._client.query(
            f"""
            SELECT ?name ?path ?strategy ?groupByProp ?dateProp
                   ?scope ?scopeQuery ?createdBy ?visibility ?createdAt
                   ?filenameTemplate ?pathTemplate ?readOnly ?subtreesJson ?writeThrough
                   (GROUP_CONCAT(DISTINCT ?tf; separator="|") AS ?typeFilters)
            FROM <{GRAPH_MOUNTS}>
            WHERE {{
              <{mount_iri}> a <{NS_SEMPKM}MountSpec> ;
                            <{MOUNT_NAME}> ?name ;
                            <{MOUNT_PATH}> ?path ;
                            <{DIRECTORY_STRATEGY}> ?strategy ;
                            <{CREATED_BY}> ?createdBy ;
                            <{VISIBILITY}> ?visibility .
              OPTIONAL {{ <{mount_iri}> <{GROUP_BY_PROPERTY}> ?groupByProp }}
              OPTIONAL {{ <{mount_iri}> <{DATE_PROPERTY}> ?dateProp }}
              OPTIONAL {{ <{mount_iri}> <{SPARQL_SCOPE}> ?scope }}
              OPTIONAL {{ <{mount_iri}> <{SCOPE_QUERY}> ?scopeQuery }}
              OPTIONAL {{ <{mount_iri}> <{CREATED_AT}> ?createdAt }}
              OPTIONAL {{ <{mount_iri}> <{TYPE_FILTER}> ?tf }}
              OPTIONAL {{ <{mount_iri}> <{FILENAME_TEMPLATE}> ?filenameTemplate }}
              OPTIONAL {{ <{mount_iri}> <{PATH_TEMPLATE}> ?pathTemplate }}
              OPTIONAL {{ <{mount_iri}> <{READ_ONLY}> ?readOnly }}
              OPTIONAL {{ <{mount_iri}> <{SUBTREES_JSON}> ?subtreesJson }}
              OPTIONAL {{ <{mount_iri}> <{WRITE_THROUGH}> ?writeThrough }}
            }}
            GROUP BY ?name ?path ?strategy ?groupByProp ?dateProp
                     ?scope ?scopeQuery ?createdBy ?visibility ?createdAt
                     ?filenameTemplate ?pathTemplate ?readOnly ?subtreesJson ?writeThrough
            LIMIT 1
            """
        )
        bindings = result["results"]["bindings"]
        if not bindings:
            return None

        b = bindings[0]
        tf_raw = b.get("typeFilters", {}).get("value", "")
        type_filter = [s for s in tf_raw.split("|") if s] or None
        read_only_raw = str(b.get("readOnly", {}).get("value", "")).lower()
        write_through_raw = str(b.get("writeThrough", {}).get("value", "")).lower()
        subtrees = parse_subtrees_json(b.get("subtreesJson", {}).get("value"))
        return MountDefinition(
            id=mount_id,
            name=b["name"]["value"],
            path=b["path"]["value"],
            strategy=b["strategy"]["value"],
            group_by_property=b.get("groupByProp", {}).get("value"),
            date_property=b.get("dateProp", {}).get("value"),
            sparql_scope=b.get("scope", {}).get("value", "all"),
            scope_query=b.get("scopeQuery", {}).get("value"),
            type_filter=type_filter,
            filename_template=b.get("filenameTemplate", {}).get("value"),
            path_template=b.get("pathTemplate", {}).get("value"),
            read_only=(read_only_raw == "true"),
            created_by=b["createdBy"]["value"],
            visibility=b["visibility"]["value"],
            created_at=b.get("createdAt", {}).get("value", ""),
            subtrees=subtrees,
            write_through=(write_through_raw == "true" or bool(subtrees)),
        )

    def get_mount_by_prefix(self, prefix: str) -> MountDefinition | None:
        """Get a mount definition by its path prefix. Used by provider dispatch."""
        result = self._client.query(
            f"""
            SELECT ?mount ?name ?strategy ?groupByProp ?dateProp
                   ?scope ?scopeQuery ?createdBy ?visibility ?createdAt
                   ?filenameTemplate ?pathTemplate ?readOnly ?subtreesJson ?writeThrough
                   (GROUP_CONCAT(DISTINCT ?tf; separator="|") AS ?typeFilters)
            FROM <{GRAPH_MOUNTS}>
            WHERE {{
              ?mount a <{NS_SEMPKM}MountSpec> ;
                     <{MOUNT_NAME}> ?name ;
                     <{MOUNT_PATH}> "{prefix}" ;
                     <{DIRECTORY_STRATEGY}> ?strategy ;
                     <{CREATED_BY}> ?createdBy ;
                     <{VISIBILITY}> ?visibility .
              OPTIONAL {{ ?mount <{GROUP_BY_PROPERTY}> ?groupByProp }}
              OPTIONAL {{ ?mount <{DATE_PROPERTY}> ?dateProp }}
              OPTIONAL {{ ?mount <{SPARQL_SCOPE}> ?scope }}
              OPTIONAL {{ ?mount <{SCOPE_QUERY}> ?scopeQuery }}
              OPTIONAL {{ ?mount <{CREATED_AT}> ?createdAt }}
              OPTIONAL {{ ?mount <{TYPE_FILTER}> ?tf }}
              OPTIONAL {{ ?mount <{FILENAME_TEMPLATE}> ?filenameTemplate }}
              OPTIONAL {{ ?mount <{PATH_TEMPLATE}> ?pathTemplate }}
              OPTIONAL {{ ?mount <{READ_ONLY}> ?readOnly }}
              OPTIONAL {{ ?mount <{SUBTREES_JSON}> ?subtreesJson }}
              OPTIONAL {{ ?mount <{WRITE_THROUGH}> ?writeThrough }}
            }}
            GROUP BY ?mount ?name ?strategy ?groupByProp ?dateProp
                     ?scope ?scopeQuery ?createdBy ?visibility ?createdAt
                     ?filenameTemplate ?pathTemplate ?readOnly ?subtreesJson ?writeThrough
            LIMIT 1
            """
        )
        bindings = result["results"]["bindings"]
        if not bindings:
            return None

        b = bindings[0]
        mount_iri = b["mount"]["value"]
        mount_id = mount_iri.replace(NS_MOUNT, "") if mount_iri.startswith(NS_MOUNT) else mount_iri
        tf_raw = b.get("typeFilters", {}).get("value", "")
        type_filter = [s for s in tf_raw.split("|") if s] or None
        read_only_raw = str(b.get("readOnly", {}).get("value", "")).lower()
        write_through_raw = str(b.get("writeThrough", {}).get("value", "")).lower()
        subtrees = parse_subtrees_json(b.get("subtreesJson", {}).get("value"))
        return MountDefinition(
            id=mount_id,
            name=b["name"]["value"],
            path=prefix,
            strategy=b["strategy"]["value"],
            group_by_property=b.get("groupByProp", {}).get("value"),
            date_property=b.get("dateProp", {}).get("value"),
            sparql_scope=b.get("scope", {}).get("value", "all"),
            scope_query=b.get("scopeQuery", {}).get("value"),
            type_filter=type_filter,
            filename_template=b.get("filenameTemplate", {}).get("value"),
            path_template=b.get("pathTemplate", {}).get("value"),
            read_only=(read_only_raw == "true"),
            created_by=b["createdBy"]["value"],
            visibility=b["visibility"]["value"],
            created_at=b.get("createdAt", {}).get("value", ""),
            subtrees=subtrees,
            write_through=(write_through_raw == "true" or bool(subtrees)),
        )

    def create_mount(self, mount: MountDefinition) -> MountDefinition:
        """Create a new mount definition.

        Generates UUID and timestamp, validates path, and inserts RDF triples.
        Raises ValueError on validation failure.
        """
        from app.vfs.template_strategy import parse_strategy_and_template

        # Generate ID and timestamp
        mount.id = str(uuid.uuid4())
        mount.created_at = datetime.now(UTC).isoformat()

        # Validate strategy unless multi-subtree mount
        if mount.has_subtrees:
            if not mount.strategy:
                mount.strategy = "multi-subtree"
            mount.write_through = True
        else:
            mount.strategy, mount.path_template = parse_strategy_and_template(
                mount.strategy, mount.path_template
            )

        # Validate path
        _validate_mount_path(mount.path, self._client)

        # Build INSERT DATA
        mount_iri = f"{NS_MOUNT}{mount.id}"
        triples = [
            f'<{mount_iri}> a <{NS_SEMPKM}MountSpec>',
            f'<{mount_iri}> <{MOUNT_NAME}> "{sparql_escape_string(mount.name)}"',
            f'<{mount_iri}> <{MOUNT_PATH}> "{sparql_escape_string(mount.path)}"',
            f'<{mount_iri}> <{DIRECTORY_STRATEGY}> "{sparql_escape_string(mount.strategy)}"',
            f'<{mount_iri}> <{CREATED_BY}> <{mount.created_by}>',
            f'<{mount_iri}> <{VISIBILITY}> "{sparql_escape_string(mount.visibility)}"',
            f'<{mount_iri}> <{CREATED_AT}> "{sparql_escape_string(mount.created_at)}"^^<http://www.w3.org/2001/XMLSchema#dateTime>',
        ]
        if mount.group_by_property:
            triples.append(
                f'<{mount_iri}> <{GROUP_BY_PROPERTY}> {safe_iri(mount.group_by_property)}'
            )
        if mount.date_property:
            triples.append(
                f'<{mount_iri}> <{DATE_PROPERTY}> {safe_iri(mount.date_property)}'
            )
        if mount.sparql_scope and mount.sparql_scope != "all":
            triples.append(
                f'<{mount_iri}> <{SPARQL_SCOPE}> "{sparql_escape_string(mount.sparql_scope)}"'
            )
        if mount.scope_query:
            triples.append(
                f'<{mount_iri}> <{SCOPE_QUERY}> {safe_iri(mount.scope_query)}'
            )
        if mount.type_filter:
            for tf_iri in mount.type_filter:
                triples.append(
                    f'<{mount_iri}> <{TYPE_FILTER}> {safe_iri(tf_iri)}'
                )
        if mount.filename_template:
            triples.append(
                f'<{mount_iri}> <{FILENAME_TEMPLATE}> "{sparql_escape_string(mount.filename_template)}"'
            )
        if mount.path_template:
            triples.append(
                f'<{mount_iri}> <{PATH_TEMPLATE}> "{sparql_escape_string(mount.path_template)}"'
            )
        if mount.read_only:
            triples.append(
                f'<{mount_iri}> <{READ_ONLY}> "true"^^<http://www.w3.org/2001/XMLSchema#boolean>'
            )
        if mount.subtrees:
            serialized = json.dumps([st.to_dict() for st in mount.subtrees], ensure_ascii=False)
            triples.append(
                f'<{mount_iri}> <{SUBTREES_JSON}> "{sparql_escape_string(serialized)}"'
            )
        if mount.is_write_through:
            triples.append(
                f'<{mount_iri}> <{WRITE_THROUGH}> "true"^^<http://www.w3.org/2001/XMLSchema#boolean>'
            )

        sparql = f"""
        INSERT DATA {{
          GRAPH <{GRAPH_MOUNTS}> {{
            {' .\n            '.join(triples)} .
          }}
        }}
        """
        self._client.update(sparql)

        # Invalidate cache
        from app.vfs.cache import clear_mount_cache
        clear_mount_cache()

        return mount

    def update_mount(self, mount_id: str, updates: dict) -> MountDefinition:
        """Update a mount definition.

        Deletes all existing triples for the mount and re-inserts with updates applied.
        Returns the updated MountDefinition or raises ValueError.
        """
        from app.vfs.template_strategy import parse_strategy_and_template

        existing = self.get_mount_by_id(mount_id)
        if existing is None:
            raise ValueError(f"Mount '{mount_id}' not found.")

        # Apply updates
        if "name" in updates:
            existing.name = updates["name"]
        if "path" in updates:
            existing.path = updates["path"]
        if "strategy" in updates:
            existing.strategy = updates["strategy"]
        if "group_by_property" in updates:
            existing.group_by_property = updates["group_by_property"]
        if "date_property" in updates:
            existing.date_property = updates["date_property"]
        if "sparql_scope" in updates:
            existing.sparql_scope = updates["sparql_scope"]
        if "scope_query" in updates:
            existing.scope_query = updates["scope_query"]
        if "type_filter" in updates:
            existing.type_filter = updates["type_filter"]
        if "filename_template" in updates:
            existing.filename_template = updates["filename_template"]
        if "path_template" in updates:
            existing.path_template = updates["path_template"]
        if "read_only" in updates and updates["read_only"] is not None:
            existing.read_only = bool(updates["read_only"])
        if "visibility" in updates:
            existing.visibility = updates["visibility"]
        if "subtrees" in updates and updates["subtrees"] is not None:
            existing.subtrees = [
                st if isinstance(st, SubtreeSpec) else SubtreeSpec.from_dict(st)
                for st in updates["subtrees"]
            ]
        if "write_through" in updates and updates["write_through"] is not None:
            existing.write_through = bool(updates["write_through"])

        if existing.has_subtrees:
            if not existing.strategy:
                existing.strategy = "multi-subtree"
            existing.write_through = True
        else:
            # Validate strategy if changed (supports pipe-delimited chains & templates)
            existing.strategy, existing.path_template = parse_strategy_and_template(
                existing.strategy, existing.path_template
            )

        # Validate path if changed
        if "path" in updates:
            _validate_mount_path(existing.path, self._client, exclude_id=mount_id)

        # Delete old triples then insert new ones
        mount_iri = f"{NS_MOUNT}{mount_id}"
        delete_sparql = f"""
        DELETE WHERE {{
          GRAPH <{GRAPH_MOUNTS}> {{
            <{mount_iri}> ?p ?o .
          }}
        }}
        """
        self._client.update(delete_sparql)

        # Re-insert with updated values
        triples = [
            f'<{mount_iri}> a <{NS_SEMPKM}MountSpec>',
            f'<{mount_iri}> <{MOUNT_NAME}> "{sparql_escape_string(existing.name)}"',
            f'<{mount_iri}> <{MOUNT_PATH}> "{sparql_escape_string(existing.path)}"',
            f'<{mount_iri}> <{DIRECTORY_STRATEGY}> "{sparql_escape_string(existing.strategy)}"',
            f'<{mount_iri}> <{CREATED_BY}> <{existing.created_by}>',
            f'<{mount_iri}> <{VISIBILITY}> "{sparql_escape_string(existing.visibility)}"',
            f'<{mount_iri}> <{CREATED_AT}> "{sparql_escape_string(existing.created_at)}"^^<http://www.w3.org/2001/XMLSchema#dateTime>',
        ]
        if existing.group_by_property:
            triples.append(
                f'<{mount_iri}> <{GROUP_BY_PROPERTY}> {safe_iri(existing.group_by_property)}'
            )
        if existing.date_property:
            triples.append(
                f'<{mount_iri}> <{DATE_PROPERTY}> {safe_iri(existing.date_property)}'
            )
        if existing.sparql_scope and existing.sparql_scope != "all":
            triples.append(
                f'<{mount_iri}> <{SPARQL_SCOPE}> "{sparql_escape_string(existing.sparql_scope)}"'
            )
        if existing.scope_query:
            triples.append(
                f'<{mount_iri}> <{SCOPE_QUERY}> {safe_iri(existing.scope_query)}'
            )
        if existing.type_filter:
            for tf_iri in existing.type_filter:
                triples.append(
                    f'<{mount_iri}> <{TYPE_FILTER}> {safe_iri(tf_iri)}'
                )
        if existing.filename_template:
            triples.append(
                f'<{mount_iri}> <{FILENAME_TEMPLATE}> "{sparql_escape_string(existing.filename_template)}"'
            )
        if existing.path_template:
            triples.append(
                f'<{mount_iri}> <{PATH_TEMPLATE}> "{sparql_escape_string(existing.path_template)}"'
            )
        if existing.read_only:
            triples.append(
                f'<{mount_iri}> <{READ_ONLY}> "true"^^<http://www.w3.org/2001/XMLSchema#boolean>'
            )
        if existing.subtrees:
            serialized = json.dumps([st.to_dict() for st in existing.subtrees], ensure_ascii=False)
            triples.append(
                f'<{mount_iri}> <{SUBTREES_JSON}> "{sparql_escape_string(serialized)}"'
            )
        if existing.is_write_through:
            triples.append(
                f'<{mount_iri}> <{WRITE_THROUGH}> "true"^^<http://www.w3.org/2001/XMLSchema#boolean>'
            )

        insert_sparql = f"""
        INSERT DATA {{
          GRAPH <{GRAPH_MOUNTS}> {{
            {' .\n            '.join(triples)} .
          }}
        }}
        """
        self._client.update(insert_sparql)

        # Invalidate cache
        from app.vfs.cache import clear_mount_cache
        clear_mount_cache()

        return existing

    def delete_mount(self, mount_id: str) -> bool:
        """Delete a mount definition. Returns True if deleted, False if not found."""
        existing = self.get_mount_by_id(mount_id)
        if existing is None:
            return False

        mount_iri = f"{NS_MOUNT}{mount_id}"
        sparql = f"""
        DELETE WHERE {{
          GRAPH <{GRAPH_MOUNTS}> {{
            <{mount_iri}> ?p ?o .
          }}
        }}
        """
        self._client.update(sparql)

        # Invalidate cache
        from app.vfs.cache import clear_mount_cache
        clear_mount_cache()

        return True

    # ── Internal helpers ────────────────────────────────────────────

    def _binding_to_mount(self, b: dict) -> MountDefinition:
        """Convert a SPARQL result binding to a MountDefinition."""
        mount_iri = b["mount"]["value"]
        mount_id = (
            mount_iri.replace(NS_MOUNT, "")
            if mount_iri.startswith(NS_MOUNT)
            else mount_iri
        )
        read_only_raw = str(b.get("readOnly", {}).get("value", "")).lower()
        write_through_raw = str(b.get("writeThrough", {}).get("value", "")).lower()
        subtrees = parse_subtrees_json(b.get("subtreesJson", {}).get("value"))
        return MountDefinition(
            id=mount_id,
            name=b["name"]["value"],
            path=b["path"]["value"],
            strategy=b["strategy"]["value"],
            group_by_property=b.get("groupByProp", {}).get("value"),
            date_property=b.get("dateProp", {}).get("value"),
            sparql_scope=b.get("scope", {}).get("value", "all"),
            scope_query=b.get("scopeQuery", {}).get("value"),
            filename_template=b.get("filenameTemplate", {}).get("value"),
            path_template=b.get("pathTemplate", {}).get("value"),
            read_only=(read_only_raw == "true"),
            created_by=b["createdBy"]["value"],
            visibility=b["visibility"]["value"],
            created_at=b.get("createdAt", {}).get("value", ""),
            subtrees=subtrees,
            write_through=(write_through_raw == "true" or bool(subtrees)),
        )
