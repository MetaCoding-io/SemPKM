"""Tests for opt-in Ed25519 Cloud SSO, owner Zero-Peek toggle, and idle-hibernation SSE."""

from __future__ import annotations

import asyncio
import base64
import json
import time
import uuid

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.auth.dependencies import get_current_user
from app.auth.models import InstanceConfig, SecurityAuditLog, UsedMagicToken, User, UserSession
from app.auth.router import router as auth_router
from app.auth.service import AuthService
from app.config import Settings, settings
from app.db.base import Base
from app.db.session import get_db_session
from app.events import stream as stream_mod
from app.events.stream import WorkspaceEventBus, router as events_stream_router
from app.lint.broadcast import SSEEvent


def _generate_ed25519_keypair():
    priv = Ed25519PrivateKey.generate()
    pub = priv.public_key()
    pem = pub.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    raw_bytes = pub.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return priv, pub, pem, raw_bytes


def _sign_cloud_sso_jwt(
    priv: Ed25519PrivateKey,
    *,
    sub: str = "owner",
    aud: str = "https://tenant.sempkm.cloud",
    jti: str | None = None,
    iat_offset: int = 0,
    ttl: int = 45,
    extra_claims: dict | None = None,
    omit_claims: set[str] | None = None,
) -> str:
    now = int(time.time())
    iat = now + iat_offset
    payload: dict = {
        "sub": sub,
        "aud": aud,
        "iat": iat,
        "exp": iat + ttl,
        "jti": jti if jti is not None else str(uuid.uuid4()),
    }
    if extra_claims:
        payload.update(extra_claims)
    for key in omit_claims or set():
        payload.pop(key, None)
    return jwt.encode(payload, priv, algorithm="EdDSA")


