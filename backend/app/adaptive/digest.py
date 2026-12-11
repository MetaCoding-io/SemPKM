"""Weekly Sunday Digest service for Adaptive UI Phase 2 (Storyboard #4).

Synthesizes rare, user-reviewed workspace layout proposals (all ``selected: false``
by default) from ``ViewUsageEvent`` telemetry, ``QueryService`` manual query
history, ``EventStore`` edit frequencies, and existing ``DashboardSpec`` blocks:

- ``add-block`` (``view-embed``): views repeatedly opened in morning/weekday
  sessions that are not yet embedded on a dashboard.
- ``demote-block``: dashboard blocks untouched for >= 30 days, explicitly noting
  ``"It stays reachable under Everything"`` (``/browser/everything``).
- ``add-stat-block`` (``stat-card``): repeatedly run manual SPARQL queries.

Every mutation is validated by ``SpecOracle`` and applied via
``ProvenanceService.apply_and_stamp(..., actor="ai_sunday_digest")`` so
Workspace History provides one-click Revert. State & dismissals persist in
``UserSetting`` (within the 4096-byte value cap) with zero Alembic migrations.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select

from app.adaptive.oracle import SpecOracle, _local_name
from app.adaptive.provenance import ProvenanceAccessError, ProvenanceService
from app.adaptive.telemetry import TelemetryService
from app.auth.models import UserSetting
from app.dashboard.registry import BLOCK_REGISTRY

logger = logging.getLogger(__name__)

_DIGEST_STATE_KEY = "adaptive.digest.state"
_DIGEST_DISMISSED_KEY = "adaptive.digest.dismissed"
_DIGEST_APPLIED_KEY = "adaptive.digest.applied"
_MAX_SETTING_BYTES = 4096
_MAX_CACHE_USERS = 200
_STALE_BLOCK_DAYS = 30
_MAX_DIGEST_PROPOSALS = 5
_MIN_REPEATED_OPENS = 3
_MIN_REPEATED_QUERIES = 3

# Bounded process-local cache keyed by str(user_id)
_DIGEST_CACHE: OrderedDict[str, dict[str, Any]] = OrderedDict()


def _cache_digest(user_id: str, payload: dict[str, Any]) -> None:
    if user_id in _DIGEST_CACHE:
        _DIGEST_CACHE.move_to_end(user_id)
    _DIGEST_CACHE[user_id] = payload
    while len(_DIGEST_CACHE) > _MAX_CACHE_USERS:
        _DIGEST_CACHE.popitem(last=False)


def _parse_iso_dt(raw: str | None) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _stable_id(prefix: str, *parts: str) -> str:
    raw = "|".join(parts).encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()[:12]
    return f"{prefix}-{digest}"


def _next_gridstack_y(blocks: list[dict[str, Any]]) -> int:
    max_y = 0
    for b in blocks:
        if isinstance(b, dict) and "y" in b and "h" in b:
            try:
                max_y = max(max_y, int(b.get("y", 0)) + int(b.get("h", 4)))
            except (TypeError, ValueError):
                continue
    return max_y


def _block_display_label(block: dict[str, Any], idx: int) -> str:
    cfg = block.get("config") or {}
    for k in ("title", "label", "text", "spec_iri", "object_iri", "target_class"):
        val = cfg.get(k)
        if isinstance(val, str) and val.strip():
            s = val.strip()
            if s.startswith(("http://", "https://", "urn:")):
                return _local_name(s)
            return s
    btype = str(block.get("type") or "block")
    return f"{btype} #{idx + 1}"


def _extract_stat_query(raw_query: str) -> str:
    """Convert a repeated SELECT query into a valid stat-card COUNT query when needed."""
    q = raw_query.strip()
    if not q:
        return q
    if re.search(r"\bCOUNT\s*\(", q, re.IGNORECASE):
        return q
    # Preserve PREFIX declarations and extract outer WHERE { ... }
    prefix_lines = re.findall(
        r"^\s*PREFIX\s+[A-Za-z0-9_.-]*:\s*<[^>]+>", q, re.IGNORECASE | re.MULTILINE
    )
    where_match = re.search(r"\bWHERE\s*\{", q, re.IGNORECASE)
    if not where_match:
        return q
    start = where_match.end() - 1
    depth = 0
    in_quote: str | None = None
    in_iri = False
    end = -1
    i = start
    while i < len(q):
        ch = q[i]
        if in_quote:
            if ch == "\\" and i + 1 < len(q):
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
            i += 1
            continue
        if in_iri:
            if ch == ">":
                in_iri = False
            i += 1
            continue
        if ch in ('"', "'"):
            in_quote = ch
        elif ch == "<":
            in_iri = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = i
                break
        i += 1
    if end == -1:
        return q
    where_body = q[start + 1 : end].strip()
    if not where_body:
        return q
    # Determine primary variable in SELECT if present
    sel_match = re.search(r"\bSELECT\s+(?:DISTINCT\s+)?(\?[A-Za-z0-9_]+)", q, re.IGNORECASE)
    target_var = sel_match.group(1) if sel_match else "*"
    prefix_block = "\n".join(prefix_lines)
    count_expr = f"COUNT(DISTINCT {target_var})" if target_var != "*" else "COUNT(*)"
    if prefix_block:
        return f"{prefix_block}\nSELECT ({count_expr} AS ?count) WHERE {{\n  {where_body}\n}}"
    return f"SELECT ({count_expr} AS ?count) WHERE {{\n  {where_body}\n}}"


def _infer_stat_label(query_text: str, explicit_label: str | None = None) -> str:
    if explicit_label and explicit_label.strip():
        return explicit_label.strip()
    low = query_text.lower()
    if "overdue" in low:
        return "Overdue items"
    m = re.search(r"\ba\s+(?:[A-Za-z0-9_-]+:([A-Za-z0-9_]+)|<[^>]*[/#:]([A-Za-z0-9_]+)>)", query_text)
    if m:
        cls_name = m.group(1) or m.group(2)
        if cls_name:
            return f"{cls_name} count"
    return "Query count"


@dataclass
class DigestProposal:
    """Single actionable proposal inside a Weekly Sunday Digest."""

    proposal_id: str
    action_type: str  # "add-block" | "demote-block" | "add-stat-block"
    title: str
    reason: str
    target_dashboard_id: str
    target_dashboard_name: str
    before_summary: str
    after_summary: str
    selected: bool = False  # Non-negotiable: ALWAYS False by default
    block: dict[str, Any] | None = None
    demote_block_index: int | None = None
    demote_block_label: str | None = None
    demote_block_spec_iri: str | None = None
    reachability_note: str = ""
    evidence_event_iris: list[str] = field(default_factory=list)
    applied: bool = False
    dismissed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "proposal_id": self.proposal_id,
            "action_type": self.action_type,
            "title": self.title,
            "reason": self.reason,
            "selected": False if not self.applied else self.selected,
            "target_dashboard_id": self.target_dashboard_id,
            "target_dashboard_name": self.target_dashboard_name,
            "before_summary": self.before_summary,
            "after_summary": self.after_summary,
            "block": self.block,
            "demote_block_index": self.demote_block_index,
            "demote_block_label": self.demote_block_label,
            "demote_block_spec_iri": self.demote_block_spec_iri,
            "reachability_note": self.reachability_note,
            "evidence_event_iris": self.evidence_event_iris,
            "applied": self.applied,
            "dismissed": self.dismissed,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DigestProposal":
        return cls(
            proposal_id=str(data.get("proposal_id") or ""),
            action_type=str(data.get("action_type") or "add-block"),
            title=str(data.get("title") or ""),
            reason=str(data.get("reason") or ""),
            target_dashboard_id=str(data.get("target_dashboard_id") or ""),
            target_dashboard_name=str(data.get("target_dashboard_name") or ""),
            before_summary=str(data.get("before_summary") or ""),
            after_summary=str(data.get("after_summary") or ""),
            selected=bool(data.get("selected", False)),
            block=data.get("block"),
            demote_block_index=data.get("demote_block_index"),
            demote_block_label=data.get("demote_block_label"),
            demote_block_spec_iri=data.get("demote_block_spec_iri"),
            reachability_note=str(data.get("reachability_note") or ""),
            evidence_event_iris=list(data.get("evidence_event_iris") or []),
            applied=bool(data.get("applied", False)),
            dismissed=bool(data.get("dismissed", False)),
        )


def _serialize_digest_for_setting(
    payload: dict[str, Any], *, max_bytes: int = _MAX_SETTING_BYTES
) -> str:
    """Serialize digest payload to JSON guaranteed <= *max_bytes*."""

    def _fits(s: str) -> bool:
        return len(s.encode("utf-8")) <= max_bytes and len(s) <= max_bytes

    compact = {
        "digest_id": payload.get("digest_id", ""),
        "generated_at": payload.get("generated_at", ""),
        "lookback_days": payload.get("lookback_days", 7),
        "proposals": [dict(p) for p in (payload.get("proposals") or [])],
    }
    raw = json.dumps(compact, ensure_ascii=False, separators=(",", ":"))
    if _fits(raw):
        return raw

    # Trim evidence lists and long reason strings
    for p in compact["proposals"]:
        p["evidence_event_iris"] = (p.get("evidence_event_iris") or [])[:3]
        if isinstance(p.get("reason"), str) and len(p["reason"]) > 180:
            p["reason"] = p["reason"][:177] + "..."
    raw = json.dumps(compact, ensure_ascii=False, separators=(",", ":"))
    if _fits(raw):
        return raw

    # Trim long query text in stat-card / summaries if still large
    for p in compact["proposals"]:
        p["evidence_event_iris"] = []
        p["before_summary"] = str(p.get("before_summary") or "")[:90]
        p["after_summary"] = str(p.get("after_summary") or "")[:90]
    raw = json.dumps(compact, ensure_ascii=False, separators=(",", ":"))
    if _fits(raw):
        return raw

    while len(compact["proposals"]) > 1 and not _fits(raw):
        compact["proposals"].pop()
        raw = json.dumps(compact, ensure_ascii=False, separators=(",", ":"))
    if _fits(raw):
        return raw

    # Last resort: store minimal header
    minimal = {
        "digest_id": compact["digest_id"],
        "generated_at": compact["generated_at"],
        "lookback_days": compact["lookback_days"],
        "proposals": [],
    }
    return json.dumps(minimal, ensure_ascii=False, separators=(",", ":"))


class DigestService:
    """Synthesizes, persists, applies, and dismisses Weekly Sunday Digest batches."""

    def __init__(
        self,
        *,
        session_factory=None,
        oracle: SpecOracle | None = None,
        provenance_service: ProvenanceService | None = None,
        telemetry_service: TelemetryService | None = None,
        dashboard_service=None,
        view_spec_service=None,
        query_service=None,
        triplestore_client=None,
    ) -> None:
        self._session_factory = session_factory
        self._oracle = oracle or SpecOracle(
            triplestore_client=triplestore_client,
            view_spec_service=view_spec_service,
            dashboard_service=dashboard_service,
        )
        self._provenance = provenance_service
        self._telemetry = telemetry_service
        self._dashboard_service = dashboard_service
        self._view_spec_service = view_spec_service
        self._query_service = query_service
        self._client = triplestore_client

    # ------------------------------------------------------------------
    # UserSetting persistence helpers (<= 4096 bytes)
    # ------------------------------------------------------------------

    async def _read_setting_json(self, user_id: uuid.UUID, key: str, default: Any) -> Any:
        if self._session_factory is None:
            return default
        try:
            async with self._session_factory() as session:
                res = await session.execute(
                    select(UserSetting).where(
                        UserSetting.user_id == user_id,
                        UserSetting.key == key,
                    )
                )
                row = res.scalar_one_or_none()
                if row and row.value:
                    return json.loads(row.value)
        except Exception:
            logger.warning("DigestService failed reading UserSetting %s", key, exc_info=True)
        return default

    async def _write_setting_raw(self, user_id: uuid.UUID, key: str, raw: str) -> None:
        if self._session_factory is None:
            return
        if len(raw.encode("utf-8")) > _MAX_SETTING_BYTES:
            raise ValueError(f"UserSetting '{key}' exceeds {_MAX_SETTING_BYTES} bytes")
        async with self._session_factory() as session:
            res = await session.execute(
                select(UserSetting).where(
                    UserSetting.user_id == user_id,
                    UserSetting.key == key,
                )
            )
            row = res.scalar_one_or_none()
            if row is None:
                session.add(UserSetting(user_id=user_id, key=key, value=raw))
            else:
                row.value = raw
            await session.commit()

    async def _get_id_set(self, user_id: uuid.UUID, key: str) -> list[str]:
        val = await self._read_setting_json(user_id, key, [])
        if isinstance(val, list):
            return [str(x) for x in val if x]
        return []

    async def _append_ids(self, user_id: uuid.UUID, key: str, new_ids: list[str]) -> list[str]:
        existing = await self._get_id_set(user_id, key)
        merged = list(existing)
        for pid in new_ids:
            if pid and pid not in merged:
                merged.append(pid)
        merged = merged[-100:]
        raw = json.dumps(merged, separators=(",", ":"))
        while len(raw.encode("utf-8")) > _MAX_SETTING_BYTES and len(merged) > 1:
            merged.pop(0)
            raw = json.dumps(merged, separators=(",", ":"))
        await self._write_setting_raw(user_id, key, raw)
        return merged

    # ------------------------------------------------------------------
    # Evidence gathering & synthesis
    # ------------------------------------------------------------------

    async def _load_user_dashboards(self, user_id: uuid.UUID) -> list[Any]:
        if self._dashboard_service is None:
            return []
        try:
            return await self._dashboard_service.list_for_user(user_id)
        except Exception:
            logger.warning("DigestService failed loading dashboards", exc_info=True)
            return []

    async def _load_view_labels(self) -> dict[str, tuple[str, str]]:
        """Return ``{spec_iri: (label, renderer_type)}`` from ViewSpecService."""
        out: dict[str, tuple[str, str]] = {}
        if self._view_spec_service is None:
            return out
        try:
            specs = await self._view_spec_service.get_all_view_specs()
            for sp in specs:
                out[sp.spec_iri] = (sp.label or _local_name(sp.spec_iri), sp.renderer_type or "table")
        except Exception:
            logger.warning("DigestService failed loading view specs", exc_info=True)
        return out

    async def _count_recent_events(self, lookback_dt: datetime) -> int:
        """Count recent EventStore write events within lookback window (optional)."""
        if self._client is None:
            return 0
        sparql = """PREFIX sempkm: <urn:sempkm:>
