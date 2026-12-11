"""Hybrid 3-Leg Retrieval (Vector + Lucene FTS + 1-Hop SPARQL Graph) with RRF (k=60).

Also provides deterministic extractive citation synthesis, summarization, and
claim/task/link extraction with optional LLM enhancement via ``LLMConfigService``.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import TIMEOUT_LLM_SHORT
from app.rag.embeddings import (
    LOCAL_EMBEDDING_MODEL,
    RagEntityIndexer,
    _is_valid_entity_iri,
    cosine_similarity,
    embed_local_hash,
    embed_query_for_model,
)
from app.rag.models import EntityEmbedding
from app.rdf.namespaces import CURRENT_GRAPH, SEMPKM
from app.services.labels import LabelService, humanize_iri
from app.services.llm import LLMConfigService
from app.services.search import SearchService
from app.sparql.builder import safe_iri
from app.triplestore.client import TriplestoreClient

logger = logging.getLogger(__name__)

RRF_K = 60
_RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
_SEMPKM_EDGE = str(SEMPKM.Edge)
_LUCENE_SPECIAL_RE = re.compile(r'[?:\[\](){}"^~*!/\\]+')
_TOKEN_RE = re.compile(r"[a-zA-Z0-9]{2,}")
_STOP_WORDS = frozenset({
    "the", "and", "for", "are", "but", "not", "you", "all", "can", "had",
    "her", "was", "one", "our", "out", "has", "have", "been", "with", "this",
    "that", "from", "they", "will", "what", "when", "where", "which", "who",
    "how", "why", "into", "about", "there", "their", "them", "then", "than",
    "some", "such", "only", "very", "also", "more", "most", "does", "did",
})


def reciprocal_rank_fusion(
    ranked_lists: dict[str, list[str]],
    *,
    k: int = RRF_K,
) -> list[dict[str, Any]]:
    """Fuse multiple ordered candidate lists using Reciprocal Rank Fusion.

    ``score(d) = sum(1 / (k + rank_i(d)))`` with 1-based ranks.
    Returns entries sorted descending by ``rrf_score``, then leg count, then IRI.
    """
    scores: dict[str, float] = {}
    legs_map: dict[str, list[str]] = {}
    ranks_map: dict[str, dict[str, int]] = {}

    for leg_name, iris in ranked_lists.items():
        seen_in_leg: set[str] = set()
        rank = 0
        for iri in iris:
            if not iri or iri in seen_in_leg:
                continue
            seen_in_leg.add(iri)
            rank += 1
            scores[iri] = scores.get(iri, 0.0) + (1.0 / (k + rank))
            legs_map.setdefault(iri, []).append(leg_name)
            ranks_map.setdefault(iri, {})[leg_name] = rank

    fused = [
        {
            "iri": iri,
            "rrf_score": round(score, 8),
            "legs": legs_map[iri],
            "ranks": ranks_map[iri],
        }
        for iri, score in scores.items()
    ]
    fused.sort(key=lambda item: (-item["rrf_score"], -len(item["legs"]), item["iri"]))
    return fused


def _sanitize_fts_query(query: str) -> str:
    cleaned = _LUCENE_SPECIAL_RE.sub(" ", query or "")
    cleaned = " ".join(cleaned.split())
    return cleaned.strip()


def _extract_query_terms(text: str) -> set[str]:
    return {
        t.lower()
        for t in _TOKEN_RE.findall(text or "")
        if len(t) >= 2 and t.lower() not in _STOP_WORDS
    }


async def _expand_1hop_graph(
    client: TriplestoreClient,
    seed_iris: list[str],
    label_service: LabelService | None = None,
) -> tuple[list[str], dict[str, list[dict[str, str]]], dict[str, dict[str, str]]]:
    """Expand 1-hop SPARQL neighborhood around ``seed_iris``.

    Returns:
        - ``graph_ranked_iris``: neighbor IRIs ordered by seed-connectivity score
        - ``triples_by_iri``: ``{iri: [{"predicate": ..., "object": ...}]}``
        - ``neighbor_meta``: ``{iri: {"label": ..., "type_iri": ...}}``
    """
    clean_seeds = [s for s in dict.fromkeys(seed_iris) if _is_valid_entity_iri(s)]
    if not clean_seeds:
        return [], {}, {}

    seed_rank_weight = {iri: 1.0 / (idx + 1) for idx, iri in enumerate(clean_seeds)}
    values = " ".join(safe_iri(s) for s in clean_seeds[:12])

    raw_triples: list[tuple[str, str, str]] = []  # (subject_iri, pred_iri, obj_iri_or_lit)
    neighbor_scores: dict[str, float] = {}
    iris_to_label: set[str] = set(clean_seeds)

    # 1. Direct outbound/inbound IRI links
    direct_sparql = f"""SELECT ?seed ?p ?other ?dir WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    VALUES ?seed {{ {values} }}
    {{
      ?seed ?p ?other .
      FILTER(isIRI(?other) && ?p != <{_RDF_TYPE}>)
      FILTER(!STRSTARTS(STR(?other), "urn:sempkm:edge:"))
      BIND("out" AS ?dir)
    }}
    UNION
    {{
      ?other ?p ?seed .
      FILTER(isIRI(?other) && ?p != <{_RDF_TYPE}>)
      FILTER(!STRSTARTS(STR(?other), "urn:sempkm:edge:"))
      BIND("in" AS ?dir)
    }}
  }}
}}
LIMIT 120"""
    try:
        res = await client.query(direct_sparql)
        for row in res.get("results", {}).get("bindings", []):
            seed = row.get("seed", {}).get("value", "")
            pred = row.get("p", {}).get("value", "")
            other = row.get("other", {}).get("value", "")
            direction = row.get("dir", {}).get("value", "out")
            if not seed or not pred or not other or not _is_valid_entity_iri(other):
                continue
            iris_to_label.update((pred, other))
            if direction == "out":
                raw_triples.append((seed, pred, other))
            else:
                raw_triples.append((other, pred, seed))
            if other not in seed_rank_weight:
                neighbor_scores[other] = neighbor_scores.get(other, 0.0) + seed_rank_weight.get(seed, 0.2)
            else:
                # Reinforce connected seeds slightly in graph leg
                neighbor_scores[other] = neighbor_scores.get(other, 0.0) + 0.5 * seed_rank_weight.get(seed, 0.2)
    except Exception:
        logger.debug("1-hop direct SPARQL expansion failed", exc_info=True)

    # 2. Reified sempkm:Edge 1-hop links
    edge_sparql = f"""PREFIX sempkm: <urn:sempkm:>
