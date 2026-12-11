"""Live wiki-link, embed, and rename synchronization for VFS writes.

Reuses the ``WIKILINK_FULL_RE`` pattern from ``app.obsidian.executor`` /
``scanner.py`` and batch label-resolution SPARQL patterns from
``app.canvas.router.resolve_wikilinks`` to keep RDF graph edges consistent
on every body-mutating PUT, new object creation, and title rename:

1. ``[[wikilinks]]`` -> ``dcterms:references``
2. ``![[embeds]]`` -> ``foaf:depiction`` (images) / ``bpkm:embeds`` (other)
3. Unresolved targets -> ``bpkm:unresolvedRef`` multi-valued literal
4. Late reconciliation -> on ``object.create``, converts matching
   ``bpkm:unresolvedRef`` literals into resolved edges
5. Rename propagation -> on ``dcterms:title`` change (Foo -> Bar), finds
   all referencing objects via ``dcterms:references`` / embeds and rewrites
   ``[[Foo]]`` / ``[[Foo|alias]]`` in their bodies with ``"auto: title rename"``
   provenance.
"""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path
from typing import Any

from rdflib import Literal, URIRef
from rdflib.namespace import XSD

from app.events.store import EventStore, Operation
from app.rdf.namespaces import CURRENT_GRAPH, SEMPKM
from app.sparql.builder import safe_iri, sparql_escape_string
from app.vfs.blobs import BPKM_NS, NFO_FILE_NAME, DCTERMS_FORMAT

logger = logging.getLogger(__name__)

# Reused from app.obsidian.executor / scanner.py: excludes ![[embeds]] and \[[escaped]]
WIKILINK_FULL_RE = re.compile(
    r"(?<![!\\])\[\[([^\]\|#]+)(?:#[^\]\|]*)?\s*(?:\|([^\]]*))?\]\]"
)

# Sibling regex matching ![[embeds]] (images, PDFs, transcluded notes), excluding \![[escaped]]
EMBED_RE = re.compile(
    r"(?<!\\)!\[\[([^\]\|#]+)(?:#[^\]\|]*)?\s*(?:\|([^\]]*))?\]\]"
)

# Fenced code blocks and inline code spans to strip/preserve before link/embed extraction
CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```", re.MULTILINE)
INLINE_CODE_RE = re.compile(r"(`+)[^\n]*?\1")

DCTERMS_REFERENCES = "http://purl.org/dc/terms/references"
BPKM_EMBEDS = f"{BPKM_NS}embeds"
FOAF_DEPICTION = "http://xmlns.com/foaf/0.1/depiction"
BPKM_UNRESOLVED_REF = f"{BPKM_NS}unresolvedRef"

IMAGE_EXTENSIONS = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".svg", ".webp", ".avif", ".ico",
})

_LABEL_PREDICATES = (
    "http://purl.org/dc/terms/title",
    "http://www.w3.org/2000/01/rdf-schema#label",
    "http://www.w3.org/2004/02/skos/core#prefLabel",
    "https://schema.org/name",
    "http://xmlns.com/foaf/0.1/name",
    NFO_FILE_NAME,
)


def extract_wikilinks_and_embeds(body: str) -> tuple[list[str], list[str]]:
    """Extract deduplicated ``[[wikilinks]]`` and ``![[embeds]]`` from Markdown.

    Strips fenced code blocks before scanning. Multiple occurrences of the same
    target collapse to a single entry while preserving first-seen order.
    """
    if not body:
        return [], []
    clean_body = CODE_BLOCK_RE.sub("", body)
    clean_body = INLINE_CODE_RE.sub("", clean_body)

    links: list[str] = []
    seen_links: set[str] = set()
    for match in WIKILINK_FULL_RE.finditer(clean_body):
        target = match.group(1).strip()
        if target and target not in seen_links:
            seen_links.add(target)
            links.append(target)

    embeds: list[str] = []
    seen_embeds: set[str] = set()
    for match in EMBED_RE.finditer(clean_body):
        target = match.group(1).strip()
        if target and target not in seen_embeds:
            seen_embeds.add(target)
            embeds.append(target)

    return links, embeds


