"""Unit and router tests for GH #130 (app install path containment) & GH #131 (per-app uv venv dedup)."""

from __future__ import annotations

import logging
import sys
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import unquote_plus

import httpx
import pytest
from fastapi import FastAPI

from app.apps.admin_router import app_admin_router
from app.apps.manager import AppManager
from app.auth.dependencies import get_current_user
from app.auth.models import User


REPO_ROOT = Path(__file__).resolve().parents[2]


def _write_minimal_manifest(
    app_dir: Path,
    app_id: str = "rss-reader",
    requirements: str | None = None,
) -> Path:
    app_dir.mkdir(parents=True, exist_ok=True)
    req_line = f'  requirements: "{requirements}"\n' if requirements is not None else ""
    manifest_text = (
        f'appId: "{app_id}"\n'
        'name: "Test App"\n'
        'version: "1.0.0"\n'
        'dependencies:\n'
        '  platform: ">=0.1.0"\n'
        'backend:\n'
        '  entrypoint: "app:app"\n'
        f"{req_line}"
    )
    manifest_path = app_dir / "manifest.yaml"
    manifest_path.write_text(manifest_text, encoding="utf-8")
    return manifest_path


def _make_manager(tmp_path: Path) -> tuple[AppManager, Path, Path]:
    apps_dir = tmp_path / "apps"
    data_dir = tmp_path / "data" / "apps"
    apps_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)

    @asynccontextmanager
    async def _fake_session_factory():
        session = MagicMock()
        session.add = MagicMock()
        session.commit = AsyncMock()
        session.get = AsyncMock(return_value=None)
        yield session

    manager = AppManager(
        session_factory=_fake_session_factory,
        triplestore_client=MagicMock(),
        apps_dir=apps_dir,
        data_dir=data_dir,
        platform_url="http://localhost:8000",
    )
    return manager, apps_dir, data_dir


# ──────────────────────────────────────────────────────────────────────
# 1. AppManager.resolve_contained_app_dir
# ──────────────────────────────────────────────────────────────────────


