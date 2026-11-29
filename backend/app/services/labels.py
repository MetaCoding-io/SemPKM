"""Label resolution service with SPARQL COALESCE batch queries and TTL caching.

Resolves IRIs to human-readable labels using the precedence chain:
dcterms:title > rdfs:label > skos:prefLabel > schema:name > foaf:name > humanized IRI fallback.

Supports configurable language preferences, batch resolution in a single SPARQL
query, TTL-based caching with explicit invalidation, SHACL ``" Shape"`` suffix
cleanup, and CamelCase / QName / URN local-name humanization.
"""

import logging
import re
from typing import Optional

from cachetools import TTLCache

from app.services.prefixes import PrefixRegistry
from app.triplestore.client import TriplestoreClient
from app.rdf.namespaces import CURRENT_GRAPH

logger = logging.getLogger(__name__)

# CamelCase / acronym boundary splitters:
#   "ActionItem"   -> "Action Item"
#   "HTTPRequest"  -> "HTTP Request"
#   "dateCreated"  -> "date Created"
_CAMEL_ACRONYM_RE = re.compile(r"([A-Z]+)([A-Z][a-z])")
_CAMEL_LOWER_UPPER_RE = re.compile(r"([a-z0-9])([A-Z])")
_SEPARATOR_RE = re.compile(r"[_\-]+")
_WHITESPACE_RE = re.compile(r"\s+")


def _extract_local_name(iri: str) -> str:
    """Extract the local identifier segment from an IRI, URN, or QName.

    Examples:
        - ``urn:sempkm:model:basic-pkm:Note`` -> ``Note``
        - ``bpkm:ActionItem`` -> ``ActionItem``
        - ``http://purl.org/dc/terms/dateCreated`` -> ``dateCreated``
        - ``http://www.w3.org/2001/XMLSchema#dateTime`` -> ``dateTime``
    """
    value = iri.strip().rstrip("/#")
    if not value:
        return iri
    if "#" in value:
        return value.rsplit("#", 1)[-1]
    if "/" in value:
        after_slash = value.rsplit("/", 1)[-1]
        if ":" in after_slash:
            return after_slash.rsplit(":", 1)[-1]
        return after_slash
    if ":" in value:
        return value.rsplit(":", 1)[-1]
    return value


def _is_shape_iri(iri: str) -> bool:
    """Return True if *iri* refers to a SHACL shape resource."""
    if not iri:
        return False
    if ":shapes:" in iri or "/shapes/" in iri:
        return True
    local = _extract_local_name(iri)
    return len(local) > len("Shape") and local.endswith("Shape")


def strip_shape_suffix(label: str) -> str:
    """Strip a leaked trailing ``" Shape"`` suffix from a SHACL shape label.

    Preserves the label unchanged if it is literally ``"Shape"`` or does not
    end with ``" Shape"``.
    """
    if not label:
        return label
    trimmed = label.strip()
    if len(trimmed) > len(" Shape") and trimmed.endswith(" Shape"):
        return trimmed[: -len(" Shape")].rstrip()
    return label


def humanize_local_name(raw: str) -> str:
    """Convert a CamelCase, snake_case, kebab-case, or Shape local name into display text.

    Examples:
        - ``ActionItem`` -> ``Action Item``
        - ``Note`` -> ``Note``
        - ``ProjectShape`` -> ``Project``
        - ``dateCreated`` -> ``Date Created``
        - ``action_item`` -> ``Action Item``
        - ``HTTPRequest`` -> ``HTTP Request``
    """
    if not raw:
        return raw
    text = raw.strip()
    if not text:
        return raw

    # Strip compound "Shape" / "_Shape" / " Shape" suffix (never blank out bare "Shape")
    if len(text) > len(" Shape") and text.endswith(" Shape"):
        text = text[: -len(" Shape")].rstrip()
    elif len(text) > len("Shape") and text.endswith("Shape"):
        prefix_part = text[: -len("Shape")].rstrip("_- ")
        if prefix_part:
            text = prefix_part

    # Split separators and CamelCase / acronym boundaries
    text = _SEPARATOR_RE.sub(" ", text)
    text = _CAMEL_ACRONYM_RE.sub(r"\1 \2", text)
    text = _CAMEL_LOWER_UPPER_RE.sub(r"\1 \2", text)
    text = _WHITESPACE_RE.sub(" ", text).strip()

    if not text:
        return raw

    # Capitalize all-lowercase words while preserving intentional casing/acronyms
    words: list[str] = []
    for word in text.split(" "):
        if word.islower():
            words.append(word[0].upper() + word[1:])
        else:
            words.append(word)
    return " ".join(words)