def is_image_embed(target: str, mime_type: str | None = None) -> bool:
    """Return True if an embed target is an image (by MIME type or extension)."""
    if mime_type and mime_type.strip().lower().startswith("image/"):
        return True
    ext = Path((target or "").strip()).suffix.lower()
    return ext in IMAGE_EXTENSIONS


def _get_commit_client(event_store: Any, loop_local: bool = False):
    """Build a loop-local TriplestoreClient + EventStore inside WSGI threads if needed."""
    if not loop_local:
        return None, event_store
    from app.triplestore.client import TriplestoreClient

    client = getattr(event_store, "_client", None)
    if (
        isinstance(event_store, EventStore)
        and isinstance(client, TriplestoreClient)
        and isinstance(getattr(client, "base_url", None), str)
        and isinstance(getattr(client, "repository_id", None), str)
    ):
        temp_client = TriplestoreClient(client.base_url, client.repository_id)
        return temp_client, EventStore(temp_client)
    return None, event_store


class _SyncQueryAdapter:
    """Wrap a sync or async triplestore client so async wikilink helpers can query."""

    def __init__(self, sync_client: Any) -> None:
        self._sync = sync_client

    async def query(self, sparql: str) -> dict:
        import inspect
        res = self._sync.query(sparql)
        if inspect.isawaitable(res):
            return await res
        return res


def _pick_query_client(temp_client: Any, client: Any, event_store: Any) -> Any:
    if temp_client is not None:
        return temp_client
    for candidate in (client, getattr(event_store, "_client", None)):
        if candidate is None or not hasattr(candidate, "query"):
            continue
        q_fn = getattr(candidate, "query", None)
        if asyncio.iscoroutinefunction(q_fn) or type(q_fn).__name__ == "AsyncMock":
            return candidate
        return _SyncQueryAdapter(candidate)
    return None


async def resolve_targets_batch_async(
    client: Any,
    targets: list[str],
) -> dict[str, dict[str, str] | None]:
    """Batch-resolve target title/filename strings to ``{iri, mime_type}`` via SPARQL."""
    unique = [t.strip() for t in dict.fromkeys(targets) if t and t.strip()]
    resolved: dict[str, dict[str, str] | None] = {t: None for t in unique}
    if not unique or client is None:
        return resolved

    lower_literals = ", ".join(f'"{sparql_escape_string(t.lower())}"' for t in unique)
    label_values = " ".join(f"<{p}>" for p in _LABEL_PREDICATES)
    sparql = f"""
    SELECT ?title ?iri ?fmt WHERE {{
      GRAPH <{CURRENT_GRAPH}> {{
        ?iri ?labelProp ?title .
        VALUES ?labelProp {{ {label_values} }}
        OPTIONAL {{ ?iri <{DCTERMS_FORMAT}> ?fmt }}
      }}
      FILTER(LCASE(STR(?title)) IN ({lower_literals}))
    }}
    """
    result = await client.query(sparql)
    bindings = (
        result.get("results", {}).get("bindings", [])
        if isinstance(result, dict)
        else []
    )
    by_exact: dict[str, dict[str, str]] = {}
    by_lower: dict[str, dict[str, str]] = {}
    for b in bindings:
        title_val = b.get("title", {}).get("value", "")
        iri_val = b.get("iri", {}).get("value", "")
        fmt_val = b.get("fmt", {}).get("value", "")
        if not title_val or not iri_val:
            continue
        info = {"iri": iri_val, "mime_type": fmt_val}
        by_exact.setdefault(title_val, info)
        by_lower.setdefault(title_val.lower(), info)

    for t in unique:
        resolved[t] = by_exact.get(t) or by_lower.get(t.lower())

    return resolved


