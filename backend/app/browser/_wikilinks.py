"""Helpers for PKM Part 2: wikilink edge sync, embeds, excerpts, and unlinked mentions."""

from __future__ import annotations

import logging
import re
from typing import Any

from app.commands.handlers.edge_create import handle_edge_create
from app.commands.schemas import EdgeCreateParams
from app.events.store import Operation
from app.rdf.namespaces import CURRENT_GRAPH
from app.services import class_hierarchy
from app.services.labels import LabelService, humanize_iri
from app.services.shapes import ShapesService
from app.sparql.builder import sparql_escape_string, values_clause as sparql_values_clause
from app.triplestore.client import TriplestoreClient

from ._helpers import _validate_iri

logger = logging.getLogger(__name__)

DCTERMS_REFERENCES = "http://purl.org/dc/terms/references"
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
RDFS_RESOURCE = "http://www.w3.org/2000/01/rdf-schema#Resource"
SEMPKM_EDGE_TYPE = "urn:sempkm:Edge"
SEMPKM_CANVAS_TYPE = "urn:sempkm:Canvas"

_LABEL_PREDICATES = (
    "http://purl.org/dc/terms/title",
    "http://www.w3.org/2000/01/rdf-schema#label",
    "http://www.w3.org/2004/02/skos/core#prefLabel",
    "https://schema.org/name",
    "http://xmlns.com/foaf/0.1/name",
)

_EXCERPT_FALLBACK_PREDICATES = (
    "http://purl.org/dc/terms/description",
    "http://www.w3.org/2004/02/skos/core#definition",
    "https://schema.org/description",
    "http://schema.org/description",
    "http://www.w3.org/2000/01/rdf-schema#comment",
)

_FENCED_CODE_RE = re.compile(r"```[\s\S]*?```|~~~[\s\S]*?~~~")
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_WIKILINK_RE = re.compile(r"(?<!!)\[\[([^\]\n]+)\]\]")
_EMBED_RE = re.compile(r"!\[\[([^\]\n]+)\]\]")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_PROTECTED_SPAN_RE = re.compile(
    r"(```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]+`|!\[\[[^\]\n]+\]\]|\[\[[^\]\n]+\]\]|\[[^\]]*\]\([^)]*\)|https?://\S+)"
)
_LUCENE_SPECIAL_RE = re.compile(r'([+\-&|!(){}\[\]^"~*?:\\/])')


def _is_iri_like(value: str) -> bool:
    val = str(value or "").strip().lower()
    return val.startswith(("http://", "https://", "urn:"))


def parse_wikilink_inner(inner: str) -> dict[str, str] | None:
    """Parse inner text of ``[[...]]`` into ``{iri, title, alias}``."""
    if not isinstance(inner, str):
        return None
    trimmed = inner.strip()
    if not trimmed or "[" in trimmed or "]" in trimmed:
        return None

    if "|" in trimmed:
        raw_target, raw_alias = trimmed.split("|", 1)
        raw_target = raw_target.strip()
        raw_alias = raw_alias.strip()
    else:
        raw_target = trimmed
        raw_alias = ""

    if not raw_target:
        return None

    if _is_iri_like(raw_target):
        return {
            "iri": raw_target,
            "title": raw_alias or raw_target,
            "alias": raw_alias,
        }

    target_title = raw_target.split("#", 1)[0].strip() if "#" in raw_target else raw_target
    if not target_title:
        return None

    return {
        "iri": "",
        "title": target_title,
        "alias": raw_alias,
    }


def extract_wikilink_tokens(markdown: str) -> list[dict[str, str]]:
    """Extract deduplicated ``[[wikilink]]`` tokens from Markdown outside code/embeds."""
    if not markdown:
        return []
    cleaned = _FENCED_CODE_RE.sub(" ", markdown)
    cleaned = _INLINE_CODE_RE.sub(" ", cleaned)

    tokens: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for match in _WIKILINK_RE.finditer(cleaned):
        parsed = parse_wikilink_inner(match.group(1))
        if not parsed:
            continue
        key = (parsed["iri"], parsed["title"].lower() if not parsed["iri"] else "")
        if key in seen:
            continue
        seen.add(key)
        tokens.append(parsed)
    return tokens


