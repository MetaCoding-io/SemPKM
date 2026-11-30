"""Tests for GH #72: skip_seed / include_seed on Mental Model install (API + Admin UI).

Verifies:
- POST /api/models/install defaults to skip_seed=False (materializes seed data).
- POST /api/models/install accepts skip_seed=true and include_seed=false to skip seed data.
- POST /api/models/install rejects conflicting skip_seed=true & include_seed=true.
- POST /admin/models/install passes user_id and skip_seed (default False; True when skip_seed=true or include_seed=false).
- POST /admin/models/marketplace-install passes skip_seed to registry_service.download_and_install().
- Admin templates (models.html and _marketplace.html) render skip_seed checkboxes on all install forms.
"""

import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from jinja2_fragments.fastapi import Jinja2Blocks
from rdflib import URIRef

from app.admin.router import router as admin_router
from app.auth.dependencies import get_current_user, require_role
from app.auth.models import User
from app.dependencies import get_model_service, get_ops_log_service
from app.models.router import router as models_router
from app.services.models import InstallResult, ModelService

PPV_MODEL_DIR = Path(__file__).resolve().parent.parent.parent / "models" / "ppv"


def _make_owner() -> User:
    return User(
        id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
        email="owner@example.com",
        role="owner",
    )


def _mock_triplestore_empty():
    client = AsyncMock()
    client.query = AsyncMock(return_value={"boolean": False, "results": {"bindings": []}})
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
            affected_iris=["urn:sempkm:model:ppv"],
        )
    )
    return es


def _mock_prefix_registry():
    pr = MagicMock()
    pr.register_model_prefixes = MagicMock()
    return pr


def _setup_templates(app: FastAPI) -> None:
    templates_dir = Path(__file__).resolve().parent.parent / "app" / "templates"
    templates = Jinja2Blocks(directory=str(templates_dir))
    from app.template_helpers import asset_url

    templates.env.filters["asset_url"] = asset_url
    templates.env.filters["dict_without"] = (
        lambda d, *keys: {k: v for k, v in d.items() if k not in keys}
    )
    templates.env.filters["urlencode"] = lambda s: s
    templates.env.filters["compact_iri"] = lambda s: s
    templates.env.globals["asset_manifest_available"] = False
    app.state.templates = templates


def _build_api_app(model_service) -> FastAPI:
    app = FastAPI()
    app.include_router(models_router)
    owner = _make_owner()

    async def _owner():
        return owner

    app.dependency_overrides[get_current_user] = _owner
    app.dependency_overrides[require_role("owner")] = _owner
    app.dependency_overrides[get_model_service] = lambda: model_service

    app.state.view_spec_service = MagicMock()
    app.state.view_spec_service.invalidate_cache = MagicMock()
    app.state.validation_service = MagicMock()
    app.state.validation_service.invalidate_cache = MagicMock()
    app.state.shapes_service = MagicMock()
    app.state.shapes_service.clear_cache = MagicMock()
    return app


def _build_admin_app(model_service, registry_service=None) -> FastAPI:
    app = FastAPI()
    _setup_templates(app)
    app.include_router(admin_router)
    owner = _make_owner()

    async def _owner():
        return owner

    app.dependency_overrides[get_current_user] = _owner
    app.dependency_overrides[require_role("owner")] = _owner
    app.dependency_overrides[get_model_service] = lambda: model_service
    ops_log = MagicMock()
    ops_log.log_activity = AsyncMock()
    app.dependency_overrides[get_ops_log_service] = lambda: ops_log

    app.state.view_spec_service = MagicMock()
    app.state.view_spec_service.invalidate_cache = MagicMock()
    app.state.validation_service = MagicMock()
    app.state.validation_service.invalidate_cache = MagicMock()
    app.state.shapes_service = MagicMock()
    app.state.shapes_service.clear_cache = MagicMock()
    if registry_service is not None:
        app.state.registry_service = registry_service
    return app