class TestResolveContainedAppDir:
    def test_accepts_valid_slug_and_direct_child_path(self, tmp_path: Path):
        manager, apps_dir, _ = _make_manager(tmp_path)
        app_dir = apps_dir / "rss-reader"
        _write_minimal_manifest(app_dir, app_id="rss-reader")

        assert manager.resolve_contained_app_dir("rss-reader") == app_dir.resolve()
        assert manager.resolve_contained_app_dir(Path("rss-reader")) == app_dir.resolve()
        assert manager.resolve_contained_app_dir(str(app_dir)) == app_dir.resolve()
        assert manager.resolve_contained_app_dir(app_dir) == app_dir.resolve()

    @pytest.mark.parametrize(
        "bad_input",
        [
            "",
            "   ",
            "rss-reader\x00",
            "../etc",
            "../../etc/passwd",
            "/app/data/imports/evil",
        ],
    )
    def test_rejects_empty_nul_traversal_and_outside_paths(self, tmp_path: Path, bad_input: str):
        manager, apps_dir, _ = _make_manager(tmp_path)
        _write_minimal_manifest(apps_dir / "rss-reader")

        with pytest.raises(ValueError) as exc_info:
            manager.resolve_contained_app_dir(bad_input)
        assert str(apps_dir) not in str(exc_info.value)

    def test_rejects_apps_root_itself(self, tmp_path: Path):
        manager, apps_dir, _ = _make_manager(tmp_path)
        with pytest.raises(ValueError):
            manager.resolve_contained_app_dir(str(apps_dir))
        with pytest.raises(ValueError):
            manager.resolve_contained_app_dir(apps_dir / ".")

    def test_rejects_nested_subpath(self, tmp_path: Path):
        manager, apps_dir, _ = _make_manager(tmp_path)
        nested = apps_dir / "group" / "rss-reader"
        _write_minimal_manifest(nested, app_id="rss-reader")

        with pytest.raises(ValueError):
            manager.resolve_contained_app_dir(str(nested))

    def test_rejects_regular_file_instead_of_dir(self, tmp_path: Path):
        manager, apps_dir, _ = _make_manager(tmp_path)
        not_a_dir = apps_dir / "not-a-dir"
        not_a_dir.write_text("hello", encoding="utf-8")

        with pytest.raises(ValueError):
            manager.resolve_contained_app_dir("not-a-dir")

    def test_rejects_outside_existing_app_dir(self, tmp_path: Path):
        manager, _, _ = _make_manager(tmp_path)
        evil_dir = tmp_path / "data" / "imports" / "evil"
        _write_minimal_manifest(evil_dir, app_id="evil-app")

        with pytest.raises(ValueError):
            manager.resolve_contained_app_dir(str(evil_dir))

    def test_rejects_broken_symlink_app_dir(self, tmp_path: Path):
        manager, apps_dir, _ = _make_manager(tmp_path)
        broken = apps_dir / "broken-app"
        broken.symlink_to(tmp_path / "does-not-exist")

        with pytest.raises(ValueError):
            manager.resolve_contained_app_dir("broken-app")

    def test_rejects_symlink_dir_escaping_apps_root(self, tmp_path: Path):
        manager, apps_dir, _ = _make_manager(tmp_path)
        outside = tmp_path / "outside-evil"
        _write_minimal_manifest(outside, app_id="outside-evil")
        escape_link = apps_dir / "escape-app"
        escape_link.symlink_to(outside)

        with pytest.raises(ValueError):
            manager.resolve_contained_app_dir("escape-app")

    def test_rejects_symlink_manifest_escaping_app_dir(self, tmp_path: Path):
        manager, apps_dir, _ = _make_manager(tmp_path)
        outside_dir = tmp_path / "outside"
        outside_manifest = _write_minimal_manifest(outside_dir, app_id="evil-app")

        app_dir = apps_dir / "evil-app"
        app_dir.mkdir(parents=True)
        (app_dir / "manifest.yaml").symlink_to(outside_manifest)

        with pytest.raises(ValueError):
            manager.resolve_contained_app_dir("evil-app")

    def test_rejects_broken_symlink_manifest(self, tmp_path: Path):
        manager, apps_dir, _ = _make_manager(tmp_path)
        app_dir = apps_dir / "evil-app"
        app_dir.mkdir(parents=True)
        (app_dir / "manifest.yaml").symlink_to(tmp_path / "missing-manifest.yaml")

        with pytest.raises(ValueError):
            manager.resolve_contained_app_dir("evil-app")

    def test_rejects_absolute_backend_requirements(self, tmp_path: Path):
        manager, apps_dir, _ = _make_manager(tmp_path)
        app_dir = apps_dir / "abs-req"
        _write_minimal_manifest(app_dir, app_id="abs-req", requirements="/etc/passwd")

        with pytest.raises(ValueError):
            manager.resolve_contained_app_dir("abs-req")

    def test_rejects_traversal_backend_requirements_even_when_absent(self, tmp_path: Path):
        manager, apps_dir, _ = _make_manager(tmp_path)
        app_dir = apps_dir / "trav-req"
        _write_minimal_manifest(
            app_dir,
            app_id="trav-req",
            requirements="../nonexistent-secret.txt",
        )

        with pytest.raises(ValueError):
            manager.resolve_contained_app_dir("trav-req")

    def test_rejects_symlink_requirements_escaping_app_dir(self, tmp_path: Path):
        manager, apps_dir, _ = _make_manager(tmp_path)
        secret_file = tmp_path / "secret.txt"
        secret_file.write_text("httpx\n", encoding="utf-8")

        app_dir = apps_dir / "sym-req"
        _write_minimal_manifest(app_dir, app_id="sym-req", requirements="requirements.txt")
        (app_dir / "requirements.txt").symlink_to(secret_file)

        with pytest.raises(ValueError):
            manager.resolve_contained_app_dir("sym-req")

    def test_rejects_broken_symlink_requirements(self, tmp_path: Path):
        manager, apps_dir, _ = _make_manager(tmp_path)
        app_dir = apps_dir / "broken-req"
        _write_minimal_manifest(app_dir, app_id="broken-req", requirements="requirements.txt")
        (app_dir / "requirements.txt").symlink_to(tmp_path / "missing-req.txt")

        with pytest.raises(ValueError):
            manager.resolve_contained_app_dir("broken-req")


