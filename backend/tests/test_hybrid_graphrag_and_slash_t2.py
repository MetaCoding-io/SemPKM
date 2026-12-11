"""Unit tests for GH #138: Hybrid GraphRAG, Slash Commands Tier 2 & Proactive Gardening."""

from __future__ import annotations

import importlib.util
import json
import math
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth.dependencies import get_current_user_or_api
from app.auth.models import InstanceConfig, User
from app.commands.exceptions import CommandError
from app.db.base import Base
from app.db.session import get_db_session
from app.dependencies import (
    get_label_service,
    get_search_service,
    get_triplestore_client,
    get_validation_queue,
)
from app.events.outbox import OutboxService
from app.rag.embeddings import (
    LOCAL_EMBEDDING_DIMS,
    LOCAL_EMBEDDING_MODEL,
    RAG_OUTBOX_SUBSCRIPTION_NAME,
    RagEntityIndexer,
    cosine_similarity,
    embed_local_hash,
    generate_embeddings,
)
from app.rag.gardening import BPKM_TAGS_PRED, DCTERMS_RELATION, GardeningService
from app.rag.models import EntityEmbedding, GardeningSuggestion
from app.rag.router import router as rag_router
from app.rag.rrf import RRF_K, reciprocal_rank_fusion
from app.services.llm import LLM_API_BASE_URL_KEY, LLM_DEFAULT_MODEL_KEY
from app.services.search import SearchResult

REPO_ROOT = Path(__file__).resolve().parents[2]
JS_DIR = REPO_ROOT / "frontend" / "static" / "js"


def _make_user(role: str = "owner") -> User:
    return User(
        id=uuid.uuid4(),
        email="rag-test@example.com",
        role=role,
    )


async def _make_sqlite_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    return engine, factory


def _make_mock_triplestore(entities: dict[str, dict] | None = None):
    """Build a mock TriplestoreClient supporting SPARQL SELECTs and EventStore commits."""
    entities = entities or {}
    committed_updates: list[str] = []

    async def _query(sparql: str) -> dict:
        if "MAX(?seq)" in sparql:
            return {"results": {"bindings": [{"maxSeq": {"value": "1"}}]}}
        if "sempkm:sequence" in sparql and "urn:sempkm:event:" in sparql:
            # Outbox ledger scan
            affected_iri = next(iter(entities.keys()), "")
            if not affected_iri:
                return {"results": {"bindings": []}}
            return {
                "results": {
                    "bindings": [
                        {
                            "event": {"value": "urn:sempkm:event:test-1"},
                            "seq": {"value": "1"},
                            "timestamp": {"value": "2026-12-11T00:00:00Z"},
                            "opType": {"value": "object.create"},
                            "affected": {"value": affected_iri},
                            "performedBy": {"value": "urn:sempkm:user:1"},
                            "description": {"value": "Created note"},
                        }
                    ]
                }
            }
        if "SELECT DISTINCT ?s WHERE" in sparql:
            return {
                "results": {
                    "bindings": [{"s": {"value": iri}} for iri in entities]
                }
            }
        if "SELECT ?s ?p ?o WHERE" in sparql:
            bindings = []
            for iri, data in entities.items():
                if f"<{iri}>" not in sparql:
                    continue
                t_iri = data.get("type_iri", "urn:sempkm:model:basic-pkm:Note")
                bindings.append(
                    {
                        "s": {"value": iri, "type": "uri"},
                        "p": {"value": "http://www.w3.org/1999/02/22-rdf-syntax-ns#type", "type": "uri"},
                        "o": {"value": t_iri, "type": "uri"},
                    }
                )
                if data.get("title"):
                    bindings.append(
                        {
                            "s": {"value": iri, "type": "uri"},
                            "p": {"value": "http://purl.org/dc/terms/title", "type": "uri"},
                            "o": {"value": data["title"], "type": "literal"},
                        }
                    )
                if data.get("body"):
                    bindings.append(
                        {
                            "s": {"value": iri, "type": "uri"},
                            "p": {"value": "urn:sempkm:body", "type": "uri"},
                            "o": {"value": data["body"], "type": "literal"},
                        }
                    )
                for pred, val in data.get("literals", []):
                    bindings.append(
                        {
                            "s": {"value": iri, "type": "uri"},
                            "p": {"value": pred, "type": "uri"},
                            "o": {"value": val, "type": "literal"},
                        }
                    )
                for pred, tgt in data.get("edges", []):
                    bindings.append(
                        {
                            "s": {"value": iri, "type": "uri"},
                            "p": {"value": pred, "type": "uri"},
                            "o": {"value": tgt, "type": "uri"},
                        }
                    )
            return {"results": {"bindings": bindings}}
        if "?seed ?p ?other ?dir" in sparql:
            bindings = []
            for iri, data in entities.items():
                if f"<{iri}>" in sparql:
                    for pred, tgt in data.get("edges", []):
                        bindings.append(
                            {
                                "seed": {"value": iri},
                                "p": {"value": pred},
                                "other": {"value": tgt},
                                "dir": {"value": "out"},
                            }
                        )
            return {"results": {"bindings": bindings}}
        if "SELECT ?s ?tag ?mod" in sparql:
            bindings = []
            for iri, data in entities.items():
                for pred, val in data.get("literals", []):
                    if pred == BPKM_TAGS_PRED:
                        bindings.append({"s": {"value": iri}, "tag": {"value": val}})
            return {"results": {"bindings": bindings}}
        if "SELECT ?tag WHERE" in sparql:
            bindings = []
            for iri, data in entities.items():
                if f"<{iri}>" in sparql:
                    for pred, val in data.get("literals", []):
                        if pred == BPKM_TAGS_PRED:
                            bindings.append({"tag": {"value": val}})
            return {"results": {"bindings": bindings}}
        return {"results": {"bindings": []}}

    async def _update(sparql: str) -> None:
        committed_updates.append(sparql)

    async def _transaction_update(txn_url: str, sparql: str) -> None:
        committed_updates.append(sparql)

    client = MagicMock()
    client.base_url = "http://mock-triplestore:8080"
    client.repository_id = "sempkm"
    client.query = AsyncMock(side_effect=_query)
    client.update = AsyncMock(side_effect=_update)
    client.begin_transaction = AsyncMock(return_value="http://mock-triplestore/txn/1")
    client.commit_transaction = AsyncMock(return_value=None)
    client.rollback_transaction = AsyncMock(return_value=None)
    client.transaction_update = AsyncMock(side_effect=_transaction_update)
    client.committed_updates = committed_updates
    return client