class TestModelsApiInstallSkipSeed:
    """Tests for POST /api/models/install skip_seed / include_seed handling."""

    @pytest.mark.asyncio
    async def test_api_install_defaults_to_include_seed(self, tmp_path):
        model_dir = tmp_path / "dummy-model"
        model_dir.mkdir()
        mock_service = MagicMock()
        mock_service.install = AsyncMock(
            return_value=InstallResult(success=True, model_id="dummy-model")
        )
        app = _build_api_app(mock_service)

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            resp = await client.post(
                "/api/models/install",
                json={"path": str(model_dir)},
            )

        assert resp.status_code == 201
        mock_service.install.assert_awaited_once()
        assert mock_service.install.call_args.kwargs["skip_seed"] is False
        app.state.shapes_service.clear_cache.assert_called_once()

    @pytest.mark.asyncio
    async def test_api_install_skip_seed_true(self, tmp_path):
        model_dir = tmp_path / "dummy-model"
        model_dir.mkdir()
        mock_service = MagicMock()
        mock_service.install = AsyncMock(
            return_value=InstallResult(success=True, model_id="dummy-model")
        )
        app = _build_api_app(mock_service)

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            resp = await client.post(
                "/api/models/install",
                json={"path": str(model_dir), "skip_seed": True},
            )

        assert resp.status_code == 201
        assert mock_service.install.call_args.kwargs["skip_seed"] is True

    @pytest.mark.asyncio
    async def test_api_install_include_seed_false(self, tmp_path):
        model_dir = tmp_path / "dummy-model"
        model_dir.mkdir()
        mock_service = MagicMock()
        mock_service.install = AsyncMock(
            return_value=InstallResult(success=True, model_id="dummy-model")
        )
        app = _build_api_app(mock_service)

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            resp = await client.post(
                "/api/models/install",
                json={"path": str(model_dir), "include_seed": False},
            )

        assert resp.status_code == 201
        assert mock_service.install.call_args.kwargs["skip_seed"] is True

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "skip_seed,include_seed",
        [(True, True), (False, False)],
    )
    async def test_api_install_rejects_conflicting_flags(
        self, tmp_path, skip_seed, include_seed
    ):
        model_dir = tmp_path / "dummy-model"
        model_dir.mkdir()
        mock_service = MagicMock()
        mock_service.install = AsyncMock()
        app = _build_api_app(mock_service)

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            resp = await client.post(
                "/api/models/install",
                json={
                    "path": str(model_dir),
                    "skip_seed": skip_seed,
                    "include_seed": include_seed,
                },
            )

        assert resp.status_code == 400
        mock_service.install.assert_not_called()

    @pytest.mark.asyncio
    async def test_api_install_explicit_non_conflicting_pairs(self, tmp_path):
        model_dir = tmp_path / "dummy-model"
        model_dir.mkdir()
        mock_service = MagicMock()
        mock_service.install = AsyncMock(
            return_value=InstallResult(success=True, model_id="dummy-model")
        )
        app = _build_api_app(mock_service)

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            r_include = await client.post(
                "/api/models/install",
                json={"path": str(model_dir), "skip_seed": False, "include_seed": True},
            )
            r_skip = await client.post(
                "/api/models/install",
                json={"path": str(model_dir), "skip_seed": True, "include_seed": False},
            )

        assert r_include.status_code == 201
        assert r_skip.status_code == 201
        assert mock_service.install.call_args_list[0].kwargs["skip_seed"] is False
        assert mock_service.install.call_args_list[1].kwargs["skip_seed"] is True

    @pytest.mark.asyncio
    async def test_api_install_with_real_model_service_skip_vs_default(self):
        # Default install materializes PPV seed data via EventStore.commit
        es_default = _mock_event_store()
        svc_default = ModelService(
            _mock_triplestore_empty(), es_default, _mock_prefix_registry()
        )
        app_default = _build_api_app(svc_default)
        async with AsyncClient(
            transport=ASGITransport(app=app_default), base_url="http://test"
        ) as client:
            r1 = await client.post(
                "/api/models/install",
                json={"path": str(PPV_MODEL_DIR)},
            )
        assert r1.status_code == 201
        es_default.commit.assert_called_once()

        # skip_seed=True skips seed materialization
        es_skip = _mock_event_store()
        svc_skip = ModelService(
            _mock_triplestore_empty(), es_skip, _mock_prefix_registry()
        )
        app_skip = _build_api_app(svc_skip)
        async with AsyncClient(
            transport=ASGITransport(app=app_skip), base_url="http://test"
        ) as client:
            r2 = await client.post(
                "/api/models/install",
                json={"path": str(PPV_MODEL_DIR), "skip_seed": True},
            )
        assert r2.status_code == 201
        es_skip.commit.assert_not_called()