PREFIX prov: <http://www.w3.org/ns/prov#>
SELECT ?event ?ts WHERE {
  GRAPH ?event {
    ?event a sempkm:Event ;
           prov:startedAtTime ?ts .
  }
  FILTER(STRSTARTS(STR(?event), "urn:sempkm:event:"))
}
ORDER BY DESC(?ts)
LIMIT 100"""
        try:
            res = await self._client.query(sparql)
            bindings = res.get("results", {}).get("bindings", [])
        except Exception:
            return 0
        cnt = 0
        for b in bindings:
            dt = _parse_iso_dt(b.get("ts", {}).get("value"))
            if dt and dt >= lookback_dt:
                cnt += 1
        return cnt

    async def get_digest(
        self,
        user_id: uuid.UUID,
        *,
        lookback_days: int = 7,
        refresh: bool = False,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Return or synthesize the current Weekly Sunday Digest for *user_id*."""
        uid_str = str(user_id)
        dismissed_ids = set(await self._get_id_set(user_id, _DIGEST_DISMISSED_KEY))
        applied_ids = set(await self._get_id_set(user_id, _DIGEST_APPLIED_KEY))

        if not refresh:
            cached = _DIGEST_CACHE.get(uid_str)
            if cached is not None and cached.get("lookback_days") == lookback_days:
                proposals = self._filter_and_mark(
                    [DigestProposal.from_dict(p) for p in cached.get("proposals", [])],
                    dismissed_ids,
                    applied_ids,
                )
                return self._build_response(
                    digest_id=cached.get("digest_id", ""),
                    generated_at=cached.get("generated_at", ""),
                    lookback_days=lookback_days,
                    proposals=proposals,
                    dismissed_ids=sorted(dismissed_ids),
                )

        current_now = now or datetime.now(timezone.utc)
        lookback_dt = current_now - timedelta(days=lookback_days)

        dashboards = await self._load_user_dashboards(user_id)
        view_labels = await self._load_view_labels()
        events = []
        if self._telemetry is not None:
            try:
                events = await self._telemetry.list_events(user_id, limit=1000)
            except Exception:
                events = []

        # Recent EventStore edit count for context
        recent_edits = await self._count_recent_events(lookback_dt)

        proposals: list[DigestProposal] = []

        # Pick target dashboards
        morning_dash = next(
            (d for d in dashboards if "morning" in (d.name or "").lower()), None
        )
        home_dash = next(
            (d for d in dashboards if "home" in (d.name or "").lower()), None
        )
        default_dash = home_dash or (dashboards[0] if dashboards else None)

        # Collect existing view-embed spec IRIs and stat-card queries per dashboard
        embedded_views_by_dash: dict[str, set[str]] = {}
        stat_queries_by_dash: dict[str, set[str]] = {}
        for d in dashboards:
            vset: set[str] = set()
            qset: set[str] = set()
            for blk in d.blocks or []:
                if not isinstance(blk, dict):
                    continue
                cfg = blk.get("config") or {}
                if blk.get("type") == "view-embed" and cfg.get("spec_iri"):
                    vset.add(str(cfg["spec_iri"]))
                if blk.get("type") in ("stat-card", "sparql-result") and cfg.get("query"):
                    qset.add(re.sub(r"\s+", " ", str(cfg["query"]).strip()))
            embedded_views_by_dash[d.id] = vset
            stat_queries_by_dash[d.id] = qset

        # ------------------------------------------------------------------
        # 1. add-block (view-embed) for repeatedly opened views
        # ------------------------------------------------------------------
        view_stats: dict[str, dict[str, Any]] = {}
        for ev in events:
            if ev.target_kind != "view_spec" or ev.event_type not in ("open", "dwell"):
                continue
            ev_dt = _parse_iso_dt(ev.created_at)
            if ev_dt is not None and ev_dt < lookback_dt:
                continue
            bucket = view_stats.setdefault(
                ev.target_id,
                {
                    "count": 0,
                    "morning_count": 0,
                    "weekdays": set(),
                    "event_iris": [],
                    "renderer_type": (ev.metadata or {}).get("renderer_type") or "",
                    "label": (ev.metadata or {}).get("label") or "",
                },
            )
            bucket["count"] += 1
            if ev_dt is not None:
                if ev_dt.hour < 12:
                    bucket["morning_count"] += 1
                if ev_dt.weekday() < 5:
                    bucket["weekdays"].add(ev_dt.date().isoformat())
            if len(bucket["event_iris"]) < 5:
                bucket["event_iris"].append(f"urn:sempkm:telemetry:{ev.id}")

        ranked_views = sorted(
            view_stats.items(),
            key=lambda kv: (kv[1]["morning_count"], kv[1]["count"]),
            reverse=True,
        )
        for spec_iri, st in ranked_views:
            if len(proposals) >= _MAX_DIGEST_PROPOSALS:
                break
            if st["count"] < _MIN_REPEATED_OPENS:
                continue
            target_dash = (
                morning_dash
                if (st["morning_count"] >= 2 and morning_dash is not None)
                else default_dash
            )
            if target_dash is not None and spec_iri in embedded_views_by_dash.get(target_dash.id, set()):
                continue

            vlabel, vrenderer = view_labels.get(spec_iri, ("", ""))
            label = st["label"] or vlabel or _local_name(spec_iri)
            renderer = st["renderer_type"] or vrenderer or "table"
            if renderer not in ("table", "card", "graph", "kanban", "calendar", "map", "timeline"):
                renderer = "table"

            dash_id = target_dash.id if target_dash is not None else "__create_home__"
            dash_name = target_dash.name if target_dash is not None else "Home"
            cur_blocks = list(target_dash.blocks or []) if target_dash is not None else []
            block: dict[str, Any] = {
                "type": "view-embed",
                "config": {
                    "spec_iri": spec_iri,
                    "renderer_type": renderer,
                    "title": label,
                },
            }
            if target_dash is None or target_dash.layout == "gridstack":
                block.update({"x": 0, "y": _next_gridstack_y(cur_blocks), "w": 6, "h": 4})

            if st["morning_count"] >= 2:
                reason = (
                    f"You opened '{label}' before 12:00 {st['morning_count']} times "
                    f"across {max(1, len(st['weekdays']))} weekday(s) in the last {lookback_days} days."
                )
            else:
                reason = (
                    f"You opened '{label}' {st['count']} times in the last {lookback_days} days."
                )
            if recent_edits:
                reason += f" ({recent_edits} recent workspace edits recorded.)"

            pid = _stable_id("dig-add", uid_str, dash_id, spec_iri)
            proposals.append(
                DigestProposal(
                    proposal_id=pid,
                    action_type="add-block",
                    title=f"Add {label} to your {dash_name} layout",
                    reason=reason,
                    selected=False,
                    target_dashboard_id=dash_id,
                    target_dashboard_name=dash_name,
                    before_summary=f"{dash_name}: {len(cur_blocks)} block(s) (no {label})",
                    after_summary=f"{dash_name}: {len(cur_blocks) + 1} block(s) (+ {label} view-embed)",
                    block=block,
                    evidence_event_iris=st["event_iris"],
                )
            )
            if len([p for p in proposals if p.action_type == "add-block"]) >= 2:
                break

        # ------------------------------------------------------------------
        # 2. demote-block for dashboard blocks untouched >= 30 days
        # ------------------------------------------------------------------
        # Build last-seen timestamp map across telemetry
        last_seen_map: dict[str, datetime] = {}
        first_seen_map: dict[str, datetime] = {}
        for ev in events:
            ev_dt = _parse_iso_dt(ev.created_at)
            if ev_dt is None:
                continue
            tid = ev.target_id
            if tid not in last_seen_map or ev_dt > last_seen_map[tid]:
                last_seen_map[tid] = ev_dt
            if tid not in first_seen_map or ev_dt < first_seen_map[tid]:
                first_seen_map[tid] = ev_dt

        for dash in dashboards:
            if len(proposals) >= _MAX_DIGEST_PROPOSALS:
                break
            dash_blocks = list(dash.blocks or [])
            dash_updated = _parse_iso_dt(dash.updated_at or dash.created_at)
            for idx, blk in enumerate(dash_blocks):
                if len(proposals) >= _MAX_DIGEST_PROPOSALS:
                    break
                if not isinstance(blk, dict):
                    continue
                cfg = blk.get("config") or {}
                candidate_keys = [
                    f"{dash.id}:{idx}",
                    str(blk.get("id") or "").strip(),
                    str(cfg.get("spec_iri") or "").strip(),
                    str(cfg.get("object_iri") or "").strip(),
                    str(cfg.get("title") or "").strip(),
                    str(cfg.get("label") or "").strip(),
                ]
                seen_dts = [last_seen_map[k] for k in candidate_keys if k and k in last_seen_map]
                latest_dt = max(seen_dts) if seen_dts else None
                if latest_dt is None:
                    # Only treat untouched blocks with no telemetry as stale if the dashboard itself is >= 30 days old
                    if dash_updated is None or (current_now - dash_updated).days < _STALE_BLOCK_DAYS:
                        continue
                    days_idle = (current_now - dash_updated).days
                else:
                    days_idle = (current_now - latest_dt).days
                    if days_idle < _STALE_BLOCK_DAYS:
                        continue

                blk_label = _block_display_label(blk, idx)
                spec_iri_val = str(cfg.get("spec_iri") or "")
                pid = _stable_id("dig-demote", uid_str, dash.id, str(idx), blk_label)
                proposals.append(
                    DigestProposal(
                        proposal_id=pid,
                        action_type="demote-block",
                        title=f"Hide the {blk_label} block on {dash.name}",
                        reason=f"Not opened in {days_idle} days. It stays reachable under Everything.",
                        selected=False,
                        target_dashboard_id=dash.id,
                        target_dashboard_name=dash.name,
                        before_summary=f"{dash.name}: {len(dash_blocks)} block(s) including {blk_label}",
                        after_summary=f"{dash.name}: {max(0, len(dash_blocks) - 1)} block(s) ({blk_label} hidden; stays reachable under Everything)",
                        demote_block_index=idx,
                        demote_block_label=blk_label,
                        demote_block_spec_iri=spec_iri_val or None,
                        reachability_note="It stays reachable under Everything",
                    )
                )

        # ------------------------------------------------------------------
        # 3. add-stat-block (stat-card) for repeatedly run manual queries
        # ------------------------------------------------------------------
        query_counts: dict[str, dict[str, Any]] = {}
        for ev in events:
            if ev.event_type != "query":
                continue
            ev_dt = _parse_iso_dt(ev.created_at)
            if ev_dt is not None and ev_dt < lookback_dt:
                continue
            meta = ev.metadata or {}
            raw_q = str(meta.get("query") or "").strip()
            if not raw_q and ev.target_id.strip().upper().startswith(("SELECT", "PREFIX")):
                raw_q = ev.target_id.strip()
            if not raw_q:
                continue
            norm_q = re.sub(r"\s+", " ", raw_q)
            bucket = query_counts.setdefault(
                norm_q,
                {
                    "raw_query": raw_q,
                    "count": 0,
                    "label": str(meta.get("label") or "").strip(),
                    "event_iris": [],
                },
            )
            bucket["count"] += 1
            if not bucket["label"] and meta.get("label"):
                bucket["label"] = str(meta.get("label")).strip()
            if len(bucket["event_iris"]) < 5:
                bucket["event_iris"].append(f"urn:sempkm:telemetry:{ev.id}")

        if self._query_service is not None:
            try:
                history_rows = await self._query_service.get_history(user_id, limit=100)
                for h in history_rows:
                    ev_dt = _parse_iso_dt(getattr(h, "executed_at", ""))
                    if ev_dt is not None and ev_dt < lookback_dt:
                        continue
                    raw_q = str(getattr(h, "query_text", "") or "").strip()
                    if not raw_q:
                        continue
                    norm_q = re.sub(r"\s+", " ", raw_q)
                    bucket = query_counts.setdefault(
                        norm_q,
                        {"raw_query": raw_q, "count": 0, "label": "", "event_iris": []},
                    )
                    bucket["count"] += 1
            except Exception:
                logger.debug("QueryService history check skipped in DigestService", exc_info=True)

        ranked_queries = sorted(
            query_counts.items(), key=lambda kv: kv[1]["count"], reverse=True
        )
        for _norm_q, qdata in ranked_queries:
            if len(proposals) >= _MAX_DIGEST_PROPOSALS:
                break
            if qdata["count"] < _MIN_REPEATED_QUERIES:
                continue
            stat_query = _extract_stat_query(qdata["raw_query"])
            stat_label = _infer_stat_label(qdata["raw_query"], qdata.get("label"))
            target_dash = default_dash
            dash_id = target_dash.id if target_dash is not None else "__create_home__"
            dash_name = target_dash.name if target_dash is not None else "Home"
            cur_blocks = list(target_dash.blocks or []) if target_dash is not None else []
            norm_stat_q = re.sub(r"\s+", " ", stat_query.strip())
            if target_dash is not None and norm_stat_q in stat_queries_by_dash.get(target_dash.id, set()):
                continue

            stat_block: dict[str, Any] = {
                "type": "stat-card",
                "config": {
                    "query": stat_query,
                    "label": stat_label,
                    "icon": "hash",
                    "color": "#0f766e",
                },
            }
            if target_dash is None or target_dash.layout == "gridstack":
                stat_block.update({"x": 0, "y": _next_gridstack_y(cur_blocks), "w": 3, "h": 2})

            # Validate candidate block via registry & oracle before proposing
            try:
                BLOCK_REGISTRY.validate_block(stat_block)
            except ValueError:
                continue

            pid = _stable_id("dig-stat", uid_str, dash_id, norm_stat_q)
            proposals.append(
                DigestProposal(
                    proposal_id=pid,
                    action_type="add-stat-block",
                    title=f"Add a {stat_label} stat card to {dash_name}",
                    reason=f"You ran this manual query {qdata['count']} times in the last {lookback_days} days.",
                    selected=False,
                    target_dashboard_id=dash_id,
                    target_dashboard_name=dash_name,
                    before_summary=f"{dash_name}: {len(cur_blocks)} block(s)",
                    after_summary=f"{dash_name}: {len(cur_blocks) + 1} block(s) (+ {stat_label} stat-card)",
                    block=stat_block,
                    evidence_event_iris=qdata["event_iris"],
                )
            )

        proposals = proposals[:_MAX_DIGEST_PROPOSALS]
        generated_at = current_now.isoformat()
        digest_id = _stable_id("digest", uid_str, generated_at[:10], *(p.proposal_id for p in proposals))

        cache_payload = {
            "digest_id": digest_id,
            "generated_at": generated_at,
            "lookback_days": lookback_days,
            "proposals": [p.to_dict() for p in proposals],
        }
        _cache_digest(uid_str, cache_payload)
        try:
            raw_state = _serialize_digest_for_setting(cache_payload)
            await self._write_setting_raw(user_id, _DIGEST_STATE_KEY, raw_state)
        except Exception:
            logger.warning("Failed persisting digest state to UserSetting", exc_info=True)

        active_proposals = self._filter_and_mark(proposals, dismissed_ids, applied_ids)
        return self._build_response(
            digest_id=digest_id,
            generated_at=generated_at,
            lookback_days=lookback_days,
            proposals=active_proposals,
            dismissed_ids=sorted(dismissed_ids),
        )

    @staticmethod
    def _filter_and_mark(
        proposals: list[DigestProposal],
        dismissed_ids: set[str],
        applied_ids: set[str],
    ) -> list[DigestProposal]:
        out: list[DigestProposal] = []
        for p in proposals:
            if p.proposal_id in dismissed_ids:
                continue
            p.applied = p.proposal_id in applied_ids
            p.selected = False  # Always Off by default
            out.append(p)
        return out

    @staticmethod
    def _build_response(
        *,
        digest_id: str,
        generated_at: str,
        lookback_days: int,
        proposals: list[DigestProposal],
        dismissed_ids: list[str],
    ) -> dict[str, Any]:
        unreviewed = [p for p in proposals if not p.applied and not p.dismissed]
        return {
            "digest_id": digest_id,
            "generated_at": generated_at,
            "lookback_days": lookback_days,
            "proposals": [p.to_dict() for p in proposals],
            "dismissed": dismissed_ids,
            "has_unreviewed": len(unreviewed) > 0,
        }

    # ------------------------------------------------------------------
    # Apply & Dismiss
    # ------------------------------------------------------------------

    async def apply_digest(
        self,
        user_id: uuid.UUID,
        proposal_ids: list[str],
        *,
        lookback_days: int = 7,
    ) -> dict[str, Any]:
        """Validate and apply selected digest proposals via SpecOracle & ProvenanceService."""
        cleaned_ids = list(
            dict.fromkeys(str(pid).strip() for pid in (proposal_ids or []) if str(pid).strip())
        )
        if not cleaned_ids:
            raise ValueError("Select at least one digest proposal to apply.")

        if self._provenance is None:
            raise RuntimeError("ProvenanceService is not available")
        if self._dashboard_service is None:
            raise RuntimeError("DashboardService is not available")

        # Load current digest proposals (from cache, UserSetting, or fresh synthesis)
        uid_str = str(user_id)
        cached = _DIGEST_CACHE.get(uid_str)
        if cached is None:
            stored = await self._read_setting_json(user_id, _DIGEST_STATE_KEY, None)
            if isinstance(stored, dict) and stored.get("proposals"):
                cached = stored
                _cache_digest(uid_str, cached)
        if cached is None:
            digest = await self.get_digest(user_id, lookback_days=lookback_days)
            prop_list = [DigestProposal.from_dict(p) for p in digest["proposals"]]
        else:
            prop_list = [DigestProposal.from_dict(p) for p in cached.get("proposals", [])]

        dismissed_ids = set(await self._get_id_set(user_id, _DIGEST_DISMISSED_KEY))
        applied_ids = set(await self._get_id_set(user_id, _DIGEST_APPLIED_KEY))
        prop_list = [
            p
            for p in prop_list
            if p.proposal_id not in dismissed_ids and p.proposal_id not in applied_ids
        ]

        prop_by_id = {p.proposal_id: p for p in prop_list}
        missing = [pid for pid in cleaned_ids if pid not in prop_by_id]
        if missing:
            raise KeyError(f"Digest proposal(s) not found: {', '.join(missing)}")

        # Sort demote-block proposals descending by demote_block_index so popping
        # higher indices never shifts lower indices within the same batch.
        demote_ids = [
            pid for pid in cleaned_ids if prop_by_id[pid].action_type == "demote-block"
        ]
        demote_ids.sort(
            key=lambda pid: (
                prop_by_id[pid].demote_block_index
                if isinstance(prop_by_id[pid].demote_block_index, int)
                and not isinstance(prop_by_id[pid].demote_block_index, bool)
                else -1
            ),
            reverse=True,
        )
        demote_iter = iter(demote_ids)
        ordered_ids = [
            next(demote_iter)
            if prop_by_id[pid].action_type == "demote-block"
            else pid
            for pid in cleaned_ids
        ]

        schema = await self._oracle.load_live_schema(user_id=user_id)
        applied_results: list[dict[str, Any]] = []
        provenance_records: list[dict[str, Any]] = []
        newly_applied_ids: list[str] = []
        popped_indices_by_dash: dict[str, list[int]] = {}

        for pid in ordered_ids:
            prop = prop_by_id[pid]
            dash_id = prop.target_dashboard_id

            if dash_id == "__create_home__":
                new_blocks = [dict(prop.block)] if prop.block else []
                candidate_spec = {
                    "name": prop.target_dashboard_name or "Home",
                    "description": "Created from Weekly Sunday Digest",
                    "layout": "gridstack",
                    "blocks": new_blocks,
                }
                oracle_res = await self._oracle.validate_spec(
                    "dashboard_spec", candidate_spec, schema=schema, dry_run=False, user_id=user_id
                )
                if not oracle_res.valid:
                    msgs = "; ".join(i.message for i in oracle_res.issues if i.severity == "error")
                    raise ValueError(f"SpecOracle rejected digest dashboard change: {msgs}")

                prov_rec = await self._provenance.apply_and_stamp(
                    user_id=user_id,
                    spec_kind="dashboard_spec",
                    operation="create",
                    actor="ai_sunday_digest",
                    evidence_event_iris=list(prop.evidence_event_iris),
                    reason=f"{prop.title}: {prop.reason}",
                    spec=candidate_spec,
                )
                # Update target_dashboard_id for any subsequent proposals in same batch
                for other in prop_list:
                    if other.target_dashboard_id == "__create_home__":
                        other.target_dashboard_id = prov_rec.spec_id
                applied_results.append({"proposal_id": pid, "dashboard_id": prov_rec.spec_id, "action_type": prop.action_type})
                provenance_records.append(prov_rec.to_dict())
                newly_applied_ids.append(pid)
                continue

            try:
                did = uuid.UUID(dash_id)
            except ValueError as exc:
                raise ValueError(f"Invalid target dashboard ID: {dash_id}") from exc

            dash = await self._dashboard_service.get(did)
            if dash is None:
                raise KeyError(f"Target dashboard not found: {dash_id}")
            if dash.user_id != str(user_id):
                raise ProvenanceAccessError("Target dashboard is owned by another user")

            prior_spec = {
                "id": dash.id,
                "name": dash.name,
                "description": dash.description,
                "layout": dash.layout,
                "blocks": list(dash.blocks or []),
            }
            blocks = [dict(b) for b in (dash.blocks or [])]

            if prop.action_type in ("add-block", "add-stat-block"):
                if not prop.block:
                    raise ValueError(f"Proposal '{pid}' is missing block payload")
                new_block = dict(prop.block)
                if dash.layout == "gridstack":
                    new_block.setdefault("x", 0)
                    new_block["y"] = _next_gridstack_y(blocks)
                    new_block.setdefault("w", 3 if prop.action_type == "add-stat-block" else 6)
                    new_block.setdefault("h", 2 if prop.action_type == "add-stat-block" else 4)
                blocks.append(new_block)
            elif prop.action_type == "demote-block":
                removed = False
                if prop.demote_block_spec_iri:
                    for i, b in enumerate(blocks):
                        cfg = b.get("config") or {}
                        if cfg.get("spec_iri") == prop.demote_block_spec_iri:
                            blocks.pop(i)
                            popped_indices_by_dash.setdefault(dash.id, []).append(
                                prop.demote_block_index
                                if isinstance(prop.demote_block_index, int)
                                and not isinstance(prop.demote_block_index, bool)
                                else i
                            )
                            removed = True
                            break
                if (
                    not removed
                    and isinstance(prop.demote_block_index, int)
                    and not isinstance(prop.demote_block_index, bool)
                ):
                    adj_idx = prop.demote_block_index - sum(
                        1
                        for pi in popped_indices_by_dash.get(dash.id, [])
                        if pi < prop.demote_block_index
                    )
                    if 0 <= adj_idx < len(blocks):
                        blocks.pop(adj_idx)
                        popped_indices_by_dash.setdefault(dash.id, []).append(
                            prop.demote_block_index
                        )
                        removed = True
                if not removed and prop.demote_block_label:
                    for i, b in enumerate(blocks):
                        if _block_display_label(b, i) == prop.demote_block_label:
                            blocks.pop(i)
                            popped_indices_by_dash.setdefault(dash.id, []).append(
                                prop.demote_block_index
                                if isinstance(prop.demote_block_index, int)
                                and not isinstance(prop.demote_block_index, bool)
                                else i
                            )
                            removed = True
                            break
                if not removed:
                    raise ValueError(f"Target block for demote proposal '{pid}' no longer exists on '{dash.name}'")
            else:
                raise ValueError(f"Unsupported digest action_type: {prop.action_type}")

            mutated_spec = {
                "name": dash.name,
                "description": dash.description,
                "layout": dash.layout,
                "blocks": blocks,
            }
            oracle_res = await self._oracle.validate_spec(
                "dashboard_spec", mutated_spec, schema=schema, dry_run=False, user_id=user_id
            )
            if not oracle_res.valid:
                msgs = "; ".join(i.message for i in oracle_res.issues if i.severity == "error")
                raise ValueError(f"SpecOracle rejected digest dashboard change: {msgs}")

            prov_rec = await self._provenance.apply_and_stamp(
                user_id=user_id,
                spec_kind="dashboard_spec",
                spec_id=dash.id,
                operation="update",
                actor="ai_sunday_digest",
                evidence_event_iris=list(prop.evidence_event_iris),
                reason=f"{prop.title}: {prop.reason}",
                spec={"blocks": blocks},
                previous_spec=prior_spec,
            )
            applied_results.append({
                "proposal_id": pid,
                "dashboard_id": dash.id,
                "action_type": prop.action_type,
                "provenance_id": prov_rec.id,
            })
            provenance_records.append(prov_rec.to_dict())
            newly_applied_ids.append(pid)

        await self._append_ids(user_id, _DIGEST_APPLIED_KEY, newly_applied_ids)
        return {
            "status": "applied",
            "applied_count": len(applied_results),
            "applied": applied_results,
            "provenance_records": provenance_records,
        }

    async def dismiss_digest(
        self,
        user_id: uuid.UUID,
        proposal_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Dismiss specific proposal IDs or all current digest proposals for *user_id*."""
        targets = [str(p).strip() for p in (proposal_ids or []) if str(p).strip()]
        if not targets:
            digest = await self.get_digest(user_id)
            targets = [p["proposal_id"] for p in digest.get("proposals", []) if p.get("proposal_id")]

        dismissed = await self._append_ids(user_id, _DIGEST_DISMISSED_KEY, targets)
        return {
            "status": "dismissed",
            "dismissed_ids": targets,
            "all_dismissed": dismissed,
        }
