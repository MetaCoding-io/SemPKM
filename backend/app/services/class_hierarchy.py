"""Follow ``rdfs:subClassOf`` across installed models when a query runs.

A model may declare its class a kind of another model's class. Lists, pickers and
views that ask for the parent then include the child, without storing inferred
types (which would also show the child under the parent in the explorer).

The hierarchy is process-wide: ``configure`` it once at startup and ``invalidate``
it when models change. Unconfigured, every class only matches itself.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable, Iterable

from cachetools import TTLCache
from rdflib import Graph, URIRef
from rdflib.namespace import RDF, RDFS

from app.sparql.builder import safe_iri

logger = logging.getLogger(__name__)

_loader: Callable[[], Awaitable[Graph]] | None = None
_cache: TTLCache[str, Graph] = TTLCache(maxsize=1, ttl=60)


def configure(loader: Callable[[], Awaitable[Graph]] | None) -> None:
    """Set the loader that returns the merged ontology of the installed models."""
    global _loader
    _loader = loader
    _cache.clear()


def invalidate() -> None:
    """Forget the cached hierarchy after a model is installed, updated or removed."""
    _cache.clear()


async def _graph() -> Graph:
    if _loader is None:
        return Graph()
    if "ontology" not in _cache:
        try:
            _cache["ontology"] = await _loader()
        except Exception:
            logger.warning("Could not load the class hierarchy; matching exact types", exc_info=True)
            return Graph()
    return _cache["ontology"]


async def subclasses(class_iri: str) -> list[str]:
    """*class_iri* first, then every class below it."""
    graph = await _graph()
    below = {str(c) for c in graph.transitive_subjects(RDFS.subClassOf, URIRef(class_iri))
             if isinstance(c, URIRef)}
    return [class_iri, *sorted(below - {class_iri})]


async def with_superclasses(class_iris: Iterable[str]) -> set[str]:
    """The given classes plus every class above them."""
    graph = await _graph()
    found = set(class_iris)
    for iri in list(found):
        found |= {str(c) for c in graph.transitive_objects(URIRef(iri), RDFS.subClassOf)
                  if isinstance(c, URIRef)}
    return found


async def include_subclasses(query: str, class_iri: str | None) -> str:
    """Make ``?x a <class_iri>`` in the WHERE part of *query* match subclasses too.

    The test becomes a DISTINCT sub-select, so an object with both types gives one row.
    The query is returned unchanged when the class has no subclasses.
    """
    if not class_iri:
        return query
    classes = await subclasses(class_iri)
    where = re.search(r"\bWHERE\b", query, re.IGNORECASE)
    if len(classes) == 1 or where is None:
        return query
    values = " ".join(safe_iri(c) for c in classes)
    pattern = re.compile(
        rf"(\?\w+)\s+(?:a|rdf:type|<{re.escape(str(RDF.type))}>)\s+<{re.escape(class_iri)}>\s*(;|\.|(?=\}}))"
    )

    def replace(match: re.Match[str]) -> str:
        var, end = match.groups()
        test = f"{{ SELECT DISTINCT {var} WHERE {{ VALUES ?_kind {{ {values} }} {var} a ?_kind }} }}"
        return f"{test} {var} " if end == ";" else f"{test} {end}"

    return query[: where.start()] + pattern.sub(replace, query[where.start():])
