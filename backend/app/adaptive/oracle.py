"""Spec Validator Oracle for SemPKM adaptive UI specs.

Validates ViewSpec, DashboardSpec, WorkflowSpec, and ContextRule payloads
against:
1. Structural & type invariants (valid renderer types, block types, step types).
2. SPARQL syntax & read-only enforcement via rdflib's SPARQL parser/algebra.
3. SELECT projection coverage of declared columns & chart variables.
4. Installed OWL/SHACL schema conformance (classes & predicates).
5. Optional RDF4J dry-run probe for ViewSpecs.
6. Deterministic plain-language query reading summarizing target type,
   selected fields, joins, filters, grouping, and ordering.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

from rdflib import Graph, Literal, URIRef, Variable
from rdflib.namespace import OWL, RDF, RDFS, SH
from rdflib.plugins.sparql.algebra import translateQuery
from rdflib.plugins.sparql.parser import parseQuery

from app.dashboard.models import VALID_LAYOUTS
from app.dashboard.registry import BLOCK_REGISTRY
from app.rdf.namespaces import COMMON_PREFIXES, GIST_GRAPH, MODELS_GRAPH, USER_TYPES_GRAPH
from app.sparql.builder import safe_iri
from app.sparql.client import scope_to_current_graph
from app.workflow.models import VALID_STEP_TYPES

logger = logging.getLogger(__name__)

VALID_VIEW_RENDERERS: frozenset[str] = frozenset({
    "table",
    "card",
    "graph",
    "graph-3d",
    "kanban",
    "calendar",
    "map",
    "timeline",
    "quadrant",
    "bmc",
    "okr",
    "decision-matrix",
    "tree",
})

# Built-in RDF/RDFS/OWL vocabulary terms always valid in SPARQL queries
BUILTIN_CLASSES: frozenset[str] = frozenset({
    str(OWL.Thing),
    str(RDFS.Resource),
    str(OWL.Class),
    str(RDFS.Class),
})

BUILTIN_PREDICATES: frozenset[str] = frozenset({
    str(RDF.type),
    str(RDFS.label),
    str(RDFS.comment),
    str(RDFS.subClassOf),
    str(RDFS.subPropertyOf),
    str(RDFS.domain),
    str(RDFS.range),
    str(OWL.sameAs),
    "urn:sempkm:vocab:body",
    "urn:sempkm:body",
})

_SPARQL_NON_CODE_RE = re.compile(
    r'"""(?:[^"\\]|\\.|"(?!""))*"""'
    r"|'''(?:[^'\\]|\\.|'(?!''))*'''"
    r'|"(?:[^"\\\r\n]|\\.)*"'
    r"|'(?:[^'\\\r\n]|\\.)*'"
    r"|<[^<>\s\"{}|\\^`]*>"
    r"|#[^\r\n]*",
    re.DOTALL,
)
_PROLOGUE_DECL_RE = re.compile(
    r"^\s*(?:BASE\s+<[^>]*>|PREFIX\s+[A-Za-z0-9_.-]*:\s*<[^>]*>)\s*",
    re.IGNORECASE,
)
_UPDATE_KW_RE = re.compile(
    r"^(INSERT|DELETE|DROP|CLEAR|LOAD|CREATE|COPY|MOVE|ADD)\b",
    re.IGNORECASE,
)


def _is_sparql_update_query(query_text: str) -> bool:
    """Return True if *query_text* starts with a SPARQL Update keyword after comments/prologue."""
    # Remove # comments while preserving <IRI> and string literals untouched
    def _strip_comment(m: re.Match[str]) -> str:
        tok = m.group(0)
        return " " if tok.startswith("#") else tok

    cleaned = _SPARQL_NON_CODE_RE.sub(_strip_comment, query_text).lstrip()
    while True:
        m = _PROLOGUE_DECL_RE.match(cleaned)
        if not m:
            break
        cleaned = cleaned[m.end():]
    return bool(_UPDATE_KW_RE.match(cleaned))

_PREFIX_DECL_RE = re.compile(r"^\s*PREFIX\s+([A-Za-z0-9_-]*):", re.IGNORECASE | re.MULTILINE)


@dataclass
class OracleIssue:
    """Single validation issue emitted by SpecOracle."""

    code: str
    message: str
    severity: str = "error"  # "error" | "warning" | "info"
    path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
            "path": self.path,
        }


@dataclass
class SchemaContext:
    """Known OWL/SHACL classes, predicates, views, dashboards, and prefixes."""

    classes: set[str] = field(default_factory=set)
    predicates: set[str] = field(default_factory=set)
    view_iris: set[str] = field(default_factory=set)
    dashboard_ids: set[str] = field(default_factory=set)
    prefixes: dict[str, str] = field(default_factory=lambda: dict(COMMON_PREFIXES))
    labels: dict[str, str] = field(default_factory=dict)
    schema_loaded: bool = False


@dataclass
class OracleResult:
    """Full validation report returned by SpecOracle."""

    valid: bool
    spec_kind: str
    issues: list[OracleIssue] = field(default_factory=list)
    projected_variables: list[str] = field(default_factory=list)
    referenced_classes: list[str] = field(default_factory=list)
    referenced_predicates: list[str] = field(default_factory=list)
    unknown_classes: list[str] = field(default_factory=list)
    unknown_predicates: list[str] = field(default_factory=list)
    plain_language_reading: str = ""
    semantic_gaps: list[dict[str, Any]] = field(default_factory=list)
    dry_run_ok: bool | None = None
    dry_run_row_count: int | None = None
    dry_run_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "spec_kind": self.spec_kind,
            "issues": [i.to_dict() for i in self.issues],
            "projected_variables": self.projected_variables,
            "referenced_classes": self.referenced_classes,
            "referenced_predicates": self.referenced_predicates,
            "unknown_classes": self.unknown_classes,
            "unknown_predicates": self.unknown_predicates,
            "plain_language_reading": self.plain_language_reading,
            "semantic_gaps": self.semantic_gaps,
            "dry_run_ok": self.dry_run_ok,
            "dry_run_row_count": self.dry_run_row_count,
            "dry_run_error": self.dry_run_error,
        }


def _local_name(iri: str) -> str:
    """Extract a readable short name from a full IRI."""
    for sep in ("#", "/", ":"):
        idx = iri.rfind(sep)
        if 0 <= idx < len(iri) - 1:
            return iri[idx + 1:]
    return iri


def _humanize_name(name: str) -> str:
    """Turn camelCase/snake_case/kebab-case identifier into readable words."""
    if not name:
        return ""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    spaced = spaced.replace("_", " ").replace("-", " ").strip()
    return spaced


def extract_schema_terms_from_graphs(
    ontology: Graph | None = None,
    shapes: Graph | None = None,
    prefixes: dict[str, str] | None = None,
) -> SchemaContext:
    """Build a SchemaContext directly from rdflib ontology and shapes graphs."""
    ctx = SchemaContext(
        prefixes={**COMMON_PREFIXES, **(prefixes or {})},
        schema_loaded=True,
    )

    if ontology is not None:
        for cls_type in (OWL.Class, RDFS.Class):
            for s in ontology.subjects(RDF.type, cls_type):
                if isinstance(s, URIRef):
                    iri = str(s)
                    ctx.classes.add(iri)
                    lbl = ontology.value(s, RDFS.label)
                    if isinstance(lbl, Literal):
                        ctx.labels[iri] = str(lbl)

        for prop_type in (
            OWL.ObjectProperty,
            OWL.DatatypeProperty,
            OWL.AnnotationProperty,
            RDF.Property,
        ):
            for s in ontology.subjects(RDF.type, prop_type):
                if isinstance(s, URIRef):
                    iri = str(s)
                    ctx.predicates.add(iri)
                    lbl = ontology.value(s, RDFS.label)
                    if isinstance(lbl, Literal):
                        ctx.labels[iri] = str(lbl)

    if shapes is not None:
        for _, _, target_cls in shapes.triples((None, SH.targetClass, None)):
            if isinstance(target_cls, URIRef):
                ctx.classes.add(str(target_cls))
        for prop_shape, _, path_obj in shapes.triples((None, SH.path, None)):
            if isinstance(path_obj, URIRef):
                iri = str(path_obj)
                ctx.predicates.add(iri)
                name_lit = shapes.value(prop_shape, SH.name)
                if isinstance(name_lit, Literal) and iri not in ctx.labels:
                    ctx.labels[iri] = str(name_lit)

    return ctx


def _prepend_missing_prefixes(query_text: str, prefixes: dict[str, str]) -> str:
    """Prepend missing PREFIX declarations so rdflib can parse prefixed queries."""
    declared = {m.group(1) for m in _PREFIX_DECL_RE.finditer(query_text)}
    lines: list[str] = []
    for prefix, uri in prefixes.items():
        if prefix not in declared:
            lines.append(f"PREFIX {prefix}: <{uri}>")
    if not lines:
        return query_text
    return "\n".join(lines) + "\n" + query_text


def _format_expr(expr: Any, labels: dict[str, str] | None = None) -> str:
    """Format an rdflib SPARQL algebra expression into concise readable text."""
    if expr is None:
        return ""
    if isinstance(expr, Variable):
        return f"?{expr}"
    if isinstance(expr, URIRef):
        iri = str(expr)
        return (labels or {}).get(iri, _local_name(iri))
    if isinstance(expr, Literal):
        val = str(expr)
        return f'"{val}"' if isinstance(expr.toPython(), str) else val

    name = getattr(expr, "name", "")
    if name == "RelationalExpression":
        left = _format_expr(expr.get("expr"), labels)
        op = expr.get("op", "=")
        if "other" in expr:
            right = _format_expr(expr.get("other"), labels)
            return f"{left} {op} {right}"
        if "list" in expr:
            items = ", ".join(_format_expr(x, labels) for x in (expr.get("list") or []))
            return f"{left} {op} ({items})"
        return f"{left} {op}"
    if name == "ConditionalAndExpression":
        parts = [_format_expr(expr.get("expr"), labels)]
        parts.extend(_format_expr(o, labels) for o in (expr.get("other") or []))
        return " and ".join(p for p in parts if p)
    if name == "ConditionalOrExpression":
        parts = [_format_expr(expr.get("expr"), labels)]
        parts.extend(_format_expr(o, labels) for o in (expr.get("other") or []))
        return " or ".join(p for p in parts if p)
    if name == "UnaryNot":
        return f"not ({_format_expr(expr.get('expr'), labels)})"
    if name.startswith("Builtin_"):
        fn_name = name.replace("Builtin_", "")
        args = []
        for k in ("arg", "arg1", "arg2", "text", "pattern", "expr"):
            if k in expr and expr[k] is not None:
                args.append(_format_expr(expr[k], labels))
        return f"{fn_name}({', '.join(args)})"
    return str(name or expr)


@dataclass
class _SparqlAnalysis:
    query_form: str = "SELECT"
    select_star: bool = False
    projected_vars: list[str] = field(default_factory=list)
    referenced_classes: list[str] = field(default_factory=list)
    referenced_predicates: list[str] = field(default_factory=list)
    joins: list[str] = field(default_factory=list)
    filters: list[str] = field(default_factory=list)
    group_by: list[str] = field(default_factory=list)
    aggregates: list[str] = field(default_factory=list)
    order_by: list[str] = field(default_factory=list)
    limit: int | None = None
    required_triples: list[tuple[str, str, str]] = field(default_factory=list)
    optional_triples: list[tuple[str, str, str]] = field(default_factory=list)
    subject_var: str = "s"


def _term_repr(term: Any) -> str:
    if isinstance(term, Variable):
        return f"?{term}"
    if isinstance(term, URIRef):
        return f"<{term}>"
    return str(term)


def _analyze_algebra(alg: Any, labels: dict[str, str] | None = None) -> _SparqlAnalysis:
    """Walk an rdflib translated Query algebra and extract structural facets."""
    info = _SparqlAnalysis()
    root = alg.algebra
    root_name = getattr(root, "name", "")

    if root_name == "ConstructQuery":
        info.query_form = "CONSTRUCT"
    elif root_name == "AskQuery":
        info.query_form = "ASK"
    elif root_name == "DescribeQuery":
        info.query_form = "DESCRIBE"
    else:
        info.query_form = "SELECT"

    pv = root.get("PV") if hasattr(root, "get") else None
    if pv is not None:
        info.projected_vars = [str(v) for v in pv]

    classes_seen: list[str] = []
    preds_seen: list[str] = []

    def _add_cls(iri: str) -> None:
        if iri not in classes_seen:
            classes_seen.append(iri)

    def _add_pred(iri: str) -> None:
        if iri not in preds_seen:
            preds_seen.append(iri)

    def _walk(node: Any, in_optional: bool = False) -> None:
        if node is None:
            return
        if isinstance(node, (list, tuple)):
            for item in node:
                _walk(item, in_optional=in_optional)
            return
        if not isinstance(node, dict):
            return

        nname = getattr(node, "name", "")

        if nname == "Project":
            node_pv = node.get("PV")
            if node_pv is not None and not info.projected_vars:
                info.projected_vars = [str(v) for v in node_pv]
        elif nname == "BGP":
            for s, p, o in node.get("triples") or []:
                triple_tup = (_term_repr(s), _term_repr(p), _term_repr(o))
                if in_optional:
                    info.optional_triples.append(triple_tup)
                else:
                    info.required_triples.append(triple_tup)
                if isinstance(p, URIRef):
                    if p == RDF.type:
                        if isinstance(o, URIRef):
                            _add_cls(str(o))
                        if isinstance(s, Variable) and not in_optional:
                            info.subject_var = str(s)
                    else:
                        p_iri = str(p)
                        _add_pred(p_iri)
                        # Record join if subject is not ?s (multi-hop link) or inside OPTIONAL
                        p_label = (labels or {}).get(p_iri, _humanize_name(_local_name(p_iri)))
                        if isinstance(s, Variable) and str(s) != "s":
                            desc = f"linked via {p_label} (?{s})"
                            if in_optional:
                                desc = f"optional {desc}"
                            if desc not in info.joins:
                                info.joins.append(desc)
                        elif in_optional:
                            desc = f"optional {p_label}"
                            if desc not in info.joins:
                                info.joins.append(desc)
        elif nname == "LeftJoin":
            _walk(node.get("p1"), in_optional=in_optional)
            _walk(node.get("p2"), in_optional=True)
            expr = node.get("expr")
            if expr is not None and getattr(expr, "name", "") != "TrueFilter":
                ftxt = _format_expr(expr, labels)
                if ftxt and ftxt not in info.filters:
                    info.filters.append(ftxt)
            return
        elif nname == "Filter":
            ftxt = _format_expr(node.get("expr"), labels)
            if ftxt and ftxt not in info.filters:
                info.filters.append(ftxt)
        elif nname == "Group":
            for gvar in node.get("expr") or []:
                gtxt = _format_expr(gvar, labels)
                if gtxt and gtxt not in info.group_by:
                    info.group_by.append(gtxt)
        elif nname == "AggregateJoin":
            for agg in node.get("A") or []:
                aname = getattr(agg, "name", "")
                if aname.startswith("Aggregate_") and aname != "Aggregate_Sample":
                    fn = aname.replace("Aggregate_", "").upper()
                    v = agg.get("vars")
                    vtxt = _format_expr(v, labels) if v else "*"
                    info.aggregates.append(f"{fn}({vtxt})")
        elif nname == "OrderBy":
            for cond in node.get("expr") or []:
                direction = (cond.get("order") or "ASC").upper()
                ce = _format_expr(cond.get("expr"), labels)
                clause = f"{ce} {direction.lower()}"
                if clause not in info.order_by:
                    info.order_by.append(clause)
        elif nname == "Slice":
            length = node.get("length")
            if isinstance(length, int):
                info.limit = length

        for key, val in node.items():
            if key in ("triples", "PV", "datasetClause"):
                continue
            _walk(val, in_optional=in_optional)

    _walk(root)
    info.referenced_classes = classes_seen
    info.referenced_predicates = preds_seen
    return info


_CORE_LABEL_PREDICATES: frozenset[str] = frozenset({
    str(RDF.type),
    str(RDFS.label),
    "http://purl.org/dc/terms/title",
    "http://xmlns.com/foaf/0.1/name",
    "http://www.w3.org/2004/02/skos/core#prefLabel",
    "https://schema.org/name",
    "http://schema.org/name",
    "urn:sempkm:model:crm:firstName",
    "urn:sempkm:model:crm:lastName",
})


def _find_matching_brace(text: str, open_idx: int) -> int:
    """Return index of '}' matching '{' at open_idx, ignoring strings and IRIs."""
    depth = 0
    i = open_idx
    n = len(text)
    in_quote: str | None = None
    in_iri = False
    while i < n:
        ch = text[i]
        if in_quote:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
        elif in_iri:
            if ch == ">":
                in_iri = False
        else:
            if ch in ('"', "'"):
                in_quote = ch
            elif ch == "<":
                in_iri = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return i
        i += 1
    return -1


def _split_top_level_where_items(body: str) -> list[str]:
    """Split a WHERE body at brace-depth 0 into statements / blocks / clauses."""
    items: list[str] = []
    buf: list[str] = []
    brace_depth = 0
    paren_depth = 0
    bracket_depth = 0
    in_quote: str | None = None
    in_iri = False
    i = 0
    n = len(body)

    def _flush() -> None:
        chunk = "".join(buf).strip()
        buf.clear()
        if chunk:
            items.append(chunk)

    while i < n:
        ch = body[i]
        if in_quote:
            buf.append(ch)
            if ch == "\\" and i + 1 < n:
                i += 1
                buf.append(body[i])
            elif ch == in_quote:
                in_quote = None
            i += 1
            continue
        if in_iri:
            buf.append(ch)
            if ch == ">":
                in_iri = False
            i += 1
            continue

        if ch in ('"', "'"):
            in_quote = ch
            buf.append(ch)
        elif ch == "<":
            in_iri = True
            buf.append(ch)
        elif ch == "{":
            brace_depth += 1
            buf.append(ch)
        elif ch == "}":
            brace_depth = max(0, brace_depth - 1)
            buf.append(ch)
            if brace_depth == 0 and paren_depth == 0 and bracket_depth == 0:
                _flush()
        elif ch == "(":
            paren_depth += 1
            buf.append(ch)
        elif ch == ")":
            paren_depth = max(0, paren_depth - 1)
            buf.append(ch)
            if brace_depth == 0 and paren_depth == 0 and bracket_depth == 0:
                cur = "".join(buf).lstrip()
                if re.match(r"^(FILTER|BIND)\b", cur, re.IGNORECASE):
                    _flush()
        elif ch == "[":
            bracket_depth += 1
            buf.append(ch)
        elif ch == "]":
            bracket_depth = max(0, bracket_depth - 1)
            buf.append(ch)
        elif ch == "." and brace_depth == 0 and paren_depth == 0 and bracket_depth == 0:
            # Check if this dot is part of a decimal literal like 3.14
            nxt = body[i + 1] if i + 1 < n else ""
            if nxt.isdigit():
                buf.append(ch)
            else:
                _flush()
        else:
            buf.append(ch)
        i += 1

    _flush()
    return items


def _split_sparql_tokens(text: str, sep: str) -> list[str]:
    """Split *text* by *sep* outside quotes, <IRIs>, (), and []."""
    parts: list[str] = []
    buf: list[str] = []
    in_quote: str | None = None
    in_iri = False
    paren = 0
    bracket = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if in_quote:
            buf.append(ch)
            if ch == "\\" and i + 1 < n:
                i += 1
                buf.append(text[i])
            elif ch == in_quote:
                in_quote = None
            i += 1
            continue
        if in_iri:
            buf.append(ch)
            if ch == ">":
                in_iri = False
            i += 1
            continue
        if ch in ('"', "'"):
            in_quote = ch
            buf.append(ch)
        elif ch == "<":
            in_iri = True
            buf.append(ch)
        elif ch == "(":
            paren += 1
            buf.append(ch)
        elif ch == ")":
            paren = max(0, paren - 1)
            buf.append(ch)
        elif ch == "[":
            bracket += 1
            buf.append(ch)
        elif ch == "]":
            bracket = max(0, bracket - 1)
            buf.append(ch)
        elif ch == sep and paren == 0 and bracket == 0:
            part = "".join(buf).strip()
            if part:
                parts.append(part)
            buf.clear()
        else:
            buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _expand_triple_block(stmt: str) -> list[tuple[str, str, str]] | None:
    """Expand a semicolon/comma triple statement into [(s, p, o), ...], or None."""
    if re.match(r"^(OPTIONAL|UNION|FILTER|BIND|VALUES|MINUS|GRAPH|SERVICE)\b", stmt, re.IGNORECASE):
        return None
    if "{" in stmt or "}" in stmt:
        return None
    po_segments = _split_sparql_tokens(stmt, ";")
    if not po_segments:
        return None

    first_tokens = _split_sparql_tokens(po_segments[0], " ")
    # Collapse extra whitespace-split empty segments by re-tokenizing first segment cleanly
    first_tokens = re.findall(
        r'<[^<>]*>|"(?:[^"\\]|\\.)*"(?:@[a-zA-Z-]+|\^\^(?:<[^<>]*>|[A-Za-z0-9_:-]+))?|'
        r"'(?:[^'\\]|\\.)*'(?:@[a-zA-Z-]+|\^\^(?:<[^<>]*>|[A-Za-z0-9_:-]+))?|"
        r"\?[A-Za-z0-9_]+|\$[A-Za-z0-9_]+|[^\s,;]+",
        po_segments[0],
    )
    if len(first_tokens) < 3:
        return None

    subj = first_tokens[0]
    triples: list[tuple[str, str, str]] = []
    first_pred = first_tokens[1]
    first_obj_raw = " ".join(first_tokens[2:])
    for obj in _split_sparql_tokens(first_obj_raw, ","):
        triples.append((subj, first_pred, obj))

    for seg in po_segments[1:]:
        seg_tokens = re.findall(
            r'<[^<>]*>|"(?:[^"\\]|\\.)*"(?:@[a-zA-Z-]+|\^\^(?:<[^<>]*>|[A-Za-z0-9_:-]+))?|'
            r"'(?:[^'\\]|\\.)*'(?:@[a-zA-Z-]+|\^\^(?:<[^<>]*>|[A-Za-z0-9_:-]+))?|"
            r"\?[A-Za-z0-9_]+|\$[A-Za-z0-9_]+|[^\s,;]+",
            seg,
        )
        if len(seg_tokens) < 2:
            return None
        pred = seg_tokens[0]
        obj_raw = " ".join(seg_tokens[1:])
        for obj in _split_sparql_tokens(obj_raw, ","):
            triples.append((subj, pred, obj))

    return triples


def _expand_term_iri(tok: str, prefixes: dict[str, str]) -> str:
    if tok.startswith("<") and tok.endswith(">"):
        return tok[1:-1]
    if tok == "a":
        return str(RDF.type)
    if ":" in tok and not tok.startswith(("?", "$", '"', "'")):
        pfx, local = tok.split(":", 1)
        if pfx in prefixes:
            return prefixes[pfx] + local
    return tok


def rewrite_sparql_with_optional(
    sparql_query: str,
    *,
    predicate_iri: str | None = None,
    target_var: str = "s",
    prefixes: dict[str, str] | None = None,
) -> str:
    """Wrap a required inner-join pattern in OPTIONAL { ... } while keeping query valid."""
    merged_prefixes = {**COMMON_PREFIXES, **(prefixes or {})}
    # Extract inline PREFIX declarations from query
    for m in re.finditer(r"PREFIX\s+([A-Za-z0-9_-]*):\s*<([^>]+)>", sparql_query, re.IGNORECASE):
        merged_prefixes[m.group(1)] = m.group(2)

    where_match = re.search(r"\bWHERE\s*\{", sparql_query, re.IGNORECASE)
    if not where_match:
        return sparql_query

    open_brace = where_match.end() - 1
    close_brace = _find_matching_brace(sparql_query, open_brace)
    if close_brace == -1:
        return sparql_query

    head = sparql_query[:open_brace + 1]
    body = sparql_query[open_brace + 1:close_brace]
    tail = sparql_query[close_brace:]

    items = _split_top_level_where_items(body)
    if not items:
        return sparql_query

    expanded_items: list[tuple[str, list[tuple[str, str, str]] | None]] = [
        (it, _expand_triple_block(it)) for it in items
    ]

    # Collect all required triples and locate the matching join component
    all_req_triples: list[tuple[int, tuple[str, str, str]]] = []
    for idx, (_raw, tris) in enumerate(expanded_items):
        if tris:
            for t in tris:
                all_req_triples.append((idx, t))

    target_subj = f"?{target_var}"
    seed_triples: list[tuple[str, str, str]] = []
    for _idx, (s, p, o) in all_req_triples:
        p_exp = _expand_term_iri(p, merged_prefixes)
        if predicate_iri:
            if p_exp == predicate_iri:
                seed_triples.append((s, p, o))
        else:
            if p_exp != str(RDF.type) and p_exp not in _CORE_LABEL_PREDICATES:
                seed_triples.append((s, p, o))
                break

    if not seed_triples:
        return sparql_query

    optional_set: set[tuple[str, str, str]] = set(seed_triples)
    # Expand connected join variables (except target_subj) across required triples
    join_vars: set[str] = set()
    for s, _p, o in seed_triples:
        if s.startswith("?") and s != target_subj:
            join_vars.add(s)
        if o.startswith("?") and o != target_subj:
            # Include forward-linked triples if o is subject of another triple
            if any(ts == o for _, (ts, _, _) in all_req_triples):
                join_vars.add(o)

    changed = True
    while changed:
        changed = False
        for _idx, t in all_req_triples:
            if t in optional_set:
                continue
            s, _p, o = t
            if s in join_vars:
                optional_set.add(t)
                changed = True
                if o.startswith("?") and o != target_subj:
                    if any(ts == o for _, (ts, _, _) in all_req_triples):
                        join_vars.add(o)

    outer_parts: list[str] = []
    optional_parts: list[str] = []
    outer_vars: set[str] = {target_subj}
    opt_only_vars: set[str] = set()

    for raw, tris in expanded_items:
        if tris is None:
            continue
        for t in tris:
            if t in optional_set:
                for tok in (t[0], t[2]):
                    if tok.startswith("?"):
                        opt_only_vars.add(tok)
            else:
                for tok in (t[0], t[2]):
                    if tok.startswith("?"):
                        outer_vars.add(tok)

    opt_only_vars -= outer_vars

    for raw, tris in expanded_items:
        if tris is None:
            # Move FILTER(...) referencing variables bound ONLY inside OPTIONAL inside OPTIONAL
            if re.match(r"^FILTER\b", raw, re.IGNORECASE) and opt_only_vars:
                fvars = set(re.findall(r"\?[A-Za-z0-9_]+", raw))
                if fvars and (fvars & opt_only_vars):
                    optional_parts.append(f"  {raw}")
                    continue
            outer_parts.append(raw)
        else:
            kept = [t for t in tris if t not in optional_set]
            moved = [t for t in tris if t in optional_set]
            for s, p, o in kept:
                outer_parts.append(f"{s} {p} {o} .")
            for s, p, o in moved:
                optional_parts.append(f"  {s} {p} {o} .")

    if not optional_parts:
        return sparql_query

    new_body = "\n  ".join(outer_parts) + "\n  OPTIONAL {\n  " + "\n  ".join(optional_parts) + "\n  }\n"
    candidate = f"{head}\n  {new_body}{tail}"
    try:
        parseQuery(_prepend_missing_prefixes(candidate, merged_prefixes))
        return candidate
    except Exception:
        return sparql_query


def generate_plain_language_reading(
    analysis: _SparqlAnalysis,
    *,
    target_class: str = "",
    renderer_type: str = "",
    columns: list[str] | None = None,
    labels: dict[str, str] | None = None,
) -> str:
    """Produce a deterministic plain-language reading of a ViewSpec query."""
    lbls = labels or {}

    # 1. Target type
    type_names: list[str] = []
    if target_class:
        type_names.append(lbls.get(target_class, _humanize_name(_local_name(target_class))))
    for cls_iri in analysis.referenced_classes:
        name = lbls.get(cls_iri, _humanize_name(_local_name(cls_iri)))
        if name and name not in type_names:
            type_names.append(name)

    target_phrase = ", ".join(type_names) if type_names else "All matching objects"

    parts: list[str] = []
    if renderer_type:
        parts.append(f"{target_phrase} rendered as {renderer_type}")
    else:
        parts.append(f"{target_phrase} ({analysis.query_form})")

    # 2. Fields / columns
    fields = columns if columns else [v for v in analysis.projected_vars if v != "s"]
    if fields:
        parts.append(f"showing {', '.join(fields)}")
    elif analysis.select_star:
        parts.append("showing all projected variables")

    # 3. Joins
    if analysis.joins:
        parts.append(f"with joins: {'; '.join(analysis.joins[:4])}")

    # 4. Filters
    if analysis.filters:
        parts.append(f"filtered by {', '.join(analysis.filters[:4])}")

    # 5. Grouping & aggregates
    if analysis.group_by or analysis.aggregates:
        grp_bits: list[str] = []
        if analysis.group_by:
            grp_bits.append(f"grouped by {', '.join(analysis.group_by)}")
        if analysis.aggregates:
            grp_bits.append(f"aggregating {', '.join(analysis.aggregates)}")
        parts.append(" and ".join(grp_bits))

    # 6. Ordering & limit
    if analysis.order_by:
        parts.append(f"ordered by {', '.join(analysis.order_by)}")
    if analysis.limit is not None:
        parts.append(f"limited to {analysis.limit} rows")

    return "; ".join(parts) + "."


class SpecOracle:
    """Validates ViewSpec, DashboardSpec, WorkflowSpec, and ContextRule specs."""

    def __init__(
        self,
        triplestore_client=None,
        view_spec_service=None,
        dashboard_service=None,
        shapes_service=None,
        prefix_registry=None,
    ) -> None:
        self._client = triplestore_client
        self._view_spec_service = view_spec_service
        self._dashboard_service = dashboard_service
        self._shapes_service = shapes_service
        self._prefix_registry = prefix_registry

    async def load_live_schema(self, user_id=None) -> SchemaContext:
        """Load installed OWL classes, SHACL predicates, views, and dashboards."""
        prefixes = dict(COMMON_PREFIXES)
        if self._prefix_registry is not None:
            try:
                prefixes.update(self._prefix_registry.get_all_prefixes())
            except Exception:
                pass

        ctx = SchemaContext(prefixes=prefixes, schema_loaded=False)

        if self._client is not None:
            try:
                model_res = await self._client.query(
                    f"SELECT ?modelId WHERE {{ GRAPH <{MODELS_GRAPH}> {{ "
                    "?m a <urn:sempkm:MentalModel> ; <urn:sempkm:modelId> ?modelId . } }"
                )
                model_ids = [
                    b["modelId"]["value"]
                    for b in model_res.get("results", {}).get("bindings", [])
                ]
                ont_graphs = [f"urn:sempkm:model:{mid}:ontology" for mid in model_ids]
                ont_graphs.extend([GIST_GRAPH, USER_TYPES_GRAPH])
                shp_graphs = [f"urn:sempkm:model:{mid}:shapes" for mid in model_ids]
                shp_graphs.append(USER_TYPES_GRAPH)

                if ont_graphs:
                    values = " ".join(f"<{g}>" for g in ont_graphs)
                    cls_res = await self._client.query(
                        "PREFIX owl: <http://www.w3.org/2002/07/owl#>\n"
                        "PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>\n"
                        "SELECT DISTINCT ?c ?label WHERE {\n"
                        f"  VALUES ?g {{ {values} }}\n"
                        "  GRAPH ?g { { ?c a owl:Class } UNION { ?c a rdfs:Class } .\n"
                        "    OPTIONAL { ?c rdfs:label ?label } }\n"
                        "}"
                    )
                    for b in cls_res.get("results", {}).get("bindings", []):
                        iri = b["c"]["value"]
                        ctx.classes.add(iri)
                        if "label" in b:
                            ctx.labels[iri] = b["label"]["value"]

                    prop_res = await self._client.query(
                        "PREFIX owl: <http://www.w3.org/2002/07/owl#>\n"
                        "PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>\n"
                        "PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>\n"
                        "SELECT DISTINCT ?p ?label WHERE {\n"
                        f"  VALUES ?g {{ {values} }}\n"
                        "  GRAPH ?g {\n"
                        "    { ?p a owl:ObjectProperty } UNION { ?p a owl:DatatypeProperty }\n"
                        "    UNION { ?p a owl:AnnotationProperty } UNION { ?p a rdf:Property } .\n"
                        "    OPTIONAL { ?p rdfs:label ?label }\n"
                        "  }\n"
                        "}"
                    )
                    for b in prop_res.get("results", {}).get("bindings", []):
                        iri = b["p"]["value"]
                        ctx.predicates.add(iri)
                        if "label" in b:
                            ctx.labels[iri] = b["label"]["value"]

                if shp_graphs:
                    shp_values = " ".join(f"<{g}>" for g in shp_graphs)
                    shp_res = await self._client.query(
                        "PREFIX sh: <http://www.w3.org/ns/shacl#>\n"
                        "SELECT DISTINCT ?tc ?path ?name WHERE {\n"
                        f"  VALUES ?g {{ {shp_values} }}\n"
                        "  GRAPH ?g {\n"
                        "    OPTIONAL { ?s sh:targetClass ?tc }\n"
                        "    OPTIONAL { ?ps sh:path ?path . OPTIONAL { ?ps sh:name ?name } }\n"
                        "  }\n"
                        "}"
                    )
                    for b in shp_res.get("results", {}).get("bindings", []):
                        if "tc" in b:
                            ctx.classes.add(b["tc"]["value"])
                        if "path" in b:
                            piri = b["path"]["value"]
                            ctx.predicates.add(piri)
                            if "name" in b and piri not in ctx.labels:
                                ctx.labels[piri] = b["name"]["value"]

                ctx.schema_loaded = True
            except Exception:
                logger.warning("SpecOracle failed loading live ontology/shapes", exc_info=True)

        if self._view_spec_service is not None:
            try:
                specs = await self._view_spec_service.get_all_view_specs()
                for sp in specs:
                    if sp.spec_iri:
                        ctx.view_iris.add(sp.spec_iri)
            except Exception:
                logger.warning("SpecOracle failed loading ViewSpecs", exc_info=True)

        if self._dashboard_service is not None and user_id is not None:
            try:
                dashes = await self._dashboard_service.list_for_user(user_id)
                for d in dashes:
                    ctx.dashboard_ids.add(str(d.id))
            except Exception:
                logger.warning("SpecOracle failed loading dashboards", exc_info=True)

        return ctx

    def _expand_prefixed(self, term: str, schema: SchemaContext) -> str:
        """Expand 'prefix:local' to a full IRI if prefix is registered."""
        if not term or term.startswith(("http://", "https://", "urn:")):
            return term
        if ":" in term:
            pfx, local = term.split(":", 1)
            base = schema.prefixes.get(pfx)
            if base:
                return base + local
        return term

    def _check_sparql(
        self,
        sparql_query: str,
        *,
        schema: SchemaContext,
        target_class: str = "",
        renderer_type: str = "",
        columns: list[str] | None = None,
        sort_default: str = "",
        issues: list[OracleIssue],
        path_prefix: str = "",
    ) -> _SparqlAnalysis | None:
        """Parse and validate a SPARQL query string against schema & columns."""
        if not sparql_query or not sparql_query.strip():
            issues.append(
                OracleIssue(
                    code="empty_sparql",
                    message="SPARQL query must not be empty",
                    path=f"{path_prefix}sparql_query",
                )
            )
            return None

        if _is_sparql_update_query(sparql_query):
            issues.append(
                OracleIssue(
                    code="sparql_write_forbidden",
                    message="View SPARQL queries must be read-only (SELECT/CONSTRUCT/ASK)",
                    path=f"{path_prefix}sparql_query",
                )
            )
            return None

        full_query = _prepend_missing_prefixes(sparql_query, schema.prefixes)
        try:
            parsed = parseQuery(full_query)
            alg = translateQuery(parsed)
        except Exception as exc:
            issues.append(
                OracleIssue(
                    code="sparql_syntax_error",
                    message=f"SPARQL parse failed: {exc}",
                    path=f"{path_prefix}sparql_query",
                )
            )
            return None

        # Detect SELECT * from raw query text before translation
        select_star = bool(
            re.search(r"SELECT\s+(?:DISTINCT\s+|REDUCED\s+)?\*", sparql_query, re.IGNORECASE)
        )
        analysis = _analyze_algebra(alg, labels=schema.labels)
        analysis.select_star = select_star

        if renderer_type == "graph" and analysis.query_form not in ("CONSTRUCT", "SELECT"):
            issues.append(
                OracleIssue(
                    code="invalid_query_form",
                    message=f"Graph renderer expects CONSTRUCT or SELECT query, got {analysis.query_form}",
                    severity="warning",
                    path=f"{path_prefix}sparql_query",
                )
            )

        # Verify SELECT projection variables cover declared columns
        cols = columns or []
        if cols and analysis.query_form == "SELECT" and not select_star:
            projected_set = set(analysis.projected_vars)
            missing_cols = [c for c in cols if c not in projected_set]
            if missing_cols:
                issues.append(
                    OracleIssue(
                        code="columns_not_projected",
                        message=(
                            f"Declared column(s) {missing_cols} not found in SELECT "
                            f"projection {analysis.projected_vars}"
                        ),
                        path=f"{path_prefix}columns",
                    )
                )

        if sort_default and analysis.query_form == "SELECT" and not select_star:
            if sort_default not in analysis.projected_vars:
                issues.append(
                    OracleIssue(
                        code="sort_default_not_projected",
                        message=(
                            f"sort_default '{sort_default}' is not in SELECT "
                            f"projection {analysis.projected_vars}"
                        ),
                        severity="warning",
                        path=f"{path_prefix}sort_default",
                    )
                )

        return analysis

    def _check_schema_conformance(
        self,
        referenced_classes: list[str],
        referenced_predicates: list[str],
        schema: SchemaContext,
        issues: list[OracleIssue],
    ) -> tuple[list[str], list[str]]:
        """Verify referenced classes and predicates exist in installed OWL/SHACL schemas."""
        unknown_classes: list[str] = []
        unknown_predicates: list[str] = []

        if not schema.schema_loaded:
            return unknown_classes, unknown_predicates

        allowed_classes = schema.classes | BUILTIN_CLASSES
        allowed_preds = schema.predicates | BUILTIN_PREDICATES

        for cls_iri in referenced_classes:
            if cls_iri not in allowed_classes:
                unknown_classes.append(cls_iri)
                issues.append(
                    OracleIssue(
                        code="unknown_class",
                        message=f"Class '{cls_iri}' is not defined in installed OWL/SHACL schemas",
                        path="target_class",
                    )
                )

        for pred_iri in referenced_predicates:
            if pred_iri not in allowed_preds:
                unknown_predicates.append(pred_iri)
                issues.append(
                    OracleIssue(
                        code="unknown_predicate",
                        message=f"Predicate '{pred_iri}' is not defined in installed OWL/SHACL schemas",
                        path="sparql_query",
                    )
                )

        return unknown_classes, unknown_predicates

    async def _detect_missing_optional_joins(
        self,
        *,
        sparql_query: str,
        analysis: _SparqlAnalysis,
        schema: SchemaContext,
        target_class: str,
        issues: list[OracleIssue],
        probe_counts: bool = False,
    ) -> list[dict[str, Any]]:
        """Flag required inner joins that exclude target-class instances with 0 linked values."""
        gaps: list[dict[str, Any]] = []
        subj_var = f"?{analysis.subject_var or 's'}"
        effective_target_class = target_class or (
            analysis.referenced_classes[0] if analysis.referenced_classes else ""
        )

        # Group candidate required joins (excluding rdf:type and core label predicates)
        candidate_preds: list[str] = []
        for s_tok, p_tok, _o_tok in analysis.required_triples:
            if not (p_tok.startswith("<") and p_tok.endswith(">")):
                continue
            p_iri = p_tok[1:-1]
            if p_iri == str(RDF.type) or p_iri in _CORE_LABEL_PREDICATES:
                continue
            # Prefer joins anchored on a non-primary subject (multi-hop/inverse) or non-label predicates
            if p_iri not in candidate_preds:
                # Skip if already present in optional_triples
                candidate_preds.append(p_iri)

        if not candidate_preds:
            return gaps

        # Only probe counts if we have a target class and a triplestore client
        total_count: int | None = None
        if probe_counts and self._client is not None and effective_target_class:
            try:
                target_class_n3 = safe_iri(effective_target_class)
                cnt_q = (
                    f"SELECT (COUNT(DISTINCT ?s) AS ?cnt) WHERE {{ "
                    f"?s a {target_class_n3} . }}"
                )
                cnt_res = await self._client.query(scope_to_current_graph(cnt_q))
                bindings = cnt_res.get("results", {}).get("bindings", [])
                if bindings and "cnt" in bindings[0]:
                    total_count = int(bindings[0]["cnt"]["value"])
            except Exception:
                total_count = None

        # Check up to first 3 candidate join predicates (typically 1 per logical join)
        seen_rewrites: set[str] = set()
        for pred_iri in candidate_preds:
            rewritten = rewrite_sparql_with_optional(
                sparql_query,
                predicate_iri=pred_iri,
                target_var=analysis.subject_var or "s",
                prefixes=schema.prefixes,
            )
            if rewritten == sparql_query or rewritten in seen_rewrites:
                continue

            excluded_count: int | None = None
            if total_count is not None and total_count > 0 and self._client is not None:
                try:
                    # Count distinct target instances matched by inner-join query
                    # Replace SELECT ... WHERE with SELECT (COUNT(DISTINCT ?s) AS ?cnt) WHERE
                    inner_cnt_q = re.sub(
                        r"SELECT\s+(?:DISTINCT\s+)?.*?\bWHERE\b",
                        f"SELECT (COUNT(DISTINCT {subj_var}) AS ?cnt) WHERE",
                        _prepend_missing_prefixes(sparql_query, schema.prefixes),
                        count=1,
                        flags=re.IGNORECASE | re.DOTALL,
                    )
                    # Strip trailing ORDER BY / LIMIT for accurate count
                    inner_cnt_q = re.sub(
                        r"\b(?:ORDER\s+BY|LIMIT|OFFSET)\b.*$",
                        "",
                        inner_cnt_q,
                        flags=re.IGNORECASE | re.DOTALL,
                    )
                    inner_res = await self._client.query(scope_to_current_graph(inner_cnt_q))
                    inner_bindings = inner_res.get("results", {}).get("bindings", [])
                    if inner_bindings and "cnt" in inner_bindings[0]:
                        matched = int(inner_bindings[0]["cnt"]["value"])
                        excluded_count = max(0, total_count - matched)
                except Exception:
                    excluded_count = None

            # If live count proved 0 instances are excluded across a non-empty class, skip
            if excluded_count == 0 and total_count is not None and total_count > 0:
                continue

            seen_rewrites.add(rewritten)
            pred_label = schema.labels.get(pred_iri, _humanize_name(_local_name(pred_iri)))
            cls_label = (
                schema.labels.get(effective_target_class, _humanize_name(_local_name(effective_target_class)))
                if effective_target_class
                else "target"
            )
            if excluded_count is not None and excluded_count > 0:
                msg = (
                    f"This inner join on {pred_label} excludes {excluded_count} "
                    f"{cls_label} instance(s) with zero linked values."
                )
            else:
                msg = (
                    f"Required join on {pred_label} may exclude {cls_label} "
                    f"instances with no linked values."
                )

            gap = {
                "code": "missing_optional_join",
                "severity": "warning",
                "message": msg,
                "predicate": pred_iri,
                "predicate_label": pred_label,
                "excluded_count": excluded_count,
                "action_label": "Include them",
                "rewritten_sparql": rewritten,
            }
            gaps.append(gap)
            issues.append(
                OracleIssue(
                    code="missing_optional_join",
                    message=msg,
                    severity="warning",
                    path="sparql_query",
                )
            )
            # Surface one concise gap per join pass unless distinct non-overlapping joins exist
            break

        return gaps

    async def validate_view_spec(
        self,
        spec: dict[str, Any],
        schema: SchemaContext | None = None,
        *,
        dry_run: bool = False,
    ) -> OracleResult:
        """Validate a ViewSpec dict synchronously or with an RDF4J dry-run probe."""
        schema = schema or SchemaContext()
        issues: list[OracleIssue] = []

        renderer_type = str(spec.get("renderer_type") or spec.get("rendererType") or "").strip()
        if not renderer_type:
            issues.append(
                OracleIssue(
                    code="missing_renderer_type",
                    message="ViewSpec is missing 'renderer_type'",
                    path="renderer_type",
                )
            )
        elif renderer_type not in VALID_VIEW_RENDERERS:
            issues.append(
                OracleIssue(
                    code="invalid_renderer_type",
                    message=(
                        f"Invalid renderer_type '{renderer_type}'. "
                        f"Must be one of {sorted(VALID_VIEW_RENDERERS)}"
                    ),
                    path="renderer_type",
                )
            )

        raw_target_class = str(spec.get("target_class") or spec.get("targetClass") or "").strip()
        target_class = self._expand_prefixed(raw_target_class, schema) if raw_target_class else ""

        raw_columns = spec.get("columns", [])
        if isinstance(raw_columns, str):
            columns = [c.strip() for c in raw_columns.split(",") if c.strip()]
        elif isinstance(raw_columns, list):
            columns = [str(c).strip() for c in raw_columns if str(c).strip()]
        else:
            columns = []
            issues.append(
                OracleIssue(
                    code="invalid_columns",
                    message="ViewSpec 'columns' must be a list of strings or comma-separated string",
                    path="columns",
                )
            )

        sort_default = str(spec.get("sort_default") or spec.get("sortDefault") or "").strip()
        sparql_query = str(spec.get("sparql_query") or spec.get("sparqlQuery") or "")

        analysis = self._check_sparql(
            sparql_query,
            schema=schema,
            target_class=target_class,
            renderer_type=renderer_type,
            columns=columns,
            sort_default=sort_default,
            issues=issues,
        )

        ref_classes: list[str] = []
        if target_class:
            ref_classes.append(target_class)
        if analysis:
            for c in analysis.referenced_classes:
                if c not in ref_classes:
                    ref_classes.append(c)

        ref_preds = analysis.referenced_predicates if analysis else []
        unknown_classes, unknown_preds = self._check_schema_conformance(
            ref_classes, ref_preds, schema, issues
        )

        reading = ""
        if analysis:
            reading = generate_plain_language_reading(
                analysis,
                target_class=target_class,
                renderer_type=renderer_type,
                columns=columns,
                labels=schema.labels,
            )

        semantic_gaps: list[dict[str, Any]] = []
        if analysis and analysis.query_form == "SELECT" and not unknown_classes and not unknown_preds:
            semantic_gaps = await self._detect_missing_optional_joins(
                sparql_query=sparql_query,
                analysis=analysis,
                schema=schema,
                target_class=target_class,
                issues=issues,
                probe_counts=(dry_run or self._client is not None),
            )

        dry_run_ok: bool | None = None
        dry_run_row_count: int | None = None
        dry_run_error: str | None = None

        if dry_run and self._client is not None and analysis is not None:
            try:
                scoped = scope_to_current_graph(
                    _prepend_missing_prefixes(sparql_query, schema.prefixes)
                )
                if analysis.query_form == "SELECT" and analysis.limit is None:
                    scoped = f"{scoped.rstrip()}\nLIMIT 5"
                res = await self._client.query(scoped)
                bindings = res.get("results", {}).get("bindings", [])
                dry_run_ok = True
                dry_run_row_count = len(bindings)
            except Exception as exc:
                dry_run_ok = False
                dry_run_error = str(exc)
                issues.append(
                    OracleIssue(
                        code="dry_run_failed",
                        message=f"RDF4J dry-run probe failed: {exc}",
                        path="sparql_query",
                    )
                )

        has_errors = any(i.severity == "error" for i in issues)
        return OracleResult(
            valid=not has_errors,
            spec_kind="view_spec",
            issues=issues,
            projected_variables=analysis.projected_vars if analysis else [],
            referenced_classes=ref_classes,
            referenced_predicates=ref_preds,
            unknown_classes=unknown_classes,
            unknown_predicates=unknown_preds,
            plain_language_reading=reading,
            semantic_gaps=semantic_gaps,
            dry_run_ok=dry_run_ok,
            dry_run_row_count=dry_run_row_count,
            dry_run_error=dry_run_error,
        )

    async def validate_dashboard_spec(
        self,
        spec: dict[str, Any],
        schema: SchemaContext | None = None,
        *,
        dry_run: bool = False,
    ) -> OracleResult:
        """Validate a DashboardSpec dict (layout, block registry, embedded SPARQL)."""
        schema = schema or SchemaContext()
        issues: list[OracleIssue] = []

        name = str(spec.get("name") or "").strip()
        if not name:
            issues.append(
                OracleIssue(
                    code="missing_name",
                    message="DashboardSpec is missing required 'name'",
                    path="name",
                )
            )

        layout = str(spec.get("layout") or "single")
        if layout not in VALID_LAYOUTS:
            issues.append(
                OracleIssue(
                    code="invalid_layout",
                    message=f"Invalid dashboard layout '{layout}'. Must be one of {sorted(VALID_LAYOUTS)}",
                    path="layout",
                )
            )

        blocks = spec.get("blocks", [])
        if not isinstance(blocks, list):
            issues.append(
                OracleIssue(
                    code="invalid_blocks",
                    message="DashboardSpec 'blocks' must be a list",
                    path="blocks",
                )
            )
            blocks = []

        ref_classes: list[str] = []
        ref_preds: list[str] = []
        readings: list[str] = []

        for idx, block in enumerate(blocks):
            if not isinstance(block, dict):
                issues.append(
                    OracleIssue(
                        code="invalid_block_entry",
                        message=f"Block {idx} must be an object",
                        path=f"blocks[{idx}]",
                    )
                )
                continue

            try:
                BLOCK_REGISTRY.validate_block(block)
                if layout == "gridstack" and "x" in block:
                    BLOCK_REGISTRY.validate_position(block)
            except ValueError as exc:
                issues.append(
                    OracleIssue(
                        code="invalid_block",
                        message=str(exc),
                        path=f"blocks[{idx}]",
                    )
                )
                continue

            btype = block.get("type", "")
            cfg = block.get("config") or {}

            if btype == "view-embed":
                rtype = cfg.get("renderer_type")
                if rtype and rtype not in VALID_VIEW_RENDERERS:
                    issues.append(
                        OracleIssue(
                            code="invalid_renderer_type",
                            message=f"Block {idx} has invalid renderer_type '{rtype}'",
                            path=f"blocks[{idx}].config.renderer_type",
                        )
                    )
                spec_iri = cfg.get("spec_iri")
                if spec_iri and schema.view_iris and spec_iri not in schema.view_iris:
                    if not str(spec_iri).startswith("urn:sempkm:view:generic-"):
                        issues.append(
                            OracleIssue(
                                code="unknown_view_ref",
                                message=f"Block {idx} references unknown view '{spec_iri}'",
                                severity="warning",
                                path=f"blocks[{idx}].config.spec_iri",
                            )
                        )
            elif btype in ("sparql-result", "stat-card", "chart", "kpi-progress"):
                q = cfg.get("query", "")
                if q:
                    analysis = self._check_sparql(
                        q,
                        schema=schema,
                        issues=issues,
                        path_prefix=f"blocks[{idx}].config.",
                    )
                    if analysis:
                        for c in analysis.referenced_classes:
                            if c not in ref_classes:
                                ref_classes.append(c)
                        for p in analysis.referenced_predicates:
                            if p not in ref_preds:
                                ref_preds.append(p)
                        if btype == "chart" and analysis.query_form == "SELECT" and not analysis.select_star:
                            missing_chart_vars = [
                                v for v in ("label", "value") if v not in analysis.projected_vars
                            ]
                            if missing_chart_vars:
                                issues.append(
                                    OracleIssue(
                                        code="chart_vars_missing",
                                        message=f"Chart block {idx} query must project ?label and ?value; missing {missing_chart_vars}",
                                        path=f"blocks[{idx}].config.query",
                                    )
                                )
                        readings.append(
                            generate_plain_language_reading(analysis, labels=schema.labels)
                        )
            elif btype == "create-form":
                tc = cfg.get("target_class", "")
                if tc:
                    tc_full = self._expand_prefixed(tc, schema)
                    if tc_full not in ref_classes:
                        ref_classes.append(tc_full)
            elif btype == "form-group":
                for slot in cfg.get("slots", []):
                    tc = slot.get("target_class", "")
                    if tc:
                        tc_full = self._expand_prefixed(tc, schema)
                        if tc_full not in ref_classes:
                            ref_classes.append(tc_full)

        unknown_classes, unknown_preds = self._check_schema_conformance(
            ref_classes, ref_preds, schema, issues
        )

        reading = (
            f"Dashboard '{name or 'untitled'}' ({layout} layout) with {len(blocks)} block(s)."
        )
        if readings:
            reading += " Queries: " + " | ".join(readings)

        has_errors = any(i.severity == "error" for i in issues)
        return OracleResult(
            valid=not has_errors,
            spec_kind="dashboard_spec",
            issues=issues,
            referenced_classes=ref_classes,
            referenced_predicates=ref_preds,
            unknown_classes=unknown_classes,
            unknown_predicates=unknown_preds,
            plain_language_reading=reading,
        )

    async def validate_workflow_spec(
        self,
        spec: dict[str, Any],
        schema: SchemaContext | None = None,
    ) -> OracleResult:
        """Validate a WorkflowSpec dict (steps, step types, and step target references)."""
        schema = schema or SchemaContext()
        issues: list[OracleIssue] = []

        name = str(spec.get("name") or "").strip()
        if not name:
            issues.append(
                OracleIssue(
                    code="missing_name",
                    message="WorkflowSpec is missing required 'name'",
                    path="name",
                )
            )

        steps = spec.get("steps")
        if not isinstance(steps, list) or len(steps) == 0:
            issues.append(
                OracleIssue(
                    code="empty_steps",
                    message="WorkflowSpec must define at least one step",
                    path="steps",
                )
            )
            steps = []

        ref_classes: list[str] = []
        step_descriptions: list[str] = []

        for idx, step in enumerate(steps):
            if not isinstance(step, dict):
                issues.append(
                    OracleIssue(
                        code="invalid_step",
                        message=f"Step {idx} must be an object",
                        path=f"steps[{idx}]",
                    )
                )
                continue

            stype = step.get("type")
            if stype not in VALID_STEP_TYPES:
                issues.append(
                    OracleIssue(
                        code="invalid_step_type",
                        message=f"Step {idx} has invalid type {stype!r}; must be one of {sorted(VALID_STEP_TYPES)}",
                        path=f"steps[{idx}].type",
                    )
                )
                continue

            cfg = step.get("config") or {}
            if not isinstance(cfg, dict):
                issues.append(
                    OracleIssue(
                        code="invalid_step_config",
                        message=f"Step {idx} 'config' must be an object",
                        path=f"steps[{idx}].config",
                    )
                )
                continue

            label = str(step.get("label") or f"Step {idx + 1}")
            step_descriptions.append(f"{label} ({stype})")

            if stype == "view":
                spec_iri = str(cfg.get("spec_iri") or "").strip()
                if not spec_iri:
                    issues.append(
                        OracleIssue(
                            code="missing_step_view_ref",
                            message=f"View step {idx} requires 'config.spec_iri'",
                            path=f"steps[{idx}].config.spec_iri",
                        )
                    )
                elif schema.view_iris and spec_iri not in schema.view_iris:
                    if not spec_iri.startswith("urn:sempkm:view:generic-"):
                        issues.append(
                            OracleIssue(
                                code="unknown_step_view_ref",
                                message=f"View step {idx} references unknown view '{spec_iri}'",
                                path=f"steps[{idx}].config.spec_iri",
                            )
                        )
                rtype = cfg.get("renderer_type")
                if rtype and rtype not in VALID_VIEW_RENDERERS:
                    issues.append(
                        OracleIssue(
                            code="invalid_renderer_type",
                            message=f"View step {idx} has invalid renderer_type '{rtype}'",
                            path=f"steps[{idx}].config.renderer_type",
                        )
                    )
            elif stype == "dashboard":
                dash_id = str(cfg.get("dashboard_id") or cfg.get("dashboard_name") or "").strip()
                if not dash_id:
                    issues.append(
                        OracleIssue(
                            code="missing_step_dashboard_ref",
                            message=f"Dashboard step {idx} requires 'config.dashboard_id'",
                            path=f"steps[{idx}].config.dashboard_id",
                        )
                    )
                elif (
                    cfg.get("dashboard_id")
                    and schema.dashboard_ids
                    and str(cfg["dashboard_id"]) not in schema.dashboard_ids
                ):
                    issues.append(
                        OracleIssue(
                            code="unknown_step_dashboard_ref",
                            message=f"Dashboard step {idx} references unknown dashboard '{cfg['dashboard_id']}'",
                            path=f"steps[{idx}].config.dashboard_id",
                        )
                    )
            elif stype == "form":
                tc = str(cfg.get("target_class") or "").strip()
                if not tc:
                    issues.append(
                        OracleIssue(
                            code="missing_step_target_class",
                            message=f"Form step {idx} requires 'config.target_class'",
                            path=f"steps[{idx}].config.target_class",
                        )
                    )
                else:
                    tc_full = self._expand_prefixed(tc, schema)
                    if tc_full not in ref_classes:
                        ref_classes.append(tc_full)

        unknown_classes, _ = self._check_schema_conformance(ref_classes, [], schema, issues)
        reading = f"Workflow '{name or 'untitled'}' with {len(steps)} step(s): {' -> '.join(step_descriptions)}."
        has_errors = any(i.severity == "error" for i in issues)
        return OracleResult(
            valid=not has_errors,
            spec_kind="workflow_spec",
            issues=issues,
            referenced_classes=ref_classes,
            unknown_classes=unknown_classes,
            plain_language_reading=reading,
        )

    async def validate_context_rule(self, spec: dict[str, Any]) -> OracleResult:
        """Validate a ContextRule spec dict."""
        issues: list[OracleIssue] = []
        name = str(spec.get("name") or "").strip()
        persona_id = str(spec.get("persona_id") or "").strip()
        conditions = spec.get("conditions")

        if not name:
            issues.append(OracleIssue(code="missing_name", message="ContextRule requires 'name'", path="name"))
        if not persona_id:
            issues.append(
                OracleIssue(code="missing_persona_id", message="ContextRule requires 'persona_id'", path="persona_id")
            )
        if not isinstance(conditions, dict):
            issues.append(
                OracleIssue(code="invalid_conditions", message="ContextRule 'conditions' must be an object", path="conditions")
            )

        reading = f"Context rule '{name or 'untitled'}' activating persona '{persona_id}' when {conditions}."
        has_errors = any(i.severity == "error" for i in issues)
        return OracleResult(
            valid=not has_errors,
            spec_kind="context_rule",
            issues=issues,
            plain_language_reading=reading,
        )

    async def validate_spec(
        self,
        spec_kind: str,
        spec: dict[str, Any],
        *,
        schema: SchemaContext | None = None,
        dry_run: bool = False,
        user_id=None,
    ) -> OracleResult:
        """Dispatch spec validation across ViewSpec, DashboardSpec, WorkflowSpec, and ContextRule."""
        if schema is None:
            schema = await self.load_live_schema(user_id=user_id)

        norm = spec_kind.lower().strip()
        if norm in ("view_spec", "viewspec", "view"):
            return await self.validate_view_spec(spec, schema=schema, dry_run=dry_run)
        if norm in ("dashboard_spec", "dashboardspec", "dashboard"):
            return await self.validate_dashboard_spec(spec, schema=schema, dry_run=dry_run)
        if norm in ("workflow_spec", "workflowspec", "workflow"):
            return await self.validate_workflow_spec(spec, schema=schema)
        if norm in ("context_rule", "contextrule", "rule"):
            return await self.validate_context_rule(spec)

        return OracleResult(
            valid=False,
            spec_kind=spec_kind,
            issues=[
                OracleIssue(
                    code="unsupported_spec_kind",
                    message=f"Unsupported spec_kind: {spec_kind!r}",
                    path="spec_kind",
                )
            ],
        )
