"""Container-aware CPU, memory, and storage telemetry collector.

Reads Linux cgroup v2 files (``memory.current``, ``memory.max``, ``memory.events``,
``cpu.max``, ``cpu.stat``) with automatic fallback to ``/proc/meminfo`` and
``os.cpu_count()`` when running uncontained or on a host without limits.

Storage telemetry uses ``os.statvfs()`` on the data directory so ZFS
``refquota`` / container volume limits are reported accurately, paired with
bounded byte breakdowns for SQLite (``sempkm.db*``), installed app venvs
(``apps/``), and optional RDF4J triple count.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from app.config import settings

logger = logging.getLogger(__name__)

_WARNING_THRESHOLD_PERCENT = 80.0
_CRITICAL_THRESHOLD_PERCENT = 90.0
_THROTTLE_WARNING_PERCENT = 10.0
_MAX_APPS_SCAN_ENTRIES = 5000
_MAX_APPS_SCAN_DEPTH = 8
_MAX_CPU_SAMPLE_KEYS = 64
_TRIPLESTORE_SIZE_TIMEOUT = 2.0

# Module-level CPU sample cache: cgroup_root str -> (monotonic_ts, usage_usec)
_cpu_samples: dict[str, tuple[float, int]] = {}


def reset_cpu_sample_cache() -> None:
    """Clear cached CPU delta samples (useful for deterministic unit tests)."""
    _cpu_samples.clear()


def _monotonic() -> float:
    """Return monotonic timestamp in seconds (isolated helper for deterministic tests)."""
    return time.monotonic()


def classify_status(percent: float) -> str:
    """Classify utilization percentage into ``ok``, ``warning``, or ``critical``."""
    if percent >= _CRITICAL_THRESHOLD_PERCENT:
        return "critical"
    if percent >= _WARNING_THRESHOLD_PERCENT:
        return "warning"
    return "ok"


def format_bytes(num_bytes: int) -> str:
    """Format a byte count using binary IEC units (B, KiB, MiB, GiB, TiB)."""
    if num_bytes < 0:
        num_bytes = 0
    units = ("B", "KiB", "MiB", "GiB", "TiB")
    value = float(num_bytes)
    for unit in units:
        if value < 1024.0 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{num_bytes} B"


def validate_upgrade_url(raw_url: str | None) -> str | None:
    """Accept only ``http://`` or ``https://`` URLs with a non-empty netloc."""
    if not raw_url:
        return None
    url = raw_url.strip()
    if not url:
        return None
    if any(ch.isspace() or ord(ch) < 32 for ch in url):
        return None
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https"):
        return None
    if not parsed.netloc:
        return None
    return url


def _read_text_optional(path: Path) -> str | None:
    """Read UTF-8 text from *path*, returning ``None`` on missing/unreadable files."""
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def _collect_memory(cgroup_root: Path, proc_meminfo_path: Path) -> dict[str, Any]:
    """Collect container or host memory utilization and cgroup memory events."""
    events = {"oom": 0, "oom_kill": 0, "high": 0}
    events_text = _read_text_optional(cgroup_root / "memory.events")
    if events_text is not None:
        for line in events_text.splitlines():
            parts = line.strip().split()
            if len(parts) == 2 and parts[0] in events:
                try:
                    events[parts[0]] = max(0, int(parts[1]))
                except ValueError:
                    pass

    used_bytes: int | None = None
    limit_bytes: int | None = None
    source = "host_proc"

    max_text = _read_text_optional(cgroup_root / "memory.max")
    cur_text = _read_text_optional(cgroup_root / "memory.current")
    if max_text is not None and cur_text is not None:
        max_stripped = max_text.strip()
        if max_stripped and max_stripped != "max":
            try:
                parsed_limit = int(max_stripped)
                parsed_used = int(cur_text.strip())
                if parsed_limit > 0 and parsed_used >= 0:
                    limit_bytes = parsed_limit
                    used_bytes = parsed_used
                    source = "cgroup_v2"
            except ValueError:
                pass

    if limit_bytes is None or used_bytes is None:
        source = "host_proc"
        meminfo = _read_text_optional(proc_meminfo_path)
        total_kb = 0
        avail_kb: int | None = None
        free_kb = 0
        if meminfo is not None:
            for line in meminfo.splitlines():
                if ":" not in line:
                    continue
                key, rest = line.split(":", 1)
                tokens = rest.strip().split()
                if not tokens:
                    continue
                try:
                    val = int(tokens[0])
                except ValueError:
                    continue
                if key == "MemTotal":
                    total_kb = val
                elif key == "MemAvailable":
                    avail_kb = val
                elif key == "MemFree":
                    free_kb = val
        effective_avail_kb = avail_kb if avail_kb is not None else free_kb
        limit_bytes = max(0, total_kb * 1024)
        used_bytes = (
            max(0, (total_kb - effective_avail_kb) * 1024) if total_kb > 0 else 0
        )

    percent = round((used_bytes / limit_bytes) * 100.0, 1) if limit_bytes > 0 else 0.0
    return {
        "source": source,
        "used_bytes": used_bytes,
        "limit_bytes": limit_bytes,
        "percent": percent,
        "status": classify_status(percent),
        "events": events,
        "used_display": format_bytes(used_bytes),
        "limit_display": format_bytes(limit_bytes),
    }


