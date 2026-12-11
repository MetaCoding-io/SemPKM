#!/usr/bin/env python3
"""Render SemPKM's unified backlog into .meta/MANAGER.md and .meta/dashboard.html.

Single source of truth: .meta/backlog.json (+ live checkbox counts from TOUR.md).
Optional --sync-gh pulls live GitHub issue states/labels via `gh issue list` and
discovers newly opened issues not yet tracked in backlog.json.

Usage:
    python3 scripts/render_backlog.py            # render MANAGER.md + dashboard.html
    python3 scripts/render_backlog.py --sync-gh  # sync GitHub issues into backlog.json, then render
    python3 scripts/render_backlog.py --check    # verify generated files are up to date (exit 1 if stale)
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKLOG_JSON = REPO_ROOT / ".meta" / "backlog.json"
RELEASE_JSON = REPO_ROOT / ".meta" / "release.json"
MANAGER_MD = REPO_ROOT / ".meta" / "MANAGER.md"
DASHBOARD_HTML = REPO_ROOT / ".meta" / "dashboard.html"
TOUR_MD = REPO_ROOT / "TOUR.md"


def read_release_rule() -> str:
    """Return human-readable next PR bump rule from ``.meta/release.json``."""
    if not RELEASE_JSON.exists():
        return "bump=patch"
    try:
        raw = json.loads(RELEASE_JSON.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "bump=patch"
    if not isinstance(raw, dict):
        return "bump=patch"
    target = raw.get("target_version")
    if target:
        return f"target=v{target}"
    bump = str(raw.get("bump", "patch")).lower()
    return f"bump={bump}"

PRIORITY_ORDER = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
STATUS_ORDER = {"in_progress": 0, "open": 1, "deferred": 2, "done": 3}

TOUR_PREFIXES = (
    "Pre-flight",
    "1.", "2.", "3.", "4.", "5.", "6.", "7.", "8.", "9.", "10.",
    "11.", "12.", "13.", "14.", "15.", "16.", "17.", "18.", "19.", "20.", "21.",
    "22.", "23.",
)


def parse_tour_sections(tour_path: Path) -> list[list[Any]]:
    """Parse TOUR.md section headings and count checked/unchecked checkboxes."""
    if not tour_path.exists():
        return []
    sections: list[list[Any]] = []
    active = False
    for line in tour_path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            heading = line[3:].strip()
            if heading.startswith(TOUR_PREFIXES):
                sections.append([heading, 0, 0])
                active = True
            else:
                active = False
        elif active and sections:
            if line.startswith("- [x] ") or line.startswith("- [X] "):
                sections[-1][1] += 1
            elif line.startswith("- [ ] "):
                sections[-1][2] += 1
    return sections


def sync_github_issues(data: dict[str, Any]) -> tuple[int, int]:
    """Pull live GitHub issue status via `gh issue list` and update backlog.json data.

    Returns (updated_count, added_count).
    """
    cmd = [
        "gh", "issue", "list",
        "--state", "all",
        "--limit", "200",
        "--json", "number,title,state,labels,url,updatedAt",
    ]
    proc = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"gh issue list failed ({proc.returncode}): {proc.stderr.strip()}")

    gh_issues = json.loads(proc.stdout)
    by_number: dict[int, dict[str, Any]] = {int(it["number"]): it for it in gh_issues}

    tracked_numbers: set[int] = set()
    updated = 0
    for item in data.get("items", []):
        num = item.get("gh_issue")
        if num is None:
            continue
        num_int = int(num)
        tracked_numbers.add(num_int)
        gh = by_number.get(num_int)
        if not gh:
            continue
        state = (gh.get("state") or "").upper()
        labels = {lbl.get("name", "").lower() for lbl in gh.get("labels", [])}
        new_status = item.get("status", "open")
        if state == "CLOSED":
            new_status = "done"
        elif "status:in-progress" in labels or "in-progress" in labels:
            new_status = "in_progress"
        elif state == "OPEN" and item.get("status") == "done":
            new_status = "open"
        if new_status != item.get("status"):
            item["status"] = new_status
            updated += 1

    added = 0
    for num, gh in sorted(by_number.items(), reverse=True):
        if num in tracked_numbers:
            continue
        if (gh.get("state") or "").upper() != "OPEN":
            continue
        labels = {lbl.get("name", "").lower() for lbl in gh.get("labels", [])}
        priority = "P1" if "bug" in labels else "P2"
        status = "in_progress" if ("status:in-progress" in labels or "in-progress" in labels) else "open"
        data["items"].append({
            "id": f"gh-{num}",
            "priority": priority,
            "status": status,
            "source": "GitHub",
            "ref": f"GH #{num}",
            "gh_issue": num,
            "area": "Setup / Infra" if "bug" in labels else "Docs / Hygiene",
            "lane": "docs-hygiene",
            "branch": None,
            "title": gh.get("title", f"Issue #{num}"),
            "note": "Auto-discovered from GitHub via --sync-gh; assign area, lane, and priority.",
            "next_action": "Triage priority & lane",
        })
        added += 1

    data["last_synced"] = dt.date.today().isoformat()
    return updated, added


def item_url(item: dict[str, Any], repo: str) -> str | None:
    num = item.get("gh_issue")
    if num is not None:
        return f"https://github.com/{repo}/issues/{int(num)}"
    return None


def compute_stats(data: dict[str, Any], tour_sections: list[list[Any]]) -> dict[str, Any]:
    items = data.get("items", [])
    active_items = [it for it in items if it.get("status") != "done"]
    in_progress = [it for it in items if it.get("status") == "in_progress"]
    done_items = [it for it in items if it.get("status") == "done"]
    open_gh = [it for it in active_items if it.get("gh_issue") is not None]

    by_priority: dict[str, list[dict[str, Any]]] = {p: [] for p in ("P0", "P1", "P2", "P3")}
    for it in active_items:
        p = it.get("priority", "P3")
        by_priority.setdefault(p, []).append(it)

    tour_done = sum(s[1] for s in tour_sections)
    tour_open = sum(s[2] for s in tour_sections)
    tour_total = tour_done + tour_open
    tour_pct = round((tour_done / tour_total) * 100) if tour_total else 0

    lanes = data.get("lanes", {})
    lane_usage: dict[str, dict[str, Any]] = {}
    for lane_id, meta in lanes.items():
        lane_items = [it for it in active_items if it.get("lane") == lane_id]
        busy = [it for it in lane_items if it.get("status") == "in_progress"]
        lane_usage[lane_id] = {
            "label": meta.get("label", lane_id),
            "owns": meta.get("owns", ""),
            "active_count": len(lane_items),
            "in_progress": busy,
            "top_open": sorted(
                [it for it in lane_items if it.get("status") == "open"],
                key=lambda x: (PRIORITY_ORDER.get(x.get("priority", "P3"), 9), x.get("id", "")),
            )[:2],
        }

    return {
        "total_items": len(items),
        "active_items": active_items,
        "in_progress": in_progress,
        "done_items": done_items,
        "open_gh_count": len(open_gh),
        "by_priority": by_priority,
        "tour_done": tour_done,
        "tour_open": tour_open,
        "tour_total": tour_total,
        "tour_pct": tour_pct,
        "lane_usage": lane_usage,
        "milestones_count": len(data.get("completed_milestones", [])),
        "branches_count": len(data.get("unmerged_branches", [])),
        "research_count": len(data.get("research_docs", [])),
    }


def render_manager_md(data: dict[str, Any], tour_sections: list[list[Any]]) -> str:
    stats = compute_stats(data, tour_sections)
    repo = data.get("repo", "MetaCoding-io/SemPKM")
    release = data.get("release", {})
    rel_ver = release.get("current_version", "0.0.0")
    last_tag = release.get("last_git_tag", "none")
    gh_rel_cnt = release.get("github_releases_published", 0)
    next_rel = release.get("next_release_action", "—")
    rel_rule = read_release_rule()
    lines: list[str] = [
        "# SemPKM — AI Project Manager & Unified Backlog",
        "",
        "> **Generated file — do not hand-edit.** Source of truth: [`.meta/backlog.json`](backlog.json) + live [`TOUR.md`](../TOUR.md) checkboxes.  ",
        "> Regenerate with `python3 scripts/render_backlog.py` (or `--sync-gh` to sync GitHub Issues).  ",
        "> Interactive HTML view: [`.meta/dashboard.html`](dashboard.html)",
        "",
        "## Status Snapshot",
        "",
        "| Metric | Value | Notes |",
        "|---|---|---|",
        f"| **OpenGSD Milestones** | **{stats['milestones_count']} / {stats['milestones_count']}** (100%) | M001–M056 + Stages 0–5 complete |",
        f"| **Platform Version & Releases** | **v{rel_ver}** (last tag: `{last_tag}`, GH Releases: `{gh_rel_cnt}`, next PR: `{rel_rule}`) | {next_rel} |",
        f"| **Active Backlog Items** | **{len(stats['active_items'])}** open · **{len(stats['in_progress'])}** in progress · **{len(stats['done_items'])}** done | P0: {len(stats['by_priority']['P0'])}, P1: {len(stats['by_priority']['P1'])}, P2: {len(stats['by_priority']['P2'])}, P3: {len(stats['by_priority']['P3'])} |",
        f"| **Tracked Open GitHub Issues** | **{stats['open_gh_count']}** | Just-in-time issues opened when dispatching unfiled items |",
        f"| **TOUR.md Walkthrough** | **{stats['tour_done']} / {stats['tour_total']}** ({stats['tour_pct']}%) | {stats['tour_open']} unchecked across remaining sections |",
        f"| **Unmerged Remote Branches** | **{stats['branches_count']} groups** | Incl. GH #61 migrations PR & 1 pre-scrub secret hazard |",
        f"| **Last Synced** | `{data.get('last_synced', 'unknown')}` | Integration: `{data.get('integration_branch', 'develop')}` · Prod: `{data.get('production_branch', 'main')}` |",
        "",
        "## Parallel Execution Lanes",
        "",
        "Dispatch at most **one active agent worktree per lane** to avoid merge conflicts. Workers never edit `.meta/backlog.json`, `MANAGER.md`, or `dashboard.html` on feature branches — only the manager/merge step updates them on `develop`.",
        "",
        "| Lane | State | File Ownership | Active Queue | Top Next Candidates |",
        "|---|---|---|---|---|",
    ]

    for lane_id, info in stats["lane_usage"].items():
        if info["in_progress"]:
            in_prog_refs = ", ".join(it["ref"] for it in info["in_progress"])
            state = f"🟡 Busy ({in_prog_refs})"
        else:
            state = "🟢 Free"
        top_str = "; ".join(f"`{it['priority']}` {it['ref']}: {it['title'][:58]}" for it in info["top_open"]) or "—"
        lines.append(
            f"| `{lane_id}` | {state} | {info['owns']} | {info['active_count']} | {top_str} |"
        )

    lines.append("")
    lines.append("## Prioritized Backlog")
    lines.append("")

    priority_labels = {
        "P0": "P0 — Fix Now (First-Run, App SDK & Validation Trust)",
        "P1": "P1 — High-ROI UX, Research Workflow & QA Pass",
        "P2": "P2 — Ready Branch Merges, Docs Drift & Repo Hygiene",
        "P3": "P3 — Next Scheduled Milestones & Strategic Bets",
    }

    for prio in ("P0", "P1", "P2", "P3"):
        bucket = sorted(
            stats["by_priority"].get(prio, []),
            key=lambda x: (STATUS_ORDER.get(x.get("status", "open"), 9), x.get("lane", ""), x.get("id", "")),
        )
        lines.append(f"### {priority_labels[prio]} ({len(bucket)})")
        lines.append("")
        if not bucket:
            lines.append("_No active items._")
            lines.append("")
            continue
        lines.append("| Status | Ref | Lane | Item | Next Action |")
        lines.append("|---|---|---|---|---|")
        for it in bucket:
            st = {"in_progress": "🟡 In Progress", "open": "⚪ Open", "deferred": "⏸ Deferred"}.get(
                it.get("status", "open"), it.get("status", "open")
            )
            url = item_url(it, repo)
            ref = f"[{it['ref']}]({url})" if url else f"`{it['ref']}`"
            title = it["title"].replace("|", "\\|")
            next_act = it.get("next_action", "").replace("|", "\\|")
            lines.append(f"| {st} | {ref} | `{it.get('lane', '')}` | **{title}** | {next_act} |")
        lines.append("")

    if stats["done_items"]:
        lines.append(f"### Completed Since Transition ({len(stats['done_items'])})")
        lines.append("")
        for it in stats["done_items"]:
            url = item_url(it, repo)
            ref = f"[{it['ref']}]({url})" if url else f"`{it['ref']}`"
            lines.append(f"- ✅ {ref} — {it['title']}")
        lines.append("")

    lines.extend([
        "## TOUR.md Walkthrough Coverage",
        "",
        "| Section | Done | Open | Progress |",
        "|---|---:|---:|---:|",
    ])
    for name, done, opn in tour_sections:
        tot = done + opn
        pct = round((done / tot) * 100) if tot else 0
        lines.append(f"| {name} | {done} | {opn} | {pct}% |")

    lines.extend([
        "",
        "## Unmerged Remote Branches",
        "",
        "| Bucket | Branch | Summary |",
        "|---|---|---|",
    ])
    for br in data.get("unmerged_branches", []):
        lines.append(f"| **{br['bucket']}** | `{br['branch']}` | {br['summary']} |")

    lines.extend([
        "",
        "## Workflow & Mandatory Definition of Done",
        "",
        "1. **Dispatch:** Pick items in disjoint `lane`s, open a GitHub issue (just-in-time) if unfiled, label `status:in-progress`, and spin up an isolated worktree (`./scripts/worktree.py create <slug> --seed`).",
        "2. **Docs Sync (Required):** Update applicable user guides (`docs/guide/*.md`), marketing/walkthrough docs, `CODEBASE.md`, and `TOUR.md` in the same branch.",
        "3. **E2E & Regression Gate (Required):** Add/update `pytest` + Playwright E2E specs for new/changed behavior, run strict CSP + CSS token + E2E checks against the worktree stack (`source .env`).",
        "4. **Closeout:** Merge `--no-ff` into `develop` (never `main`), tear down worktree (keeping local branch), close the GitHub issue with a structured summary (Changes, Docs Updated, Tests/E2E), then update `.meta/backlog.json` on `develop` and run `python3 scripts/render_backlog.py --sync-gh`.",
        "5. **Production Release (`develop` → `main`):** Bump `backend/app/_version.py` + `backend/pyproject.toml` (`uv lock`), merge `--no-ff` into `main`, create annotated tag `vX.Y.Z`, push `--follow-tags`, and publish a GitHub Release (`gh release create vX.Y.Z`).",
        "",
    ])
    return "\n".join(lines)


def _json_for_script(obj: Any) -> str:
    """Safely serialize JSON for embedding inside an HTML <script> block."""
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


def render_dashboard_html(data: dict[str, Any], tour_sections: list[list[Any]]) -> str:
    stats = compute_stats(data, tour_sections)
    repo = data.get("repo", "MetaCoding-io/SemPKM")
    release = data.get("release", {})
    rel_ver = str(release.get("current_version", "0.0.0"))
    last_tag = str(release.get("last_git_tag", "none"))
    gh_rel_cnt = str(release.get("github_releases_published", 0))
    rel_rule = read_release_rule()

    js_items = []
    for it in data.get("items", []):
        js_items.append({
            "id": it["id"],
            "p": it["priority"],
            "status": it.get("status", "open"),
            "src": it["source"],
            "ref": it["ref"],
            "url": item_url(it, repo),
            "area": it["area"],
            "lane": it.get("lane", ""),
            "branch": it.get("branch"),
            "title": it["title"],
            "note": it.get("note", ""),
            "next_action": it.get("next_action", ""),
        })

    lanes = data.get("lanes", {})
    lane_options = "\n".join(
        f'        <option value="{html.escape(k)}">{html.escape(v.get("label", k))} ({html.escape(k)})</option>'
        for k, v in lanes.items()
    )

    p0_cnt = len(stats["by_priority"]["P0"])
    p1_cnt = len(stats["by_priority"]["P1"])
    p2_cnt = len(stats["by_priority"]["P2"])
    p3_cnt = len(stats["by_priority"]["P3"])
    free_lanes = sum(1 for v in stats["lane_usage"].values() if not v["in_progress"])
    total_lanes = len(stats["lane_usage"])

    tour_bugs_rows = "\n".join(
        f'              <tr><td><code>{html.escape(b["id"])}</code></td>'
        f'<td><span class="badge {"b-p0" if b["severity"] in ("Broken", "Branch") else "b-p1"}">{html.escape(b["severity"])}</span></td>'
        f'<td>{html.escape(b["summary"])}</td></tr>'
        for b in data.get("tour_open_bugs", [])
    )

    branch_rows = "\n".join(
        f'            <tr><td><span class="badge {_branch_badge(b["bucket"])}">{html.escape(b["bucket"])}</span></td>'
        f'<td><code>{html.escape(b["branch"])}</code></td><td>{html.escape(b["summary"])}</td></tr>'
        for b in data.get("unmerged_branches", [])
        if b["bucket"] != "DO NOT MERGE"
    )

    doc_rows = "\n".join(
        f'            <tr><td><code>{html.escape(d["path"])}</code></td>'
        f'<td><span class="badge {_doc_badge(d["status"])}">{html.escape(d["status"])}</span></td>'
        f'<td>{html.escape(d["takeaway"])}</td></tr>'
        for d in data.get("research_docs", [])
    )

    return f"""<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>SemPKM — AI Project Manager Dashboard</title>