SELECT ?seed ?pred ?other ?dir WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    VALUES ?seed {{ {values} }}
    {{
      ?e a sempkm:Edge ;
         sempkm:source ?seed ;
         sempkm:predicate ?pred ;
         sempkm:target ?other .
      BIND("out" AS ?dir)
    }}
    UNION
    {{
      ?e a sempkm:Edge ;
         sempkm:target ?seed ;
         sempkm:predicate ?pred ;
         sempkm:source ?other .
      BIND("in" AS ?dir)
    }}
  }}
}}
LIMIT 120"""
    try:
        res = await client.query(edge_sparql)
        for row in res.get("results", {}).get("bindings", []):
            seed = row.get("seed", {}).get("value", "")
            pred = row.get("pred", {}).get("value", "")
            other = row.get("other", {}).get("value", "")
            direction = row.get("dir", {}).get("value", "out")
            if not seed or not pred or not other or not _is_valid_entity_iri(other):
                continue
            iris_to_label.update((pred, other))
            if direction == "out":
                raw_triples.append((seed, pred, other))
            else:
                raw_triples.append((other, pred, seed))
            neighbor_scores[other] = neighbor_scores.get(other, 0.0) + seed_rank_weight.get(seed, 0.2)
    except Exception:
        logger.debug("1-hop reified edge SPARQL expansion failed", exc_info=True)

    # Resolve labels and types for discovered neighbors
    resolved: dict[str, str] = {}
    if label_service is not None and iris_to_label:
        try:
            resolved = await label_service.resolve_batch(list(iris_to_label))
        except Exception:
            logger.debug("Label resolution in 1-hop expansion failed", exc_info=True)

    neighbor_types: dict[str, str] = {}
    candidate_neighbors = [
        i for i in neighbor_scores if i not in seed_rank_weight and _is_valid_entity_iri(i)
    ]
    if candidate_neighbors:
        n_values = " ".join(safe_iri(i) for i in candidate_neighbors[:40])
        type_sparql = f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
SELECT ?s ?t WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    VALUES ?s {{ {n_values} }}
    ?s rdf:type ?t .
    FILTER(?t != <http://www.w3.org/2000/01/rdf-schema#Resource> && ?t != <{_SEMPKM_EDGE}>)
  }}
}}"""
        try:
            tres = await client.query(type_sparql)
            for row in tres.get("results", {}).get("bindings", []):
                s = row.get("s", {}).get("value", "")
                t = row.get("t", {}).get("value", "")
                if s and t and s not in neighbor_types:
                    neighbor_types[s] = t
        except Exception:
            logger.debug("Neighbor type lookup failed", exc_info=True)

    triples_by_iri: dict[str, list[dict[str, str]]] = {}
    seen_triple: set[tuple[str, str, str]] = set()
    for subj, pred, obj in raw_triples:
        key = (subj, pred, obj)
        if key in seen_triple:
            continue
        seen_triple.add(key)
        pred_label = resolved.get(pred) or humanize_iri(pred)
        obj_label = resolved.get(obj) or humanize_iri(obj)
        subj_label = resolved.get(subj) or humanize_iri(subj)
        triples_by_iri.setdefault(subj, []).append(
            {"predicate": pred_label, "object": obj_label}
        )
        triples_by_iri.setdefault(obj, []).append(
            {"predicate": f"inv:{pred_label}", "object": subj_label}
        )

    ranked_graph_iris = [
        iri
        for iri, _ in sorted(
            neighbor_scores.items(), key=lambda kv: (-kv[1], kv[0])
        )
    ]
    neighbor_meta = {
        iri: {
            "label": resolved.get(iri) or humanize_iri(iri),
            "type_iri": neighbor_types.get(iri, ""),
        }
        for iri in iris_to_label
    }
    return ranked_graph_iris, triples_by_iri, neighbor_meta