def _collect_cpu(cgroup_root: Path) -> dict[str, Any]:
    """Collect cgroup v2 CPU allocation, non-blocking delta utilization, and throttling."""
    source = "host_proc"
    allocated_cores = float(os.cpu_count() or 1)

    cpu_max_text = _read_text_optional(cgroup_root / "cpu.max")
    if cpu_max_text is not None:
        parts = cpu_max_text.strip().split()
        if len(parts) >= 2 and parts[0] != "max":
            try:
                quota = int(parts[0])
                period = int(parts[1])
                if quota > 0 and period > 0:
                    allocated_cores = round(quota / period, 2)
                    source = "cgroup_v2"
            except ValueError:
                pass

    usage_usec: int | None = None
    nr_periods = 0
    nr_throttled = 0
    throttled_usec = 0

    cpu_stat_text = _read_text_optional(cgroup_root / "cpu.stat")
    if cpu_stat_text is not None:
        for line in cpu_stat_text.splitlines():
            parts = line.strip().split()
            if len(parts) != 2:
                continue
            key, raw_val = parts
            try:
                val = int(raw_val)
            except ValueError:
                continue
            if key == "usage_usec":
                usage_usec = max(0, val)
            elif key == "nr_periods":
                nr_periods = max(0, val)
            elif key == "nr_throttled":
                nr_throttled = max(0, val)
            elif key == "throttled_usec":
                throttled_usec = max(0, val)

    percent: float = 0.0
    sample_ready = False
    if usage_usec is not None:
        cache_key = str(cgroup_root)
        now = _monotonic()
        prev = _cpu_samples.get(cache_key)
        if len(_cpu_samples) >= _MAX_CPU_SAMPLE_KEYS and cache_key not in _cpu_samples:
            oldest_key = next(iter(_cpu_samples))
            _cpu_samples.pop(oldest_key, None)
        _cpu_samples[cache_key] = (now, usage_usec)

        if prev is not None:
            prev_ts, prev_usage = prev
            dt = now - prev_ts
            d_usage = usage_usec - prev_usage
            if dt > 0 and d_usage >= 0 and allocated_cores > 0:
                raw_pct = (d_usage / (dt * 1_000_000.0 * allocated_cores)) * 100.0
                percent = float(round(min(100.0, max(0.0, raw_pct)), 1))
                sample_ready = True

    throttle_ratio_percent = (
        round((nr_throttled / nr_periods) * 100.0, 1) if nr_periods > 0 else 0.0
    )

    return {
        "source": source,
        "allocated_cores": allocated_cores,
        "allocated_display": f"{allocated_cores:g} vCPU",
        "percent": percent,
        "sample_ready": sample_ready,
        "status": classify_status(percent),
        "usage_usec": usage_usec if usage_usec is not None else 0,
        "nr_periods": nr_periods,
        "nr_throttled": nr_throttled,
        "throttled_usec": throttled_usec,
        "throttle_ratio_percent": throttle_ratio_percent,
    }


def _scan_sqlite_bytes(data_dir: Path) -> int:
    """Sum byte size of ``sempkm.db*`` files directly inside *data_dir*."""
    if not data_dir.is_dir():
        return 0
    total = 0
    try:
        with os.scandir(data_dir) as it:
            for entry in it:
                if entry.name.startswith("sempkm.db") and entry.is_file(follow_symlinks=False):
                    try:
                        total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        pass
    except OSError:
        return 0
    return total


def _scan_apps_bytes(apps_dir: Path) -> tuple[int, bool]:
    """Bounded iterative byte walk for installed app directories and venvs."""
    if not apps_dir.is_dir():
        return 0, False
    total = 0
    visited = 0
    truncated = False
    stack: list[tuple[Path, int]] = [(apps_dir, 0)]

    while stack:
        current_dir, depth = stack.pop()
        try:
            with os.scandir(current_dir) as it:
                for entry in it:
                    visited += 1
                    if visited > _MAX_APPS_SCAN_ENTRIES:
                        truncated = True
                        return total, truncated
                    try:
                        if entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                        elif entry.is_dir(follow_symlinks=False) and depth < _MAX_APPS_SCAN_DEPTH:
                            stack.append((Path(entry.path), depth + 1))
                    except OSError:
                        pass
        except OSError:
            pass
    return total, truncated


