"""Tests for GH #69: deferred Basic PKM starter seed data installation.

Verifies:
- ModelService.install(..., skip_seed=True) installs schema/shapes/views/rules
  without materializing seed triples into urn:sempkm:current.
- ensure_starter_model(..., skip_seed=True) defers seed materialization on
  fresh unconfigured startup.
- ModelService.install_seed() and ensure_starter_seed() materialize seed data
  after setup completes and are idempotent (never double-seed).
- POST /api/auth/setup materializes starter seed data by default
  (include_seed=True) and skips it when include_seed=False.
- Full two-step setup (configure-instance + setup) sets BASE_NAMESPACE before
  deferred seed runs and causes newly created objects to use the configured
  namespace.
"""

import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from rdflib import Dataset, URIRef
from rdflib.namespace import RDF

from app.api.setup_routes import setup_router
from app.auth.router import router as auth_router
from app.commands.handlers.object_create import handle_object_create
from app.commands.schemas import ObjectCreateParams
from app.config import settings
from app.rdf.namespaces import CURRENT_GRAPH
from app.services.models import (
    ModelService,
    ensure_starter_model,
    ensure_starter_seed,
)

BASIC_PKM_DIR = Path(__file__).resolve().parent.parent.parent / "models" / "basic-pkm"


def _mock_triplestore(*, model_installed: bool = False, seed_exists: bool = False):
    client = AsyncMock()

    async def _query(sparql: str):
        if "VALUES ?s" in sparql:
            return {"boolean": seed_exists}
        if "ASK" in sparql:
            return {"boolean": model_installed}
        if "SELECT ?model" in sparql:
            if model_installed:
                return {
                    "results": {
                        "bindings": [
                            {
                                "model": {"value": "urn:sempkm:model:basic-pkm"},
                                "modelId": {"value": "basic-pkm"},
                                "version": {"value": "2.2.0"},
                                "name": {"value": "Basic PKM"},
                                "description": {"value": "PKM"},
                                "namespace": {"value": "urn:sempkm:model:basic-pkm:"},
                                "installedAt": {"value": "2026-11-30T00:00:00Z"},
                            }
                        ]
                    }
                }
            return {"results": {"bindings": []}}
        return {"results": {"bindings": []}}

    client.query = AsyncMock(side_effect=_query)
    client.construct = AsyncMock(return_value="")
    client.update = AsyncMock(return_value=None)
    client.begin_transaction = AsyncMock(return_value="http://triplestore/txn/1")
    client.transaction_update = AsyncMock(return_value=None)
    client.commit_transaction = AsyncMock(return_value=None)
    client.rollback_transaction = AsyncMock(return_value=None)
    return client


def _mock_event_store():
    es = AsyncMock()
    es.commit = AsyncMock(
        return_value=MagicMock(
            event_iri=URIRef("urn:sempkm:event:test-1"),
            timestamp="2026-11-30T00:00:00+00:00",
            affected_iris=["urn:sempkm:model:basic-pkm"],
        )
    )
    return es


def _mock_prefix_registry():
    pr = MagicMock()
    pr.register_model_prefixes = MagicMock()
    return pr