async def _call_chat_completion(
    db: AsyncSession,
    messages: list[dict[str, str]],
    *,
    temperature: float = 0.2,
) -> str | None:
    """Call OpenAI-compatible ``/v1/chat/completions`` if configured; else None."""
    svc = LLMConfigService()
    cfg = await svc.get_config(db)
    base_url = (cfg.get("api_base_url") or "").strip().rstrip("/")
    model = (cfg.get("default_model") or "").strip()
    if not base_url or not model:
        return None

    api_key = await svc.get_decrypted_api_key(db)
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    url = (
        f"{base_url}/chat/completions"
        if base_url.endswith("/v1")
        else f"{base_url}/v1/chat/completions"
    )
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_LLM_SHORT) as client:
            resp = await client.post(
                url,
                headers=headers,
                json={
                    "model": model,
                    "messages": messages,
                    "temperature": temperature,
                    "stream": False,
                },
            )
            if resp.status_code != 200:
                logger.warning("LLM completion HTTP %d", resp.status_code)
                return None
            data = resp.json()
            choices = data.get("choices") or []
            if choices and isinstance(choices[0], dict):
                msg = choices[0].get("message") or {}
                content = msg.get("content")
                if isinstance(content, str) and content.strip():
                    return content.strip()
    except Exception as exc:
        logger.warning("LLM completion error (%s); using deterministic fallback", exc)
    return None


def _extract_relevant_snippet(
    context_text: str, query_terms: set[str], max_chars: int = 240
) -> str:
    """Pick the most query-relevant non-header lines from entity context."""
    if not context_text:
        return ""
    lines = [
        ln.strip()
        for ln in context_text.splitlines()
        if ln.strip() and not ln.strip().startswith(("Title:", "Type:", "Properties:", "Connections:", "Body:"))
    ]
    if not lines:
        return context_text[:max_chars].strip()

    def _score_line(line: str) -> tuple[int, int]:
        low = line.lower()
        hits = sum(1 for term in query_terms if term in low)
        return (hits, -len(line))

    best = sorted(lines, key=_score_line, reverse=True)
    chosen = " ".join(best[:2]).strip()
    if len(chosen) > max_chars:
        chosen = chosen[: max_chars - 1].rstrip() + "…"
    return chosen