async def _query_existing_sync_state(
    client: Any,
    source_iri: str,
) -> tuple[set[str], set[str], set[str], set[str]]:
    """Return existing (references, embeds, depictions, unresolved_refs) for ``source_iri``."""
    safe_src = safe_iri(source_iri)
    sparql = f"""
    SELECT ?p ?o WHERE {{
      GRAPH <{CURRENT_GRAPH}> {{
        {safe_src} ?p ?o .
        VALUES ?p {{
          <{DCTERMS_REFERENCES}>
          <{BPKM_EMBEDS}>
          <{FOAF_DEPICTION}>
          <{BPKM_UNRESOLVED_REF}>
        }}
      }}
    }}
    """
    result = await client.query(sparql)
    bindings = (
        result.get("results", {}).get("bindings", [])
        if isinstance(result, dict)
        else []
    )
    refs: set[str] = set()
    embeds: set[str] = set()
    depictions: set[str] = set()
    unresolved: set[str] = set()
    for b in bindings:
        p = b.get("p", {}).get("value", "")
        o = b.get("o", {}).get("value", "")
        if not o:
            continue
        if p == DCTERMS_REFERENCES:
            refs.add(o)
        elif p == BPKM_EMBEDS:
            embeds.add(o)
        elif p == FOAF_DEPICTION:
            depictions.add(o)
        elif p == BPKM_UNRESOLVED_REF:
            unresolved.add(o)
    return refs, embeds, depictions, unresolved


async def reconcile_body_links_async(
    *,
    source_iri: str,
    body: str,
    client: Any,
    event_store: Any,
    user_iri: str | None = None,
    user_role: str = "member",
    loop_local: bool = False,
) -> dict[str, Any]:
    """Extract, resolve, and reconcile wiki-links & embeds for ``source_iri``.

    Returns a summary dict with added/removed edge counts and unresolved refs.
    """
    links, embeds = extract_wikilinks_and_embeds(body)
    temp_client, active_store = _get_commit_client(event_store, loop_local=loop_local)
    query_client = _pick_query_client(temp_client, client, event_store)
    if query_client is None:
        return {"references_added": 0, "references_removed": 0, "embeds_added": 0, "embeds_removed": 0, "unresolved_refs": []}

    try:
        resolved_map = await resolve_targets_batch_async(query_client, links + embeds)

        desired_refs: set[str] = set()
        desired_embeds: set[str] = set()
        desired_depictions: set[str] = set()
        desired_unresolved: set[str] = set()

        for target in links:
            hit = resolved_map.get(target)
            if hit and hit["iri"] != source_iri:
                desired_refs.add(hit["iri"])
            elif hit is None:
                desired_unresolved.add(target)

        for target in embeds:
            hit = resolved_map.get(target)
            if hit and hit["iri"] != source_iri:
                if is_image_embed(target, hit.get("mime_type")):
                    desired_depictions.add(hit["iri"])
                else:
                    desired_embeds.add(hit["iri"])
            elif hit is None:
                desired_unresolved.add(target)

        cur_refs, cur_embeds, cur_depictions, cur_unresolved = await _query_existing_sync_state(
            query_client, source_iri
        )

        subject = URIRef(source_iri)
        inserts: list[tuple] = []
        delete_data: list[tuple] = []

        for pred_str, desired_set, current_set, is_literal in (
            (DCTERMS_REFERENCES, desired_refs, cur_refs, False),
            (BPKM_EMBEDS, desired_embeds, cur_embeds, False),
            (FOAF_DEPICTION, desired_depictions, cur_depictions, False),
            (BPKM_UNRESOLVED_REF, desired_unresolved, cur_unresolved, True),
        ):
            pred = URIRef(pred_str)
            for val in sorted(desired_set - current_set):
                term = Literal(val) if is_literal else URIRef(val)
                inserts.append((subject, pred, term))
            for val in sorted(current_set - desired_set):
                term = Literal(val) if is_literal else URIRef(val)
                delete_data.append((subject, pred, term))

        if inserts or delete_data:
            op = Operation(
                operation_type="wikilink.sync",
                affected_iris=[source_iri],
                description=f"Synced wiki-links and embeds on {source_iri}",
                data_triples=inserts + delete_data,
                materialize_inserts=inserts,
                materialize_delete_data=delete_data,
            )
            await active_store.commit(
                [op],
                performed_by=URIRef(user_iri) if user_iri else None,
                performed_by_role=user_role,
            )

        return {
            "references_added": len(desired_refs - cur_refs),
            "references_removed": len(cur_refs - desired_refs),
            "embeds_added": len((desired_embeds - cur_embeds) | (desired_depictions - cur_depictions)),
            "embeds_removed": len((cur_embeds - desired_embeds) | (cur_depictions - desired_depictions)),
            "unresolved_refs": sorted(desired_unresolved),
        }
    finally:
        if temp_client is not None:
            await temp_client.close()