<style>
  :root {{
    --bg: #0f1419;
    --bg-elev: #161d24;
    --bg-card: #1b242d;
    --bg-hover: #222e3a;
    --border: #2a3744;
    --border-subtle: #202b36;
    --text: #e6edf3;
    --text-muted: #93a4b5;
    --text-faint: #6c7f92;
    --teal: #2dd4bf;
    --teal-dim: rgba(45, 212, 191, 0.14);
    --teal-border: rgba(45, 212, 191, 0.35);
    --red: #f87171;
    --red-dim: rgba(248, 113, 113, 0.14);
    --amber: #fbbf24;
    --amber-dim: rgba(251, 191, 36, 0.14);
    --blue: #60a5fa;
    --blue-dim: rgba(96, 165, 250, 0.14);
    --purple: #c084fc;
    --purple-dim: rgba(192, 132, 252, 0.14);
    --green: #4ade80;
    --green-dim: rgba(74, 222, 128, 0.14);
    --radius: 10px;
    --radius-sm: 6px;
    --font-sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, Roboto, sans-serif;
    --font-mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  }}
  [data-theme="light"] {{
    --bg: #f6f8fa;
    --bg-elev: #ffffff;
    --bg-card: #ffffff;
    --bg-hover: #f0f4f8;
    --border: #d8e0e8;
    --border-subtle: #e7edf2;
    --text: #16202a;
    --text-muted: #526373;
    --text-faint: #788896;
    --teal: #0d9488;
    --teal-dim: rgba(13, 148, 136, 0.1);
    --teal-border: rgba(13, 148, 136, 0.3);
    --red: #dc2626;
    --red-dim: rgba(220, 38, 38, 0.1);
    --amber: #d97706;
    --amber-dim: rgba(217, 119, 6, 0.12);
    --blue: #2563eb;
    --blue-dim: rgba(37, 99, 235, 0.1);
    --purple: #9333ea;
    --purple-dim: rgba(147, 51, 234, 0.1);
    --green: #16a34a;
    --green-dim: rgba(22, 163, 74, 0.1);
  }}
  * {{ box-sizing: border-box; }}
  html, body {{
    margin: 0; padding: 0; background: var(--bg); color: var(--text);
    font-family: var(--font-sans); font-size: 14px; line-height: 1.5;
    -webkit-font-smoothing: antialiased;
  }}
  a {{ color: var(--teal); text-decoration: none; }}
  a:hover {{ text-decoration: underline; }}
  code {{
    font-family: var(--font-mono); font-size: 0.85em; background: var(--bg-hover);
    padding: 1px 5px; border-radius: 4px; border: 1px solid var(--border-subtle);
  }}
  .topbar {{
    position: sticky; top: 0; z-index: 30;
    background: color-mix(in srgb, var(--bg) 88%, transparent);
    backdrop-filter: blur(10px); border-bottom: 1px solid var(--border);
    padding: 14px 24px; display: flex; align-items: center;
    justify-content: space-between; gap: 16px; flex-wrap: wrap;
  }}
  .brand {{ display: flex; align-items: center; gap: 12px; }}
  .brand-dot {{
    width: 32px; height: 32px; border-radius: 8px;
    background: linear-gradient(135deg, var(--teal), #0ea5e9);
    display: grid; place-items: center; color: #0b1116; font-weight: 800; font-size: 15px;
    flex-shrink: 0;
  }}
  .brand h1 {{ margin: 0; font-size: 17px; font-weight: 700; letter-spacing: -0.01em; }}
  .brand .sub {{ font-size: 12px; color: var(--text-muted); }}
  .top-actions {{ display: flex; align-items: center; gap: 10px; }}
  .btn {{
    background: var(--bg-card); color: var(--text); border: 1px solid var(--border);
    border-radius: var(--radius-sm); padding: 6px 12px; font-size: 12.5px; font-weight: 500;
    cursor: pointer; transition: background 0.15s, border-color 0.15s;
  }}
  .btn:hover {{ background: var(--bg-hover); border-color: var(--teal-border); }}
  .wrap {{ max-width: 1400px; margin: 0 auto; padding: 20px 24px 64px; }}
  .summary-banner {{
    background: linear-gradient(135deg, var(--teal-dim), var(--blue-dim));
    border: 1px solid var(--teal-border); border-radius: var(--radius);
    padding: 15px 20px; margin-bottom: 20px;
    display: grid; grid-template-columns: 1fr auto; gap: 16px; align-items: center;
  }}
  .summary-banner h2 {{ margin: 0 0 4px; font-size: 15px; font-weight: 700; }}
  .summary-banner p {{ margin: 0; color: var(--text-muted); font-size: 13px; max-width: 960px; }}
  .summary-meta {{ text-align: right; font-size: 12px; color: var(--text-muted); white-space: nowrap; }}
  .kpi-grid {{
    display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
    gap: 12px; margin-bottom: 20px;
  }}
  .kpi {{
    background: var(--bg-card); border: 1px solid var(--border);
    border-radius: var(--radius); padding: 14px 16px;
    display: flex; flex-direction: column; gap: 6px;
  }}
  .kpi-label {{ font-size: 11.5px; text-transform: uppercase; letter-spacing: 0.05em; color: var(--text-muted); font-weight: 600; }}
  .kpi-val {{ font-size: 26px; font-weight: 800; letter-spacing: -0.02em; line-height: 1.1; }}
  .kpi-val.teal {{ color: var(--teal); }}
  .kpi-val.amber {{ color: var(--amber); }}
  .kpi-val.red {{ color: var(--red); }}
  .kpi-val.blue {{ color: var(--blue); }}
  .kpi-val.purple {{ color: var(--purple); }}
  .kpi-sub {{ font-size: 12px; color: var(--text-muted); }}
  .bar-track {{ height: 6px; background: var(--bg-hover); border-radius: 99px; overflow: hidden; margin-top: 2px; }}
  .bar-fill {{ height: 100%; border-radius: 99px; background: var(--teal); }}
  .bar-fill.amber {{ background: var(--amber); }}
  .section-title {{ font-size: 14px; font-weight: 700; margin: 0 0 10px; display: flex; align-items: center; gap: 8px; }}
  .lane-grid {{
    display: grid; grid-template-columns: repeat(auto-fill, minmax(245px, 1fr));
    gap: 10px; margin-bottom: 22px;
  }}
  .lane-card {{
    background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius-sm);
    padding: 10px 12px; cursor: pointer; transition: border-color 0.15s, background 0.15s;
  }}
  .lane-card:hover {{ border-color: var(--teal-border); background: var(--bg-hover); }}
  .lane-card.busy {{ border-left: 3px solid var(--amber); }}
  .lane-card.free {{ border-left: 3px solid var(--green); }}
  .lane-top {{ display: flex; justify-content: space-between; align-items: center; gap: 6px; margin-bottom: 4px; }}
  .lane-name {{ font-weight: 700; font-size: 12.5px; }}
  .lane-owns {{ font-size: 11.5px; color: var(--text-muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
  .tabs {{
    display: flex; gap: 6px; border-bottom: 1px solid var(--border);
    margin-bottom: 16px; overflow-x: auto;
  }}
  .tab-btn {{
    background: transparent; border: none; border-bottom: 2px solid transparent;
    color: var(--text-muted); padding: 10px 16px; font-size: 13.5px; font-weight: 600;
    cursor: pointer; white-space: nowrap; transition: color 0.15s, border-color 0.15s;
  }}
  .tab-btn:hover {{ color: var(--text); }}
  .tab-btn.active {{ color: var(--teal); border-bottom-color: var(--teal); }}
  .tab-count {{
    display: inline-block; margin-left: 6px; font-size: 11px; padding: 1px 6px;
    border-radius: 99px; background: var(--bg-hover); color: var(--text-muted);
  }}
  .tab-btn.active .tab-count {{ background: var(--teal-dim); color: var(--teal); }}
  .tab-panel {{ display: none; }}
  .tab-panel.active {{ display: block; }}
  .filters {{
    background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius);
    padding: 12px 14px; margin-bottom: 14px; display: flex; flex-wrap: wrap; gap: 10px; align-items: center;
  }}
  .search-input {{
    flex: 1 1 220px; background: var(--bg); border: 1px solid var(--border);
    border-radius: var(--radius-sm); color: var(--text); padding: 7px 11px; font-size: 13px; outline: none;
  }}
  .search-input:focus {{ border-color: var(--teal); }}
  .filter-select {{
    background: var(--bg); border: 1px solid var(--border); border-radius: var(--radius-sm);
    color: var(--text); padding: 7px 10px; font-size: 12.5px;
  }}
  .filter-stats {{ font-size: 12px; color: var(--text-muted); margin-left: auto; }}
  .table-wrap {{
    background: var(--bg-card); border: 1px solid var(--border);
    border-radius: var(--radius); overflow-x: auto;
  }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th {{
    text-align: left; font-size: 11px; text-transform: uppercase; letter-spacing: 0.05em;
    color: var(--text-muted); background: var(--bg-elev); padding: 10px 12px;
    border-bottom: 1px solid var(--border); white-space: nowrap;
  }}
  td {{ padding: 10px 12px; border-bottom: 1px solid var(--border-subtle); vertical-align: top; }}
  tr:last-child td {{ border-bottom: none; }}
  tr:hover td {{ background: var(--bg-hover); }}
  tr.triaged td, tr.done-row td {{ opacity: 0.52; }}
  tr.triaged .item-title, tr.done-row .item-title {{ text-decoration: line-through; }}
  .item-title {{ font-weight: 600; color: var(--text); margin-bottom: 2px; }}
  .item-note {{ font-size: 12px; color: var(--text-muted); line-height: 1.4; }}
  .badge {{
    display: inline-flex; align-items: center; gap: 4px; padding: 2px 8px; border-radius: 99px;
    font-size: 11px; font-weight: 600; white-space: nowrap; border: 1px solid transparent;
  }}
  .b-p0 {{ background: var(--red-dim); color: var(--red); border-color: rgba(248,113,113,0.3); }}
  .b-p1 {{ background: var(--amber-dim); color: var(--amber); border-color: rgba(251,191,36,0.3); }}
  .b-p2 {{ background: var(--teal-dim); color: var(--teal); border-color: var(--teal-border); }}
  .b-p3 {{ background: var(--purple-dim); color: var(--purple); border-color: rgba(192,132,252,0.3); }}
  .b-done {{ background: var(--green-dim); color: var(--green); border-color: rgba(74,222,128,0.3); }}
  .b-prog {{ background: var(--amber-dim); color: var(--amber); border-color: rgba(251,191,36,0.35); }}
  .b-src {{ background: var(--bg-hover); color: var(--text-muted); border-color: var(--border); }}
  .b-blue {{ background: var(--blue-dim); color: var(--blue); border-color: rgba(96,165,250,0.3); }}
  .grid-2 {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(420px, 1fr)); gap: 16px; }}
  .card {{ background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius); padding: 16px 18px; }}
  .card h3 {{ margin: 0 0 10px; font-size: 14px; font-weight: 700; display: flex; align-items: center; justify-content: space-between; }}
  .tour-row {{
    display: grid; grid-template-columns: 230px 1fr 82px; align-items: center;
    gap: 12px; padding: 7px 0; border-bottom: 1px solid var(--border-subtle); font-size: 12.5px;
  }}
  .tour-row:last-child {{ border-bottom: none; }}
  .tour-name {{ font-weight: 500; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  .tour-pct {{ text-align: right; font-family: var(--font-mono); font-size: 12px; color: var(--text-muted); }}
  .ms-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(235px, 1fr)); gap: 8px; }}
  .ms-pill {{
    background: var(--bg); border: 1px solid var(--border-subtle); border-radius: var(--radius-sm);
    padding: 7px 10px; font-size: 12px; display: flex; gap: 8px; align-items: baseline;
  }}
  .ms-id {{ font-family: var(--font-mono); font-weight: 700; color: var(--green); flex-shrink: 0; }}
  .ms-title {{ color: var(--text-muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
  .hazard-box {{
    background: var(--red-dim); border: 1px solid rgba(248,113,113,0.4);
    border-radius: var(--radius); padding: 12px 16px; margin-bottom: 14px; font-size: 12.5px;
  }}
  .hazard-box strong {{ color: var(--red); }}
  .chk {{ width: 16px; height: 16px; accent-color: var(--teal); cursor: pointer; }}
  @media (max-width: 720px) {{
    .summary-banner {{ grid-template-columns: 1fr; }}
    .summary-meta {{ text-align: left; }}
    .grid-2 {{ grid-template-columns: 1fr; }}
    .tour-row {{ grid-template-columns: 150px 1fr 64px; }}
  }}
</style>
</head>
<body>

<header class="topbar">
  <div class="brand">
    <div class="brand-dot">S</div>
    <div>
      <h1>SemPKM — AI Project Manager Dashboard</h1>
      <div class="sub">Generated from <code>.meta/backlog.json</code> + live <code>TOUR.md</code> · Sync via <code>python3 scripts/render_backlog.py --sync-gh</code></div>
    </div>
  </div>
  <div class="top-actions">
    <button class="btn" id="reset-triage-btn" title="Clear local triage checkboxes">Reset Local Checks</button>
    <button class="btn" id="theme-btn">☀ Light Mode</button>
  </div>
</header>

<main class="wrap">
  <section class="summary-banner">
    <div>
      <h2>Workflow: Single Source of Truth + Parallel Worktree Lanes + Mandatory Docs &amp; E2E Gate</h2>
      <p>
        OpenGSD milestones (<code>M001</code>–<code>M056</code>) are 100% complete. Dispatch parallel worktrees (<code>./scripts/worktree.py create &lt;slug&gt; --seed</code>) across <strong>disjoint lanes</strong>, track live execution in <strong>GitHub Issues</strong> (opened just-in-time), enforce <strong>Docs + Playwright E2E + Strict CSP</strong> before merging into <code>develop</code>, and regenerate this dashboard on <code>develop</code> only.
      </p>
    </div>
    <div class="summary-meta">
      <div><strong>Version:</strong> <code>v{html.escape(rel_ver)}</code> · <strong>Last Tag:</strong> <code>{html.escape(last_tag)}</code> · <strong>GH Releases:</strong> <code>{html.escape(gh_rel_cnt)}</code> · <strong>Next PR:</strong> <code>{html.escape(rel_rule)}</code></div>
      <div><strong>Integration:</strong> <code>{html.escape(data.get("integration_branch", "develop"))}</code> · <strong>Prod:</strong> <code>{html.escape(data.get("production_branch", "main"))}</code></div>
      <div><strong>Last synced:</strong> <code>{html.escape(data.get("last_synced", "unknown"))}</code></div>
    </div>
  </section>

  <section class="kpi-grid">
    <div class="kpi">
      <div class="kpi-label">Active Backlog</div>
      <div class="kpi-val red">{len(stats["active_items"])}</div>
      <div class="kpi-sub">P0: {p0_cnt} · P1: {p1_cnt} · P2: {p2_cnt} · P3: {p3_cnt} ({len(stats["done_items"])} done)</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">Parallel Lanes Ready</div>
      <div class="kpi-val teal">{free_lanes} / {total_lanes}</div>
      <div class="kpi-sub">{len(stats["in_progress"])} item(s) currently in progress</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">TOUR.md Walkthrough</div>
      <div class="kpi-val amber">{stats["tour_done"]} / {stats["tour_total"]}</div>
      <div class="kpi-sub">{stats["tour_pct"]}% verified · {stats["tour_open"]} checks remaining</div>
      <div class="bar-track"><div class="bar-fill amber" style="width:{stats['tour_pct']}%"></div></div>
    </div>
    <div class="kpi">
      <div class="kpi-label">Tracked Open GH Issues</div>
      <div class="kpi-val blue">{stats["open_gh_count"]}</div>
      <div class="kpi-sub">Unfiled items open GH issues just-in-time</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">OpenGSD Milestones</div>
      <div class="kpi-val purple">{stats["milestones_count"]} / {stats["milestones_count"]}</div>
      <div class="kpi-sub">100% shipped · M001–M056 + Stages 0–5</div>
      <div class="bar-track"><div class="bar-fill" style="width:100%"></div></div>
    </div>
  </section>

  <h2 class="section-title">Parallel Worktree Lanes <span style="font-size:12px;font-weight:400;color:var(--text-muted)">(click a lane to filter the backlog; run at most 1 active worktree per lane)</span></h2>
  <section class="lane-grid" id="lane-grid"></section>

  <nav class="tabs" role="tablist">
    <button class="tab-btn active" data-tab="backlog">Unified Master Backlog <span class="tab-count" id="cnt-backlog">{stats["total_items"]}</span></button>
    <button class="tab-btn" data-tab="tour">TOUR.md Coverage &amp; Bugs <span class="tab-count">{len(tour_sections)} sections</span></button>
    <button class="tab-btn" data-tab="gsd">OpenGSD Archive <span class="tab-count">{stats["milestones_count"]} done</span></button>
    <button class="tab-btn" data-tab="branches">Branches &amp; Research Vault <span class="tab-count">{stats["branches_count"]} groups · {stats["research_count"]} docs</span></button>
  </nav>

  <section class="tab-panel active" id="tab-backlog">
    <div class="filters">
      <input type="search" id="f-search" class="search-input" placeholder="Search issues, IDs, lanes, files, descriptions...">
      <select id="f-priority" class="filter-select">
        <option value="all">All Priorities</option>
        <option value="P0">P0 — Fix Now</option>
        <option value="P1">P1 — High-ROI UX / QA</option>
        <option value="P2">P2 — Merges &amp; Hygiene</option>
        <option value="P3">P3 — Future Milestones</option>
      </select>
      <select id="f-status" class="filter-select">
        <option value="active" selected>Active (Open + In Progress)</option>
        <option value="all">All Statuses</option>
        <option value="open">Open Only</option>
        <option value="in_progress">In Progress Only</option>
        <option value="done">Done Only</option>
      </select>
      <select id="f-lane" class="filter-select">
        <option value="all">All Lanes</option>
{lane_options}
      </select>
      <select id="f-source" class="filter-select">
        <option value="all">All Sources</option>
        <option value="GitHub">GitHub Issues</option>
        <option value="TOUR.md">TOUR.md</option>
        <option value="GSD Design">.gsd/ Design &amp; Queue</option>
        <option value="Walkthrough">Walkthrough Review</option>
        <option value="Branch">Unmerged Branch</option>
        <option value="Research">Docs / Research</option>
      </select>
      <span class="filter-stats" id="filter-stats"></span>
    </div>

    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th style="width:34px" title="Local browser triage checkbox">✓</th>
            <th style="width:66px">Prio</th>
            <th style="width:105px">Status</th>
            <th style="width:125px">Lane</th>
            <th style="width:120px">Source / Ref</th>
            <th>Work Item &amp; Context</th>
            <th style="width:170px">Next Action</th>
          </tr>
        </thead>
        <tbody id="backlog-tbody"></tbody>
      </table>
    </div>
  </section>

  <section class="tab-panel" id="tab-tour">
    <div class="grid-2">
      <div class="card">
        <h3>Live <code>TOUR.md</code> Section Coverage <span class="badge b-p1">{stats["tour_done"]} / {stats["tour_total"]} ({stats["tour_pct"]}%)</span></h3>
        <div id="tour-sections-list"></div>
      </div>
      <div class="card">
        <h3>Open / Unaddressed TOUR.md Bugs</h3>
        <div class="table-wrap" style="border:none">
          <table>
            <thead><tr><th>Bug #</th><th>Severity</th><th>Summary</th></tr></thead>
            <tbody>
{tour_bugs_rows}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </section>

  <section class="tab-panel" id="tab-gsd">
    <div class="card">
      <h3>All {stats["milestones_count"]} Completed OpenGSD Milestones (M001–M056) <span class="badge b-done">100% Shipped</span></h3>
      <p style="font-size:12.5px;color:var(--text-muted);margin-top:0">
        Historical GSD planning is complete (legacy <code>.planning/</code> archived locally and <code>.gsd/QUEUE.md</code> marked archived). Active work is now tracked in <code>.meta/backlog.json</code> and GitHub Issues.
      </p>
      <div class="ms-grid" id="ms-grid"></div>
    </div>
  </section>

  <section class="tab-panel" id="tab-branches">
    <div class="grid-2">
      <div class="card">
        <h3>Unmerged Remote Branches</h3>
        <table>
          <thead><tr><th>Bucket</th><th>Branch</th><th>What's Inside</th></tr></thead>
          <tbody>
{branch_rows}
          </tbody>
        </table>
      </div>
      <div class="card">
        <h3>Key Active Design &amp; Research Docs</h3>
        <table>
          <thead><tr><th>Document</th><th>Status</th><th>Takeaway</th></tr></thead>
          <tbody>
{doc_rows}
          </tbody>
        </table>
      </div>
    </div>
  </section>
</main>

<script>
const BACKLOG_ITEMS = {_json_for_script(js_items)};
const LANES = {_json_for_script(lanes)};
const TOUR_SECTIONS = {_json_for_script(tour_sections)};
const MILESTONES = {_json_for_script(data.get("completed_milestones", []))};

const STORAGE_KEY = 'sempkm_backlog_triage_v2';
let triaged = {{}};
try {{ triaged = JSON.parse(localStorage.getItem(STORAGE_KEY) || '{{}}'); }} catch (_) {{}}
function saveTriaged() {{
  try {{ localStorage.setItem(STORAGE_KEY, JSON.stringify(triaged)); }} catch (_) {{}}
}}
function esc(s) {{
  return String(s).replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
}}

function renderLanes() {{
  const grid = document.getElementById('lane-grid');
  grid.innerHTML = Object.entries(LANES).map(([id, meta]) => {{
    const active = BACKLOG_ITEMS.filter(it => it.lane === id && it.status !== 'done');
    const busy = active.filter(it => it.status === 'in_progress');
    const badge = busy.length
      ? `<span class="badge b-prog">Busy (${{busy.length}})</span>`
      : `<span class="badge b-done">Free · ${{active.length}}</span>`;
    return `
      <div class="lane-card ${{busy.length ? 'busy' : 'free'}}" data-lane="${{esc(id)}}">
        <div class="lane-top">
          <span class="lane-name">${{esc(meta.label)}}</span>
          ${{badge}}
        </div>
        <div class="lane-owns" title="${{esc(meta.owns)}}">${{esc(meta.owns)}}</div>
      </div>`;
  }}).join('');
  grid.querySelectorAll('.lane-card').forEach(card => {{
    card.addEventListener('click', () => {{
      const sel = document.getElementById('f-lane');
      sel.value = sel.value === card.dataset.lane ? 'all' : card.dataset.lane;
      document.querySelector('[data-tab="backlog"]').click();
      renderBacklog();
    }});
  }});
}}

function statusBadge(st) {{
  if (st === 'in_progress') return '<span class="badge b-prog">In Progress</span>';
  if (st === 'done') return '<span class="badge b-done">Done</span>';
  if (st === 'deferred') return '<span class="badge b-src">Deferred</span>';
  return '<span class="badge b-src">Open</span>';
}}

function renderBacklog() {{
  const q = document.getElementById('f-search').value.trim().toLowerCase();
  const fp = document.getElementById('f-priority').value;
  const fst = document.getElementById('f-status').value;
  const fl = document.getElementById('f-lane').value;
  const fsrc = document.getElementById('f-source').value;

  const filtered = BACKLOG_ITEMS.filter(it => {{
    if (fp !== 'all' && it.p !== fp) return false;
    if (fst === 'active' && it.status === 'done') return false;
    if (fst !== 'all' && fst !== 'active' && it.status !== fst) return false;
    if (fl !== 'all' && it.lane !== fl) return false;
    if (fsrc !== 'all' && it.src !== fsrc) return false;
    if (q) {{
      const hay = `${{it.p}} ${{it.status}} ${{it.lane}} ${{it.src}} ${{it.ref}} ${{it.area}} ${{it.title}} ${{it.note}} ${{it.next_action}}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }}
    return true;
  }});

  const doneCnt = Object.values(triaged).filter(Boolean).length;
  document.getElementById('filter-stats').textContent =
    `Showing ${{filtered.length}} of ${{BACKLOG_ITEMS.length}} items` + (doneCnt ? ` · ${{doneCnt}} locally checked` : '');

  const tbody = document.getElementById('backlog-tbody');
  tbody.innerHTML = filtered.map(it => {{
    const pCls = 'b-' + it.p.toLowerCase();
    const isChecked = !!triaged[it.id];
    const rowCls = [isChecked ? 'triaged' : '', it.status === 'done' ? 'done-row' : ''].filter(Boolean).join(' ');
    const refHtml = it.url
      ? `<a href="${{esc(it.url)}}" target="_blank" rel="noopener">${{esc(it.ref)}} ↗</a>`
      : `<span>${{esc(it.ref)}}</span>`;
    return `
      <tr class="${{rowCls}}" data-id="${{esc(it.id)}}">
        <td><input type="checkbox" class="chk" data-id="${{esc(it.id)}}" ${{isChecked ? 'checked' : ''}}></td>
        <td><span class="badge ${{pCls}}">${{esc(it.p)}}</span></td>
        <td>${{statusBadge(it.status)}}</td>
        <td><code>${{esc(it.lane)}}</code></td>
        <td>
          <div><span class="badge b-src">${{esc(it.src)}}</span></div>
          <div style="font-size:11.5px;margin-top:4px;color:var(--text-muted)">${{refHtml}}</div>
        </td>
        <td>
          <div class="item-title">${{esc(it.title)}}</div>
          <div class="item-note">${{esc(it.note)}}</div>
        </td>
        <td><span style="font-size:12px;color:var(--text-muted)">${{esc(it.next_action)}}</span></td>
      </tr>`;
  }}).join('') || '<tr><td colspan="7" style="text-align:center;color:var(--text-muted);padding:28px">No matching items.</td></tr>';

  tbody.querySelectorAll('.chk').forEach(cb => {{
    cb.addEventListener('change', () => {{
      triaged[cb.dataset.id] = cb.checked;
      saveTriaged();
      renderBacklog();
    }});
  }});
}}

function renderTour() {{
  document.getElementById('tour-sections-list').innerHTML = TOUR_SECTIONS.map(([name, done, open]) => {{
    const total = done + open;
    const pct = total ? Math.round((done / total) * 100) : 0;
    const fillColor = pct === 100 ? 'var(--green)' : (pct > 0 ? 'var(--amber)' : 'var(--border)');
    return `
      <div class="tour-row">
        <div class="tour-name" title="${{esc(name)}}">${{esc(name)}}</div>
        <div class="bar-track"><div class="bar-fill" style="width:${{pct}}%;background:${{fillColor}}"></div></div>
        <div class="tour-pct">${{done}}/${{total}} (${{pct}}%)</div>
      </div>`;
  }}).join('');
}}

function renderMilestones() {{
  document.getElementById('ms-grid').innerHTML = MILESTONES.map(([id, title]) => `
    <div class="ms-pill" title="${{esc(id + ': ' + title)}}">
      <span class="ms-id">✓ ${{esc(id)}}</span>
      <span class="ms-title">${{esc(title)}}</span>
    </div>`).join('');
}}

document.querySelectorAll('.tab-btn').forEach(btn => {{
  btn.addEventListener('click', () => {{
    document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('active'));
    btn.classList.add('active');
    document.getElementById('tab-' + btn.dataset.tab).classList.add('active');
  }});
}});

['f-search', 'f-priority', 'f-status', 'f-lane', 'f-source'].forEach(id => {{
  document.getElementById(id).addEventListener('input', renderBacklog);
  document.getElementById(id).addEventListener('change', renderBacklog);
}});

const themeBtn = document.getElementById('theme-btn');
themeBtn.addEventListener('click', () => {{
  const cur = document.documentElement.getAttribute('data-theme');
  const next = cur === 'dark' ? 'light' : 'dark';
  document.documentElement.setAttribute('data-theme', next);
  themeBtn.textContent = next === 'dark' ? '☀ Light Mode' : '☾ Dark Mode';
}});

document.getElementById('reset-triage-btn').addEventListener('click', () => {{
  triaged = {{}};
  saveTriaged();
  renderBacklog();
}});

renderLanes();
renderBacklog();
renderTour();
renderMilestones();
</script>
</body>
</html>
"""


def _branch_badge(bucket: str) -> str:
    if bucket == "Review Code":
        return "b-p1"
    if bucket == "1-Hunk Conflict":
        return "b-p2"
    if bucket.startswith("Clean Docs"):
        return "b-done"
    return "b-src"


def _doc_badge(status: str) -> str:
    low = status.lower()
    if "bug" in low:
        return "b-p0"
    if "proposed" in low:
        return "b-p1"
    if "resolved" in low:
        return "b-done"
    if "accepted" in low:
        return "b-blue"
    return "b-p3"


def main() -> int:
    parser = argparse.ArgumentParser(description="Render .meta/MANAGER.md and .meta/dashboard.html from .meta/backlog.json")
    parser.add_argument("--sync-gh", action="store_true", help="Sync issue states & new open issues from GitHub via gh CLI")
    parser.add_argument("--check", action="store_true", help="Exit 1 if generated files are out of date")
    args = parser.parse_args()

    if not BACKLOG_JSON.exists():
        print(f"Error: {BACKLOG_JSON} not found", file=sys.stderr)
        return 1

    data = json.loads(BACKLOG_JSON.read_text(encoding="utf-8"))

    if args.sync_gh:
        updated, added = sync_github_issues(data)
        BACKLOG_JSON.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Synced GitHub issues: {updated} status update(s), {added} new issue(s) added.")

    tour_sections = parse_tour_sections(TOUR_MD)
    md_out = render_manager_md(data, tour_sections)
    html_out = render_dashboard_html(data, tour_sections)

    if args.check:
        stale = []
        if not MANAGER_MD.exists() or MANAGER_MD.read_text(encoding="utf-8") != md_out:
            stale.append(str(MANAGER_MD.relative_to(REPO_ROOT)))
        if not DASHBOARD_HTML.exists() or DASHBOARD_HTML.read_text(encoding="utf-8") != html_out:
            stale.append(str(DASHBOARD_HTML.relative_to(REPO_ROOT)))
        if stale:
            print("Stale generated planning files: " + ", ".join(stale), file=sys.stderr)
            print("Run: python3 scripts/render_backlog.py", file=sys.stderr)
            return 1
        print("OK: .meta/MANAGER.md and .meta/dashboard.html are up to date.")
        return 0

    MANAGER_MD.write_text(md_out, encoding="utf-8")
    DASHBOARD_HTML.write_text(html_out, encoding="utf-8")
    print(f"Rendered {MANAGER_MD.relative_to(REPO_ROOT)} and {DASHBOARD_HTML.relative_to(REPO_ROOT)} ({len(data.get('items', []))} items, {len(tour_sections)} TOUR sections).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