def _synthesize_extractive_answer(
    query: str,
    citations: list[dict[str, Any]],
    contexts_by_iri: dict[str, str],
) -> str:
    """Deterministic grounded answer synthesis with ``[[iri|label]]`` citations."""
    if not citations:
        return (
            f'No matching knowledge objects were found for "{query}". '
            "Try indexing the knowledge base or broadening your query terms."
        )

    q_terms = _extract_query_terms(query)
    bullets: list[str] = []
    for c in citations[:4]:
        iri = c["iri"]
        label = c["label"]
        ctx = contexts_by_iri.get(iri, "")
        snippet = c.get("snippet") or _extract_relevant_snippet(ctx, q_terms, max_chars=220)
        triples = c.get("triples") or []
        triple_summary = ""
        if triples:
            t_parts = [f"{t['predicate']} → {t['object']}" for t in triples[:2]]
            triple_summary = f" (Links: {'; '.join(t_parts)})"
        detail = snippet if snippet else "Matched in knowledge graph"
        bullets.append(f"- [[{iri}|{label}]]: {detail}{triple_summary}")

    lead_refs = ", ".join(f"[[{c['iri']}|{c['label']}]]" for c in citations[:3])
    return (
        f"Based on your knowledge graph ({lead_refs}):\n\n"
        + "\n".join(bullets)
    )