class TestDeferredStarterSeed:
    """Unit tests for skip_seed and deferred seed materialization."""

    @pytest.mark.asyncio
    async def test_install_skip_seed_installs_schema_without_seed_triples(self):
        client = _mock_triplestore(model_installed=False)
        event_store = _mock_event_store()
        service = ModelService(client, event_store, _mock_prefix_registry())

        result = await service.install(BASIC_PKM_DIR, skip_seed=True)

        assert result.success, f"Install failed: {result.errors}"
        assert result.model_id == "basic-pkm"
        # Model artifact transaction committed, but EventStore.commit NOT called for seed
        client.commit_transaction.assert_called_once()
        event_store.commit.assert_not_called()

    @pytest.mark.asyncio
    async def test_install_default_materializes_seed_triples(self):
        client = _mock_triplestore(model_installed=False)
        event_store = _mock_event_store()
        service = ModelService(client, event_store, _mock_prefix_registry())

        result = await service.install(BASIC_PKM_DIR)

        assert result.success, f"Install failed: {result.errors}"
        event_store.commit.assert_called_once()
        ops = event_store.commit.call_args[0][0]
        assert len(ops) == 1
        assert ops[0].operation_type == "model.install"
        assert len(ops[0].materialize_inserts) > 200

    @pytest.mark.asyncio
    async def test_ensure_starter_model_defers_seed_when_skip_seed_true(self):
        client = _mock_triplestore(model_installed=False)
        event_store = _mock_event_store()
        service = ModelService(client, event_store, _mock_prefix_registry())

        await ensure_starter_model(service, BASIC_PKM_DIR, skip_seed=True)

        client.commit_transaction.assert_called_once()
        event_store.commit.assert_not_called()

    @pytest.mark.asyncio
    async def test_install_seed_materializes_when_model_installed_and_unseeded(self):
        client = _mock_triplestore(model_installed=True, seed_exists=False)
        event_store = _mock_event_store()
        service = ModelService(client, event_store, _mock_prefix_registry())
        owner_id = uuid.uuid4()

        result = await service.install_seed(
            "basic-pkm", model_dir=BASIC_PKM_DIR, user_id=owner_id
        )

        assert result.success, f"install_seed failed: {result.errors}"
        event_store.commit.assert_called_once()
        ops = event_store.commit.call_args[0][0]
        assert ops[0].operation_type == "model.install"
        assert len(ops[0].materialize_inserts) > 200
        assert (
            event_store.commit.call_args.kwargs["performed_by"]
            == URIRef(f"urn:sempkm:user:{owner_id}")
        )

    @pytest.mark.asyncio
    async def test_install_seed_is_idempotent_when_seed_already_present(self):
        client = _mock_triplestore(model_installed=True, seed_exists=True)
        event_store = _mock_event_store()
        service = ModelService(client, event_store, _mock_prefix_registry())

        result = await service.install_seed("basic-pkm", model_dir=BASIC_PKM_DIR)

        assert result.success
        event_store.commit.assert_not_called()

    @pytest.mark.asyncio
    async def test_ensure_starter_seed_installs_full_model_if_missing(self):
        client = _mock_triplestore(model_installed=False)
        event_store = _mock_event_store()
        service = ModelService(client, event_store, _mock_prefix_registry())

        result = await ensure_starter_seed(service, BASIC_PKM_DIR)

        assert result is not None
        assert result.success
        client.commit_transaction.assert_called_once()
        event_store.commit.assert_called_once()


