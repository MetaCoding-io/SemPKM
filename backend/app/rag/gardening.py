"""Proactive Knowledge Gardening service.

Scans ``entity_embeddings`` and the current RDF graph (``urn:sempkm:current``)
to propose actionable ``link``, ``tag``, and ``revisit`` suggestions stored in
``gardening_suggestions``. Approving a suggestion executes ``edge.create`` or
``object.patch`` strictly through SemPKM's event-sourced command handlers.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from rdflib import URIRef
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.commands.dispatcher import dispatch
from app.commands.schemas import (
    EdgeCreateCommand,
    EdgeCreateParams,
    ObjectPatchCommand,
    ObjectPatchParams,
)
from app.config import settings
from app.events.store import EventStore
from app.rag.embeddings import (
    RagEntityIndexer,
    _is_valid_entity_iri,
    cosine_similarity,
    embed_local_hash,
)
from app.rag.models import EntityEmbedding, GardeningSuggestion
from app.rdf.namespaces import CURRENT_GRAPH
from app.services.labels import humanize_iri
from app.sparql.builder import safe_iri
from app.triplestore.client import TriplestoreClient
from app.validation.queue import AsyncValidationQueue

logger = logging.getLogger(__name__)

DCTERMS_RELATION = "http://purl.org/dc/terms/relation"
DCTERMS_MODIFIED = "http://purl.org/dc/terms/modified"
BPKM_TAGS_PRED = "urn:sempkm:model:basic-pkm:tags"
_RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"

_INFRASTRUCTURE_TYPE_PREFIXES = (
    "urn:sempkm:model:agents:",
)
_INFRASTRUCTURE_IRI_PREFIXES = (
    "urn:sempkm:agent:",
    "urn:sempkm:behavior:",
    "urn:sempkm:grant:",
    "urn:sempkm:approval:",
    "urn:sempkm:run:",
)


def is_infrastructure_entity(object_iri: str | None, type_iri: str | None = None) -> bool:
    """Return True for internal agent/runtime infrastructure objects excluded from personal gardening."""
    if type_iri and any(type_iri.startswith(p) for p in _INFRASTRUCTURE_TYPE_PREFIXES):
        return True
    if object_iri and any(object_iri.startswith(p) for p in _INFRASTRUCTURE_IRI_PREFIXES):
        return True
    return False


class GardeningService:
    """Generates, lists, approves, and dismisses proactive gardening suggestions."""

    def __init__(self, indexer: RagEntityIndexer | None = None) -> None:
        self._indexer = indexer

    async def _fetch_existing_links_and_tags(
        self, client: TriplestoreClient
    ) -> tuple[set[tuple[str, str]], dict[str, set[str]], dict[str, str], dict[str, int]]:
        """Query current graph for existing undirected links, tags, modified dates, and edge counts."""
        linked_pairs: set[tuple[str, str]] = set()
        tags_by_iri: dict[str, set[str]] = {}
        modified_by_iri: dict[str, str] = {}
        degree_by_iri: dict[str, int] = {}

        # 1. Reified sempkm:Edge links
        edge_sparql = f"""PREFIX sempkm: <urn:sempkm:>
SELECT ?src ?tgt WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    ?e a sempkm:Edge ;
       sempkm:source ?src ;
       sempkm:target ?tgt .
  }}
}}"""
        try:
            res = await client.query(edge_sparql)
            for row in res.get("results", {}).get("bindings", []):
                src = row.get("src", {}).get("value", "")
                tgt = row.get("tgt", {}).get("value", "")
                if src and tgt:
                    linked_pairs.add((src, tgt))
                    linked_pairs.add((tgt, src))
                    degree_by_iri[src] = degree_by_iri.get(src, 0) + 1
                    degree_by_iri[tgt] = degree_by_iri.get(tgt, 0) + 1
        except Exception:
            logger.debug("Gardening edge scan failed", exc_info=True)

        # 2. Direct IRI links (excluding rdf:type)
        direct_sparql = f"""SELECT ?s ?o WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    ?s ?p ?o .
    FILTER(isIRI(?s) && isIRI(?o) && ?p != <{_RDF_TYPE}>)
    FILTER(!STRSTARTS(STR(?s), "urn:sempkm:edge:"))
    FILTER(!STRSTARTS(STR(?o), "urn:sempkm:edge:"))
  }}
}}
LIMIT 1500"""
        try:
            res = await client.query(direct_sparql)
            for row in res.get("results", {}).get("bindings", []):
                s = row.get("s", {}).get("value", "")
                o = row.get("o", {}).get("value", "")
                if s and o:
                    linked_pairs.add((s, o))
                    linked_pairs.add((o, s))
                    degree_by_iri[s] = degree_by_iri.get(s, 0) + 1
                    degree_by_iri[o] = degree_by_iri.get(o, 0) + 1
        except Exception:
            logger.debug("Gardening direct-link scan failed", exc_info=True)

        # 3. Tags and modified timestamps
        meta_sparql = f"""PREFIX dcterms: <http://purl.org/dc/terms/>
