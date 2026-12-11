"""Incremental entity-context embeddings & EventOutbox consumer.

Builds rich per-entity context documents (title + RDF type label + literal
properties + 1-hop outbound edges + Markdown body) from ``urn:sempkm:current``,
computes embeddings via configured OpenAI-compatible ``/v1/embeddings`` or
Ollama ``/api/embed`` (falling back cleanly to the built-in deterministic
``local-hash-256`` embedder), and incrementally syncs via ``OutboxService``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.models import InstanceConfig
from app.config import TIMEOUT_LLM_SHORT
from app.events.outbox import OutboxService
from app.rag.models import EntityEmbedding
from app.rdf.namespaces import CURRENT_GRAPH, SEMPKM
from app.services.labels import LabelService, humanize_iri, strip_shape_suffix
from app.services.llm import LLMConfigService
from app.sparql.builder import safe_iri
from app.triplestore.client import TriplestoreClient

logger = logging.getLogger(__name__)

LOCAL_EMBEDDING_MODEL = "local-hash-256"
LOCAL_EMBEDDING_DIMS = 256
RAG_OUTBOX_SUBSCRIPTION_NAME = "rag_entity_indexer"
LLM_EMBEDDING_MODEL_KEY = "llm.embedding_model"

_RDFS_RESOURCE = "http://www.w3.org/2000/01/rdf-schema#Resource"
_RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
_SEMPKM_EDGE = str(SEMPKM.Edge)
_SEMPKM_BODY = str(SEMPKM.body)

_TITLE_PREDICATES = (
    "http://purl.org/dc/terms/title",
    "http://www.w3.org/2000/01/rdf-schema#label",
    "http://www.w3.org/2004/02/skos/core#prefLabel",
    "https://schema.org/name",
    "http://schema.org/name",
    "http://xmlns.com/foaf/0.1/name",
    "urn:sempkm:model:research:statement",
    "urn:sempkm:model:research:question",
    "urn:sempkm:model:research:thesis",
)

_IGNORED_LITERAL_PREDICATES = {
    "http://purl.org/dc/terms/created",
    "http://purl.org/dc/terms/modified",
}

_WORD_RE = re.compile(r"[a-z0-9]{2,}")


# ---------------------------------------------------------------------------
# Deterministic local hashing embedder & cosine math
# ---------------------------------------------------------------------------


def embed_local_hash(text: str, dimensions: int = LOCAL_EMBEDDING_DIMS) -> list[float]:
    """Compute a deterministic L2-normalized word/char-ngram hash embedding."""
    vec = [0.0] * dimensions
    normalized = (text or "").lower().strip()
    if not normalized:
        return vec

    words = _WORD_RE.findall(normalized)
    if not words:
        return vec

    def _add_feature(feature: str, weight: float) -> None:
        digest = hashlib.sha256(feature.encode("utf-8")).digest()
        idx = int.from_bytes(digest[:4], "big") % dimensions
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[idx] += sign * weight

    for i, word in enumerate(words):
        _add_feature(f"w:{word}", 2.0)
        if i + 1 < len(words):
            _add_feature(f"bg:{word}_{words[i + 1]}", 1.5)
        if len(word) >= 3:
            padded = f"<{word}>"
            for n in (3, 4, 5):
                if len(padded) >= n:
                    for j in range(len(padded) - n + 1):
                        _add_feature(f"c{n}:{padded[j:j + n]}", 0.5)

    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0.0:
        vec = [round(v / norm, 8) for v in vec]
    return vec


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Compute cosine similarity between two equal-length float vectors."""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return float(dot / (na * nb))


