"""Unit and API tests for container-aware cloud resource telemetry & Admin UI."""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from jinja2_fragments.fastapi import Jinja2Blocks

from app.admin.router import router as admin_router
from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.config import settings
from app.db.session import get_db_session
from app.middleware.timing import timing_router
from app.monitoring import resources as resources_mod
from app.monitoring.resources import (
    classify_status,
    collect_resource_snapshot,
    format_bytes,
    reset_cpu_sample_cache,
    validate_upgrade_url,
)
from app.template_helpers import init_template_helpers


@pytest.fixture(autouse=True)
def _clean_cpu_cache():
    reset_cpu_sample_cache()
    yield
    reset_cpu_sample_cache()


def _write_proc_meminfo(path: Path, total_kb: int, avail_kb: int) -> Path:
    path.write_text(
        f"MemTotal:       {total_kb} kB\n"
        f"MemFree:         {avail_kb // 2} kB\n"
        f"MemAvailable:   {avail_kb} kB\n",
        encoding="utf-8",
    )
    return path


def _fake_statvfs(
    *, total_bytes: int, free_bytes: int, avail_bytes: int | None = None, block_size: int = 4096
) -> SimpleNamespace:
    if avail_bytes is None:
        avail_bytes = free_bytes
    return SimpleNamespace(
        f_frsize=block_size,
        f_bsize=block_size,
        f_blocks=total_bytes // block_size,
        f_bfree=free_bytes // block_size,
        f_bavail=avail_bytes // block_size,
    )


def _make_admin_test_app() -> FastAPI:
    app = FastAPI()
    templates_dir = Path(__file__).resolve().parents[1] / "app" / "templates"
    templates = Jinja2Blocks(directory=templates_dir)
    app.state.templates = templates
    init_template_helpers(app)
    app.include_router(timing_router)
    app.include_router(admin_router)
    return app


class TestStatusAndUrlValidation:
    def test_classify_status_thresholds(self):
        assert classify_status(0.0) == "ok"
        assert classify_status(79.9) == "ok"
        assert classify_status(80.0) == "warning"
        assert classify_status(89.9) == "warning"
        assert classify_status(90.0) == "critical"
        assert classify_status(100.0) == "critical"

    def test_validate_upgrade_url_accepts_http_and_https(self):
        assert (
            validate_upgrade_url("https://cloud.sempkm.org/billing/upgrade")
            == "https://cloud.sempkm.org/billing/upgrade"
        )
        assert (
            validate_upgrade_url("  http://localhost:9000/upgrade  ")
            == "http://localhost:9000/upgrade"
        )

    @pytest.mark.parametrize(
        "bad_url",
        [
            "",
            "   ",
            None,
            "/relative/upgrade",
            "javascript:alert(1)",
            "JAVASCRIPT:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "ftp://example.com/upgrade",
            "https://",
            "https:///missing-host",
            "https://example.com/bad\nheader",
        ],
    )
    def test_validate_upgrade_url_rejects_unsafe_or_empty(self, bad_url):
        assert validate_upgrade_url(bad_url) is None

    def test_format_bytes(self):
        assert format_bytes(512) == "512 B"
        assert format_bytes(1024) == "1.0 KiB"
        assert format_bytes(512 * 1024 * 1024) == "512.0 MiB"
        assert format_bytes(2 * 1024 * 1024 * 1024) == "2.0 GiB"