@pytest.fixture
async def sso_env(monkeypatch):
    """In-memory SQLite DB + FastAPI auth app + owner & member users."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    auth_service = AuthService(session_factory)

    owner = await auth_service.create_owner("owner@cloud.test")
    member = await auth_service.create_user("member@cloud.test", "member")
    owner_session = await auth_service.create_session(owner)
    member_session = await auth_service.create_session(member)

    app = FastAPI()
    app.state.auth_service = auth_service
    app.state.async_session_factory = session_factory
    app.include_router(auth_router)

    async def _override_db():
        async with session_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db_session] = _override_db

    priv, pub, pem, raw_bytes = _generate_ed25519_keypair()
    monkeypatch.setattr(settings, "cloud_sso_public_key", pem)
    monkeypatch.setattr(settings, "app_base_url", "https://tenant.sempkm.cloud")
    monkeypatch.setattr(settings, "cookie_secure", False)

    yield {
        "app": app,
        "engine": engine,
        "session_factory": session_factory,
        "auth_service": auth_service,
        "owner": owner,
        "member": member,
        "owner_cookie": owner_session.token,
        "member_cookie": member_session.token,
        "priv": priv,
        "pub": pub,
        "pem": pem,
        "raw_bytes": raw_bytes,
    }

    await engine.dispose()


class TestSettingsDefaults:
    def test_cloud_settings_defaults(self, monkeypatch):
        for env_name in (
            "CLOUD_SSO_PUBLIC_KEY",
            "CLOUD_UPGRADE_URL",
            "SERVE_STATIC_ASSETS",
            "SSE_MAX_IDLE_SECONDS",
        ):
            monkeypatch.delenv(env_name, raising=False)
        fresh = Settings()
        assert fresh.cloud_sso_public_key == ""
        assert fresh.cloud_upgrade_url == ""
        assert fresh.serve_static_assets is False
        assert fresh.sse_max_idle_seconds == 0


class TestCloudSsoEndpoint:
    @pytest.mark.asyncio
    async def test_returns_404_when_public_key_unset(self, sso_env, monkeypatch):
        monkeypatch.setattr(settings, "cloud_sso_public_key", "")
        token = _sign_cloud_sso_jwt(sso_env["priv"])

        transport = ASGITransport(app=sso_env["app"])
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/api/auth/cloud-sso", params={"token": token})
            assert resp.status_code == 404

            resp_empty = await client.get("/api/auth/cloud-sso")
            assert resp_empty.status_code == 404

    @pytest.mark.asyncio
    async def test_valid_ed25519_pem_login_owner_sets_cookie_session_and_audit(self, sso_env):
        jti = "sso-jti-" + uuid.uuid4().hex
        token = _sign_cloud_sso_jwt(sso_env["priv"], sub="owner", jti=jti)

        transport = ASGITransport(app=sso_env["app"])
        async with AsyncClient(
            transport=transport, base_url="http://test", follow_redirects=False
        ) as client:
            resp = await client.get("/api/auth/cloud-sso", params={"token": token})

        assert resp.status_code == 302
        assert resp.headers["location"] == "/browser/"
        cookie_val = resp.cookies.get("sempkm_session")
        assert cookie_val

        verified_user = await sso_env["auth_service"].verify_session(cookie_val)
        assert verified_user is not None
        assert verified_user.id == sso_env["owner"].id

        async with sso_env["session_factory"]() as db:
            logs = (
                await db.execute(
                    select(SecurityAuditLog).where(
                        SecurityAuditLog.event_type == "cloud_sso_login"
                    )
                )
            ).scalars().all()
            assert len(logs) == 1
            assert logs[0].user_id == sso_env["owner"].id
            detail = json.loads(logs[0].detail)
            assert detail["email"] == "owner@cloud.test"
            assert detail["jti"] == jti

    @pytest.mark.asyncio
    async def test_valid_key_formats_escaped_pem_base64_urlsafe_hex_and_email_sub(
        self, sso_env, monkeypatch
    ):
        raw_bytes = sso_env["raw_bytes"]
        escaped_pem = sso_env["pem"].replace("\n", "\\n")
        b64_key = base64.b64encode(raw_bytes).decode("ascii")
        b64url_unpadded = base64.urlsafe_b64encode(raw_bytes).decode("ascii").rstrip("=")
        hex_key = raw_bytes.hex()

        transport = ASGITransport(app=sso_env["app"])
        async with AsyncClient(
            transport=transport, base_url="http://test", follow_redirects=False
        ) as client:
            for key_material in (escaped_pem, b64_key, b64url_unpadded, hex_key):
                monkeypatch.setattr(settings, "cloud_sso_public_key", key_material)
                token = _sign_cloud_sso_jwt(
                    sso_env["priv"],
                    sub="member@cloud.test",
                    aud="https://tenant.sempkm.cloud/",
                )
                resp = await client.get(
                    "/api/auth/cloud-sso",
                    params={"token": token, "next": "/browser/settings?cat=1"},
                )
                assert resp.status_code == 302
                assert resp.headers["location"] == "/browser/settings?cat=1"
                cookie_val = resp.cookies.get("sempkm_session")
                assert cookie_val
                user = await sso_env["auth_service"].verify_session(cookie_val)
                assert user is not None
                assert user.email == "member@cloud.test"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "unsafe_next",
        [
            "https://evil.com/phish",
            "http://evil.com",
            "//evil.com/path",
            "/\\evil.com",
            "javascript:alert(1)",
            "browser/relative-no-slash",
        ],
    )
    async def test_unsafe_next_redirect_sanitized_to_browser(self, sso_env, unsafe_next):
        token = _sign_cloud_sso_jwt(sso_env["priv"], sub="owner")
        transport = ASGITransport(app=sso_env["app"])
        async with AsyncClient(
            transport=transport, base_url="http://test", follow_redirects=False
        ) as client:
            resp = await client.get(
                "/api/auth/cloud-sso",
                params={"token": token, "next": unsafe_next},
            )
        assert resp.status_code == 302
        assert resp.headers["location"] == "/browser/"

    @pytest.mark.asyncio
    async def test_rejects_ttl_over_60_seconds(self, sso_env):
        token = _sign_cloud_sso_jwt(sso_env["priv"], ttl=61)
        transport = ASGITransport(app=sso_env["app"])
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/api/auth/cloud-sso", params={"token": token})
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_allows_iat_clock_skew_within_30s_and_rejects_beyond(self, sso_env):
        # Regression test: PyJWT's default verify_iat=True (leeway=0) rejects
        # iat > now before verify_cloud_sso_jwt enforces MAX_IAT_CLOCK_SKEW_SECONDS (30s).
        token_within_skew = _sign_cloud_sso_jwt(
            sso_env["priv"], sub="owner", iat_offset=10, ttl=45
        )
        token_beyond_skew = _sign_cloud_sso_jwt(
            sso_env["priv"], sub="owner", iat_offset=31, ttl=45
        )
        transport = ASGITransport(app=sso_env["app"])
        async with AsyncClient(
            transport=transport, base_url="http://test", follow_redirects=False
        ) as client:
            resp_ok = await client.get(
                "/api/auth/cloud-sso", params={"token": token_within_skew}
            )
            assert resp_ok.status_code == 302
            assert resp_ok.cookies.get("sempkm_session")

            resp_bad = await client.get(
                "/api/auth/cloud-sso", params={"token": token_beyond_skew}
            )
            assert resp_bad.status_code == 401

    @pytest.mark.asyncio
    async def test_rejects_wrong_or_empty_audience(self, sso_env, monkeypatch):
        token_wrong_aud = _sign_cloud_sso_jwt(
            sso_env["priv"], aud="https://other.sempkm.cloud"
        )
        transport = ASGITransport(app=sso_env["app"])
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/api/auth/cloud-sso", params={"token": token_wrong_aud})
            assert resp.status_code == 401

            monkeypatch.setattr(settings, "app_base_url", "")
            token_ok = _sign_cloud_sso_jwt(sso_env["priv"], aud="")
            resp_empty_base = await client.get("/api/auth/cloud-sso", params={"token": token_ok})
            assert resp_empty_base.status_code == 401

    @pytest.mark.asyncio
    async def test_rejects_hs256_algorithm_confusion(self, sso_env):
        import hashlib
        import hmac

        now = int(time.time())
        claims = {
            "sub": "owner",
            "aud": "https://tenant.sempkm.cloud",
            "iat": now,
            "exp": now + 30,
            "jti": str(uuid.uuid4()),
        }
        # 1) HS256 signed with raw 32-byte Ed25519 public key
        forged_raw = jwt.encode(claims, sso_env["raw_bytes"], algorithm="HS256")

        # 2) Manually forged HS256 signed with PEM public key bytes
        def _b64u(data: bytes) -> str:
            return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")

        hdr_hs = _b64u(json.dumps({"alg": "HS256", "typ": "JWT"}).encode("utf-8"))
        body_b64 = _b64u(json.dumps({**claims, "jti": str(uuid.uuid4())}).encode("utf-8"))
        sig = _b64u(
            hmac.new(
                sso_env["pem"].encode("utf-8"),
                f"{hdr_hs}.{body_b64}".encode("ascii"),
                hashlib.sha256,
            ).digest()
        )
        forged_pem = f"{hdr_hs}.{body_b64}.{sig}"

        # 3) Unsigned alg=none token
        hdr_none = _b64u(json.dumps({"alg": "none", "typ": "JWT"}).encode("utf-8"))
        forged_none = f"{hdr_none}.{body_b64}."

        transport = ASGITransport(app=sso_env["app"])
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            for forged in (forged_raw, forged_pem, forged_none):
                resp = await client.get("/api/auth/cloud-sso", params={"token": forged})
                assert resp.status_code == 401

    @pytest.mark.asyncio
    @pytest.mark.parametrize("missing_claim", ["jti", "iat", "exp", "aud", "sub"])
    async def test_rejects_missing_required_claims(self, sso_env, missing_claim):
        token = _sign_cloud_sso_jwt(sso_env["priv"], omit_claims={missing_claim})
        transport = ASGITransport(app=sso_env["app"])
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/api/auth/cloud-sso", params={"token": token})
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_replay_same_jti_rejected_401_and_audited(self, sso_env):
        jti = "replay-jti-" + uuid.uuid4().hex
        token = _sign_cloud_sso_jwt(sso_env["priv"], jti=jti)

        transport = ASGITransport(app=sso_env["app"])
        async with AsyncClient(
            transport=transport, base_url="http://test", follow_redirects=False
        ) as client:
            first = await client.get("/api/auth/cloud-sso", params={"token": token})
            assert first.status_code == 302

            second = await client.get("/api/auth/cloud-sso", params={"token": token})
            assert second.status_code == 401

        async with sso_env["session_factory"]() as db:
            used_rows = (await db.execute(select(UsedMagicToken))).scalars().all()
            assert len(used_rows) == 1

            replay_logs = (
                await db.execute(
                    select(SecurityAuditLog).where(
                        SecurityAuditLog.event_type == "cloud_sso_replay_rejected"
                    )
                )
            ).scalars().all()
            assert len(replay_logs) == 1
            assert json.loads(replay_logs[0].detail)["jti"] == jti

    @pytest.mark.asyncio
    async def test_rejects_unknown_user_and_incomplete_setup(self, sso_env):
        token_unknown = _sign_cloud_sso_jwt(sso_env["priv"], sub="nobody@cloud.test")
        transport = ASGITransport(app=sso_env["app"])
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/api/auth/cloud-sso", params={"token": token_unknown})
        assert resp.status_code == 403

    @pytest.mark.asyncio
    async def test_rejects_403_when_setup_incomplete(self, monkeypatch):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        auth_service = AuthService(session_factory)
        # Create a member only (no owner -> is_setup_complete() is False)
        await auth_service.create_user("orphan@cloud.test", "member")

        app = FastAPI()
        app.state.auth_service = auth_service
        app.state.async_session_factory = session_factory
        app.include_router(auth_router)

        async def _override_db():
            async with session_factory() as session:
                try:
                    yield session
                    await session.commit()
                except Exception:
                    await session.rollback()
                    raise

        app.dependency_overrides[get_db_session] = _override_db

        priv, _pub, pem, _raw = _generate_ed25519_keypair()
        monkeypatch.setattr(settings, "cloud_sso_public_key", pem)
        monkeypatch.setattr(settings, "app_base_url", "https://tenant.sempkm.cloud")

        token = _sign_cloud_sso_jwt(priv, sub="orphan@cloud.test")
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/api/auth/cloud-sso", params={"token": token})
        assert resp.status_code == 403
        await engine.dispose()


class TestZeroPeekToggle:
    @pytest.mark.asyncio
    async def test_owner_can_get_and_toggle_zero_peek_and_block_sso(self, sso_env):
        transport = ASGITransport(app=sso_env["app"])
        async with AsyncClient(
            transport=transport, base_url="http://test", follow_redirects=False
        ) as client:
            # Member gets 403
            m_get = await client.get(
                "/api/auth/cloud-sso/settings",
                cookies={"sempkm_session": sso_env["member_cookie"]},
            )
            assert m_get.status_code == 403

            m_post = await client.post(
                "/api/auth/cloud-sso/settings",
                json={"zero_peek_disabled": True},
                cookies={"sempkm_session": sso_env["member_cookie"]},
            )
            assert m_post.status_code == 403

            # Owner initial state: configured=True, zero_peek_disabled=False
            o_get = await client.get(
                "/api/auth/cloud-sso/settings",
                cookies={"sempkm_session": sso_env["owner_cookie"]},
            )
            assert o_get.status_code == 200
            assert o_get.json() == {"configured": True, "zero_peek_disabled": False}

            # Owner enables Zero-Peek
            o_post = await client.post(
                "/api/auth/cloud-sso/settings",
                json={"zero_peek_disabled": True},
                cookies={"sempkm_session": sso_env["owner_cookie"]},
            )
            assert o_post.status_code == 200
            assert o_post.json() == {"configured": True, "zero_peek_disabled": True}

            # Verify persisted in SQL instance_config
            async with sso_env["session_factory"]() as db:
                row = (
                    await db.execute(
                        select(InstanceConfig).where(
                            InstanceConfig.key == "cloud_sso_disabled"
                        )
                    )
                ).scalar_one_or_none()
                assert row is not None
                assert row.value == "true"

            # Cloud SSO login is now blocked with 403 and audited
            token = _sign_cloud_sso_jwt(sso_env["priv"], sub="owner")
            blocked = await client.get("/api/auth/cloud-sso", params={"token": token})
            assert blocked.status_code == 403

            # Re-enable Cloud SSO
            o_reenable = await client.post(
                "/api/auth/cloud-sso/settings",
                json={"zero_peek_disabled": False},
                cookies={"sempkm_session": sso_env["owner_cookie"]},
            )
            assert o_reenable.status_code == 200
            assert o_reenable.json()["zero_peek_disabled"] is False

            # Valid login succeeds now
            allowed = await client.get("/api/auth/cloud-sso", params={"token": token})
            assert allowed.status_code == 302

        async with sso_env["session_factory"]() as db:
            blocked_logs = (
                await db.execute(
                    select(SecurityAuditLog).where(
                        SecurityAuditLog.event_type == "cloud_sso_blocked_zero_peek"
                    )
                )
            ).scalars().all()
            assert len(blocked_logs) == 1

            updated_logs = (
                await db.execute(
                    select(SecurityAuditLog).where(
                        SecurityAuditLog.event_type == "cloud_sso_zero_peek_updated"
                    )
                )
            ).scalars().all()
            assert len(updated_logs) == 2
            assert updated_logs[0].user_id == sso_env["owner"].id


class TestSseIdleClose:
    @pytest.mark.asyncio
    async def test_sse_emits_idle_close_and_closes_when_max_idle_set(self, monkeypatch):
        app = FastAPI()
        bus = WorkspaceEventBus()
        app.state.workspace_event_bus = bus
        app.state.shutdown_event = asyncio.Event()
        app.include_router(events_stream_router)

        user = User(id=uuid.uuid4(), email="sse@cloud.test", role="owner")
        app.dependency_overrides[get_current_user] = lambda: user

        monkeypatch.setattr(stream_mod, "KEEPALIVE_INTERVAL", 0.05)
        monkeypatch.setattr(settings, "sse_max_idle_seconds", 0.16)

        transport = ASGITransport(app=app)
        chunks: list[str] = []
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            async with client.stream("GET", "/api/events/stream") as resp:
                assert resp.status_code == 200
                async for text in resp.aiter_text():
                    chunks.append(text)

        body = "".join(chunks)
        assert ": keepalive" in body
        assert "retry: 15000\n" in body
        assert "event: server:idle-close\n" in body
        assert 'data: {"reason":"idle_timeout"}' in body

    @pytest.mark.asyncio
    async def test_sse_domain_event_resets_idle_timer_and_zero_disables_idle_close(
        self, monkeypatch
    ):
        app = FastAPI()
        bus = WorkspaceEventBus()
        app.state.workspace_event_bus = bus
        shutdown_event = asyncio.Event()
        app.state.shutdown_event = shutdown_event
        app.include_router(events_stream_router)

        user = User(id=uuid.uuid4(), email="sse2@cloud.test", role="owner")
        app.dependency_overrides[get_current_user] = lambda: user

        # Case 1: sse_max_idle_seconds = 0 keeps connection open with keepalives only
        monkeypatch.setattr(stream_mod, "KEEPALIVE_INTERVAL", 0.04)
        monkeypatch.setattr(settings, "sse_max_idle_seconds", 0)

        async def _stop_soon():
            await asyncio.sleep(0.11)
            await bus.publish(SSEEvent(event="graph:event", data={"ok": True}))
            await asyncio.sleep(0.03)
            shutdown_event.set()

        stopper = asyncio.create_task(_stop_soon())
        transport = ASGITransport(app=app)
        chunks: list[str] = []
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            async with client.stream("GET", "/api/events/stream") as resp:
                assert resp.status_code == 200
                async for text in resp.aiter_text():
                    chunks.append(text)
        await stopper

        body = "".join(chunks)
        assert ": keepalive" in body
        assert "event: graph:event" in body
        assert "server:idle-close" not in body

    @pytest.mark.asyncio
    async def test_sse_domain_event_extends_idle_deadline(self, monkeypatch):
        app = FastAPI()
        bus = WorkspaceEventBus()
        app.state.workspace_event_bus = bus
        app.state.shutdown_event = asyncio.Event()
        app.include_router(events_stream_router)

        user = User(id=uuid.uuid4(), email="sse3@cloud.test", role="owner")
        app.dependency_overrides[get_current_user] = lambda: user

        monkeypatch.setattr(stream_mod, "KEEPALIVE_INTERVAL", 0.04)
        monkeypatch.setattr(settings, "sse_max_idle_seconds", 0.12)

        async def _publish_once():
            await asyncio.sleep(0.07)
            await bus.publish(SSEEvent(event="graph:event", data={"reset": True}))

        pub_task = asyncio.create_task(_publish_once())
        t0 = time.monotonic()
        transport = ASGITransport(app=app)
        chunks: list[str] = []
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            async with client.stream("GET", "/api/events/stream") as resp:
                assert resp.status_code == 200
                async for text in resp.aiter_text():
                    chunks.append(text)
        elapsed = time.monotonic() - t0
        await pub_task

        body = "".join(chunks)
        assert "event: graph:event" in body
        assert "event: server:idle-close\n" in body
        assert elapsed >= 0.17