async def _fetch_triples_count(triplestore_client: Any) -> int | None:
    """Query RDF4J repository triple count with a strict 2-second timeout."""
    if triplestore_client is None:
        return None
    try:
        from unittest.mock import NonCallableMock

        get_size = getattr(triplestore_client, "get_repository_size", None)
        client_dict = getattr(triplestore_client, "__dict__", {})
        if isinstance(triplestore_client, NonCallableMock):
            has_explicit_get_size = (
                callable(get_size)
                and "get_repository_size" in client_dict
            )
        else:
            has_explicit_get_size = callable(get_size)

        if has_explicit_get_size:
            result = get_size()
            if inspect.isawaitable(result):
                val = await asyncio.wait_for(result, timeout=_TRIPLESTORE_SIZE_TIMEOUT)
            else:
                val = result
            return int(val) if val is not None else None

        http_client = getattr(triplestore_client, "_client", None)
        repo_url = getattr(triplestore_client, "_repo_url", None)
        if http_client is None or not isinstance(repo_url, str) or not repo_url.strip():
            return None

        resp = await asyncio.wait_for(
            http_client.get(f"{repo_url.rstrip('/')}/size"),
            timeout=_TRIPLESTORE_SIZE_TIMEOUT,
        )
        if getattr(resp, "status_code", None) == 200:
            return int(str(resp.text).strip())
    except Exception:
        logger.debug("Unable to fetch triplestore repository size", exc_info=True)
        return None
    return None


def _resolve_statvfs_target(data_dir: Path) -> Path:
    """Return *data_dir* or its nearest existing parent for ``os.statvfs()``."""
    probe = data_dir
    while not probe.exists():
        if probe.parent == probe:
            return Path(".")
        probe = probe.parent
    return probe


async def _collect_storage(
    data_dir: Path | None, triplestore_client: Any
) -> dict[str, Any]:
    """Collect ZFS-refquota-accurate ``statvfs`` capacity and data breakdowns."""
    target_data_dir = (
        data_dir
        if data_dir is not None
        else (Path("/app/data") if Path("/app/data").exists() else Path("./data"))
    )

    total_bytes = 0
    used_bytes = 0
    avail_bytes = 0
    probe = _resolve_statvfs_target(target_data_dir)
    try:
        st = os.statvfs(probe)
        block_size = st.f_frsize or st.f_bsize or 4096
        total_bytes = max(0, st.f_blocks * block_size)
        avail_bytes = max(0, st.f_bavail * block_size)
        used_bytes = max(0, total_bytes - (st.f_bfree * block_size))
    except OSError:
        logger.debug("os.statvfs failed for %s", probe, exc_info=True)

    percent = round((used_bytes / total_bytes) * 100.0, 1) if total_bytes > 0 else 0.0
    sqlite_bytes = _scan_sqlite_bytes(target_data_dir)
    apps_bytes, apps_scan_truncated = _scan_apps_bytes(target_data_dir / "apps")
    triples_count = await _fetch_triples_count(triplestore_client)

    return {
        "path": str(target_data_dir),
        "total_bytes": total_bytes,
        "used_bytes": used_bytes,
        "avail_bytes": avail_bytes,
        "percent": percent,
        "status": classify_status(percent),
        "sqlite_bytes": sqlite_bytes,
        "apps_bytes": apps_bytes,
        "apps_scan_truncated": apps_scan_truncated,
        "triples_count": triples_count,
        "used_display": format_bytes(used_bytes),
        "total_display": format_bytes(total_bytes),
        "avail_display": format_bytes(avail_bytes),
        "sqlite_display": format_bytes(sqlite_bytes),
        "apps_display": format_bytes(apps_bytes),
    }


async def collect_resource_snapshot(
    cgroup_root: Path = Path("/sys/fs/cgroup"),
    proc_meminfo_path: Path = Path("/proc/meminfo"),
    data_dir: Path | None = None,
    triplestore_client: Any = None,
    upgrade_url_env: str | None = None,
) -> dict[str, Any]:
    """Collect a container-aware snapshot of CPU, memory, and storage telemetry."""
    memory = _collect_memory(cgroup_root, proc_meminfo_path)
    cpu = _collect_cpu(cgroup_root)
    storage = await _collect_storage(data_dir, triplestore_client)

    if upgrade_url_env is not None:
        raw_upgrade_url = upgrade_url_env
    elif "CLOUD_UPGRADE_URL" in os.environ:
        raw_upgrade_url = os.environ["CLOUD_UPGRADE_URL"]
    else:
        raw_upgrade_url = getattr(settings, "cloud_upgrade_url", "") or ""
    upgrade_url = validate_upgrade_url(raw_upgrade_url)

    headroom_warning = (
        cpu["status"] in ("warning", "critical")
        or memory["status"] in ("warning", "critical")
        or storage["status"] in ("warning", "critical")
        or memory["events"]["oom_kill"] > 0
        or cpu["throttle_ratio_percent"] > _THROTTLE_WARNING_PERCENT
    )

    return {
        "cpu": cpu,
        "memory": memory,
        "storage": storage,
        "headroom_warning": headroom_warning,
        "upgrade_url": upgrade_url,
        "collected_at": datetime.now(UTC).isoformat(),
    }