def reconcile_body_links_sync(
    *,
    source_iri: str,
    body: str,
    event_store: Any,
    client: Any = None,
    user_iri: str | None = None,
    user_role: str = "member",
) -> dict[str, Any]:
    """Sync wrapper for ``reconcile_body_links_async`` safe inside WSGI threads."""
    return asyncio.run(
        reconcile_body_links_async(
            source_iri=source_iri,
            body=body,
            client=client,
            event_store=event_store,
            user_iri=user_iri,
            user_role=user_role,
            loop_local=True,
        )
    )


async def reconcile_unresolved_refs_for_new_object_async(
    *,
    new_iri: str,
    titles: list[str],
    mime_type: str | None = None,
    client: Any,
    event_store: Any,
    user_iri: str | None = None,
    user_role: str = "member",
    loop_local: bool = False,
) -> int:
    """Late reconciliation: resolve existing ``bpkm:unresolvedRef`` pointing to a new object.

    Returns the number of reconciled reference edges created.
    """
    clean_titles = [t.strip() for t in dict.fromkeys(titles) if t and t.strip()]
    if not clean_titles:
        return 0

    temp_client, active_store = _get_commit_client(event_store, loop_local=loop_local)
    query_client = _pick_query_client(temp_client, client, event_store)
    if query_client is None:
        return 0

    try:
        lower_literals = ", ".join(f'"{sparql_escape_string(t.lower())}"' for t in clean_titles)
        sparql = f"""
        SELECT ?source ?refVal ?body WHERE {{
          GRAPH <{CURRENT_GRAPH}> {{
            ?source <{BPKM_UNRESOLVED_REF}> ?refVal .
            OPTIONAL {{
              ?source ?bodyPred ?body .
              FILTER(STRENDS(STR(?bodyPred), ":body") || STR(?bodyPred) = "{SEMPKM.body}")
            }}
          }}
          FILTER(LCASE(STR(?refVal)) IN ({lower_literals}))
        }}
        """
        result = await query_client.query(sparql)
        bindings = (
            result.get("results", {}).get("bindings", [])
            if isinstance(result, dict)
            else []
        )
        if not bindings:
            return 0

        target_ref = URIRef(new_iri)
        inserts: list[tuple] = []
        delete_data: list[tuple] = []
        affected: list[str] = []

        seen_pairs: set[tuple[str, str]] = set()
        for b in bindings:
            src = b.get("source", {}).get("value", "")
            ref_val = b.get("refVal", {}).get("value", "")
            body_text = b.get("body", {}).get("value", "")
            if not src or not ref_val or src == new_iri:
                continue
            pair = (src, ref_val)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)

            src_ref = URIRef(src)
            delete_data.append((src_ref, URIRef(BPKM_UNRESOLVED_REF), Literal(ref_val)))
            # Determine if source embedded or linked (or both)
            _, embeds = extract_wikilinks_and_embeds(body_text)
            links, _ = extract_wikilinks_and_embeds(body_text)
            ref_lower = ref_val.lower()
            is_embedded = any(e.lower() == ref_lower for e in embeds)
            is_linked = any(l.lower() == ref_lower for l in links) or not is_embedded

            if is_linked:
                inserts.append((src_ref, URIRef(DCTERMS_REFERENCES), target_ref))
            if is_embedded:
                pred_iri = FOAF_DEPICTION if is_image_embed(ref_val, mime_type) else BPKM_EMBEDS
                inserts.append((src_ref, URIRef(pred_iri), target_ref))

            if src not in affected:
                affected.append(src)

        if not inserts and not delete_data:
            return 0

        op = Operation(
            operation_type="wikilink.reconcile_late",
            affected_iris=[new_iri, *affected],
            description=f"Late reconciliation of unresolved wiki-links to {new_iri}",
            data_triples=inserts + delete_data,
            materialize_inserts=inserts,
            materialize_delete_data=delete_data,
        )
        await active_store.commit(
            [op],
            performed_by=URIRef(user_iri) if user_iri else None,
            performed_by_role=user_role,
        )
        return len(affected)
    finally:
        if temp_client is not None:
            await temp_client.close()