async def retrieve_hybrid_and_ask(
    *,
    query: str,
    db: AsyncSession,
    triplestore_client: TriplestoreClient,
    search_service: SearchService | None,
    label_service: LabelService | None = None,
    indexer: RagEntityIndexer | None = None,
    top_k: int = 6,
    object_iri: str | None = None,
    focus_iris: list[str] | None = None,
) -> dict[str, Any]:
    """Run 3-leg Hybrid Vector + FTS + 1-Hop SPARQL retrieval fused via RRF (k=60)."""
    # Load persisted embeddings; lazily index if completely empty and indexer is provided
    rows = list((await db.execute(select(EntityEmbedding))).scalars().all())
    if not rows and indexer is not None:
        try:
            await indexer.index_entities(force=False)
            rows = list((await db.execute(select(EntityEmbedding))).scalars().all())
        except Exception:
            logger.debug("Lazy RAG index on ask failed", exc_info=True)

    rows_by_iri: dict[str, EntityEmbedding] = {r.object_iri: r for r in rows}

    # --- Leg 1: Dense Vector Similarity ---
    vector_ranked: list[str] = []
    embedding_model = LOCAL_EMBEDDING_MODEL
    if rows:
        distinct_models = list(dict.fromkeys(r.model_id for r in rows if r.model_id))
        embedding_model = distinct_models[0] if distinct_models else LOCAL_EMBEDDING_MODEL
        query_vecs_by_model: dict[str, list[float]] = {}
        for mid in distinct_models or [LOCAL_EMBEDDING_MODEL]:
            query_vecs_by_model[mid] = await embed_query_for_model(query, mid, db=db)

        scored_vec: list[tuple[float, str]] = []
        for r in rows:
            q_vec = query_vecs_by_model.get(r.model_id) or embed_local_hash(query)
            sim = cosine_similarity(q_vec, r.vector)
            scored_vec.append((sim, r.object_iri))
        scored_vec.sort(key=lambda item: (-item[0], item[1]))
        positive_vec = [iri for sim, iri in scored_vec if sim > 0.01][:20]
        if not positive_vec and scored_vec:
            positive_vec = [iri for _, iri in scored_vec[:5]]
        vector_ranked = positive_vec

    # --- Leg 2: Lucene FTS (SearchService) ---
    fts_ranked: list[str] = []
    fts_snippets: dict[str, str] = {}
    fts_meta: dict[str, dict[str, str]] = {}
    if search_service is not None:
        clean_q = _sanitize_fts_query(query)
        if clean_q:
            try:
                fts_results = await search_service.search(clean_q, limit=20)
                for sr in fts_results:
                    if not _is_valid_entity_iri(sr.iri):
                        continue
                    fts_ranked.append(sr.iri)
                    if sr.snippet:
                        fts_snippets[sr.iri] = re.sub(r"<[^>]+>", "", sr.snippet).strip()
                    fts_meta[sr.iri] = {
                        "label": sr.label or humanize_iri(sr.iri),
                        "type_iri": sr.type or "",
                    }
            except Exception:
                logger.debug("FTS leg failed", exc_info=True)

    # --- Leg 3: 1-Hop SPARQL Graph Neighborhood Expansion ---
    seeds: list[str] = []
    if object_iri:
        seeds.append(object_iri)
    for fi in focus_iris or []:
        if fi:
            seeds.append(fi)
    seeds.extend(vector_ranked[:5])
    seeds.extend(fts_ranked[:5])

    graph_ranked, triples_by_iri, graph_meta = await _expand_1hop_graph(
        triplestore_client, seeds, label_service=label_service
    )

    # --- Reciprocal Rank Fusion (k=60) ---
    fused = reciprocal_rank_fusion(
        {
            "vector": vector_ranked,
            "fts": fts_ranked,
            "graph": graph_ranked,
        },
        k=RRF_K,
    )

    # Also ensure triples exist for top fused candidates that weren't seeds
    top_candidates = fused[:top_k]
    missing_triple_iris = [
        item["iri"] for item in top_candidates if item["iri"] not in triples_by_iri
    ]
    if missing_triple_iris:
        _, extra_triples, extra_meta = await _expand_1hop_graph(
            triplestore_client, missing_triple_iris, label_service=label_service
        )
        triples_by_iri.update(extra_triples)
        for k_iri, m_val in extra_meta.items():
            graph_meta.setdefault(k_iri, m_val)

    # Resolve any missing labels cleanly
    unresolved_iris = [
        item["iri"]
        for item in top_candidates
        if item["iri"] not in rows_by_iri
        and item["iri"] not in fts_meta
        and item["iri"] not in graph_meta
    ]
    batch_labels: dict[str, str] = {}
    if label_service is not None and unresolved_iris:
        try:
            batch_labels = await label_service.resolve_batch(unresolved_iris)
        except Exception:
            pass

    q_terms = _extract_query_terms(query)
    citations: list[dict[str, Any]] = []
    contexts_by_iri: dict[str, str] = {}
    for item in top_candidates:
        iri = item["iri"]
        emb = rows_by_iri.get(iri)
        label = (
            (emb.title if emb and emb.title else None)
            or fts_meta.get(iri, {}).get("label")
            or graph_meta.get(iri, {}).get("label")
            or batch_labels.get(iri)
            or humanize_iri(iri)
        )
        type_iri = (
            (emb.type_iri if emb and emb.type_iri else None)
            or fts_meta.get(iri, {}).get("type_iri")
            or graph_meta.get(iri, {}).get("type_iri")
            or None
        )
        ctx_text = emb.context_text if emb else ""
        if ctx_text:
            contexts_by_iri[iri] = ctx_text
        snippet = fts_snippets.get(iri) or _extract_relevant_snippet(ctx_text, q_terms)
        citations.append(
            {
                "iri": iri,
                "label": label,
                "type_iri": type_iri,
                "rrf_score": item["rrf_score"],
                "legs": item["legs"],
                "triples": triples_by_iri.get(iri, [])[:8],
                "snippet": snippet,
            }
        )

    # --- Grounded Answer Synthesis ---
    llm_used = False
    answer = ""
    if citations:
        context_blocks = []
        for idx, c in enumerate(citations, 1):
            ctx = contexts_by_iri.get(c["iri"], c.get("snippet", ""))
            t_str = "; ".join(
                f"{t['predicate']} -> {t['object']}" for t in c["triples"][:5]
            )
            block = f"[{idx}] {c['label']} ({c['iri']})\n{ctx[:900]}"
            if t_str:
                block += f"\nTriples: {t_str}"
            context_blocks.append(block)

        llm_messages = [
            {
                "role": "system",
                "content": (
                    "You are SemPKM's GraphRAG assistant. Answer the user's question "
                    "using ONLY the retrieved knowledge graph context below. Cite objects "
                    "inline using [[IRI|Label]] notation so the editor can render clickable "
                    "wikilinks. Keep the answer concise and grounded."
                ),
            },
            {
                "role": "user",
                "content": f"Question: {query}\n\nRetrieved Context:\n\n" + "\n\n---\n\n".join(context_blocks),
            },
        ]
        llm_answer = await _call_chat_completion(db, llm_messages)
        if llm_answer:
            answer = llm_answer
            llm_used = True

    if not answer:
        answer = _synthesize_extractive_answer(query, citations, contexts_by_iri)

    return {
        "answer": answer,
        "citations": citations,
        "retrieval_stats": {
            "vector_hits": len(vector_ranked),
            "fts_hits": len(fts_ranked),
            "graph_hits": len(graph_ranked),
            "total_candidates": len(fused),
            "k": RRF_K,
            "llm_used": llm_used,
            "embedding_model": embedding_model,
        },
    }