def compute_context_hash(context_text: str) -> str:
    """Compute SHA-256 hex digest of an entity context document."""
    return hashlib.sha256((context_text or "").encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Embedding provider resolution (OpenAI /v1/embeddings, Ollama /api/embed, local)
# ---------------------------------------------------------------------------


def _is_ollama_url(base_url: str, model: str) -> bool:
    parsed = urlparse(base_url)
    host = (parsed.hostname or "").lower()
    if parsed.port == 11434 or "ollama" in host:
        return True
    if model.lower().startswith("ollama:"):
        return True
    return False


async def _get_embedding_config(db: AsyncSession) -> dict[str, Any]:
    svc = LLMConfigService()
    cfg = await svc.get_config(db)
    api_key = await svc.get_decrypted_api_key(db)
    res = await db.execute(
        select(InstanceConfig).where(InstanceConfig.key == LLM_EMBEDDING_MODEL_KEY)
    )
    row = res.scalar_one_or_none()
    embedding_model = (row.value or "").strip() if row else ""
    return {
        "api_base_url": (cfg.get("api_base_url") or "").strip().rstrip("/"),
        "api_key": api_key,
        "default_model": (cfg.get("default_model") or "").strip(),
        "embedding_model": embedding_model,
    }


async def generate_embeddings(
    texts: list[str],
    db: AsyncSession | None = None,
    *,
    force_local: bool = False,
) -> tuple[str, list[list[float]]]:
    """Embed a batch of texts using configured remote provider or local-hash-256.

    Returns ``(model_id, vectors)``. Falls back transparently to
    ``local-hash-256`` if no remote embedding provider is configured or if the
    remote request fails.
    """
    if not texts:
        return LOCAL_EMBEDDING_MODEL, []

    if not force_local and db is not None:
        cfg = await _get_embedding_config(db)
        base_url = cfg["api_base_url"]
        model = cfg["embedding_model"]
        # Only call remote embedding endpoint automatically if an embedding model
        # is explicitly configured OR the configured provider is Ollama.
        is_ollama = bool(base_url and _is_ollama_url(base_url, model or cfg["default_model"]))
        effective_model = model or (cfg["default_model"] if is_ollama else "")
        if base_url and effective_model:
            headers: dict[str, str] = {"Content-Type": "application/json"}
            if cfg["api_key"]:
                headers["Authorization"] = f"Bearer {cfg['api_key']}"
            try:
                async with httpx.AsyncClient(timeout=TIMEOUT_LLM_SHORT) as client:
                    if is_ollama:
                        clean_model = effective_model.removeprefix("ollama:")
                        url = f"{base_url}/api/embed"
                        resp = await client.post(
                            url,
                            headers=headers,
                            json={"model": clean_model, "input": texts},
                        )
                        if resp.status_code == 200:
                            data = resp.json()
                            vecs = data.get("embeddings")
                            if isinstance(vecs, list) and len(vecs) == len(texts):
                                return clean_model, [
                                    [float(x) for x in v] for v in vecs
                                ]
                    else:
                        embed_url = (
                            f"{base_url}/embeddings"
                            if base_url.endswith("/v1")
                            else f"{base_url}/v1/embeddings"
                        )
                        resp = await client.post(
                            embed_url,
                            headers=headers,
                            json={"model": effective_model, "input": texts},
                        )
                        if resp.status_code == 200:
                            data = resp.json()
                            rows = data.get("data") or []
                            if isinstance(rows, list) and len(rows) == len(texts):
                                rows_sorted = sorted(
                                    rows, key=lambda r: r.get("index", 0)
                                )
                                return effective_model, [
                                    [float(x) for x in r["embedding"]]
                                    for r in rows_sorted
                                ]
            except Exception as exc:
                logger.warning(
                    "Remote embedding failed (%s), falling back to %s",
                    exc,
                    LOCAL_EMBEDDING_MODEL,
                )

    return LOCAL_EMBEDDING_MODEL, [embed_local_hash(t) for t in texts]


async def embed_query_for_model(
    query: str,
    model_id: str,
    db: AsyncSession | None = None,
) -> list[float]:
    """Embed a query string matching the target stored ``model_id``."""
    if model_id == LOCAL_EMBEDDING_MODEL or not model_id:
        return embed_local_hash(query)
    used_model, vecs = await generate_embeddings([query], db=db, force_local=False)
    if used_model == model_id and vecs:
        return vecs[0]
    return embed_local_hash(query)


# ---------------------------------------------------------------------------
# Entity Context Builder & Incremental Indexer
# ---------------------------------------------------------------------------


def _is_valid_entity_iri(value: str) -> bool:
    """Return True if *value* is a valid non-edge/non-event IRI accepted by ``safe_iri``."""
    if not value or value.startswith(("urn:sempkm:edge:", "urn:sempkm:event:")):
        return False
    try:
        safe_iri(value)
        return True
    except ValueError:
        return False


def _is_body_predicate(pred_iri: str) -> bool:
    if pred_iri == _SEMPKM_BODY:
        return True
    lowered = pred_iri.lower()
    return lowered.endswith((":body", "/body", "#body"))


def _pick_title(
    iri: str,
    literals: list[tuple[str, str]],
    resolved_label: str | None = None,
) -> str:
    by_pred: dict[str, list[str]] = {}
    for pred, val in literals:
        if val.strip():
            by_pred.setdefault(pred, []).append(val.strip())
    for cand in _TITLE_PREDICATES:
        vals = by_pred.get(cand)
        if vals:
            return vals[0]
    if resolved_label and resolved_label != iri:
        return resolved_label
    return humanize_iri(iri) or iri


class RagEntityIndexer:
    """Builds entity-context documents from RDF4J and persists embeddings in SQLite."""

    def __init__(
        self,
        triplestore_client: TriplestoreClient,
        session_factory: async_sessionmaker[AsyncSession],
        label_service: LabelService | None = None,
        outbox_service: OutboxService | None = None,
    ) -> None:
        self._client = triplestore_client
        self._session_factory = session_factory
        self._labels = label_service
        self._outbox = outbox_service

    async def ensure_outbox_subscription(self) -> str | None:
        """Register the ``rag_entity_indexer`` EventOutbox subscription if missing."""
        if self._outbox is None:
            return None
        sub = await self._outbox.create_subscription(
            RAG_OUTBOX_SUBSCRIPTION_NAME,
            consumer_type="internal",
            filter_config={},
            max_retries=5,
            lease_seconds=60,
            enabled=True,
        )
        return sub.id

    async def _list_current_entity_iris(self) -> list[str]:
        sparql = f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
SELECT DISTINCT ?s WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    ?s rdf:type ?type .
    FILTER(?type != <{_RDFS_RESOURCE}> && ?type != <{_SEMPKM_EDGE}>)
    FILTER(isIRI(?s))
  }}
}}
ORDER BY ?s"""
        res = await self._client.query(sparql)
        bindings = res.get("results", {}).get("bindings", []) if isinstance(res, dict) else []
        iris: list[str] = []
        seen: set[str] = set()
        for row in bindings:
            iri = row.get("s", {}).get("value", "")
            if iri and iri not in seen and not iri.startswith("urn:sempkm:edge:"):
                seen.add(iri)
                iris.append(iri)
        return iris

    async def _expand_affected_iris(self, raw_iris: list[str]) -> list[str]:
        """Expand any Edge IRIs in ``affected_iris`` to their endpoint entity IRIs."""
        direct: list[str] = []
        edge_iris: list[str] = []
        for iri in raw_iris:
            if not iri or iri.startswith("urn:sempkm:event:"):
                continue
            if iri.startswith("urn:sempkm:edge:"):
                try:
                    safe_iri(iri)
                    edge_iris.append(iri)
                except ValueError:
                    continue
            elif _is_valid_entity_iri(iri):
                direct.append(iri)

        if edge_iris:
            values = " ".join(safe_iri(e) for e in edge_iris[:50])
            sparql = f"""PREFIX sempkm: <urn:sempkm:>