def reconcile_unresolved_refs_for_new_object_sync(
    *,
    new_iri: str,
    titles: list[str],
    mime_type: str | None = None,
    event_store: Any,
    client: Any = None,
    user_iri: str | None = None,
    user_role: str = "member",
) -> int:
    """Sync wrapper for ``reconcile_unresolved_refs_for_new_object_async``."""
    return asyncio.run(
        reconcile_unresolved_refs_for_new_object_async(
            new_iri=new_iri,
            titles=titles,
            mime_type=mime_type,
            client=client,
            event_store=event_store,
            user_iri=user_iri,
            user_role=user_role,
            loop_local=True,
        )
    )


def rewrite_wikilinks_for_rename(body: str, old_title: str, new_title: str) -> str:
    """Rewrite ``[[old_title]]`` / ``[[old_title|alias]]`` / ``[[old_title#h]]`` -> ``new_title``.

    Preserves fenced code blocks verbatim and preserves headings and aliases.
    """
    if not body or not old_title or not new_title or old_title == new_title:
        return body

    # Preserve fenced code blocks using placeholder substitution
    code_blocks: list[str] = []

    def _stash_code(match: re.Match[str]) -> str:
        idx = len(code_blocks)
        code_blocks.append(match.group(0))
        return f"\x00CODEBLOCK_{idx}\x00"

    masked = CODE_BLOCK_RE.sub(_stash_code, body)
    masked = INLINE_CODE_RE.sub(_stash_code, masked)

    escaped_old = re.escape(old_title.strip())
    # Match both [[old...]] and ![[old...]], skipping escaped \[[ / \![[ / !\[[
    pattern = re.compile(
        rf"((?<![!\\])!?\[\[){escaped_old}(\s*(?:#[^\]\|]*)?\s*(?:\|[^\]]*)?\]\])",
        re.IGNORECASE,
    )

    def _replace(match: re.Match[str]) -> str:
        return f"{match.group(1)}{new_title}{match.group(2)}"

    rewritten = pattern.sub(_replace, masked)

    for idx, block in enumerate(code_blocks):
        rewritten = rewritten.replace(f"\x00CODEBLOCK_{idx}\x00", block)

    return rewritten