# ──────────────────────────────────────────────────────────────────────
# 2. POST /admin/apps/install route containment
# ──────────────────────────────────────────────────────────────────────


def _build_admin_test_app(manager: AppManager, role: str = "owner") -> FastAPI:
    test_app = FastAPI()
    test_app.include_router(app_admin_router)
    test_app.state.app_manager = manager

    async def _fake_user() -> User:
        return User(
            id=uuid.uuid4(),
            email=f"{role}@example.com",
            display_name=role.title(),
            role=role,
        )

    test_app.dependency_overrides[get_current_user] = _fake_user
    return test_app


class TestAdminAppsInstallRoute:
    @pytest.mark.parametrize(
        "evil_path",
        [
            "../etc",
            "/app/data/imports/evil",
            "../../var/tmp/payload",
            "",
        ],
    )
    async def test_rejects_traversal_and_outside_paths_without_leaking_fs(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
        evil_path: str,
    ):
        manager, apps_dir, _ = _make_manager(tmp_path)
        manager.install = AsyncMock()
        app = _build_admin_test_app(manager, role="owner")

        caplog.set_level(logging.WARNING)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/admin/apps/install",
                data={"app_path": evil_path},
                follow_redirects=False,
            )

        assert resp.status_code == 303
        location = resp.headers["location"]
        assert location.startswith("/admin/apps?error=")
        decoded_error = unquote_plus(location.split("error=", 1)[1])
        assert "Invalid app path" in decoded_error
        assert str(apps_dir) not in decoded_error
        assert str(tmp_path) not in decoded_error
        assert "/app/data" not in decoded_error
        manager.install.assert_not_awaited()
        assert any("Security warning" in r.message for r in caplog.records)

    async def test_rejects_symlink_escape_via_route(self, tmp_path: Path):
        manager, apps_dir, _ = _make_manager(tmp_path)
        outside = tmp_path / "outside-evil"
        _write_minimal_manifest(outside, app_id="outside-evil")
        (apps_dir / "escape-app").symlink_to(outside)

        manager.install = AsyncMock()
        app = _build_admin_test_app(manager, role="owner")

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/admin/apps/install",
                data={"app_path": str(apps_dir / "escape-app")},
                follow_redirects=False,
            )

        assert resp.status_code == 303
        assert resp.headers["location"].startswith("/admin/apps?error=")
        manager.install.assert_not_awaited()

    async def test_accepts_valid_slug_and_redirects_with_success(self, tmp_path: Path):
        manager, apps_dir, _ = _make_manager(tmp_path)
        app_dir = apps_dir / "rss-reader"
        _write_minimal_manifest(app_dir, app_id="rss-reader")

        manager.install = AsyncMock(
            return_value={"app_id": "rss-reader", "status": "running", "version": "1.0.0"}
        )
        app = _build_admin_test_app(manager, role="owner")

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/admin/apps/install",
                data={"app_path": "rss-reader"},
                follow_redirects=False,
            )

        assert resp.status_code == 303
        assert resp.headers["location"] == "/admin/apps?success=App+installed+successfully"
        manager.install.assert_awaited_once_with(app_dir.resolve())

    async def test_member_role_forbidden(self, tmp_path: Path):
        manager, _, _ = _make_manager(tmp_path)
        app = _build_admin_test_app(manager, role="member")

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/admin/apps/install",
                data={"app_path": "rss-reader"},
                follow_redirects=False,
            )

        assert resp.status_code == 403


# ──────────────────────────────────────────────────────────────────────
# 3. AppManager.install() defense-in-depth & uv venv deduplication
# ──────────────────────────────────────────────────────────────────────