class TestMemoryCollection:
    async def test_cgroup_v2_memory_parsing(self, tmp_path: Path, monkeypatch):
        cg = tmp_path / "cgroup"
        cg.mkdir()
        (cg / "memory.current").write_text("536870912\n", encoding="utf-8")
        (cg / "memory.max").write_text("1073741824\n", encoding="utf-8")
        (cg / "memory.events").write_text(
            "low 0\nhigh 3\nmax 1\noom 1\noom_kill 0\n", encoding="utf-8"
        )
        proc = _write_proc_meminfo(tmp_path / "meminfo", 8_000_000, 4_000_000)
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        monkeypatch.setattr(
            os, "statvfs", lambda _p: _fake_statvfs(total_bytes=10_000 * 4096, free_bytes=5_000 * 4096)
        )
        monkeypatch.delenv("CLOUD_UPGRADE_URL", raising=False)

        snap = await collect_resource_snapshot(
            cgroup_root=cg, proc_meminfo_path=proc, data_dir=data_dir
        )
        mem = snap["memory"]
        assert mem["source"] == "cgroup_v2"
        assert mem["used_bytes"] == 536870912
        assert mem["limit_bytes"] == 1073741824
        assert mem["percent"] == 50.0
        assert mem["status"] == "ok"
        assert mem["events"] == {"oom": 1, "oom_kill": 0, "high": 3}

    async def test_memory_max_unlimited_falls_back_to_proc_meminfo(self, tmp_path: Path, monkeypatch):
        cg = tmp_path / "cgroup"
        cg.mkdir()
        (cg / "memory.current").write_text("123456\n", encoding="utf-8")
        (cg / "memory.max").write_text("max\n", encoding="utf-8")
        proc = _write_proc_meminfo(tmp_path / "meminfo", 4_000_000, 1_000_000)
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        monkeypatch.setattr(
            os, "statvfs", lambda _p: _fake_statvfs(total_bytes=10_000 * 4096, free_bytes=5_000 * 4096)
        )

        snap = await collect_resource_snapshot(
            cgroup_root=cg, proc_meminfo_path=proc, data_dir=data_dir
        )
        mem = snap["memory"]
        assert mem["source"] == "host_proc"
        assert mem["limit_bytes"] == 4_000_000 * 1024
        assert mem["used_bytes"] == 3_000_000 * 1024
        assert mem["percent"] == 75.0
        assert mem["status"] == "ok"

    async def test_missing_cgroup_dir_falls_back_cleanly(self, tmp_path: Path, monkeypatch):
        missing_cg = tmp_path / "no-such-cgroup"
        proc = _write_proc_meminfo(tmp_path / "meminfo", 2_000_000, 300_000)
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        monkeypatch.setattr(
            os, "statvfs", lambda _p: _fake_statvfs(total_bytes=10_000 * 4096, free_bytes=5_000 * 4096)
        )
        monkeypatch.setattr(os, "cpu_count", lambda: 4)

        snap = await collect_resource_snapshot(
            cgroup_root=missing_cg, proc_meminfo_path=proc, data_dir=data_dir
        )
        assert snap["memory"]["source"] == "host_proc"
        assert snap["memory"]["percent"] == 85.0
        assert snap["memory"]["status"] == "warning"
        assert snap["cpu"]["source"] == "host_proc"
        assert snap["cpu"]["allocated_cores"] == 4.0
        assert isinstance(snap["cpu"]["percent"], float)
        assert snap["cpu"]["percent"] == 0.0
        assert snap["cpu"]["sample_ready"] is False
        assert snap["headroom_warning"] is True