def _build_test_app(
    *,
    user: User,
    triplestore_client,
    db_factory,
    search_service=None,
    label_service=None,
    validation_queue=None,
    outbox_service=None,
) -> FastAPI:
    app = FastAPI()
    app.include_router(rag_router)
    app.state.triplestore_client = triplestore_client
    app.state.async_session_factory = db_factory
    app.state.outbox_service = outbox_service or OutboxService(
        triplestore_client, db_factory
    )
    app.state.label_service = label_service
    app.state.rag_entity_indexer = RagEntityIndexer(
        triplestore_client=triplestore_client,
        session_factory=db_factory,
        label_service=label_service,
        outbox_service=app.state.outbox_service,
    )
    app.state.gardening_service = GardeningService(
        indexer=app.state.rag_entity_indexer
    )

    app.dependency_overrides[get_current_user_or_api] = lambda: user
    app.dependency_overrides[get_triplestore_client] = lambda: triplestore_client
    app.dependency_overrides[get_search_service] = lambda: search_service
    app.dependency_overrides[get_label_service] = lambda: label_service
    app.dependency_overrides[get_validation_queue] = lambda: validation_queue

    async def _override_db():
        async with db_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    return app


# ---------------------------------------------------------------------------
# 1. Migration & Route Registration
# ---------------------------------------------------------------------------


class TestMigrationAndRoutes:
    def test_migration_031_linear_revision_chain(self):
        mig_path = (
            REPO_ROOT
            / "backend"
            / "migrations"
            / "versions"
            / "031_entity_embeddings_and_gardening.py"
        )
        assert mig_path.is_file()
        spec = importlib.util.spec_from_file_location("mig031", mig_path)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        assert mod.revision == "031"
        assert mod.down_revision == "030"

    def test_main_app_registers_rag_routes(self):
        from app.main import app as main_app

        paths = {route.path for route in main_app.routes}
        for expected in (
            "/api/rag/index",
            "/api/rag/status",
            "/api/rag/ask",
            "/api/ask",
            "/api/rag/neighbors",
            "/api/rag/summarize",
            "/api/rag/extract",
            "/api/rag/gardening",
            "/api/rag/gardening/scan",
            "/api/rag/gardening/{suggestion_id}/approve",
            "/api/rag/gardening/{suggestion_id}/dismiss",
        ):
            assert expected in paths, f"Missing route: {expected}"