async def find_semantic_neighbors(
    *,
    db: AsyncSession,
    triplestore_client: TriplestoreClient,
    search_service: SearchService | None,
    label_service: LabelService | None = None,
    indexer: RagEntityIndexer | None = None,
    object_iri: str | None = None,
    query: str | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Find top semantic neighbors for ``/suggest-links`` using vector + FTS + graph."""
    clean_query = (query or "").strip()
    if object_iri and not clean_query:
        if not object_iri.startswith(("http://", "https://", "urn:")):
            return []

    rows = list((await db.execute(select(EntityEmbedding))).scalars().all())
    if not rows and indexer is not None:
        try:
            await indexer.index_entities(force=False)
            rows = list((await db.execute(select(EntityEmbedding))).scalars().all())
        except Exception:
            pass

    rows_by_iri = {r.object_iri: r for r in rows}
    source_row = rows_by_iri.get(object_iri) if object_iri else None

    search_text = (query or "").strip()
    if not search_text and source_row is not None:
        search_text = f"{source_row.title}\n{source_row.context_text[:800]}"
    elif not search_text and object_iri:
        search_text = humanize_iri(object_iri)

    vector_ranked: list[str] = []
    sim_scores: dict[str, float] = {}
    if rows:
        if source_row is not None and not (query or "").strip():
            q_vec = source_row.vector
            q_model = source_row.model_id
        else:
            q_model = rows[0].model_id or LOCAL_EMBEDDING_MODEL
            q_vec = await embed_query_for_model(search_text, q_model, db=db)

        scored: list[tuple[float, str]] = []
        for r in rows:
            if object_iri and r.object_iri == object_iri:
                continue
            vec_to_use = q_vec if r.model_id == q_model else embed_local_hash(search_text)
            sim = cosine_similarity(vec_to_use, r.vector)
            sim_scores[r.object_iri] = sim
            scored.append((sim, r.object_iri))
        scored.sort(key=lambda item: (-item[0], item[1]))
        vector_ranked = [iri for sim, iri in scored if sim > 0.0][:20]
        if not vector_ranked and scored:
            vector_ranked = [iri for _, iri in scored[:limit]]

    fts_ranked: list[str] = []
    if search_service is not None and search_text:
        clean_q = _sanitize_fts_query(search_text[:120])
        if clean_q:
            try:
                for sr in await search_service.search(clean_q, limit=15):
                    if _is_valid_entity_iri(sr.iri) and sr.iri != object_iri:
                        fts_ranked.append(sr.iri)
            except Exception:
                pass

    seeds = ([object_iri] if object_iri else []) + vector_ranked[:4]
    graph_ranked, _, graph_meta = await _expand_1hop_graph(
        triplestore_client, seeds, label_service=label_service
    )
    if object_iri:
        graph_ranked = [iri for iri in graph_ranked if iri != object_iri]

    fused = reciprocal_rank_fusion(
        {"vector": vector_ranked, "fts": fts_ranked, "graph": graph_ranked},
        k=RRF_K,
    )

    neighbors: list[dict[str, Any]] = []
    for item in fused:
        iri = item["iri"]
        if object_iri and iri == object_iri:
            continue
        emb = rows_by_iri.get(iri)
        title = (
            (emb.title if emb and emb.title else None)
            or graph_meta.get(iri, {}).get("label")
            or humanize_iri(iri)
        )
        type_iri = (
            (emb.type_iri if emb and emb.type_iri else None)
            or graph_meta.get(iri, {}).get("type_iri")
            or None
        )
        sim = sim_scores.get(iri, 0.0)
        legs_str = ", ".join(item["legs"])
        rationale = f"Matched via {legs_str}"
        if sim > 0:
            rationale += f" (sim {sim:.2f})"
        neighbors.append(
            {
                "iri": iri,
                "title": title,
                "label": title,
                "type_iri": type_iri,
                "score": item["rrf_score"],
                "legs": item["legs"],
                "rationale": rationale,
            }
        )
        if len(neighbors) >= limit:
            break

    return neighbors


async def summarize_note_text(
    *,
    text: str,
    db: AsyncSession,
    title: str = "",
) -> dict[str, Any]:
    """Summarize note content into concise prose + ``> [!NOTE] Summary`` callout."""
    clean = (text or "").strip()
    llm_messages = [
        {
            "role": "system",
            "content": (
                "Summarize the following note concisely in 2-4 bullet points or 2-3 "
                "clear sentences. Preserve key technical terms, decisions, and entities."
            ),
        },
        {
            "role": "user",
            "content": (f"Title: {title}\n\n{clean}" if title else clean)[:12000],
        },
    ]
    llm_summary = await _call_chat_completion(db, llm_messages, temperature=0.2)
    if llm_summary:
        summary = llm_summary.strip()
        llm_used = True
    else:
        llm_used = False
        # Deterministic extractive summarizer: rank sentences by term frequency & position
        raw_lines = [
            re.sub(r"^[#>*\-\s]+", "", ln).strip()
            for ln in clean.splitlines()
            if ln.strip() and not ln.strip().startswith("```")
        ]
        joined = " ".join(raw_lines)
        sentences = [
            s.strip()
            for s in re.split(r"(?<=[.!?])\s+", joined)
            if len(s.strip()) >= 12
        ]
        if not sentences:
            summary = clean[:400]
        else:
            tf: dict[str, int] = {}
            for s in sentences:
                for tok in _extract_query_terms(s):
                    tf[tok] = tf.get(tok, 0) + 1
            scored_sents: list[tuple[float, int, str]] = []
            for idx, s in enumerate(sentences):
                terms = _extract_query_terms(s)
                score = sum(tf.get(t, 0) for t in terms) / max(1, len(terms))
                if idx == 0:
                    score += 0.5
                scored_sents.append((score, idx, s))
            top_sents = sorted(scored_sents, key=lambda x: (-x[0], x[1]))[:3]
            top_sents.sort(key=lambda x: x[1])
            summary = " ".join(s for _, _, s in top_sents)

    quoted_lines = "\n".join(
        f"> {ln}" if ln.strip() else ">" for ln in summary.splitlines()
    )
    callout = f"> [!NOTE] Summary\n{quoted_lines}"
    return {
        "summary": summary,
        "callout_markdown": callout,
        "llm_used": llm_used,
    }


async def extract_structured_proposals(
    *,
    text: str,
    db: AsyncSession,
    object_iri: str | None = None,
    title: str = "",
    neighbors: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Extract candidate claims, tasks, and links as reviewable proposals."""
    clean = (text or "").strip()
    proposals: list[dict[str, Any]] = []
    llm_used = False

    neighbor_hints = "\n".join(
        f"- {n['title']} ({n['iri']})" for n in (neighbors or [])[:6]
    )
    llm_messages = [
        {
            "role": "system",
            "content": (
                "Extract structured knowledge proposals from the note as JSON object "
                'with key "proposals": list of items with fields '
                '{"kind": "claim"|"task"|"link", "title": str, "description": str, '
                '"target_iri": str|null, "confidence": "high"|"medium"|"low"}. '
                "Return valid JSON only."
            ),
        },
        {
            "role": "user",
            "content": (
                f"Title: {title}\nObject IRI: {object_iri or ''}\n"
                f"Candidate neighbors:\n{neighbor_hints}\n\nText:\n{clean[:8000]}"
            ),
        },
    ]
    llm_raw = await _call_chat_completion(db, llm_messages, temperature=0.1)
    if llm_raw:
        try:
            json_match = re.search(r"\{[\s\S]*\}", llm_raw)
            parsed = json.loads(json_match.group(0) if json_match else llm_raw)
            raw_list = parsed.get("proposals") if isinstance(parsed, dict) else None
            if isinstance(raw_list, list):
                for item in raw_list[:10]:
                    if not isinstance(item, dict):
                        continue
                    kind = str(item.get("kind", "")).lower().strip()
                    p_title = str(item.get("title", "")).strip()
                    if kind not in ("claim", "task", "link") or not p_title:
                        continue
                    prop_id = str(uuid.uuid4())[:8]
                    if kind == "task":
                        proposals.append(
                            {
                                "id": prop_id,
                                "kind": "task",
                                "title": p_title,
                                "description": str(item.get("description", "")).strip(),
                                "type_iri": "urn:sempkm:model:basic-pkm:Task",
                                "target_iri": None,
                                "predicate_iri": None,
                                "properties": {"dcterms:title": p_title},
                                "confidence": str(item.get("confidence", "medium")),
                            }
                        )
                    elif kind == "claim":
                        proposals.append(
                            {
                                "id": prop_id,
                                "kind": "claim",
                                "title": p_title,
                                "description": str(item.get("description", "")).strip(),
                                "type_iri": "urn:sempkm:model:research:Claim",
                                "target_iri": None,
                                "predicate_iri": None,
                                "properties": {
                                    "dcterms:title": p_title[:120],
                                    "urn:sempkm:model:research:statement": p_title,
                                },
                                "confidence": str(item.get("confidence", "medium")),
                            }
                        )
                    else:
                        tgt = item.get("target_iri")
                        if tgt:
                            proposals.append(
                                {
                                    "id": prop_id,
                                    "kind": "link",
                                    "title": p_title,
                                    "description": str(item.get("description", "")).strip(),
                                    "type_iri": None,
                                    "target_iri": str(tgt),
                                    "predicate_iri": "http://purl.org/dc/terms/relation",
                                    "properties": {},
                                    "confidence": str(item.get("confidence", "medium")),
                                }
                            )
                if proposals:
                    llm_used = True
        except Exception:
            proposals = []

    if not proposals:
        # Deterministic extraction fallback
        seen_titles: set[str] = set()
        for raw_line in clean.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            # Task extraction: markdown checkboxes or TODO/Action prefixes
            todo_m = re.match(
                r"^(?:[-*]\s+\[\s\]\s+|(?:TODO|TASK|ACTION)\s*[:\-]\s+)(.+)$",
                line,
                re.IGNORECASE,
            )
            if todo_m:
                task_title = todo_m.group(1).strip()
                if task_title and task_title.lower() not in seen_titles:
                    seen_titles.add(task_title.lower())
                    proposals.append(
                        {
                            "id": str(uuid.uuid4())[:8],
                            "kind": "task",
                            "title": task_title[:140],
                            "description": "Extracted action item",
                            "type_iri": "urn:sempkm:model:basic-pkm:Task",
                            "target_iri": None,
                            "predicate_iri": None,
                            "properties": {"dcterms:title": task_title[:140]},
                            "confidence": "high",
                        }
                    )
                continue

            # Explicit Claim prefix or strong declarative assertion
            claim_m = re.match(r"^(?:CLAIM|HYPOTHESIS|FINDING)\s*[:\-]\s+(.+)$", line, re.IGNORECASE)
            if claim_m:
                stmt = claim_m.group(1).strip()
                if stmt and stmt.lower() not in seen_titles:
                    seen_titles.add(stmt.lower())
                    proposals.append(
                        {
                            "id": str(uuid.uuid4())[:8],
                            "kind": "claim",
                            "title": stmt[:140],
                            "description": "Extracted claim statement",
                            "type_iri": "urn:sempkm:model:research:Claim",
                            "target_iri": None,
                            "predicate_iri": None,
                            "properties": {
                                "dcterms:title": stmt[:120],
                                "urn:sempkm:model:research:statement": stmt,
                            },
                            "confidence": "high",
                        }
                    )

        # If no explicit tasks/claims found from prefixes, mine sentences for assertions/tasks
        if not any(p["kind"] in ("task", "claim") for p in proposals):
            plain = re.sub(r"^[#>*\-\s]+", "", clean, flags=re.MULTILINE)
            for sent in re.split(r"(?<=[.!?])\s+|\n+", plain):
                s = sent.strip()
                if len(s) < 16 or s.lower() in seen_titles:
                    continue
                if re.search(r"\b(must|should|need to|follow up|schedule|review|implement)\b", s, re.IGNORECASE):
                    seen_titles.add(s.lower())
                    proposals.append(
                        {
                            "id": str(uuid.uuid4())[:8],
                            "kind": "task",
                            "title": s[:140],
                            "description": "Detected actionable statement",
                            "type_iri": "urn:sempkm:model:basic-pkm:Task",
                            "target_iri": None,
                            "predicate_iri": None,
                            "properties": {"dcterms:title": s[:140]},
                            "confidence": "medium",
                        }
                    )
                elif len(s) >= 24 and not s.endswith("?"):
                    seen_titles.add(s.lower())
                    proposals.append(
                        {
                            "id": str(uuid.uuid4())[:8],
                            "kind": "claim",
                            "title": s[:140],
                            "description": "Detected factual/analytical claim",
                            "type_iri": "urn:sempkm:model:research:Claim",
                            "target_iri": None,
                            "predicate_iri": None,
                            "properties": {
                                "dcterms:title": s[:120],
                                "urn:sempkm:model:research:statement": s,
                            },
                            "confidence": "medium",
                        }
                    )
                if len(proposals) >= 5:
                    break

        # Semantic neighbor link proposals
        for n in (neighbors or [])[:3]:
            proposals.append(
                {
                    "id": str(uuid.uuid4())[:8],
                    "kind": "link",
                    "title": f"Link to {n['title']}",
                    "description": n.get("rationale") or "Semantic neighbor",
                    "type_iri": None,
                    "target_iri": n["iri"],
                    "predicate_iri": "http://purl.org/dc/terms/relation",
                    "properties": {},
                    "confidence": "medium",
                }
            )

    return {
        "proposals": proposals[:12],
        "llm_used": llm_used,
    }