class TestAppManagerInstallAndVenvDedup:
    async def test_install_rejects_outside_path_before_running_uv(self, tmp_path: Path):
        manager, _, _ = _make_manager(tmp_path)
        outside = tmp_path / "data" / "imports" / "evil"
        _write_minimal_manifest(outside, app_id="evil-app")

        manager._run_uv = AsyncMock()
        with pytest.raises(ValueError):
            await manager.install(outside)

        manager._run_uv.assert_not_awaited()

    async def test_install_uses_system_site_packages_writes_pth_and_skips_sdk_reinstall(
        self, tmp_path: Path
    ):
        manager, apps_dir, data_dir = _make_manager(tmp_path)
        app_dir = apps_dir / "rss-reader"
        _write_minimal_manifest(app_dir, app_id="rss-reader", requirements="requirements.txt")
        (app_dir / "requirements.txt").write_text("feedparser>=6.0\n", encoding="utf-8")

        platform_purelib = tmp_path / "platform-venv" / "purelib"
        platform_platlib = tmp_path / "platform-venv" / "platlib"
        (platform_purelib / "sempkm_app_sdk").mkdir(parents=True)
        platform_platlib.mkdir(parents=True)

        manager._run_uv = AsyncMock(return_value="")
        manager._is_sdk_importable = AsyncMock(return_value=True)
        manager.start = AsyncMock()

        def _fake_get_path(name: str) -> str | None:
            if name == "purelib":
                return str(platform_purelib)
            if name == "platlib":
                return str(platform_platlib)
            return None

        with patch("app.apps.manager.sysconfig.get_path", side_effect=_fake_get_path):
            result = await manager.install("rss-reader")

        assert result == {"app_id": "rss-reader", "status": "running", "version": "1.0.0"}

        venv_path = data_dir / "rss-reader" / "venv"
        venv_python = venv_path / "bin" / "python"
        assert manager._run_uv.await_count == 2
        assert manager._run_uv.await_args_list[0].args[0] == [
            "venv", "--system-site-packages", str(venv_path),
        ]
        assert manager._run_uv.await_args_list[1].args[0] == [
            "pip", "install", "--no-cache",
            "-r", str((app_dir / "requirements.txt").resolve()),
            "--python", str(venv_python),
        ]

        pth_file = (
            venv_path
            / "lib"
            / f"python{sys.version_info.major}.{sys.version_info.minor}"
            / "site-packages"
            / "_sempkm_platform.pth"
        )
        assert pth_file.is_file()
        pth_lines = pth_file.read_text(encoding="utf-8").splitlines()
        assert str(platform_purelib) in pth_lines
        assert str(platform_platlib) in pth_lines
        manager._is_sdk_importable.assert_awaited_once_with(venv_python)
        manager.start.assert_awaited_once_with("rss-reader")

    async def test_install_falls_back_to_sdk_install_when_not_importable(self, tmp_path: Path):
        manager, apps_dir, data_dir = _make_manager(tmp_path)
        app_dir = apps_dir / "my-app"
        _write_minimal_manifest(app_dir, app_id="my-app")

        empty_purelib = tmp_path / "empty-purelib"
        empty_purelib.mkdir(parents=True)

        manager._run_uv = AsyncMock(return_value="")
        manager._is_sdk_importable = AsyncMock(return_value=False)
        manager.start = AsyncMock()

        with patch("app.apps.manager.sysconfig.get_path", return_value=str(empty_purelib)):
            await manager.install(app_dir)

        venv_path = data_dir / "my-app" / "venv"
        venv_python = venv_path / "bin" / "python"
        assert manager._run_uv.await_count == 2
        assert manager._run_uv.await_args_list[0].args[0] == [
            "venv", "--system-site-packages", str(venv_path),
        ]
        sdk_install_args = manager._run_uv.await_args_list[1].args[0]
        assert sdk_install_args[:3] == ["pip", "install", "--no-cache"]
        assert sdk_install_args[3].endswith("/sdk")
        assert sdk_install_args[4:] == ["--python", str(venv_python)]

    def test_backend_dockerfile_preinstalls_app_sdk(self):
        dockerfile = (REPO_ROOT / "backend" / "Dockerfile").read_text(encoding="utf-8")
        assert "COPY sdk/ /app/backend/sdk/" in dockerfile
        assert "RUN uv pip install --no-cache --no-deps /app/backend/sdk" in dockerfile