# ---------------------------------------------------------------------------
# 2. Deterministic & Remote Embeddings + EventOutbox Consumer
# ---------------------------------------------------------------------------


class TestEmbeddingsAndOutbox:
    def test_local_hash_embedder_is_deterministic_and_l2_normalized(self):
        v1 = embed_local_hash("Event sourcing stores immutable domain events in a ledger.")
        v2 = embed_local_hash("Event sourcing stores immutable domain events in a ledger.")
        v3 = embed_local_hash("Event ledger and domain event sourcing architecture")
        v4 = embed_local_hash("Banana bread baking recipe with walnuts and cinnamon")

        assert len(v1) == LOCAL_EMBEDDING_DIMS
        assert v1 == v2
        norm = math.sqrt(sum(x * x for x in v1))
        assert abs(norm - 1.0) < 1e-5
        assert cosine_similarity(v1, v3) > cosine_similarity(v1, v4)

    @pytest.mark.asyncio
    async def test_generate_embeddings_remote_openai_and_ollama_with_fallback(self):
        engine, factory = await _make_sqlite_session()
        try:
            async with factory() as db:
                db.add(InstanceConfig(key=LLM_API_BASE_URL_KEY, value="https://api.example.com/v1"))
                db.add(InstanceConfig(key=LLM_DEFAULT_MODEL_KEY, value="gpt-4o"))
                db.add(InstanceConfig(key="llm.embedding_model", value="text-embedding-3-small"))
                await db.commit()

                mock_resp = MagicMock()
                mock_resp.status_code = 200
                mock_resp.json.return_value = {
                    "data": [{"index": 0, "embedding": [0.6, 0.8]}]
                }
                mock_client = MagicMock()
                mock_client.__aenter__ = AsyncMock(return_value=mock_client)
                mock_client.__aexit__ = AsyncMock(return_value=None)
                mock_client.post = AsyncMock(return_value=mock_resp)

                with patch("app.rag.embeddings.httpx.AsyncClient", return_value=mock_client):
                    model_id, vecs = await generate_embeddings(["hello world"], db=db)

                assert model_id == "text-embedding-3-small"
                assert vecs == [[0.6, 0.8]]

                # Ollama /api/embed test
                cfg_row = (
                    await db.execute(
                        select(InstanceConfig).where(InstanceConfig.key == LLM_API_BASE_URL_KEY)
                    )
                ).scalar_one()
                cfg_row.value = "http://localhost:11434"
                emb_row = (
                    await db.execute(
                        select(InstanceConfig).where(InstanceConfig.key == "llm.embedding_model")
                    )
                ).scalar_one()
                emb_row.value = "nomic-embed-text"
                await db.commit()

                mock_ollama_resp = MagicMock()
                mock_ollama_resp.status_code = 200
                mock_ollama_resp.json.return_value = {"embeddings": [[0.1, 0.2, 0.3]]}
                mock_client.post = AsyncMock(return_value=mock_ollama_resp)

                with patch("app.rag.embeddings.httpx.AsyncClient", return_value=mock_client):
                    model_id2, vecs2 = await generate_embeddings(["hello ollama"], db=db)
                assert model_id2 == "nomic-embed-text"
                assert vecs2 == [[0.1, 0.2, 0.3]]
                assert mock_client.post.call_args.args[0].endswith("/api/embed")

                # Failure falls back cleanly to local-hash-256
                mock_client.post = AsyncMock(side_effect=RuntimeError("offline"))
                with patch("app.rag.embeddings.httpx.AsyncClient", return_value=mock_client):
                    model_id3, vecs3 = await generate_embeddings(["fallback check"], db=db)
                assert model_id3 == LOCAL_EMBEDDING_MODEL
                assert len(vecs3[0]) == LOCAL_EMBEDDING_DIMS
        finally:
            await engine.dispose()

    @pytest.mark.asyncio
    async def test_incremental_indexing_and_outbox_consumer(self):
        engine, factory = await _make_sqlite_session()
        entities = {
            "urn:sempkm:data:note-1": {
                "type_iri": "urn:sempkm:model:basic-pkm:Note",
                "title": "Event Sourcing Architecture",
                "body": "Immutable RDF event graphs record every change.",
                "literals": [(BPKM_TAGS_PRED, "architecture,events")],
                "edges": [("http://purl.org/dc/terms/relation", "urn:sempkm:data:concept-1")],
            },
            "urn:sempkm:data:concept-1": {
                "type_iri": "urn:sempkm:model:basic-pkm:Concept",
                "title": "Event Sourcing",
                "body": "Storing state transitions as an append-only event log.",
                "literals": [],
                "edges": [],
            },
        }
        client = _make_mock_triplestore(entities)
        outbox = OutboxService(client, factory)
        indexer = RagEntityIndexer(client, factory, outbox_service=outbox)

        try:
            # Outbox consumer syncs event-1 -> indexes note-1
            ob_res = await indexer.sync_from_outbox()
            assert ob_res["processed"] == 1
            assert ob_res["indexed"] == 1

            status = await outbox.get_status()
            subs = {s["name"]: s for s in status["subscriptions"]}
            assert RAG_OUTBOX_SUBSCRIPTION_NAME in subs
            assert subs[RAG_OUTBOX_SUBSCRIPTION_NAME]["counts"].get("acked") == 1

            # Full incremental sync indexes concept-1 and skips unchanged note-1
            full1 = await indexer.index_entities()
            assert full1["indexed"] == 1
            assert full1["skipped"] == 1
            assert full1["total"] == 2

            # Second sync with no changes skips both
            full2 = await indexer.index_entities()
            assert full2["indexed"] == 0
            assert full2["skipped"] == 2

            # Deleting an entity from graph removes its stale embedding row
            del entities["urn:sempkm:data:concept-1"]
            full3 = await indexer.index_entities()
            assert full3["deleted"] == 1
            assert full3["total"] == 1
        finally:
            await engine.dispose()