class TestAdminModelsInstallSkipSeed:
    """Tests for Admin UI /admin/models/install and marketplace-install skip_seed."""

    @pytest.mark.asyncio
    async def test_admin_install_default_includes_seed_and_passes_user_id(self):
        mock_service = MagicMock()
        mock_service.install = AsyncMock(
            return_value=InstallResult(success=True, model_id="ppv")
        )
        mock_service.list_models = AsyncMock(return_value=[])
        app = _build_admin_app(mock_service)

        with patch("app.admin.router.scan_available_models", return_value=[]):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                resp = await client.post(
                    "/admin/models/install",
                    data={"path": "/app/models/ppv"},
                )

        assert resp.status_code == 200
        mock_service.install.assert_awaited_once_with(
            Path("/app/models/ppv"),
            user_id=_make_owner().id,
            skip_seed=False,
        )
        assert "Seed data skipped" not in resp.text

    @pytest.mark.asyncio
    async def test_admin_install_skip_seed_checkbox_checked(self):
        mock_service = MagicMock()
        mock_service.install = AsyncMock(
            return_value=InstallResult(success=True, model_id="ppv")
        )
        mock_service.list_models = AsyncMock(return_value=[])
        app = _build_admin_app(mock_service)

        with patch("app.admin.router.scan_available_models", return_value=[]):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                resp = await client.post(
                    "/admin/models/install",
                    data={"path": "/app/models/ppv", "skip_seed": "true"},
                )

        assert resp.status_code == 200
        mock_service.install.assert_awaited_once_with(
            Path("/app/models/ppv"),
            user_id=_make_owner().id,
            skip_seed=True,
        )
        assert "Seed data skipped" in resp.text

    @pytest.mark.asyncio
    async def test_admin_install_include_seed_false(self):
        mock_service = MagicMock()
        mock_service.install = AsyncMock(
            return_value=InstallResult(success=True, model_id="ppv")
        )
        mock_service.list_models = AsyncMock(return_value=[])
        app = _build_admin_app(mock_service)

        with patch("app.admin.router.scan_available_models", return_value=[]):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                resp = await client.post(
                    "/admin/models/install",
                    data={"path": "/app/models/ppv", "include_seed": "false"},
                )

        assert resp.status_code == 200
        assert mock_service.install.call_args.kwargs["skip_seed"] is True

    @pytest.mark.asyncio
    async def test_admin_marketplace_install_forwards_skip_seed(self):
        mock_service = MagicMock()
        mock_service.list_models = AsyncMock(return_value=[])
        mock_registry = MagicMock()
        mock_registry.enabled = True
        mock_registry.download_and_install = AsyncMock(
            return_value=InstallResult(success=True, model_id="crm")
        )
        app = _build_admin_app(mock_service, registry_service=mock_registry)

        with patch("app.admin.router.scan_available_models", return_value=[]):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                resp_default = await client.post(
                    "/admin/models/marketplace-install",
                    data={"model_id": "crm"},
                )
                resp_skip = await client.post(
                    "/admin/models/marketplace-install",
                    data={"model_id": "crm", "skip_seed": "true"},
                )

        assert resp_default.status_code == 200
        assert resp_skip.status_code == 200
        assert mock_registry.download_and_install.call_args_list[0].kwargs["skip_seed"] is False
        assert mock_registry.download_and_install.call_args_list[1].kwargs["skip_seed"] is True
        assert "Seed data skipped" in resp_skip.text

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "skip_seed,include_seed",
        [("true", "true"), ("false", "false")],
    )
    async def test_admin_install_rejects_conflicting_flags(
        self, skip_seed, include_seed
    ):
        mock_service = MagicMock()
        mock_service.install = AsyncMock()
        mock_service.list_models = AsyncMock(return_value=[])
        app = _build_admin_app(mock_service)

        with patch("app.admin.router.scan_available_models", return_value=[]):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                resp = await client.post(
                    "/admin/models/install",
                    data={
                        "path": "/app/models/ppv",
                        "skip_seed": skip_seed,
                        "include_seed": include_seed,
                    },
                )

        assert resp.status_code == 400
        mock_service.install.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "skip_seed,include_seed",
        [("true", "true"), ("false", "false")],
    )
    async def test_admin_marketplace_install_rejects_conflicting_flags(
        self, skip_seed, include_seed
    ):
        mock_service = MagicMock()
        mock_service.list_models = AsyncMock(return_value=[])
        mock_registry = MagicMock()
        mock_registry.enabled = True
        mock_registry.download_and_install = AsyncMock()
        app = _build_admin_app(mock_service, registry_service=mock_registry)

        with patch("app.admin.router.scan_available_models", return_value=[]):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                resp = await client.post(
                    "/admin/models/marketplace-install",
                    data={
                        "model_id": "crm",
                        "skip_seed": skip_seed,
                        "include_seed": include_seed,
                    },
                )

        assert resp.status_code == 400
        mock_registry.download_and_install.assert_not_called()

    @pytest.mark.asyncio
    async def test_admin_install_empty_string_form_defaults_to_include_seed(self):
        mock_service = MagicMock()
        mock_service.install = AsyncMock(
            return_value=InstallResult(success=True, model_id="ppv")
        )
        mock_service.list_models = AsyncMock(return_value=[])
        app = _build_admin_app(mock_service)

        with patch("app.admin.router.scan_available_models", return_value=[]):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                resp = await client.post(
                    "/admin/models/install",
                    data={"path": "/app/models/ppv", "skip_seed": "", "include_seed": ""},
                )

        assert resp.status_code == 200
        assert mock_service.install.call_args.kwargs["skip_seed"] is False

    @pytest.mark.asyncio
    async def test_admin_marketplace_install_audits_skip_seed(self):
        mock_service = MagicMock()
        mock_service.list_models = AsyncMock(return_value=[])
        mock_registry = MagicMock()
        mock_registry.enabled = True
        mock_registry.download_and_install = AsyncMock(
            return_value=InstallResult(success=True, model_id="crm")
        )
        app = _build_admin_app(mock_service, registry_service=mock_registry)

        with (
            patch("app.admin.router.scan_available_models", return_value=[]),
            patch("app.admin.router._security_audit", new_callable=AsyncMock) as mock_audit,
        ):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                r_default = await client.post(
                    "/admin/models/marketplace-install",
                    data={"model_id": "crm"},
                )
                r_skip = await client.post(
                    "/admin/models/marketplace-install",
                    data={"model_id": "crm", "skip_seed": "true"},
                )

        assert r_default.status_code == 200
        assert r_skip.status_code == 200
        assert mock_audit.await_count == 2
        assert mock_audit.call_args_list[0].kwargs["detail"]["skip_seed"] is False
        assert mock_audit.call_args_list[1].kwargs["detail"]["skip_seed"] is True

    def test_admin_templates_include_skip_seed_checkbox(self):
        templates_dir = Path(__file__).resolve().parent.parent / "app" / "templates"
        models_html = (templates_dir / "admin" / "models.html").read_text(encoding="utf-8")
        marketplace_html = (templates_dir / "admin" / "_marketplace.html").read_text(
            encoding="utf-8"
        )

        # Available-models card form + install-from-path form both expose skip_seed checkbox
        assert models_html.count('name="skip_seed" value="true"') == 2
        assert 'id="install-path-skip-seed"' in models_html
        # Marketplace card install form exposes skip_seed checkbox
        assert marketplace_html.count('name="skip_seed" value="true"') == 1