class TestSetupCompletionSeedingFlow:
    """Integration tests for configure-instance -> POST /api/auth/setup."""

    @pytest_asyncio.fixture
    async def setup_app(self, tmp_path, monkeypatch):
        monkeypatch.setattr(settings, "base_namespace", "https://example.org/data/")
        monkeypatch.setattr(settings, "app_base_url", "")
        monkeypatch.delenv("BASE_NAMESPACE", raising=False)
        monkeypatch.delenv("APP_BASE_URL", raising=False)

        config_path = tmp_path / ".instance-config.json"
        monkeypatch.setattr("app.instance_config.DEFAULT_CONFIG_PATH", config_path)
        token_path = tmp_path / ".setup-token"
        token_path.write_text("test-setup-token", encoding="utf-8")
        monkeypatch.setattr(settings, "setup_token_path", str(token_path))

        # Real rdflib Dataset with ONLY the startup sentinel (no seed triples yet)
        ds = Dataset()
        g = ds.graph(URIRef(CURRENT_GRAPH))
        g.add((URIRef(CURRENT_GRAPH), RDF.type, URIRef("urn:sempkm:StateGraph")))

        triplestore_client = MagicMock()

        async def _query(sparql: str):
            if "VALUES ?s" in sparql:
                res = ds.query(sparql)
                return {"boolean": bool(res.askAnswer)}
            if "ASK" in sparql and "urn:sempkm:StateGraph" in sparql:
                res = ds.query(sparql)
                return {"boolean": bool(res.askAnswer)}
            if "ASK" in sparql and "urn:sempkm:models" in sparql:
                return {"boolean": True}
            if "SELECT ?model" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {
                                "model": {"value": "urn:sempkm:model:basic-pkm"},
                                "modelId": {"value": "basic-pkm"},
                                "version": {"value": "2.2.0"},
                                "name": {"value": "Basic PKM"},
                                "description": {"value": "PKM"},
                                "namespace": {"value": "urn:sempkm:model:basic-pkm:"},
                                "installedAt": {"value": "2026-11-30T00:00:00Z"},
                            }
                        ]
                    }
                }
            return {"results": {"bindings": []}}

        triplestore_client.query = AsyncMock(side_effect=_query)
        event_store = _mock_event_store()

        async def _commit_into_dataset(ops, performed_by=None, **_kwargs):
            for op in ops:
                for s, p, o in op.materialize_inserts:
                    g.add((s, p, o))
            return MagicMock(
                event_iri=URIRef("urn:sempkm:event:seed-1"),
                timestamp="2026-11-30T00:00:00+00:00",
                affected_iris=["urn:sempkm:model:basic-pkm"],
            )

        event_store.commit = AsyncMock(side_effect=_commit_into_dataset)

        model_service = ModelService(
            triplestore_client, event_store, _mock_prefix_registry()
        )

        owner_user = MagicMock()
        owner_user.id = uuid.uuid4()
        owner_user.email = "owner@example.com"
        owner_user.role = "owner"

        auth_service = AsyncMock()
        auth_service.create_owner = AsyncMock(return_value=owner_user)
        auth_service.create_session = AsyncMock(
            return_value=MagicMock(token="session-tok-123")
        )

        app = FastAPI()
        app.include_router(setup_router)
        app.include_router(auth_router)
        app.state.triplestore_client = triplestore_client
        app.state.model_service = model_service
        app.state.starter_model_path = BASIC_PKM_DIR
        app.state.auth_service = auth_service
        app.state.setup_mode = True
        app.state.setup_token = "test-setup-token"

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac, g, event_store

    @pytest.mark.asyncio
    async def test_setup_wizard_configures_namespace_then_seeds_basic_pkm(
        self, setup_app
    ):
        ac, g, event_store = setup_app

        # Before setup: only sentinel triple exists in CURRENT_GRAPH
        assert len(g) == 1

        # Step 1: configure custom domain
        cfg_resp = await ac.post(
            "/api/setup/configure-instance",
            json={"mode": "domain", "domain": "notes.example.org"},
        )
        assert cfg_resp.status_code == 200
        assert cfg_resp.json()["base_namespace"] == "https://notes.example.org/data/"
        assert settings.base_namespace == "https://notes.example.org/data/"

        # Step 2: claim instance (include_seed defaults to True)
        setup_resp = await ac.post(
            "/api/auth/setup",
            json={"token": "test-setup-token", "email": "owner@example.com"},
        )
        assert setup_resp.status_code == 200

        # Deferred seed data is now materialized into CURRENT_GRAPH
        event_store.commit.assert_called_once()
        assert (
            URIRef("urn:sempkm:model:basic-pkm:seed-project-sempkm"),
            RDF.type,
            URIRef("urn:sempkm:model:basic-pkm:Project"),
        ) in g

        # Subsequent object creation uses the configured BASE_NAMESPACE
        op = await handle_object_create(
            ObjectCreateParams(
                type="urn:sempkm:model:basic-pkm:Note",
                properties={"http://purl.org/dc/terms/title": "First Note"},
            ),
            settings.base_namespace,
        )
        assert op.affected_iris[0].startswith("https://notes.example.org/data/Note/")

    @pytest.mark.asyncio
    async def test_setup_with_include_seed_false_leaves_graph_clean(self, setup_app):
        ac, g, event_store = setup_app

        cfg_resp = await ac.post(
            "/api/setup/configure-instance",
            json={"mode": "local"},
        )
        assert cfg_resp.status_code == 200

        setup_resp = await ac.post(
            "/api/auth/setup",
            json={
                "token": "test-setup-token",
                "email": "owner@example.com",
                "include_seed": False,
            },
        )
        assert setup_resp.status_code == 200
        event_store.commit.assert_not_called()
        # Only the sentinel triple remains in CURRENT_GRAPH
        assert len(g) == 1