SELECT ?s ?tag ?mod WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    {{ ?s <{BPKM_TAGS_PRED}> ?tag . }}
    UNION
    {{ ?s dcterms:modified ?mod . }}
  }}
}}"""
        try:
            res = await client.query(meta_sparql)
            for row in res.get("results", {}).get("bindings", []):
                s = row.get("s", {}).get("value", "")
                if not s:
                    continue
                tag = row.get("tag", {}).get("value", "")
                if tag:
                    for part in tag.split(","):
                        clean = part.strip()
                        if clean:
                            tags_by_iri.setdefault(s, set()).add(clean)
                mod = row.get("mod", {}).get("value", "")
                if mod and s not in modified_by_iri:
                    modified_by_iri[s] = mod
        except Exception:
            logger.debug("Gardening tags/modified scan failed", exc_info=True)

        return linked_pairs, tags_by_iri, modified_by_iri, degree_by_iri

    async def scan(
        self,
        *,
        db: AsyncSession,
        user_id: uuid.UUID,
        triplestore_client: TriplestoreClient,
        object_iri: str | None = None,
        limit: int = 10,
    ) -> list[GardeningSuggestion]:
        """Scan embeddings + graph state to propose new link/tag/revisit suggestions."""
        if self._indexer is not None:
            # Ensure target object and peer entities are indexed before scanning
            existing_iris = list(
                (await db.execute(select(EntityEmbedding.object_iri).limit(2))).scalars().all()
            )
            needs_full_index = len(existing_iris) < 2
            if not needs_full_index and object_iri:
                existing_target = (
                    await db.execute(
                        select(EntityEmbedding).where(
                            EntityEmbedding.object_iri == object_iri
                        )
                    )
                ).scalar_one_or_none()
                needs_full_index = existing_target is None
            if needs_full_index:
                try:
                    await self._indexer.index_entities(force=False)
                except Exception:
                    logger.debug("Gardening pre-scan index failed", exc_info=True)

        all_rows = list((await db.execute(select(EntityEmbedding))).scalars().all())
        rows = [
            r for r in all_rows
            if not is_infrastructure_entity(r.object_iri, r.type_iri)
        ]
        if not rows:
            return []

        rows_by_iri = {r.object_iri: r for r in rows}
        if object_iri:
            if object_iri not in rows_by_iri:
                return []
            source_rows = [rows_by_iri[object_iri]]
        else:
            source_rows = rows[:30]

        linked_pairs, tags_by_iri, modified_by_iri, degree_by_iri = (
            await self._fetch_existing_links_and_tags(triplestore_client)
        )

        # Load existing suggestions for this user to avoid re-proposing dismissed/approved/pending items
        existing_rows = list(
            (
                await db.execute(
                    select(GardeningSuggestion).where(
                        GardeningSuggestion.user_id == user_id
                    )
                )
            )
            .scalars()
            .all()
        )
        seen_keys: set[tuple[str, str, str, str]] = set()
        for r in existing_rows:
            seen_keys.add((r.source_iri, r.target_iri or "", r.suggestion_kind, r.suggested_value))
            if r.suggestion_kind in ("tag", "revisit"):
                seen_keys.add((r.source_iri, "", r.suggestion_kind, r.suggested_value))

        candidates: list[dict[str, Any]] = []
        min_link_sim = 0.06 if object_iri else 0.14

        for src in source_rows:
            src_vec = src.vector
            scored_targets: list[tuple[float, EntityEmbedding]] = []
            for tgt in rows:
                if tgt.object_iri == src.object_iri:
                    continue
                if tgt.model_id == src.model_id:
                    sim = cosine_similarity(src_vec, tgt.vector)
                else:
                    sim = cosine_similarity(
                        embed_local_hash(src.context_text),
                        embed_local_hash(tgt.context_text),
                    )
                if sim >= min_link_sim:
                    scored_targets.append((sim, tgt))

            scored_targets.sort(key=lambda pair: (-pair[0], pair[1].object_iri))

            # 1. Link suggestions: top unlinked semantic neighbors
            link_added = 0
            for sim, tgt in scored_targets:
                if (src.object_iri, tgt.object_iri) in linked_pairs:
                    continue
                key = (src.object_iri, tgt.object_iri, "link", tgt.title or tgt.object_iri)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                candidates.append(
                    {
                        "source_iri": src.object_iri,
                        "target_iri": tgt.object_iri,
                        "suggestion_kind": "link",
                        "predicate_iri": DCTERMS_RELATION,
                        "suggested_value": tgt.title or humanize_iri(tgt.object_iri),
                        "score": round(float(sim), 4),
                        "rationale": (
                            f'Semantic similarity ({sim:.2f}) with unlinked '
                            f'"{tgt.title or humanize_iri(tgt.object_iri)}"'
                        ),
                    }
                )
                link_added += 1
                if link_added >= 3:
                    break

            # 2. Tag propagation suggestions from top semantic neighbors
            src_tags = tags_by_iri.get(src.object_iri, set())
            for sim, tgt in scored_targets[:5]:
                tgt_tags = tags_by_iri.get(tgt.object_iri, set())
                missing_tags = sorted(t for t in tgt_tags if t not in src_tags and t != "inbox")
                if not missing_tags:
                    continue
                tag_val = missing_tags[0]
                key = (src.object_iri, "", "tag", tag_val)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                candidates.append(
                    {
                        "source_iri": src.object_iri,
                        "target_iri": tgt.object_iri,
                        "suggestion_kind": "tag",
                        "predicate_iri": BPKM_TAGS_PRED,
                        "suggested_value": tag_val,
                        "score": round(float(sim) * 0.9, 4),
                        "rationale": (
                            f'Related object "{tgt.title or humanize_iri(tgt.object_iri)}" '
                            f'uses tag #{tag_val}'
                        ),
                    }
                )
                break

            # 3. Revisit suggestions for isolated objects (degree == 0)
            if degree_by_iri.get(src.object_iri, 0) == 0:
                key = (src.object_iri, "", "revisit", "isolated")
                if key not in seen_keys:
                    seen_keys.add(key)
                    top_hint = (
                        f' (e.g. "{scored_targets[0][1].title}")'
                        if scored_targets
                        else ""
                    )
                    candidates.append(
                        {
                            "source_iri": src.object_iri,
                            "target_iri": scored_targets[0][1].object_iri if scored_targets else None,
                            "suggestion_kind": "revisit",
                            "predicate_iri": DCTERMS_MODIFIED,
                            "suggested_value": "isolated",
                            "score": 0.45,
                            "rationale": (
                                f"Isolated object with 0 graph links; consider connecting{top_hint}"
                            ),
                        }
                    )

        candidates.sort(key=lambda c: (-c["score"], c["source_iri"]))
        created: list[GardeningSuggestion] = []
        for cand in candidates[:limit]:
            row = GardeningSuggestion(
                user_id=user_id,
                source_iri=cand["source_iri"],
                target_iri=cand["target_iri"],
                suggestion_kind=cand["suggestion_kind"],
                predicate_iri=cand["predicate_iri"],
                suggested_value=cand["suggested_value"],
                score=cand["score"],
                rationale=cand["rationale"],
                status="pending",
            )
            db.add(row)
            created.append(row)

        if created:
            await db.commit()
            for row in created:
                await db.refresh(row)

        return created

    async def list_suggestions(
        self,
        *,
        db: AsyncSession,
        user_id: uuid.UUID,
        object_iri: str | None = None,
        status: str = "pending",
    ) -> list[GardeningSuggestion]:
        stmt = select(GardeningSuggestion).where(
            GardeningSuggestion.user_id == user_id
        )
        if status:
            stmt = stmt.where(GardeningSuggestion.status == status)
        if object_iri:
            stmt = stmt.where(GardeningSuggestion.source_iri == object_iri)
        stmt = stmt.order_by(
            GardeningSuggestion.score.desc(),
            GardeningSuggestion.created_at.desc(),
        )
        items = list((await db.execute(stmt)).scalars().all())
        if not items:
            return []

        # Also check EntityEmbedding.type_iri to filter out any agents:* infrastructure objects
        candidate_iris = {
            iri
            for item in items
            for iri in (item.source_iri, item.target_iri)
            if iri
        }
        type_by_iri: dict[str, str] = {}
        if candidate_iris:
            emb_rows = (
                await db.execute(
                    select(EntityEmbedding.object_iri, EntityEmbedding.type_iri).where(
                        EntityEmbedding.object_iri.in_(candidate_iris)
                    )
                )
            ).all()
            type_by_iri = {obj_iri: t_iri for obj_iri, t_iri in emb_rows}

        return [
            item
            for item in items
            if not is_infrastructure_entity(item.source_iri, type_by_iri.get(item.source_iri))
            and not is_infrastructure_entity(item.target_iri, type_by_iri.get(item.target_iri or ""))
        ]

    async def _query_existing_tags(
        self, client: TriplestoreClient, object_iri: str, predicate_iri: str
    ) -> list[str]:
        if not _is_valid_entity_iri(object_iri):
            return []
        try:
            pred_ref = safe_iri(predicate_iri)
        except ValueError:
            return []
        sparql = f"""SELECT ?tag WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    {safe_iri(object_iri)} {pred_ref} ?tag .
  }}
}}"""
        try:
            res = await client.query(sparql)
            tags: list[str] = []
            for row in res.get("results", {}).get("bindings", []):
                val = row.get("tag", {}).get("value", "").strip()
                if val:
                    for part in val.split(","):
                        clean = part.strip()
                        if clean and clean not in tags:
                            tags.append(clean)
            return tags
        except Exception:
            return []

    async def approve_suggestion(
        self,
        *,
        db: AsyncSession,
        suggestion_id: uuid.UUID,
        user_id: uuid.UUID,
        user_role: str,
        triplestore_client: TriplestoreClient,
        validation_queue: AsyncValidationQueue | None = None,
        shapes_service: Any = None,
    ) -> dict[str, Any]:
        """Approve a gardening suggestion and commit via event-sourced command handlers."""
        suggestion = (
            await db.execute(
                select(GardeningSuggestion).where(
                    GardeningSuggestion.id == suggestion_id,
                    GardeningSuggestion.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
        if suggestion is None:
            raise LookupError("Gardening suggestion not found")

        if suggestion.status == "approved":
            return {
                "id": str(suggestion.id),
                "status": "approved",
                "event_iri": None,
                "command": None,
                "result_iri": suggestion.source_iri,
            }

        cmd_name: str
        if suggestion.suggestion_kind == "link":
            if not suggestion.target_iri:
                raise ValueError("Link suggestion is missing target_iri")
            cmd = EdgeCreateCommand(
                command="edge.create",
                params=EdgeCreateParams(
                    source=suggestion.source_iri,
                    target=suggestion.target_iri,
                    predicate=suggestion.predicate_iri or DCTERMS_RELATION,
                ),
            )
            cmd_name = "edge.create"
        elif suggestion.suggestion_kind == "tag":
            pred = suggestion.predicate_iri or BPKM_TAGS_PRED
            existing_tags = await self._query_existing_tags(
                triplestore_client, suggestion.source_iri, pred
            )
            new_tag = (suggestion.suggested_value or "").strip()
            merged = list(existing_tags)
            if new_tag and new_tag not in merged:
                merged.append(new_tag)
            cmd = ObjectPatchCommand(
                command="object.patch",
                params=ObjectPatchParams(
                    iri=suggestion.source_iri,
                    properties={pred: merged},
                ),
            )
            cmd_name = "object.patch"
        else:
            # Revisit approval updates dcterms:modified via event-sourced object.patch
            now_iso = datetime.now(UTC).isoformat()
            cmd = ObjectPatchCommand(
                command="object.patch",
                params=ObjectPatchParams(
                    iri=suggestion.source_iri,
                    properties={DCTERMS_MODIFIED: now_iso},
                ),
            )
            cmd_name = "object.patch"

        operation = await dispatch(
            cmd,
            settings.base_namespace,
            client=triplestore_client,
            shapes_service=shapes_service,
        )
        event_store = EventStore(triplestore_client)
        event_result = await event_store.commit(
            [operation],
            performed_by=URIRef(f"urn:sempkm:user:{user_id}"),
            performed_by_role=user_role,
        )
        if validation_queue is not None:
            try:
                await validation_queue.enqueue(
                    event_result.event_iri, event_result.timestamp
                )
            except Exception:
                logger.debug("Validation enqueue after gardening approve failed", exc_info=True)

        suggestion.status = "approved"
        await db.commit()

        result_iri = (
            operation.affected_iris[0]
            if operation.affected_iris
            else suggestion.source_iri
        )
        return {
            "id": str(suggestion.id),
            "status": "approved",
            "event_iri": event_result.event_iri,
            "command": cmd_name,
            "result_iri": result_iri,
        }

    async def dismiss_suggestion(
        self,
        *,
        db: AsyncSession,
        suggestion_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> dict[str, Any]:
        suggestion = (
            await db.execute(
                select(GardeningSuggestion).where(
                    GardeningSuggestion.id == suggestion_id,
                    GardeningSuggestion.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
        if suggestion is None:
            raise LookupError("Gardening suggestion not found")

        suggestion.status = "dismissed"
        await db.commit()
        return {
            "id": str(suggestion.id),
            "status": "dismissed",
            "event_iri": None,
            "command": None,
            "result_iri": None,
        }