async def propagate_title_rename_async(
    *,
    target_iri: str,
    old_title: str,
    new_title: str,
    client: Any,
    event_store: Any,
    user_iri: str | None = None,
    user_role: str = "member",
    loop_local: bool = False,
) -> list[str]:
    """Propagate a title rename (``old_title -> new_title``) across referencing notes' bodies.

    Commits updated bodies via ``body.set`` with ``"auto: title rename"`` provenance.
    Returns the list of updated source object IRIs.
    """
    if not old_title or not new_title or old_title.strip() == new_title.strip():
        return []

    temp_client, active_store = _get_commit_client(event_store, loop_local=loop_local)
    query_client = _pick_query_client(temp_client, client, event_store)
    if query_client is None:
        return 0

    try:
        safe_target = safe_iri(target_iri)
        sparql = f"""
        SELECT DISTINCT ?source ?bodyPred ?body WHERE {{
          GRAPH <{CURRENT_GRAPH}> {{
            {{ ?source <{DCTERMS_REFERENCES}> {safe_target} . }}
            UNION
            {{ ?source <{BPKM_EMBEDS}> {safe_target} . }}
            UNION
            {{ ?source <{FOAF_DEPICTION}> {safe_target} . }}
            ?source ?bodyPred ?body .
            FILTER(STRENDS(STR(?bodyPred), ":body") || STR(?bodyPred) = "{SEMPKM.body}")
          }}
        }}
        """
        result = await query_client.query(sparql)
        bindings = (
            result.get("results", {}).get("bindings", [])
            if isinstance(result, dict)
            else []
        )

        from app.commands.handlers.body_set import handle_body_set
        from app.commands.schemas import BodySetParams
        from app.config import settings

        ops: list[Operation] = []
        updated_sources: list[str] = []
        seen_sources: set[str] = set()

        for b in bindings:
            src = b.get("source", {}).get("value", "")
            body_pred = b.get("bodyPred", {}).get("value", "") or str(SEMPKM.body)
            old_body = b.get("body", {}).get("value", "")
            if not src or src in seen_sources or not old_body:
                continue
            seen_sources.add(src)

            new_body = rewrite_wikilinks_for_rename(old_body, old_title, new_title)
            if new_body == old_body:
                continue

            params = BodySetParams(iri=src, body=new_body, predicate=body_pred)
            op = await handle_body_set(params, settings.base_namespace)
            op.description = f"auto: title rename ({old_title} -> {new_title}) on {src}"
            ops.append(op)
            updated_sources.append(src)

        # Also update matching bpkm:unresolvedRef literals if any
        unres_sparql = f"""
        SELECT ?source ?refVal WHERE {{
          GRAPH <{CURRENT_GRAPH}> {{
            ?source <{BPKM_UNRESOLVED_REF}> ?refVal .
          }}
          FILTER(LCASE(STR(?refVal)) = "{sparql_escape_string(old_title.strip().lower())}")
        }}
        """
        unres_res = await query_client.query(unres_sparql)
        for b in (unres_res.get("results", {}).get("bindings", []) if isinstance(unres_res, dict) else []):
            src = b.get("source", {}).get("value", "")
            ref_val = b.get("refVal", {}).get("value", "")
            if not src or not ref_val:
                continue
            src_ref = URIRef(src)
            pred_ref = URIRef(BPKM_UNRESOLVED_REF)
            del_t = (src_ref, pred_ref, Literal(ref_val))
            ins_t = (src_ref, pred_ref, Literal(new_title.strip()))
            ops.append(Operation(
                operation_type="wikilink.rename_unresolved",
                affected_iris=[src],
                description=f"auto: title rename ({old_title} -> {new_title}) unresolvedRef",
                data_triples=[del_t, ins_t],
                materialize_inserts=[ins_t],
                materialize_delete_data=[del_t],
            ))

        if ops:
            await active_store.commit(
                ops,
                performed_by=URIRef(user_iri) if user_iri else None,
                performed_by_role=user_role,
            )

        return updated_sources
    finally:
        if temp_client is not None:
            await temp_client.close()


def propagate_title_rename_sync(
    *,
    target_iri: str,
    old_title: str,
    new_title: str,
    event_store: Any,
    client: Any = None,
    user_iri: str | None = None,
    user_role: str = "member",
) -> list[str]:
    """Sync wrapper for ``propagate_title_rename_async`` safe inside WSGI threads."""
    return asyncio.run(
        propagate_title_rename_async(
            target_iri=target_iri,
            old_title=old_title,
            new_title=new_title,
            client=client,
            event_store=event_store,
            user_iri=user_iri,
            user_role=user_role,
            loop_local=True,
        )
    )