class TestCpuCollection:
    async def test_cpu_delta_calculation_non_blocking_and_throttling(self, tmp_path: Path, monkeypatch):
        cg = tmp_path / "cgroup"
        cg.mkdir()
        (cg / "cpu.max").write_text("200000 100000\n", encoding="utf-8")
        (cg / "cpu.stat").write_text(
            "usage_usec 1000000\nnr_periods 100\nnr_throttled 5\nthrottled_usec 50000\n",
            encoding="utf-8",
        )
        proc = _write_proc_meminfo(tmp_path / "meminfo", 4_000_000, 2_000_000)
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        monkeypatch.setattr(
            os, "statvfs", lambda _p: _fake_statvfs(total_bytes=10_000 * 4096, free_bytes=5_000 * 4096)
        )

        ticks = iter([100.0, 101.0, 102.0])
        monkeypatch.setattr(resources_mod, "_monotonic", lambda: next(ticks))

        # Initial sample: percent must be float 0.0 and sample_ready False
        snap1 = await collect_resource_snapshot(
            cgroup_root=cg, proc_meminfo_path=proc, data_dir=data_dir
        )
        assert snap1["cpu"]["source"] == "cgroup_v2"
        assert snap1["cpu"]["allocated_cores"] == 2.0
        assert isinstance(snap1["cpu"]["percent"], float)
        assert snap1["cpu"]["percent"] == 0.0
        assert snap1["cpu"]["sample_ready"] is False
        assert snap1["cpu"]["throttle_ratio_percent"] == 5.0

        # Second sample: +1,000,000 usec over 1.0s on 2.0 cores => 50.0%
        (cg / "cpu.stat").write_text(
            "usage_usec 2000000\nnr_periods 120\nnr_throttled 6\nthrottled_usec 60000\n",
            encoding="utf-8",
        )
        snap2 = await collect_resource_snapshot(
            cgroup_root=cg, proc_meminfo_path=proc, data_dir=data_dir
        )
        assert snap2["cpu"]["sample_ready"] is True
        assert snap2["cpu"]["percent"] == 50.0
        assert snap2["cpu"]["status"] == "ok"

        # Third sample exceeding 100% is clamped cleanly to 100.0%
        (cg / "cpu.stat").write_text(
            "usage_usec 9000000\nnr_periods 140\nnr_throttled 6\nthrottled_usec 60000\n",
            encoding="utf-8",
        )
        snap3 = await collect_resource_snapshot(
            cgroup_root=cg, proc_meminfo_path=proc, data_dir=data_dir
        )
        assert snap3["cpu"]["sample_ready"] is True
        assert snap3["cpu"]["percent"] == 100.0
        assert snap3["cpu"]["status"] == "critical"

    async def test_cpu_max_unbounded_falls_back_to_os_cpu_count(self, tmp_path: Path, monkeypatch):
        cg = tmp_path / "cgroup"
        cg.mkdir()
        (cg / "cpu.max").write_text("max 100000\n", encoding="utf-8")
        (cg / "cpu.stat").write_text("usage_usec 500000\nnr_periods 10\nnr_throttled 0\n", encoding="utf-8")
        proc = _write_proc_meminfo(tmp_path / "meminfo", 4_000_000, 2_000_000)
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        monkeypatch.setattr(os, "cpu_count", lambda: 8)
        monkeypatch.setattr(
            os, "statvfs", lambda _p: _fake_statvfs(total_bytes=10_000 * 4096, free_bytes=5_000 * 4096)
        )

        snap = await collect_resource_snapshot(
            cgroup_root=cg, proc_meminfo_path=proc, data_dir=data_dir
        )
        assert snap["cpu"]["source"] == "host_proc"
        assert snap["cpu"]["allocated_cores"] == 8.0


