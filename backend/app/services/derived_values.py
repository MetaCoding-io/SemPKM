"""Properties whose value a Mental Model works out from other properties.

A model declares them in ``manifest.yaml``::

    derived_properties:
      - target_class: "ex:Errand"
        property: "other:status"
        rules:                       # the first rule whose conditions all hold wins
          - when: {"ex:finished": "true"}
            value: "done"
        default: "todo"

``EventStore`` recomputes them inside the transaction of every change, so they are
never stale and writing to one directly has no lasting effect.

The rules are process-wide: ``configure`` a loader once at startup and ``invalidate``
when models change. Unconfigured, nothing is derived.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Any

from rdflib import Literal, URIRef
from rdflib.namespace import RDF

from app.models.manifest import ManifestSchema
from app.models.migrations import expand_term
from app.sparql.builder import safe_iri

logger = logging.getLogger(__name__)
MAX_SUBJECTS_PER_QUERY = 500


@dataclass(frozen=True)
class DerivedProperty:
    """One derived property with all names expanded to IRIs."""

    target_class: str
    property: str
    rules: tuple[tuple[tuple[tuple[str, str], ...], str], ...]
    default: str | None

    @property
    def watched(self) -> set[str]:
        return {self.property} | {p for when, _ in self.rules for p, _ in when}

    def value_for(self, values: dict[str, set[str]]) -> str | None:
        for when, value in self.rules:
            if all(expected in values.get(prop, set()) for prop, expected in when):
                return value
        return self.default


def from_manifest(manifest: ManifestSchema) -> list[DerivedProperty]:
    """Read a manifest's derived properties, expanding its prefixes."""
    def iri(name: str) -> str:
        expanded = str(expand_term(name, manifest.prefixes))
        safe_iri(expanded)
        return expanded

    return [
        DerivedProperty(
            iri(d.target_class), iri(d.property),
            tuple((tuple((iri(p), v) for p, v in r.when.items()), r.value) for r in d.rules),
            d.default,
        )
        for d in manifest.derived_properties
    ]


_loader: Callable[[], Awaitable[list[DerivedProperty]]] | None = None
_loaded: list[DerivedProperty] | None = None


def configure(loader: Callable[[], Awaitable[list[DerivedProperty]]] | None) -> None:
    global _loader, _loaded
    _loader, _loaded = loader, None


def invalidate() -> None:
    global _loaded
    _loaded = None


async def active() -> list[DerivedProperty]:
    """Derived properties of the installed models."""
    global _loaded
    if _loader is None:
        return []
    if _loaded is None:
        try:
            _loaded = await _loader()
        except Exception:
            logger.warning("Could not load derived properties", exc_info=True)
            return []
    return _loaded


async def changes(
    query: Callable[[str], Awaitable[dict[str, Any]]], graph: str,
    specs: list[DerivedProperty], touched: Iterable[tuple],
) -> tuple[list[tuple], list[tuple]]:
    """Triples to remove and add after a change that wrote the *touched* triples.

    *query* must see the change, so pass the open transaction's query function.
    """
    touched = list(touched)
    removed: list[tuple] = []
    added: list[tuple] = []
    for spec in specs:
        subjects = sorted({
            str(s) for s, p, o in touched if isinstance(s, URIRef)
            and (str(p) in spec.watched or (p == RDF.type and str(o) == spec.target_class))
        })
        for start in range(0, len(subjects), MAX_SUBJECTS_PER_QUERY):
            chunk = " ".join(safe_iri(s) for s in subjects[start:start + MAX_SUBJECTS_PER_QUERY])
            props = " ".join(safe_iri(p) for p in sorted(spec.watched))
            result = await query(
                f"SELECT ?s ?p ?o WHERE {{ GRAPH {safe_iri(graph)} {{ VALUES ?s {{ {chunk} }} "
                f"?s a {safe_iri(spec.target_class)} . "
                f"OPTIONAL {{ VALUES ?p {{ {props} }} ?s ?p ?o }} }} }}"
            )
            found: dict[str, dict[str, set[str]]] = {}
            for row in result["results"]["bindings"]:
                values = found.setdefault(row["s"]["value"], {})
                if "p" in row and "o" in row:
                    values.setdefault(row["p"]["value"], set()).add(row["o"]["value"])
            for subject, values in found.items():
                wanted = spec.value_for(values)
                if values.get(spec.property, set()) == ({wanted} if wanted is not None else set()):
                    continue
                s, p = URIRef(subject), URIRef(spec.property)
                removed.append((s, p))
                if wanted is not None:
                    added.append((s, p, Literal(wanted)))
    return removed, added