def strip_markdown_for_excerpt(text: str) -> str:
    """Convert Markdown prose into clean single-line plain text for hover previews."""
    if not text:
        return ""
    out = _FENCED_CODE_RE.sub(
        lambda m: " " + m.group(0).strip("`~").strip() + " ",
        text,
    )
    out = _MD_IMAGE_RE.sub(lambda m: m.group(1) or "", out)
    out = _EMBED_RE.sub(
        lambda m: (parse_wikilink_inner(m.group(1)) or {}).get("alias")
        or (parse_wikilink_inner(m.group(1)) or {}).get("title")
        or "",
        out,
    )
    out = _WIKILINK_RE.sub(
        lambda m: (parse_wikilink_inner(m.group(1)) or {}).get("alias")
        or (parse_wikilink_inner(m.group(1)) or {}).get("title")
        or "",
        out,
    )
    out = _MD_LINK_RE.sub(lambda m: m.group(1), out)
    out = _INLINE_CODE_RE.sub(lambda m: m.group(0).strip("`"), out)
    out = _HTML_TAG_RE.sub(" ", out)
    # Strip Markdown line prefixes (headings, blockquotes, lists, HRs)
    lines: list[str] = []
    for raw_line in out.splitlines():
        line = raw_line.strip()
        if not line or re.fullmatch(r"[-*_]{3,}", line):
            continue
        line = re.sub(r"^#{1,6}\s+", "", line)
        line = re.sub(r"^>\s?", "", line)
        line = re.sub(r"^(?:[-*+]|\d+\.)\s+(?:\[[ xX]\]\s+)?", "", line)
        line = re.sub(r"(\*\*|__|~~|\*|_)", "", line)
        if line:
            lines.append(line)
    return re.sub(r"\s+", " ", " ".join(lines)).strip()


def truncate_excerpt(text: str, max_len: int = 200) -> str:
    """Strip Markdown and truncate cleanly to ~``max_len`` characters."""
    plain = strip_markdown_for_excerpt(text)
    if not plain or len(plain) <= max_len:
        return plain
    sliced = plain[: max_len - 1].rstrip()
    last_space = sliced.rfind(" ")
    if last_space >= max(0, max_len - 40):
        sliced = sliced[:last_space].rstrip()
    return f"{sliced}…"


def is_body_predicate(predicate_iri: str, shacl_body_path: str = "") -> bool:
    """Return True if a predicate holds an object's Markdown body."""
    if not predicate_iri:
        return False
    if shacl_body_path and predicate_iri == shacl_body_path:
        return True
    if predicate_iri == "urn:sempkm:body":
        return True
    return predicate_iri.endswith((":body", "/body", "#body"))


def pick_tooltip_excerpt(
    props: dict[str, str],
    body_text: str = "",
    max_len: int = 200,
) -> str:
    """Choose the best body or description excerpt for a reference tooltip."""
    if body_text and body_text.strip():
        excerpt = truncate_excerpt(body_text, max_len=max_len)
        if excerpt:
            return excerpt

    for pred in _EXCERPT_FALLBACK_PREDICATES:
        val = props.get(pred, "")
        if val and val.strip():
            excerpt = truncate_excerpt(val, max_len=max_len)
            if excerpt:
                return excerpt

    return ""


async def resolve_title_to_iri(
    client: TriplestoreClient,
    title: str,
    hidden_types: set[str] | None = None,
) -> tuple[str | None, str | None]:
    """Resolve a single title string case-insensitively to ``(iri, canonical_title)``."""
    clean = (title or "").strip()
    if not clean:
        return (None, None)

    escaped = sparql_escape_string(clean)
    label_values = " ".join(f"<{p}>" for p in _LABEL_PREDICATES)
    hidden = hidden_types or set()
    hidden_filter = ""
    if hidden:
        valid_hidden = sorted(h for h in hidden if h and "<" not in h and ">" not in h)
        if valid_hidden:
            hidden_list = ", ".join(f"<{h}>" for h in valid_hidden)
            hidden_filter = f"FILTER NOT EXISTS {{ ?iri <{RDF_TYPE}> ?ht . FILTER(?ht IN ({hidden_list})) }}"

    sparql = f"""SELECT ?iri ?label WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    ?iri ?labelProp ?label .
    VALUES ?labelProp {{ {label_values} }}
    FILTER(LCASE(STR(?label)) = LCASE("{escaped}"))
    FILTER NOT EXISTS {{ ?iri <{RDF_TYPE}> <{SEMPKM_EDGE_TYPE}> }}
    FILTER NOT EXISTS {{ ?iri <{RDF_TYPE}> <{SEMPKM_CANVAS_TYPE}> }}
    {hidden_filter}
  }}
}}
ORDER BY ?iri
LIMIT 1"""

    try:
        result = await client.query(sparql)
        bindings = result.get("results", {}).get("bindings", [])
        if bindings:
            iri = bindings[0].get("iri", {}).get("value", "")
            label = bindings[0].get("label", {}).get("value", clean)
            if iri and _validate_iri(iri):
                return (iri, label)
    except Exception:
        logger.debug("resolve_title_to_iri failed for %r", title, exc_info=True)
    return (None, None)