class TestStorageAndHeadroomTriggers:
    async def test_storage_statvfs_breakdown_and_triples(self, tmp_path: Path, monkeypatch):
        cg = tmp_path / "cgroup"
        cg.mkdir()
        (cg / "memory.current").write_text("100000\n", encoding="utf-8")
        (cg / "memory.max").write_text("1000000\n", encoding="utf-8")
        proc = _write_proc_meminfo(tmp_path / "meminfo", 4_000_000, 2_000_000)

        data_dir = tmp_path / "data"
        data_dir.mkdir()
        (data_dir / "sempkm.db").write_bytes(b"a" * 1024)
        (data_dir / "sempkm.db-wal").write_bytes(b"b" * 512)
        app_venv = data_dir / "apps" / "rss-reader" / "venv"
        app_venv.mkdir(parents=True)
        (app_venv / "lib.py").write_bytes(b"c" * 2048)

        monkeypatch.setattr(
            os,
            "statvfs",
            lambda _p: _fake_statvfs(total_bytes=1000 * 4096, free_bytes=100 * 4096, avail_bytes=100 * 4096),
        )

        mock_ts = MagicMock()
        mock_ts._repo_url = "http://triplestore:8080/rdf4j-server/repositories/sempkm"
        mock_ts._client = AsyncMock()
        mock_ts._client.get = AsyncMock(return_value=SimpleNamespace(status_code=200, text="42150\n"))

        snap = await collect_resource_snapshot(
            cgroup_root=cg,
            proc_meminfo_path=proc,
            data_dir=data_dir,
            triplestore_client=mock_ts,
            upgrade_url_env="https://cloud.sempkm.org/upgrade",
        )
        st = snap["storage"]
        assert st["total_bytes"] == 1000 * 4096
        assert st["used_bytes"] == 900 * 4096
        assert st["avail_bytes"] == 100 * 4096
        assert st["percent"] == 90.0
        assert st["status"] == "critical"
        assert st["sqlite_bytes"] == 1536
        assert st["apps_bytes"] == 2048
        assert st["triples_count"] == 42150
        assert snap["headroom_warning"] is True
        assert snap["upgrade_url"] == "https://cloud.sempkm.org/upgrade"

    async def test_triplestore_failure_returns_none_gracefully(self, tmp_path: Path, monkeypatch):
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        monkeypatch.setattr(
            os, "statvfs", lambda _p: _fake_statvfs(total_bytes=10_000 * 4096, free_bytes=8_000 * 4096)
        )
        mock_ts = MagicMock()
        mock_ts._repo_url = "http://triplestore:8080/rdf4j-server/repositories/sempkm"
        mock_ts._client = AsyncMock()
        mock_ts._client.get = AsyncMock(side_effect=RuntimeError("connection refused"))

        snap = await collect_resource_snapshot(
            cgroup_root=tmp_path / "missing",
            proc_meminfo_path=tmp_path / "missing-meminfo",
            data_dir=data_dir,
            triplestore_client=mock_ts,
            upgrade_url_env="javascript:alert(1)",
        )
        assert snap["storage"]["triples_count"] is None
        assert snap["upgrade_url"] is None

    async def test_headroom_warning_triggers_on_oom_kill_and_high_throttling(
        self, tmp_path: Path, monkeypatch
    ):
        cg = tmp_path / "cgroup"
        cg.mkdir()
        (cg / "memory.current").write_text("100000\n", encoding="utf-8")
        (cg / "memory.max").write_text("1000000\n", encoding="utf-8")
        (cg / "memory.events").write_text("oom 1\noom_kill 1\nhigh 0\n", encoding="utf-8")
        (cg / "cpu.max").write_text("200000 100000\n", encoding="utf-8")
        (cg / "cpu.stat").write_text("usage_usec 1000\nnr_periods 100\nnr_throttled 0\n", encoding="utf-8")

        data_dir = tmp_path / "data"
        data_dir.mkdir()
        monkeypatch.setattr(
            os, "statvfs", lambda _p: _fake_statvfs(total_bytes=10_000 * 4096, free_bytes=9_000 * 4096)
        )

        # Trigger 1: oom_kill > 0 even when utilization is 10%
        snap_oom = await collect_resource_snapshot(
            cgroup_root=cg, proc_meminfo_path=tmp_path / "none", data_dir=data_dir
        )
        assert snap_oom["memory"]["status"] == "ok"
        assert snap_oom["headroom_warning"] is True

        # Clear oom_kill -> no warning
        (cg / "memory.events").write_text("oom 0\noom_kill 0\nhigh 0\n", encoding="utf-8")
        snap_ok = await collect_resource_snapshot(
            cgroup_root=cg, proc_meminfo_path=tmp_path / "none", data_dir=data_dir
        )
        assert snap_ok["headroom_warning"] is False

        # Trigger 2: throttle ratio > 10% (15 / 100 = 15%)
        (cg / "cpu.stat").write_text("usage_usec 2000\nnr_periods 100\nnr_throttled 15\n", encoding="utf-8")
        snap_throttled = await collect_resource_snapshot(
            cgroup_root=cg, proc_meminfo_path=tmp_path / "none", data_dir=data_dir
        )
        assert snap_throttled["cpu"]["throttle_ratio_percent"] == 15.0
        assert snap_throttled["headroom_warning"] is True


