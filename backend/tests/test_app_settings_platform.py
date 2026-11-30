"""Tests for GH #21: Platform-rendered app settings UI (from AppSettingDef)
and ``settings-changed`` lifecycle/webhook hooks across platform + ``sempkm_app_sdk``.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.templating import Jinja2Templates
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.apps.admin_router import app_admin_router
from app.apps.manifest import AppManifestSchema, AppSettingDef
from app.apps.proxy import AppNotReachableError, AppProxy
from app.apps.registry import AppRegistry
from app.apps.router import app_proxy_router
from app.apps.settings_service import (
    coerce_and_validate_settings,
    notify_settings_changed,
    redact_sensitive_settings,
    resolve_app_settings,
)
from app.auth.dependencies import get_current_user, require_role
from app.auth.models import ApiToken, User
from app.auth.service import AuthService
from app.db.base import Base
from app.db.session import get_db_session
from sempkm_app_sdk import App, AppContext


def _sample_manifest(with_settings: bool = True) -> AppManifestSchema:
    settings_list = (
        [
            AppSettingDef(
                key="feed_title",
                label="Feed Title",
                description="Display header",
                inputType="text",
                default="My Feeds",
            ),
            AppSettingDef(
                key="api_secret",
                label="API Secret",
                description="Secret token",
                inputType="password",
                default="",
            ),
            AppSettingDef(
                key="auto_sync",
                label="Auto Sync",
                description="Enable background sync",
                inputType="toggle",
                default="true",
            ),
            AppSettingDef(
                key="sync_mode",
                label="Sync Mode",
                description="Pull vs bidirectional",
                inputType="select",
                options=["pull-only", "bidirectional"],
                default="pull-only",
            ),
            AppSettingDef(
                key="poll_limit",
                label="Poll Limit",
                description="Max items per run",
                inputType="number",
                default="25",
            ),
        ]
        if with_settings
        else []
    )
    return AppManifestSchema(
        appId="demo-settings-app",
        version="1.0.0",
        name="Demo Settings App",
        description="Tests platform settings rendering",
        permissions={"settings": with_settings},
        backend={"entrypoint": "app:app"},
        settings=settings_list,
    )


def _in_memory_triplestore(initial: dict[str, str] | None = None):
    stored: dict[str, str] = dict(initial or {})
    ts = AsyncMock()

    async def fake_query(sparql: str) -> dict:
        if "STRSTARTS(STR(?subj)" in sparql:
            return {
                "results": {
                    "bindings": [
                        {
                            "subj": {"type": "uri", "value": f"urn:sempkm:state:settings:{k}"},
                            "value": {"type": "literal", "value": v},
                        }
                        for k, v in stored.items()
                    ]
                }
            }
        return {"results": {"bindings": []}}

    async def fake_update(sparql: str) -> None:
        if "DELETE WHERE" in sparql:
            for k in list(stored):
                if f"urn:sempkm:state:settings:{k}>" in sparql:
                    stored.pop(k, None)
            return
        # Extract key and literal value from INSERT { ... <urn:sempkm:state:settings:KEY> <urn:sempkm:state:value> "VAL" ... }
        import re

        m_key = re.search(r"<urn:sempkm:state:settings:([^>]+)>", sparql)
        m_val = re.search(
            r'<urn:sempkm:state:value>\s+"((?:\\.|[^"\\])*)"', sparql
        )
        if m_key and m_val:
            raw_val = (
                m_val.group(1)
                .replace('\\"', '"')
                .replace("\\n", "\n")
                .replace("\\r", "\r")
                .replace("\\t", "\t")
                .replace("\\\\", "\\")
            )
            stored[m_key.group(1)] = raw_val

    ts.query = AsyncMock(side_effect=fake_query)
    ts.update = AsyncMock(side_effect=fake_update)
    ts._stored = stored
    return ts


# ═══════════════════════════════════════════════════════════════════════════
# 1. SDK @app.on_settings_changed + AppProxy.invoke_lifecycle
# ═══════════════════════════════════════════════════════════════════════════


class TestSDKSettingsChangedLifecycle:
    async def test_sdk_on_settings_changed_supports_one_and_two_arg_handlers(self):
        received_one: list[str] = []
        sdk_one = App("one-arg-app")

        @sdk_one.on_settings_changed
        async def handle_one(ctx: AppContext):
            received_one.append(ctx.app_id)

        ctx_one = AppContext(
            app_id="one-arg-app",
            app_dir=Path("/tmp/one"),
            platform_url="http://localhost:8000",
            app_token="secret-tok-1",
        )
        asgi_one = sdk_one.build_asgi_app(ctx_one)
        async with AsyncClient(
            transport=ASGITransport(app=asgi_one), base_url="http://test"
        ) as client:
            # Missing token rejected with 403
            r_unauth = await client.post("/_lifecycle/settings-changed", json={})
            assert r_unauth.status_code == 403

            r_ok = await client.post(
                "/_lifecycle/settings-changed",
                headers={"X-SemPKM-App-Token": "secret-tok-1"},
                json={"changed": {"poll_limit": "100"}},
            )
            assert r_ok.status_code == 200
            assert r_ok.json() == {"status": "ok", "hook": "settings-changed"}
            assert received_one == ["one-arg-app"]

        # Two-argument handler receives changed dict
        received_two: list[tuple[str, dict]] = []
        sdk_two = App("two-arg-app")

        @sdk_two.on_settings_changed
        def handle_two(ctx: AppContext, changed: dict):
            received_two.append((ctx.app_id, changed))

        ctx_two = AppContext(
            app_id="two-arg-app",
            app_dir=Path("/tmp/two"),
            platform_url="http://localhost:8000",
            app_token="secret-tok-2",
        )
        asgi_two = sdk_two.build_asgi_app(ctx_two)
        async with AsyncClient(
            transport=ASGITransport(app=asgi_two), base_url="http://test"
        ) as client:
            r_ok2 = await client.post(
                "/_lifecycle/settings-changed",
                headers={"X-SemPKM-App-Token": "secret-tok-2"},
                json={"changed": {"sync_mode": "bidirectional"}, "settings": {"sync_mode": "bidirectional"}},
            )
            assert r_ok2.status_code == 200
            assert received_two == [("two-arg-app", {"sync_mode": "bidirectional"})]

    async def test_app_proxy_invoke_lifecycle_missing_socket_raises(self):
        manager = MagicMock()
        proxy = AppProxy(manager)
        with pytest.raises(AppNotReachableError):
            await proxy.invoke_lifecycle("nonexistent-app-xyz", "settings-changed", {})


# ═══════════════════════════════════════════════════════════════════════════
# 2. settings_service unit tests
# ═══════════════════════════════════════════════════════════════════════════


class TestSettingsServiceCoercionAndHooks:
    def test_coerce_and_validate_all_five_input_types(self):
        manifest = _sample_manifest()
        coerced = coerce_and_validate_settings(
            manifest.settings,
            {
                "feed_title": "Updated Feeds",
                "api_secret": "s3cr3t",
                # auto_sync omitted -> unchecked checkbox -> "false"
                "sync_mode": "bidirectional",
                "poll_limit": "42",
            },
            partial=False,
        )
        assert coerced == {
            "feed_title": "Updated Feeds",
            "api_secret": "s3cr3t",
            "auto_sync": "false",
            "sync_mode": "bidirectional",
            "poll_limit": "42",
        }

    def test_validation_rejects_invalid_select_number_and_unknown_key(self):
        manifest = _sample_manifest()
        with pytest.raises(ValueError, match="Invalid option"):
            coerce_and_validate_settings(
                manifest.settings, {"sync_mode": "invalid-choice"}, partial=True
            )
        with pytest.raises(ValueError, match="Invalid numeric"):
            coerce_and_validate_settings(
                manifest.settings, {"poll_limit": "not-a-number"}, partial=True
            )
        with pytest.raises(ValueError, match="Unknown setting"):
            coerce_and_validate_settings(
                manifest.settings, {"nonexistent_key": "x"}, partial=True
            )

    def test_redact_sensitive_settings_masks_password_only(self):
        manifest = _sample_manifest()
        redacted = redact_sensitive_settings(
            manifest.settings,
            {"feed_title": "News", "api_secret": "top-secret", "poll_limit": "50"},
        )
        assert redacted == {"feed_title": "News", "api_secret": "***", "poll_limit": "50"}

    async def test_notify_settings_changed_invokes_lifecycle_and_webhook(self):
        manifest = _sample_manifest()
        app_manager = AsyncMock()
        app_manager.get_status = AsyncMock(return_value={"status": "running"})
        app_proxy = AsyncMock()
        app_proxy.invoke_lifecycle = AsyncMock(return_value=(200, '{"status":"ok"}'))
        webhook_service = AsyncMock()
        webhook_service.dispatch = AsyncMock()

        res = await notify_settings_changed(
            "demo-settings-app",
            manifest.settings,
            {"poll_limit": "100", "api_secret": "pw123"},
            {"feed_title": "My Feeds", "api_secret": "pw123", "poll_limit": "100"},
            app_manager=app_manager,
            app_proxy=app_proxy,
            webhook_service=webhook_service,
        )
        assert res == {"hook_invoked": True, "hook_status": 200}
        app_proxy.invoke_lifecycle.assert_awaited_once_with(
            "demo-settings-app",
            "settings-changed",
            {
                "changed": {"poll_limit": "100", "api_secret": "pw123"},
                "settings": {"feed_title": "My Feeds", "api_secret": "pw123", "poll_limit": "100"},
            },
        )
        webhook_service.dispatch.assert_awaited_once()
        wh_event, wh_payload = webhook_service.dispatch.call_args.args
        assert wh_event == "app.settings.changed"
        assert wh_payload["settings"]["api_secret"] == "***"
        assert wh_payload["changed_keys"] == ["api_secret", "poll_limit"]


# ═══════════════════════════════════════════════════════════════════════════
# 3. Admin UI & API endpoint integration tests
# ═══════════════════════════════════════════════════════════════════════════


@pytest.fixture
async def db_engine():
    engine = create_async_engine("sqlite+aiosqlite://", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def db_session_factory(db_engine):
    return async_sessionmaker(db_engine, expire_on_commit=False)


@pytest.fixture
async def db_session(db_session_factory):
    async with db_session_factory() as session:
        yield session


@pytest.fixture
async def owner_user(db_session: AsyncSession) -> User:
    user = User(id=uuid.uuid4(), email="apps-owner@example.com", role="owner")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest.fixture
async def member_user(db_session: AsyncSession) -> User:
    user = User(id=uuid.uuid4(), email="apps-member@example.com", role="member")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest.fixture
async def owner_api_token(db_session: AsyncSession, owner_user: User) -> str:
    plaintext = secrets.token_hex(32)
    token_hash = hashlib.sha256(plaintext.encode()).hexdigest()
    db_session.add(ApiToken(user_id=owner_user.id, name="apps-tok", token_hash=token_hash))
    await db_session.commit()
    return plaintext


@pytest.fixture
def apps_platform_app(db_session_factory, db_session, owner_user):
    app = FastAPI()
    templates_dir = Path(__file__).resolve().parents[1] / "app" / "templates"
    templates = Jinja2Templates(directory=str(templates_dir))
    templates.env.filters["asset_url"] = lambda name: f"/static/{name}"
    templates.env.globals["csp_nonce"] = lambda: "test-nonce"

    registry = AppRegistry()
    registry.register("demo-settings-app", _sample_manifest(with_settings=True))
    registry.register("no-settings-app", AppManifestSchema(
        appId="no-settings-app",
        version="1.0.0",
        name="No Settings App",
        backend={"entrypoint": "app:app"},
        settings=[],
    ))

    manager = MagicMock()
    manager.registry = registry
    manager.get_status = AsyncMock(return_value={"app_id": "demo-settings-app", "status": "running", "pid": 123})
    manager.get_token = MagicMock(return_value="active-app-token")

    proxy = MagicMock()
    proxy.invoke_lifecycle = AsyncMock(return_value=(200, '{"status":"ok"}'))

    webhook_service = AsyncMock()
    webhook_service.dispatch = AsyncMock()

    app.state.templates = templates
    app.state.app_manager = manager
    app.state.app_proxy = proxy
    app.state.webhook_service = webhook_service
    app.state.triplestore_client = _in_memory_triplestore()
    app.state.auth_service = AuthService(db_session_factory)
    app.state.async_session_factory = db_session_factory

    app.include_router(app_admin_router)
    app.include_router(app_proxy_router)

    async def override_db():
        yield db_session

    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_current_user] = lambda: owner_user
    # Note: require_role("owner") returns a dependency function per call; tests using
    # owner_api_token or patched get_current_user exercise real role checks.
    return app


class TestPlatformAppSettingsRoutes:
    async def test_admin_get_renders_all_five_setting_input_types_without_inline_handlers(
        self, apps_platform_app, owner_user
    ):
        with patch("app.auth.dependencies.get_current_user", return_value=owner_user):
            async with AsyncClient(
                transport=ASGITransport(app=apps_platform_app), base_url="http://test"
            ) as client:
                # Overriding get_current_user via FastAPI dependency_overrides works for
                # dependencies referencing get_current_user directly
                resp = await client.get("/admin/apps/demo-settings-app/settings")
                assert resp.status_code == 200
                html = resp.text
                assert 'name="feed_title"' in html
                assert 'type="text"' in html
                assert 'name="api_secret"' in html
                assert 'type="password"' in html
                assert 'name="auto_sync"' in html
                assert 'type="checkbox"' in html
                assert 'name="sync_mode"' in html
                assert '<option value="bidirectional"' in html
                assert 'name="poll_limit"' in html
                assert 'type="number"' in html
                # Strict CSP: no inline event attributes
                assert "onclick=" not in html
                assert "onchange=" not in html
                assert "hx-on:" not in html

                # App with no declared settings shows friendly empty state
                resp_empty = await client.get("/admin/apps/no-settings-app/settings")
                assert resp_empty.status_code == 200
                assert "does not declare any configurable settings" in resp_empty.text

    async def test_admin_post_saves_settings_triggers_hooks_and_reset_restores_defaults(
        self, apps_platform_app
    ):
        async with AsyncClient(
            transport=ASGITransport(app=apps_platform_app), base_url="http://test"
        ) as client:
            # Submit form via htmx (omitting auto_sync checkbox -> becomes "false")
            resp = await client.post(
                "/admin/apps/demo-settings-app/settings",
                headers={"HX-Request": "true"},
                data={
                    "feed_title": "Custom Feed",
                    "api_secret": "my-secret",
                    "sync_mode": "bidirectional",
                    "poll_limit": "99",
                },
            )
            assert resp.status_code == 200
            assert "Settings saved." in resp.text
            assert apps_platform_app.state.triplestore_client._stored == {
                "feed_title": "Custom Feed",
                "api_secret": "my-secret",
                "auto_sync": "false",
                "sync_mode": "bidirectional",
                "poll_limit": "99",
            }
            apps_platform_app.state.app_proxy.invoke_lifecycle.assert_awaited_once()
            hook_args = apps_platform_app.state.app_proxy.invoke_lifecycle.call_args.args
            assert hook_args[0] == "demo-settings-app"
            assert hook_args[1] == "settings-changed"
            assert hook_args[2]["changed"]["poll_limit"] == "99"
            assert hook_args[2]["changed"]["auto_sync"] == "false"
            apps_platform_app.state.webhook_service.dispatch.assert_awaited_once()

            # Invalid select value returns 400
            bad_resp = await client.post(
                "/admin/apps/demo-settings-app/settings",
                headers={"HX-Request": "true"},
                data={"sync_mode": "bogus", "poll_limit": "10"},
            )
            assert bad_resp.status_code == 400
            assert "Invalid option" in bad_resp.text

            # Reset restores defaults and invokes settings-changed hook again
            apps_platform_app.state.app_proxy.invoke_lifecycle.reset_mock()
            reset_resp = await client.post(
                "/admin/apps/demo-settings-app/settings/reset",
                headers={"HX-Request": "true"},
            )
            assert reset_resp.status_code == 200
            assert apps_platform_app.state.triplestore_client._stored == {}
            apps_platform_app.state.app_proxy.invoke_lifecycle.assert_awaited_once()

    async def test_api_app_settings_get_and_put_with_bearer_auth(
        self, apps_platform_app, owner_api_token, db_session, member_user
    ):
        plaintext_member = secrets.token_hex(32)
        db_session.add(
            ApiToken(
                user_id=member_user.id,
                name="member-tok",
                token_hash=hashlib.sha256(plaintext_member.encode()).hexdigest(),
            )
        )
        await db_session.commit()

        async with AsyncClient(
            transport=ASGITransport(app=apps_platform_app), base_url="http://test"
        ) as client:
            # Owner PUT updates subset of settings and fires hook
            put_resp = await client.put(
                "/api/apps/demo-settings-app/settings",
                headers={"Authorization": f"Bearer {owner_api_token}"},
                json={"settings": {"poll_limit": "75", "auto_sync": False}},
            )
            assert put_resp.status_code == 200, put_resp.text
            put_data = put_resp.json()
            assert put_data["values"]["poll_limit"] == "75"
            assert put_data["values"]["auto_sync"] == "false"
            assert put_data["values"]["feed_title"] == "My Feeds"
            assert put_data["changed"] == {"poll_limit": "75", "auto_sync": "false"}
            assert put_data["hook_invoked"] is True

            # Member can GET settings, but cannot PUT (403)
            member_get = await client.get(
                "/api/apps/demo-settings-app/settings",
                headers={"Authorization": f"Bearer {plaintext_member}"},
            )
            assert member_get.status_code == 200
            assert member_get.json()["values"]["poll_limit"] == "75"

            member_put = await client.put(
                "/api/apps/demo-settings-app/settings",
                headers={"Authorization": f"Bearer {plaintext_member}"},
                json={"poll_limit": "10"},
            )
            assert member_put.status_code == 403