async def resolve_wikilink_targets(
    client: TriplestoreClient,
    tokens: list[dict[str, str]],
    source_iri: str,
    hidden_types: set[str] | None = None,
) -> list[str]:
    """Resolve parsed wikilink tokens to distinct existing target IRIs (excluding self)."""
    if not tokens:
        return []

    direct_candidates: list[str] = []
    titles_to_lookup: list[str] = []
    seen_titles: set[str] = set()

    for tok in tokens:
        iri = tok.get("iri", "").strip()
        title = tok.get("title", "").strip()
        if iri:
            if _validate_iri(iri) and iri != source_iri and iri not in direct_candidates:
                direct_candidates.append(iri)
        elif title:
            low = title.lower()
            if low not in seen_titles:
                seen_titles.add(low)
                titles_to_lookup.append(title)

    valid_direct: set[str] = set()
    if direct_candidates:
        vals = sparql_values_clause("iri", direct_candidates)
        direct_sparql = f"""SELECT DISTINCT ?iri WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    {vals}
    ?iri ?p ?o .
  }}
}}"""
        try:
            res = await client.query(direct_sparql)
            for b in res.get("results", {}).get("bindings", []):
                found = b.get("iri", {}).get("value", "")
                if found and _validate_iri(found) and found != source_iri:
                    valid_direct.add(found)
        except Exception:
            logger.debug("Direct wikilink IRI existence check failed", exc_info=True)

    title_map: dict[str, str] = {}
    if titles_to_lookup:
        label_values = " ".join(f"<{p}>" for p in _LABEL_PREDICATES)
        lowered_literals = ", ".join(
            f'"{sparql_escape_string(t.lower())}"' for t in titles_to_lookup
        )
        hidden = hidden_types or set()
        hidden_filter = ""
        if hidden:
            valid_hidden = sorted(h for h in hidden if h and "<" not in h and ">" not in h)
            if valid_hidden:
                hidden_list = ", ".join(f"<{h}>" for h in valid_hidden)
                hidden_filter = f"FILTER NOT EXISTS {{ ?iri <{RDF_TYPE}> ?ht . FILTER(?ht IN ({hidden_list})) }}"

        title_sparql = f"""SELECT ?iri ?label WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    ?iri ?labelProp ?label .
    VALUES ?labelProp {{ {label_values} }}
    FILTER(LCASE(STR(?label)) IN ({lowered_literals}))
    FILTER NOT EXISTS {{ ?iri <{RDF_TYPE}> <{SEMPKM_EDGE_TYPE}> }}
    FILTER NOT EXISTS {{ ?iri <{RDF_TYPE}> <{SEMPKM_CANVAS_TYPE}> }}
    {hidden_filter}
  }}
}}
ORDER BY ?iri"""
        try:
            res = await client.query(title_sparql)
            for b in res.get("results", {}).get("bindings", []):
                iri = b.get("iri", {}).get("value", "")
                lbl = b.get("label", {}).get("value", "")
                if not iri or not lbl or iri == source_iri or not _validate_iri(iri):
                    continue
                low = lbl.strip().lower()
                if low not in title_map:
                    title_map[low] = iri
        except Exception:
            logger.debug("Wikilink title resolution SPARQL failed", exc_info=True)

    resolved: list[str] = []
    seen_iris: set[str] = set()
    for tok in tokens:
        iri = tok.get("iri", "").strip()
        target_iri = ""
        if iri and iri in valid_direct:
            target_iri = iri
        elif not iri:
            low = tok.get("title", "").strip().lower()
            target_iri = title_map.get(low, "")
        if target_iri and target_iri != source_iri and target_iri not in seen_iris:
            seen_iris.add(target_iri)
            resolved.append(target_iri)
    return resolved