SELECT ?src ?tgt WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    VALUES ?e {{ {values} }}
    OPTIONAL {{ ?e sempkm:source ?src }}
    OPTIONAL {{ ?e sempkm:target ?tgt }}
  }}
}}"""
            try:
                res = await self._client.query(sparql)
                for row in res.get("results", {}).get("bindings", []):
                    for key in ("src", "tgt"):
                        val = row.get(key, {}).get("value", "")
                        if val:
                            direct.append(val)
            except Exception:
                logger.debug("Edge expansion failed during outbox sync", exc_info=True)

        return list(dict.fromkeys(direct))

    async def _fetch_entity_contexts(
        self, iris: list[str]
    ) -> dict[str, dict[str, Any]]:
        """Query RDF4J for types, literals, 1-hop outbound edges, and body for ``iris``."""
        if not iris:
            return {}

        contexts: dict[str, dict[str, Any]] = {}
        chunk_size = 40
        target_iris_to_label: set[str] = set()

        for i in range(0, len(iris), chunk_size):
            batch = iris[i : i + chunk_size]
            values = " ".join(safe_iri(iri) for iri in batch)

            # 1. Direct triples (types, literals, direct IRI links)
            triples_sparql = f"""SELECT ?s ?p ?o WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    VALUES ?s {{ {values} }}
    ?s ?p ?o .
  }}
}}"""
            triples_res = await self._client.query(triples_sparql)
            by_subj: dict[str, dict[str, Any]] = {}
            for row in triples_res.get("results", {}).get("bindings", []):
                s = row.get("s", {}).get("value", "")
                p = row.get("p", {}).get("value", "")
                o_obj = row.get("o", {})
                o_val = o_obj.get("value", "")
                o_type = o_obj.get("type", "")
                if not s or not p:
                    continue
                entry = by_subj.setdefault(
                    s,
                    {
                        "types": [],
                        "literals": [],
                        "edges": [],
                        "body": [],
                    },
                )
                if p == _RDF_TYPE:
                    if o_val and o_val not in (_RDFS_RESOURCE, _SEMPKM_EDGE):
                        entry["types"].append(o_val)
                        target_iris_to_label.add(o_val)
                elif o_type == "uri":
                    entry["edges"].append((p, o_val))
                    target_iris_to_label.add(p)
                    target_iris_to_label.add(o_val)
                else:
                    if _is_body_predicate(p):
                        if o_val.strip():
                            entry["body"].append(o_val.strip())
                    elif p not in _IGNORED_LITERAL_PREDICATES:
                        entry["literals"].append((p, o_val))
                        target_iris_to_label.add(p)

            # 2. Reified 1-hop outbound sempkm:Edge resources
            edges_sparql = f"""PREFIX sempkm: <urn:sempkm:>