class TestAdminResourceApiAndUi:
    async def test_api_admin_resources_auth_guards(self, monkeypatch):
        monkeypatch.setattr(settings, "demo_mode", False)
        app = _make_admin_test_app()
        app.dependency_overrides[get_db_session] = lambda: AsyncMock()

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Unauthenticated -> 401
            resp_anon = await client.get("/api/admin/resources")
            assert resp_anon.status_code == 401

            # Member -> 403
            member = User(id=uuid.uuid4(), email="member@example.com", role="member")
            app.dependency_overrides[get_current_user] = lambda: member
            resp_member = await client.get("/api/admin/resources")
            assert resp_member.status_code == 403

            # Owner -> 200 with expected structure
            owner = User(id=uuid.uuid4(), email="owner@example.com", role="owner")
            app.dependency_overrides[get_current_user] = lambda: owner
            resp_owner = await client.get("/api/admin/resources")
            assert resp_owner.status_code == 200
            payload = resp_owner.json()
            assert set(["cpu", "memory", "storage", "headroom_warning", "upgrade_url", "collected_at"]).issubset(
                payload.keys()
            )
            assert isinstance(payload["cpu"]["percent"], float)
            assert payload["cpu"]["status"] in ("ok", "warning", "critical")
            assert payload["memory"]["status"] in ("ok", "warning", "critical")
            assert payload["storage"]["status"] in ("ok", "warning", "critical")

    async def test_admin_performance_renders_gauges_and_conditional_upgrade_cta(
        self, tmp_path: Path, monkeypatch
    ):
        app = _make_admin_test_app()
        owner = User(id=uuid.uuid4(), email="owner@example.com", role="owner")
        app.dependency_overrides[get_current_user] = lambda: owner

        fake_snapshot = {
            "cpu": {
                "source": "cgroup_v2",
                "allocated_cores": 2.0,
                "allocated_display": "2 vCPU",
                "percent": 42.5,
                "sample_ready": True,
                "status": "ok",
                "usage_usec": 1000,
                "nr_periods": 100,
                "nr_throttled": 2,
                "throttled_usec": 500,
                "throttle_ratio_percent": 2.0,
            },
            "memory": {
                "source": "cgroup_v2",
                "used_bytes": 850 * 1024 * 1024,
                "limit_bytes": 1024 * 1024 * 1024,
                "percent": 83.0,
                "status": "warning",
                "events": {"oom": 0, "oom_kill": 0, "high": 4},
                "used_display": "850.0 MiB",
                "limit_display": "1.0 GiB",
            },
            "storage": {
                "path": str(tmp_path),
                "total_bytes": 10 * 1024**3,
                "used_bytes": 3 * 1024**3,
                "avail_bytes": 7 * 1024**3,
                "percent": 30.0,
                "status": "ok",
                "sqlite_bytes": 4 * 1024 * 1024,
                "apps_bytes": 16 * 1024 * 1024,
                "apps_scan_truncated": False,
                "triples_count": 9876,
                "used_display": "3.0 GiB",
                "total_display": "10.0 GiB",
                "avail_display": "7.0 GiB",
                "sqlite_display": "4.0 MiB",
                "apps_display": "16.0 MiB",
            },
            "headroom_warning": True,
            "upgrade_url": "https://cloud.sempkm.org/upgrade",
            "collected_at": "2026-12-11T05:00:00+00:00",
        }

        async def _mock_snapshot(**_kwargs):
            return dict(fake_snapshot)

        monkeypatch.setattr(resources_mod, "collect_resource_snapshot", _mock_snapshot)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Full page render with upgrade_url set
            resp = await client.get("/admin/performance")
            assert resp.status_code == 200
            html = resp.text
            assert 'data-testid="resource-gauges"' in html
            assert 'data-testid="gauge-cpu"' in html
            assert 'data-testid="gauge-memory"' in html
            assert 'data-testid="gauge-storage"' in html
            assert 'data-testid="headroom-warning-banner"' in html
            assert "cgroup v2" in html
            assert "Request More Headroom (Upgrade CPU / RAM / Storage)" in html
            assert 'href="https://cloud.sempkm.org/upgrade"' in html
            assert "9,876" in html
            assert "onclick=" not in html.lower()

            # 2. HTMX partial render includes <style> block inside content block
            resp_htmx = await client.get(
                "/admin/performance", headers={"HX-Request": "true"}
            )
            assert resp_htmx.status_code == 200
            assert "<style>" in resp_htmx.text
            assert 'data-testid="resource-gauges"' in resp_htmx.text

            # 3. Without upgrade_url, CTA button must NOT render
            fake_snapshot["upgrade_url"] = None
            fake_snapshot["headroom_warning"] = False
            resp_no_cta = await client.get("/admin/performance")
            assert resp_no_cta.status_code == 200
            assert "Request More Headroom" not in resp_no_cta.text
            assert 'data-testid="headroom-warning-banner"' not in resp_no_cta.text