def humanize_iri(iri: str) -> str:
    """Convert a raw IRI, URN, or QName into a clean human-readable display label."""
    if not iri:
        return iri
    local = _extract_local_name(iri)
    if not local:
        return iri
    return humanize_local_name(local)


class LabelService:
    """Resolve IRIs to human-readable labels with caching.

    Uses SPARQL COALESCE for precedence-based label resolution and
    VALUES for batch queries. Results are cached with TTL expiry.
    """

    def __init__(
        self,
        triplestore_client: TriplestoreClient,
        prefix_registry: PrefixRegistry,
        ttl: int = 300,
        maxsize: int = 4096,
    ) -> None:
        self._client = triplestore_client
        self._prefixes = prefix_registry
        self._cache: TTLCache[str, str] = TTLCache(maxsize=maxsize, ttl=ttl)
        self._language_prefs: list[str] = ["en"]

    async def resolve(self, iri: str) -> str:
        """Resolve a single IRI to its best human-readable label.

        Checks cache first, then falls back to batch resolution.
        """
        if iri in self._cache:
            return self._cache[iri]
        results = await self.resolve_batch([iri])
        return results.get(iri, self._iri_fallback(iri))

    async def resolve_batch(self, iris: list[str]) -> dict[str, str]:
        """Resolve multiple IRIs in a single SPARQL query.

        Checks cache for each IRI, collects misses, runs a single
        VALUES-based SPARQL query with COALESCE for the precedence chain,
        and caches all results.
        """
        results: dict[str, str] = {}
        misses: list[str] = []

        for iri in iris:
            if iri in self._cache:
                results[iri] = self._cache[iri]
            else:
                misses.append(iri)

        if not misses:
            return results

        # Build VALUES clause for batch query
        values_clause = " ".join(f"(<{iri}>)" for iri in misses)
        lang = self._language_prefs[0] if self._language_prefs else "en"

        query = f"""
        PREFIX dcterms: <http://purl.org/dc/terms/>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
        PREFIX schema: <https://schema.org/>
        PREFIX foaf: <http://xmlns.com/foaf/0.1/>
        PREFIX res: <urn:sempkm:model:research:>
        PREFIX crm: <urn:sempkm:model:crm:>

        SELECT ?iri ?label ?t ?nonProse ?prose ?cfn ?cln
        FROM <{CURRENT_GRAPH}>
        FROM <urn:sempkm:inferred>
        WHERE {{
          VALUES (?iri) {{ {values_clause} }}
          OPTIONAL {{ ?iri dcterms:title ?t . {self._build_lang_filter("?t", lang)} }}
          OPTIONAL {{ ?iri rdfs:label ?r . {self._build_lang_filter("?r", lang)} }}
          OPTIONAL {{ ?iri skos:prefLabel ?s . {self._build_lang_filter("?s", lang)} }}
          OPTIONAL {{ ?iri schema:name ?n . {self._build_lang_filter("?n", lang)} }}
          OPTIONAL {{ ?iri foaf:name ?f . {self._build_lang_filter("?f", lang)} }}
          OPTIONAL {{ ?iri res:title ?rt . {self._build_lang_filter("?rt", lang)} }}
          OPTIONAL {{ ?iri crm:dealName ?cd . {self._build_lang_filter("?cd", lang)} }}
          OPTIONAL {{ ?iri res:statement ?rs . {self._build_lang_filter("?rs", lang)} }}
          OPTIONAL {{ ?iri res:question ?rq . {self._build_lang_filter("?rq", lang)} }}
          OPTIONAL {{ ?iri res:thesis ?rth . {self._build_lang_filter("?rth", lang)} }}
          OPTIONAL {{ ?iri res:description ?rd . {self._build_lang_filter("?rd", lang)} }}
          OPTIONAL {{ ?iri crm:firstName ?cfn . {self._build_lang_filter("?cfn", lang)} }}
          OPTIONAL {{ ?iri crm:lastName ?cln . {self._build_lang_filter("?cln", lang)} }}
          BIND(COALESCE(?t, ?r, ?s, ?n, ?f, ?rt, ?cd) AS ?nonProse)
          BIND(COALESCE(?rs, ?rq, ?rth, ?rd) AS ?prose)
          BIND(COALESCE(?t, ?r, ?s, ?n, ?f, ?rt, ?cd, ?rs, ?rq, ?rth, ?rd) AS ?label)
        }}
        """

        try:
            sparql_results = await self._client.query(query)
        except Exception:
            logger.warning("SPARQL label query failed", exc_info=True)
            # Fall back to IRI fallbacks for all misses
            for iri in misses:
                fallback = self._iri_fallback(iri)
                self._cache[iri] = fallback
                results[iri] = fallback
            return results

        # Track which IRIs got results from SPARQL
        resolved_iris: set[str] = set()

        for binding in sparql_results.get("results", {}).get("bindings", []):
            iri_val = binding["iri"]["value"]
            resolved_iris.add(iri_val)
            raw_label = binding.get("label", {}).get("value", "")
            if not raw_label:
                cfn = binding.get("cfn", {}).get("value", "").strip()
                cln = binding.get("cln", {}).get("value", "").strip()
                raw_label = " ".join(part for part in (cfn, cln) if part)

            if raw_label:
                has_explicit_title = bool(binding.get("t", {}).get("value"))
                has_non_prose = bool(binding.get("nonProse", {}).get("value"))
                prose_val = binding.get("prose", {}).get("value", "")
                is_prose = (not has_non_prose) and bool(prose_val) and (raw_label == prose_val)
                label = self._clean_resolved_label(
                    iri_val,
                    raw_label,
                    has_explicit_title=has_explicit_title,
                    is_prose=is_prose,
                )
                self._cache[iri_val] = label
                results[iri_val] = label
            else:
                fallback = self._iri_fallback(iri_val)
                self._cache[iri_val] = fallback
                results[iri_val] = fallback

        # Handle IRIs that weren't in SPARQL results at all
        for iri in misses:
            if iri not in resolved_iris:
                fallback = self._iri_fallback(iri)
                self._cache[iri] = fallback
                results[iri] = fallback

        return results

    def invalidate(self, iris: list[str]) -> None:
        """Remove specific IRIs from cache after writes.

        Called after EventStore commits to ensure write-your-own-read
        consistency for label changes.
        """
        for iri in iris:
            self._cache.pop(iri, None)

    def set_language_prefs(self, langs: list[str]) -> None:
        """Set language preferences and clear entire cache.

        Language change invalidates all cached labels since resolution
        results depend on the language filter.
        """
        self._language_prefs = langs
        self._cache.clear()

    @staticmethod
    def _clean_resolved_label(
        iri: str,
        label: str,
        *,
        has_explicit_title: bool = False,
        is_prose: bool = False,
        max_prose_len: int = 120,
    ) -> str:
        """Clean a SPARQL-resolved label without altering explicit user titles.

        User-authored ``dcterms:title`` values and ordinary resource labels are
        returned verbatim. For SHACL shape IRIs (e.g. ``...ProjectShape`` or
        ``...:shapes:...``) whose ``rdfs:label`` carries a leaked ``" Shape"``
        suffix, strip that suffix cleanly. Long prose fallback labels (e.g.
        ``res:statement`` or ``res:description``) are trimmed cleanly at a
        word boundary.
        """
        if has_explicit_title:
            return label
        if _is_shape_iri(iri):
            return strip_shape_suffix(label)
        if is_prose:
            collapsed = _WHITESPACE_RE.sub(" ", label).strip()
            if len(collapsed) > max_prose_len:
                clipped = collapsed[:max_prose_len].rsplit(" ", 1)[0].rstrip(" ,;:-")
                return (clipped or collapsed[:max_prose_len]) + "…"
            return collapsed
        return label

    def _iri_fallback(self, iri: str) -> str:
        """Generate a human-readable fallback label for an IRI or QName.

        Compacts via PrefixRegistry when possible, extracts the local name,
        strips leaked SHACL ``Shape`` suffixes, and humanizes CamelCase /
        snake_case / kebab-case identifiers (e.g. ``bpkm:ActionItem`` ->
        ``Action Item``, ``urn:sempkm:model:basic-pkm:Note`` -> ``Note``).
        """
        qname = self._prefixes.compact(iri)
        candidate = qname if qname != iri else iri
        humanized = humanize_iri(candidate)
        if humanized:
            return humanized
        return iri

    @staticmethod
    def _build_lang_filter(var: str, lang: str) -> str:
        """Build SPARQL FILTER clause for language preference.

        Accepts both untagged literals (LANG() = "") and language-matched
        literals per research Pitfall 6.
        """
        return f'FILTER(LANG({var}) = "" || LANG({var}) = "{lang}")'