# ---------------------------------------------------------------------------
# 3. Reciprocal Rank Fusion (k=60) & Hybrid GraphRAG Endpoints
# ---------------------------------------------------------------------------


class TestRrfAndAskEndpoints:
    def test_reciprocal_rank_fusion_formula_and_ordering(self):
        fused = reciprocal_rank_fusion(
            {
                "vector": ["a", "b", "c"],
                "fts": ["b", "d"],
                "graph": ["c", "b"],
            },
            k=60,
        )
        by_iri = {item["iri"]: item for item in fused}
        # 'b' appears at rank 2 (vector), rank 1 (fts), rank 2 (graph)
        expected_b = round(1 / 62 + 1 / 61 + 1 / 62, 8)
        assert by_iri["b"]["rrf_score"] == expected_b
        assert by_iri["b"]["legs"] == ["vector", "fts", "graph"]
        assert fused[0]["iri"] == "b"

    @pytest.mark.asyncio
    async def test_ask_and_slash_api_endpoints_end_to_end(self):
        engine, factory = await _make_sqlite_session()
        user = _make_user()
        entities = {
            "urn:sempkm:data:note-es": {
                "type_iri": "urn:sempkm:model:basic-pkm:Note",
                "title": "Architecture Decision: Event Sourcing",
                "body": "SemPKM commits immutable event graphs for auditability and undo.",
                "literals": [(BPKM_TAGS_PRED, "architecture")],
                "edges": [("http://purl.org/dc/terms/relation", "urn:sempkm:data:concept-es")],
            },
            "urn:sempkm:data:concept-es": {
                "type_iri": "urn:sempkm:model:basic-pkm:Concept",
                "title": "Event Sourcing",
                "body": "Append-only ledger pattern for semantic state changes.",
                "literals": [],
                "edges": [],
            },
        }
        client = _make_mock_triplestore(entities)
        search_svc = MagicMock()
        search_svc.search = AsyncMock(
            return_value=[
                SearchResult(
                    iri="genid-2d59896592e24b8cb56b6b8fd934775f71-307C5E4A",
                    type=None,
                    label="blank",
                    snippet="",
                    score=2.5,
                ),
                SearchResult(
                    iri="urn:sempkm:data:note-es",
                    type="urn:sempkm:model:basic-pkm:Note",
                    label="Architecture Decision: Event Sourcing",
                    snippet="immutable event graphs for auditability",
                    score=1.8,
                ),
            ]
        )

        app = _build_test_app(
            user=user,
            triplestore_client=client,
            db_factory=factory,
            search_service=search_svc,
        )
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as ac:
                idx_resp = await ac.post("/api/rag/index", json={"drain_outbox": False})
                assert idx_resp.status_code == 200
                assert idx_resp.json()["indexed"] == 2

                # Both /api/rag/ask and /api/ask work
                for path in ("/api/rag/ask", "/api/ask"):
                    ask_resp = await ac.post(
                        path,
                        json={"query": "How does SemPKM use event sourcing?", "top_k": 5},
                    )
                    assert ask_resp.status_code == 200
                    data = ask_resp.json()
                    assert data["retrieval_stats"]["k"] == RRF_K
                    assert data["retrieval_stats"]["vector_hits"] >= 1
                    assert data["retrieval_stats"]["fts_hits"] >= 1
                    assert data["retrieval_stats"]["graph_hits"] >= 1
                    assert len(data["citations"]) >= 1
                    top_cit = data["citations"][0]
                    assert top_cit["iri"] == "urn:sempkm:data:note-es"
                    assert "vector" in top_cit["legs"]
                    assert "fts" in top_cit["legs"]
                    assert len(top_cit["triples"]) >= 1
                    assert "[[urn:sempkm:data:note-es|" in data["answer"]

                # Neighbors endpoint
                nb_resp = await ac.get(
                    "/api/rag/neighbors",
                    params={"iri": "urn:sempkm:data:note-es", "limit": 5},
                )
                assert nb_resp.status_code == 200
                neighbors = nb_resp.json()["neighbors"]
                assert any(n["iri"] == "urn:sempkm:data:concept-es" for n in neighbors)

                # Summarize endpoint
                sum_resp = await ac.post(
                    "/api/rag/summarize",
                    json={
                        "title": "Event Sourcing",
                        "text": "Event sourcing records all state mutations as immutable events. This enables full audit trails and deterministic replay.",
                    },
                )
                assert sum_resp.status_code == 200
                assert sum_resp.json()["callout_markdown"].startswith("> [!NOTE] Summary")

                # Extract endpoint
                ext_resp = await ac.post(
                    "/api/rag/extract",
                    json={
                        "object_iri": "urn:sempkm:data:note-es",
                        "text": "- [ ] Benchmark RRF recall on demo seed\nCLAIM: RRF combines vector, FTS, and graph legs.",
                    },
                )
                assert ext_resp.status_code == 200
                proposals = ext_resp.json()["proposals"]
                kinds = {p["kind"] for p in proposals}
                assert "task" in kinds
                assert "claim" in kinds

                # Whitespace-only query / text validation returns 422
                for path in ("/api/rag/ask", "/api/ask"):
                    ws_ask = await ac.post(path, json={"query": "   \t\n  "})
                    assert ws_ask.status_code == 422

                ws_sum = await ac.post("/api/rag/summarize", json={"text": "  \n\t "})
                assert ws_sum.status_code == 422

                ws_ext = await ac.post("/api/rag/extract", json={"text": "   "})
                assert ws_ext.status_code == 422

                # Malformed iri without q returns empty neighbors immediately
                bad_nb = await ac.get(
                    "/api/rag/neighbors",
                    params={"iri": "not-a-valid-iri"},
                )
                assert bad_nb.status_code == 200
                assert bad_nb.json()["neighbors"] == []

                bad_nb_ws_q = await ac.get(
                    "/api/rag/neighbors",
                    params={"iri": "malformed/iri", "q": "   "},
                )
                assert bad_nb_ws_q.status_code == 200
                assert bad_nb_ws_q.json()["neighbors"] == []
        finally:
            await engine.dispose()