SELECT ?src ?pred ?tgt WHERE {{
  GRAPH <{CURRENT_GRAPH}> {{
    VALUES ?src {{ {values} }}
    ?e a sempkm:Edge ;
       sempkm:source ?src ;
       sempkm:predicate ?pred ;
       sempkm:target ?tgt .
  }}
}}"""
            try:
                edges_res = await self._client.query(edges_sparql)
                for row in edges_res.get("results", {}).get("bindings", []):
                    src = row.get("src", {}).get("value", "")
                    pred = row.get("pred", {}).get("value", "")
                    tgt = row.get("tgt", {}).get("value", "")
                    if src in by_subj and pred and tgt:
                        by_subj[src]["edges"].append((pred, tgt))
                        target_iris_to_label.add(pred)
                        target_iris_to_label.add(tgt)
            except Exception:
                logger.debug("Reified edge fetch failed", exc_info=True)

            contexts.update(by_subj)

        # Resolve labels in batch if LabelService is available
        resolved_labels: dict[str, str] = {}
        all_to_resolve = list(dict.fromkeys(list(contexts.keys()) + list(target_iris_to_label)))
        if self._labels is not None and all_to_resolve:
            try:
                resolved_labels = await self._labels.resolve_batch(all_to_resolve)
            except Exception:
                logger.debug("Label resolution batch failed during indexing", exc_info=True)

        docs: dict[str, dict[str, Any]] = {}
        for iri, data in contexts.items():
            # Skip edge resources or pure rdfs:Resource nodes with no type
            types = list(dict.fromkeys(data["types"]))
            if not types:
                continue
            type_iri = types[0]
            type_label = strip_shape_suffix(
                resolved_labels.get(type_iri) or humanize_iri(type_iri)
            )
            title = _pick_title(iri, data["literals"], resolved_labels.get(iri))

            lines = [f"Title: {title}", f"Type: {type_label}"]

            prop_lines: list[str] = []
            seen_props: set[tuple[str, str]] = set()
            for pred, val in data["literals"]:
                clean_val = val.strip()
                if not clean_val or pred in _TITLE_PREDICATES:
                    continue
                pred_lbl = resolved_labels.get(pred) or humanize_iri(pred)
                pair = (pred_lbl, clean_val)
                if pair not in seen_props:
                    seen_props.add(pair)
                    prop_lines.append(f"- {pred_lbl}: {clean_val}")
            if prop_lines:
                lines.append("Properties:")
                lines.extend(prop_lines[:30])

            edge_lines: list[str] = []
            seen_edges: set[tuple[str, str]] = set()
            for pred, tgt in data["edges"]:
                pred_lbl = resolved_labels.get(pred) or humanize_iri(pred)
                tgt_lbl = resolved_labels.get(tgt) or humanize_iri(tgt)
                pair = (pred_lbl, tgt_lbl)
                if pair not in seen_edges:
                    seen_edges.add(pair)
                    edge_lines.append(f"- {pred_lbl} -> {tgt_lbl}")
            if edge_lines:
                lines.append("Connections:")
                lines.extend(edge_lines[:30])

            body_text = "\n\n".join(data["body"]).strip()
            if body_text:
                lines.append("Body:")
                lines.append(body_text[:6000])

            context_text = "\n".join(lines).strip()
            docs[iri] = {
                "object_iri": iri,
                "type_iri": type_iri,
                "title": title,
                "context_text": context_text,
                "context_hash": compute_context_hash(context_text),
            }
        return docs

    async def index_entities(
        self,
        *,
        iris: list[str] | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Incrementally index all current entities or a targeted subset of IRIs."""
        full_scan = iris is None
        target_iris = (
            await self._list_current_entity_iris()
            if full_scan
            else list(dict.fromkeys(i for i in iris if _is_valid_entity_iri(i)))
        )

        docs = await self._fetch_entity_contexts(target_iris)

        async with self._session_factory() as db:
            existing_rows: dict[str, EntityEmbedding] = {}
            if full_scan:
                res = await db.execute(select(EntityEmbedding))
                for row in res.scalars().all():
                    existing_rows[row.object_iri] = row
            elif target_iris:
                res = await db.execute(
                    select(EntityEmbedding).where(
                        EntityEmbedding.object_iri.in_(target_iris)
                    )
                )
                for row in res.scalars().all():
                    existing_rows[row.object_iri] = row

            deleted = 0
            if full_scan:
                stale_iris = [k for k in existing_rows if k not in docs]
                if stale_iris:
                    await db.execute(
                        delete(EntityEmbedding).where(
                            EntityEmbedding.object_iri.in_(stale_iris)
                        )
                    )
                    deleted = len(stale_iris)
            else:
                missing_iris = [i for i in target_iris if i not in docs and i in existing_rows]
                if missing_iris:
                    await db.execute(
                        delete(EntityEmbedding).where(
                            EntityEmbedding.object_iri.in_(missing_iris)
                        )
                    )
                    deleted = len(missing_iris)

            to_embed: list[dict[str, Any]] = []
            skipped = 0
            for iri, doc in docs.items():
                existing = existing_rows.get(iri)
                if (
                    not force
                    and existing is not None
                    and existing.context_hash == doc["context_hash"]
                ):
                    skipped += 1
                    continue
                to_embed.append(doc)

            model_id = LOCAL_EMBEDDING_MODEL
            indexed = 0
            if to_embed:
                texts = [d["context_text"] for d in to_embed]
                model_id, vectors = await generate_embeddings(texts, db=db)
                for doc, vec in zip(to_embed, vectors):
                    iri = doc["object_iri"]
                    existing = existing_rows.get(iri)
                    if existing is not None:
                        existing.type_iri = doc["type_iri"]
                        existing.title = doc["title"]
                        existing.context_text = doc["context_text"]
                        existing.context_hash = doc["context_hash"]
                        existing.model_id = model_id
                        existing.dimensions = len(vec)
                        existing.vector_json = json.dumps(vec)
                    else:
                        db.add(
                            EntityEmbedding(
                                object_iri=iri,
                                type_iri=doc["type_iri"],
                                title=doc["title"],
                                context_text=doc["context_text"],
                                context_hash=doc["context_hash"],
                                model_id=model_id,
                                dimensions=len(vec),
                                vector_json=json.dumps(vec),
                            )
                        )
                    indexed += 1

            await db.commit()
            total_count = int(
                (await db.execute(select(func.count(EntityEmbedding.object_iri)))).scalar()
                or 0
            )

        return {
            "indexed": indexed,
            "skipped": skipped,
            "deleted": deleted,
            "total": total_count,
            "model_id": model_id,
        }

    async def sync_from_outbox(self, batch_size: int = 200) -> dict[str, Any]:
        """Poll EventOutbox for ``rag_entity_indexer`` and incrementally sync."""
        if self._outbox is None:
            return {"processed": 0, "indexed": 0, "deleted": 0}

        sub_id = await self.ensure_outbox_subscription()
        if not sub_id:
            return {"processed": 0, "indexed": 0, "deleted": 0}

        await self._outbox.poll_and_record(subscription_id=sub_id, batch_size=batch_size)
        deliveries = await self._outbox.lease_deliveries(
            sub_id, lease_owner="rag-entity-indexer", limit=batch_size
        )
        if not deliveries:
            return {"processed": 0, "indexed": 0, "deleted": 0}

        raw_iris: list[str] = []
        for d in deliveries:
            raw_iris.extend(d.affected_iris)

        expanded = await self._expand_affected_iris(raw_iris)
        try:
            stats = (
                await self.index_entities(iris=expanded, force=False)
                if expanded
                else {"indexed": 0, "skipped": 0, "deleted": 0}
            )
            for d in deliveries:
                await self._outbox.ack(d.id, lease_owner="rag-entity-indexer")
            return {
                "processed": len(deliveries),
                "indexed": stats["indexed"],
                "deleted": stats["deleted"],
            }
        except Exception as exc:
            logger.warning("Outbox RAG incremental indexing failed: %s", exc, exc_info=True)
            for d in deliveries:
                await self._outbox.nack(
                    d.id, error=str(exc)[:500], backoff_seconds=10, lease_owner="rag-entity-indexer"
                )
            raise