async def _fetch_types_for_iris(
    client: TriplestoreClient,
    iris: list[str],
) -> dict[str, set[str]]:
    """Fetch ``rdf:type`` IRIs for each subject in ``CURRENT_GRAPH``."""
    if not iris:
        return {}
    vals = sparql_values_clause("s", iris)
    sparql = f"""SELECT DISTINCT ?s ?t WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    {vals}
    ?s <{RDF_TYPE}> ?t .
    FILTER(?t != <{RDFS_RESOURCE}>)
  }}
}}"""
    types_map: dict[str, set[str]] = {}
    try:
        res = await client.query(sparql)
        for b in res.get("results", {}).get("bindings", []):
            s = b.get("s", {}).get("value", "")
            t = b.get("t", {}).get("value", "")
            if s and t:
                types_map.setdefault(s, set()).add(t)
    except Exception:
        logger.debug("Failed to fetch types for wikilink targets", exc_info=True)
    return types_map


async def existing_edges_between(
    client: TriplestoreClient,
    source_iri: str,
    target_iris: list[str],
) -> tuple[set[tuple[str, str]], set[str]]:
    """Return existing ``(predicate, target)`` pairs and existing predicate IRIs on ``source_iri``."""
    if not target_iris:
        return (set(), set())

    vals = sparql_values_clause("target", target_iris)
    sparql = f"""SELECT DISTINCT ?pred ?target WHERE {{
  {{
    GRAPH <{CURRENT_GRAPH}> {{
      {vals}
      <{source_iri}> ?pred ?target .
      FILTER(isIRI(?target) && ?pred != <{RDF_TYPE}>)
    }}
  }} UNION {{
    GRAPH <{CURRENT_GRAPH}> {{
      {vals}
      ?edge a <{SEMPKM_EDGE_TYPE}> ;
            <urn:sempkm:source> <{source_iri}> ;
            <urn:sempkm:predicate> ?pred ;
            <urn:sempkm:target> ?target .
    }}
  }}
}}"""
    pairs: set[tuple[str, str]] = set()
    try:
        res = await client.query(sparql)
        for b in res.get("results", {}).get("bindings", []):
            p = b.get("pred", {}).get("value", "")
            t = b.get("target", {}).get("value", "")
            if p and t:
                pairs.add((p, t))
    except Exception:
        logger.debug("Failed to query existing edges for %s", source_iri, exc_info=True)

    # Also check any single-valued object properties already set on source_iri
    single_sparql = f"""SELECT DISTINCT ?pred WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    <{source_iri}> ?pred ?obj .
    FILTER(isIRI(?obj) && ?pred != <{RDF_TYPE}>)
  }}
}}"""
    existing_source_preds: set[str] = set()
    try:
        s_res = await client.query(single_sparql)
        for b in s_res.get("results", {}).get("bindings", []):
            p = b.get("pred", {}).get("value", "")
            if p:
                existing_source_preds.add(p)
    except Exception:
        logger.debug("Failed to query source predicates for %s", source_iri, exc_info=True)

    return (pairs, existing_source_preds)


async def pick_wikilink_predicate(
    client: TriplestoreClient,
    shapes_service: ShapesService | None,
    source_iri: str,
    target_types: set[str],
    *,
    source_form: Any = None,
    existing_source_preds: set[str] | None = None,
) -> str:
    """Pick the best typed RDF predicate for a link from ``source_iri`` to target.

    Mirrors Canvas ``suggest-promotion`` edge predicate selection: checks
    SHACL reference properties (``sh:class`` matching ``target_types``,
    skipping ``sh:maxCount == 1`` properties already populated on ``source_iri``)
    and falls back to ``dcterms:references``.
    """
    form = source_form
    if form is None and shapes_service is not None:
        types_map = await _fetch_types_for_iris(client, [source_iri])
        for st in sorted(types_map.get(source_iri, set())):
            try:
                form = await shapes_service.get_form_for_type(st)
                if form:
                    break
            except Exception:
                continue

    if form is not None and target_types:
        target_types = await class_hierarchy.with_superclasses(target_types)
        used_preds = existing_source_preds or set()
        for prop in getattr(form, "properties", []):
            target_cls = getattr(prop, "target_class", None)
            if not target_cls or target_cls not in target_types:
                continue
            max_count = getattr(prop, "max_count", None)
            if max_count == 1 and prop.path in used_preds:
                continue
            return prop.path

    return DCTERMS_REFERENCES