# ---------------------------------------------------------------------------
# 4. Proactive Knowledge Gardening (Scan, Approve via EventStore, Dismiss)
# ---------------------------------------------------------------------------


class TestProactiveGardening:
    @pytest.mark.asyncio
    async def test_scan_approve_commits_event_and_dismiss_persists(self):
        engine, factory = await _make_sqlite_session()
        user = _make_user()
        entities = {
            "urn:sempkm:data:note-a": {
                "type_iri": "urn:sempkm:model:basic-pkm:Note",
                "title": "Semantic GraphRAG Notes",
                "body": "Hybrid vector retrieval and SPARQL neighborhood fusion for PKM.",
                "literals": [],
                "edges": [],
            },
            "urn:sempkm:data:note-b": {
                "type_iri": "urn:sempkm:model:basic-pkm:Note",
                "title": "GraphRAG Vector Fusion",
                "body": "Combining vector embeddings with SPARQL neighborhood retrieval.",
                "literals": [(BPKM_TAGS_PRED, "graphrag")],
                "edges": [],
            },
        }
        client = _make_mock_triplestore(entities)
        val_queue = MagicMock()
        val_queue.enqueue = AsyncMock()
        app = _build_test_app(
            user=user,
            triplestore_client=client,
            db_factory=factory,
            validation_queue=val_queue,
        )

        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as ac:
                scan_resp = await ac.post(
                    "/api/rag/gardening/scan",
                    json={"object_iri": "urn:sempkm:data:note-a", "limit": 10},
                )
                assert scan_resp.status_code == 200
                suggestions = scan_resp.json()["suggestions"]
                assert len(suggestions) >= 2
                kinds = {s["suggestion_kind"] for s in suggestions}
                assert "link" in kinds
                assert "tag" in kinds

                link_sug = next(s for s in suggestions if s["suggestion_kind"] == "link")
                tag_sug = next(s for s in suggestions if s["suggestion_kind"] == "tag")

                # Approve link suggestion -> commits edge.create via EventStore
                app_resp = await ac.post(f"/api/rag/gardening/{link_sug['id']}/approve")
                assert app_resp.status_code == 200
                app_data = app_resp.json()
                assert app_data["status"] == "approved"
                assert app_data["command"] == "edge.create"
                assert app_data["event_iri"].startswith("urn:sempkm:event:")
                assert len(client.committed_updates) >= 1
                assert val_queue.enqueue.await_count == 1

                # Dismiss tag suggestion -> marks dismissed, excluded from pending list
                dis_resp = await ac.post(f"/api/rag/gardening/{tag_sug['id']}/dismiss")
                assert dis_resp.status_code == 200
                assert dis_resp.json()["status"] == "dismissed"

                list_resp = await ac.get(
                    "/api/rag/gardening",
                    params={"object_iri": "urn:sempkm:data:note-a"},
                )
                assert list_resp.status_code == 200
                remaining_ids = {s["id"] for s in list_resp.json()["suggestions"]}
                assert link_sug["id"] not in remaining_ids
                assert tag_sug["id"] not in remaining_ids

                # Re-scanning does not re-emit dismissed or approved suggestions
                rescan = await ac.post(
                    "/api/rag/gardening/scan",
                    json={"object_iri": "urn:sempkm:data:note-a", "limit": 10},
                )
                assert rescan.status_code == 200
                assert rescan.json()["created"] == 0
        finally:
            await engine.dispose()

    @pytest.mark.asyncio
    async def test_gardening_approve_rejects_guest_and_missing_scope_and_handles_command_error(self):
        engine, factory = await _make_sqlite_session()
        client = _make_mock_triplestore({})
        sug_id = uuid.uuid4()

        try:
            # 1. Guest role is rejected with 403
            guest_user = _make_user(role="guest")
            guest_app = _build_test_app(
                user=guest_user,
                triplestore_client=client,
                db_factory=factory,
            )
            async with AsyncClient(
                transport=ASGITransport(app=guest_app), base_url="http://test"
            ) as ac:
                resp = await ac.post(f"/api/rag/gardening/{sug_id}/approve")
                assert resp.status_code == 403

            # 2. Bearer token missing commands:execute scope is rejected with 403
            member_user = _make_user(role="member")
            scope_app = _build_test_app(
                user=member_user,
                triplestore_client=client,
                db_factory=factory,
            )

            def _bearer_without_commands_scope(request: Request) -> User:
                request.state.auth_method = "bearer"
                request.state.api_token_scopes = {"sparql:read"}
                request.state.api_token_id = "test-readonly-token"
                return member_user

            scope_app.dependency_overrides[get_current_user_or_api] = (
                _bearer_without_commands_scope
            )
            async with AsyncClient(
                transport=ASGITransport(app=scope_app), base_url="http://test"
            ) as ac:
                resp = await ac.post(f"/api/rag/gardening/{sug_id}/approve")
                assert resp.status_code == 403
                assert "commands:execute" in resp.json()["detail"]

            # 3. CommandError during approve returns 400 cleanly instead of 500
            owner_user = _make_user(role="owner")
            async with factory() as db:
                db.add(
                    GardeningSuggestion(
                        id=sug_id,
                        user_id=owner_user.id,
                        source_iri="urn:sempkm:data:note-a",
                        target_iri="urn:sempkm:data:note-b",
                        suggestion_kind="link",
                        predicate_iri="http://purl.org/dc/terms/relation",
                        suggested_value="Note B",
                        score=0.9,
                        rationale="test",
                        status="pending",
                    )
                )
                await db.commit()

            err_app = _build_test_app(
                user=owner_user,
                triplestore_client=client,
                db_factory=factory,
            )
            with patch(
                "app.rag.gardening.dispatch",
                new=AsyncMock(side_effect=CommandError("Invalid target IRI")),
            ):
                async with AsyncClient(
                    transport=ASGITransport(app=err_app), base_url="http://test"
                ) as ac:
                    resp = await ac.post(f"/api/rag/gardening/{sug_id}/approve")
                    assert resp.status_code == 400
                    assert "Invalid target IRI" in resp.json()["detail"]
        finally:
            await engine.dispose()