async def build_wikilink_edge_operations(
    *,
    client: TriplestoreClient,
    shapes_service: ShapesService | None,
    source_iri: str,
    body_text: str,
    base_namespace: str,
    hidden_types: set[str] | None = None,
) -> list[Operation]:
    """Create deduplicated ``edge.create`` operations for resolved ``[[wikilinks]]``."""
    tokens = extract_wikilink_tokens(body_text)
    if not tokens:
        return []

    target_iris = await resolve_wikilink_targets(
        client, tokens, source_iri, hidden_types=hidden_types
    )
    if not target_iris:
        return []

    types_map = await _fetch_types_for_iris(client, [source_iri] + target_iris)
    source_form = None
    if shapes_service is not None:
        for st in sorted(types_map.get(source_iri, set())):
            try:
                source_form = await shapes_service.get_form_for_type(st)
                if source_form:
                    break
            except Exception:
                continue

    existing_pairs, existing_source_preds = await existing_edges_between(
        client, source_iri, target_iris
    )

    operations: list[Operation] = []
    for target_iri in target_iris:
        target_types = types_map.get(target_iri, set())
        predicate = await pick_wikilink_predicate(
            client,
            shapes_service,
            source_iri,
            target_types,
            source_form=source_form,
            existing_source_preds=existing_source_preds,
        )
        # Deduplicate against both exact (pred, target) AND existing dcterms:references
        if (predicate, target_iri) in existing_pairs:
            continue
        if any(t == target_iri for _, t in existing_pairs):
            continue

        edge_params = EdgeCreateParams(
            source=source_iri,
            target=target_iri,
            predicate=predicate,
        )
        edge_op = await handle_edge_create(edge_params, base_namespace)
        operations.append(edge_op)
        existing_pairs.add((predicate, target_iri))
        existing_source_preds.add(predicate)

    return operations


def escape_lucene_phrase(label: str) -> str:
    """Escape special Lucene characters for safe phrase search."""
    cleaned = _LUCENE_SPECIAL_RE.sub(r"\\\1", (label or "").strip())
    return cleaned


def extract_mention_snippet(
    body_text: str,
    label: str,
    context_chars: int = 55,
) -> str | None:
    """Find ``label`` in plain text / markdown body and return a ~120-char excerpt."""
    if not body_text or not label:
        return None
    plain = strip_markdown_for_excerpt(body_text)
    if not plain:
        return None
    idx = plain.lower().find(label.strip().lower())
    if idx == -1:
        return None
    start = max(0, idx - context_chars)
    end = min(len(plain), idx + len(label.strip()) + context_chars)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(plain) else ""
    return f"{prefix}{plain[start:end].strip()}{suffix}"


def wrap_first_unlinked_mention(body_text: str, label: str) -> str | None:
    """Wrap the first unlinked occurrence of ``label`` in ``[[label]]``.

    Skips fenced code blocks, inline code, existing ``[[...]]``/``![[...]]``
    tokens, Markdown links ``[...](...)``, and URLs. Returns ``None`` if no
    unlinked occurrence is found.
    """
    clean_label = (label or "").strip()
    if not body_text or not clean_label:
        return None

    pattern_str = re.escape(clean_label)
    if re.match(r"\w", clean_label[0]):
        pattern_str = r"(?<!\w)" + pattern_str
    if re.search(r"\w", clean_label[-1]):
        pattern_str = pattern_str + r"(?!\w)"
    mention_re = re.compile(pattern_str, re.IGNORECASE)

    parts = _PROTECTED_SPAN_RE.split(body_text)
    for idx, part in enumerate(parts):
        # Odd indices are protected spans matched by the capturing group
        if idx % 2 == 1:
            continue
        match = mention_re.search(part)
        if match:
            start, end = match.span()
            parts[idx] = f"{part[:start]}[[{clean_label}]]{part[end:]}"
            return "".join(parts)

    return None


async def find_unlinked_mentions(
    *,
    client: TriplestoreClient,
    label_service: LabelService,
    search_service: Any,
    object_iri: str,
    object_label: str,
    linked_iris: set[str],
    hidden_types: set[str] | None = None,
    limit: int = 15,
) -> list[dict[str, str]]:
    """Find objects whose body/description mentions ``object_label`` without an RDF edge."""
    clean_label = (object_label or "").strip()
    if not clean_label or len(clean_label) < 2 or clean_label == object_iri:
        return []

    excluded = set(linked_iris) | {object_iri}
    escaped = sparql_escape_string(clean_label)

    sparql = f"""SELECT DISTINCT ?mentioner ?bodyPred ?bodyText WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    ?mentioner ?bodyPred ?bodyText .
    FILTER(isIRI(?mentioner))
    FILTER(?mentioner != <{object_iri}>)
    FILTER(!STRSTARTS(STR(?mentioner), "urn:sempkm:event:"))
    FILTER(!STRSTARTS(STR(?mentioner), "urn:sempkm:canvas:"))
    FILTER(isLiteral(?bodyText))
    FILTER(
      ?bodyPred = <urn:sempkm:body>
      || STRENDS(STR(?bodyPred), ":body")
      || STRENDS(STR(?bodyPred), "/body")
      || STRENDS(STR(?bodyPred), "#body")
      || ?bodyPred = <http://purl.org/dc/terms/description>
      || ?bodyPred = <http://www.w3.org/2004/02/skos/core#definition>
      || ?bodyPred = <https://schema.org/description>
    )
    FILTER(CONTAINS(LCASE(STR(?bodyText)), LCASE("{escaped}")))
    FILTER NOT EXISTS {{ ?mentioner <{RDF_TYPE}> <{SEMPKM_EDGE_TYPE}> }}
    FILTER NOT EXISTS {{ ?mentioner <{RDF_TYPE}> <{SEMPKM_CANVAS_TYPE}> }}
  }}
}}
LIMIT 30"""

    candidate_rows: dict[str, dict[str, str]] = {}
    try:
        res = await client.query(sparql)
        for b in res.get("results", {}).get("bindings", []):
            m_iri = b.get("mentioner", {}).get("value", "")
            b_pred = b.get("bodyPred", {}).get("value", "")
            b_text = b.get("bodyText", {}).get("value", "")
            if not m_iri or m_iri in excluded or not _validate_iri(m_iri):
                continue
            if m_iri in candidate_rows:
                continue
            snippet = extract_mention_snippet(b_text, clean_label)
            if not snippet:
                continue
            candidate_rows[m_iri] = {
                "iri": m_iri,
                "bodyPredicate": b_pred,
                "snippet": snippet,
            }
    except Exception:
        logger.debug("Unlinked mentions SPARQL query failed for %s", object_iri, exc_info=True)

    # Optional LuceneSail supplement (catches indexed mentions if SPARQL returned few)
    if search_service is not None and len(candidate_rows) < limit:
        try:
            escaped_lucene = escape_lucene_phrase(clean_label)
            if escaped_lucene:
                fts_hits = await search_service.search(
                    f'"{escaped_lucene}"', limit=limit, fuzzy=False
                )
                for hit in fts_hits:
                    if not hit.iri or hit.iri in excluded or hit.iri in candidate_rows:
                        continue
                    if not _validate_iri(hit.iri):
                        continue
                    if hit.iri.startswith(("urn:sempkm:event:", "urn:sempkm:canvas:")):
                        continue
                    if hit.type and hidden_types and hit.type in hidden_types:
                        continue
                    # Only include if snippet or label match isn't just self-title
                    hit_snippet = strip_markdown_for_excerpt(hit.snippet or "")
                    if hit_snippet and clean_label.lower() in hit_snippet.lower():
                        candidate_rows[hit.iri] = {
                            "iri": hit.iri,
                            "bodyPredicate": "",
                            "snippet": hit_snippet[:140],
                        }
        except Exception:
            logger.debug("LuceneSail unlinked mentions lookup skipped", exc_info=True)

    if not candidate_rows:
        return []

    candidate_iris = list(candidate_rows.keys())
    types_map = await _fetch_types_for_iris(client, candidate_iris)
    hidden = hidden_types or set()

    filtered_iris = [
        iri
        for iri in candidate_iris
        if not (types_map.get(iri, set()) & hidden)
        and SEMPKM_EDGE_TYPE not in types_map.get(iri, set())
        and SEMPKM_CANVAS_TYPE not in types_map.get(iri, set())
    ][:limit]

    if not filtered_iris:
        return []

    labels = await label_service.resolve_batch(filtered_iris)
    mentions: list[dict[str, str]] = []
    for iri in filtered_iris:
        row = candidate_rows[iri]
        mentions.append(
            {
                "iri": iri,
                "label": labels.get(iri) or humanize_iri(iri),
                "snippet": row["snippet"],
                "bodyPredicate": row["bodyPredicate"],
            }
        )
    return mentions