# ---------------------------------------------------------------------------
# 5. Frontend JS Tier 2 Slash Helpers & Strict CSP Verification
# ---------------------------------------------------------------------------


class TestFrontendSlashTier2Helpers:
    def test_editor_js_tier2_slash_helpers_via_node(self):
        proc = subprocess.run(
            ["node", "--check", str(JS_DIR / "editor.js")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr

        rw_proc = subprocess.run(
            ["node", "--check", str(JS_DIR / "research-workflow.js")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert rw_proc.returncode == 0, rw_proc.stderr

        editor_src = (JS_DIR / "editor.js").read_text(encoding="utf-8")
        commonjs_src = editor_src.replace("export function ", "function ")
        script = f"""
const vm = require('vm');
const sandbox = {{
  window: {{ SemPKM: {{}} }},
  document: {{ body: {{ appendChild: () => {{}} }}, createElement: () => ({{}}) }},
  console,
}};
sandbox.globalThis = sandbox;
vm.runInNewContext({json.dumps(commonjs_src)}, sandbox);

const ed = sandbox.window.SemPKM;
const ids = ed.ALL_SLASH_COMMANDS.map(c => c.id);
if (!ids.includes('ask') || !ids.includes('summarize') || !ids.includes('suggest-links') || !ids.includes('extract')) {{
  throw new Error('Missing Tier 2 slash commands: ' + JSON.stringify(ids));
}}
const filteredAsk = ed.filterSlashCommands('ask', ed.ALL_SLASH_COMMANDS).map(c => c.id);
if (filteredAsk[0] !== 'ask') throw new Error('filterSlashCommands failed for ask');

const askMd = ed.formatAskAnswerInsert('Grounded answer.', [{{iri: 'urn:test:1', label: 'Note 1'}}]);
if (!askMd.includes('[[urn:test:1|Note 1]]')) throw new Error('formatAskAnswerInsert missing wikilink');

const sumMd = ed.buildSummaryCallout({{summary: 'Line one.'}});
if (!sumMd.startsWith('> [!NOTE] Summary')) throw new Error('buildSummaryCallout invalid: ' + sumMd);

const nbLink = ed.formatNeighborWikilink({{iri: 'urn:test:2', title: 'Neighbor Two'}});
if (nbLink !== '[[urn:test:2|Neighbor Two]]') throw new Error('formatNeighborWikilink unexpected: ' + nbLink);

const cmds = ed.buildExtractCommands([
  {{kind: 'task', title: 'Write tests'}},
  {{kind: 'claim', title: 'RRF improves recall'}},
  {{kind: 'link', title: 'Link to X', target_iri: 'urn:test:3'}}
], 'urn:test:src');
if (cmds.length !== 3 || cmds[0].command !== 'object.create' || cmds[1].command !== 'object.create' || cmds[2].command !== 'edge.create') {{
  throw new Error('buildExtractCommands unexpected: ' + JSON.stringify(cmds));
}}
console.log('OK');
"""
        res = subprocess.run(
            ["node", "-e", script],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, f"Node check failed:\n{res.stderr}\n{res.stdout}"
        assert "OK" in res.stdout
