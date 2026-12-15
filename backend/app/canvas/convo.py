"""Streaming AI Convo Note turn engine for Spatial Canvas (M-C4).

Reuses SemPKM's configured LLM provider (LLMConfigService + OpenAI-compatible
streaming chat completions), streams typed SSE events (`markdown_delta`,
`canvas_op`, `done`), strips `<canvas_ops>...</canvas_ops>` from displayed
Markdown incrementally across chunk boundaries, and degrades gracefully with a
deterministic heuristic synthesis when no LLM is configured in Settings.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import AsyncGenerator
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.canvas.schemas import ConvoTurnRequest
from app.config import TIMEOUT_LLM
from app.services.llm import LLMConfigService

logger = logging.getLogger(__name__)

_OPEN_TAG = "<canvas_ops>"
_CLOSE_TAG = "</canvas_ops>"
_OPEN_TAG_LEN = len(_OPEN_TAG)
_CLOSE_TAG_LEN = len(_CLOSE_TAG)

_SAFE_COLOR_RE = re.compile(r"^(#[0-9a-fA-F]{3,8}|[a-zA-Z0-9_-]{1,24})$")
_CODE_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*\n?(.*?)\n?\s*```\s*$", re.DOTALL | re.IGNORECASE)

_ALLOWED_NODE_TYPES = {"mindmap", "sticky", "shape", "draft"}
_ALLOWED_EDGE_KINDS = {"mindmap-branch", "synthesized", "context-wire", "annotation"}
_ALLOWED_FRAME_MODES = {"group", "pull", "push"}
_MAX_SPAWN_NODES = 8
_MAX_SPAWN_EDGES = 16
_MAX_SPAWN_FRAMES = 4
_MAX_ARRANGEMENTS = 12


def format_sse(event: str, payload: dict[str, Any]) -> str:
    """Format a typed Server-Sent Event frame."""
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


class CanvasOpsStreamParser:
    """Incremental streaming parser that strips `<canvas_ops>...</canvas_ops>` from Markdown.

    Safely handles tags split across arbitrary token/chunk boundaries without
    leaking raw XML or JSON payloads into emitted `markdown_delta` strings.
    """

    def __init__(self) -> None:
        self._pending: str = ""
        self._in_ops: bool = False
        self._ops_buf: str = ""
        self.raw_ops_blocks: list[str] = []

    def feed(self, chunk: str) -> str:
        """Consume a streamed text chunk and return safe visible Markdown to emit."""
        if not chunk:
            return ""

        out_parts: list[str] = []
        if self._in_ops:
            self._ops_buf += chunk
        else:
            self._pending += chunk

        while True:
            if not self._in_ops:
                lower_pending = self._pending.lower()
                idx = lower_pending.find(_OPEN_TAG)
                if idx != -1:
                    if idx > 0:
                        out_parts.append(self._pending[:idx])
                    rest = self._pending[idx + _OPEN_TAG_LEN :]
                    self._pending = ""
                    self._in_ops = True
                    self._ops_buf = rest
                    continue

                # Check if pending ends with a partial prefix of "<canvas_ops>"
                hold_len = self._partial_suffix_len(lower_pending, _OPEN_TAG)
                if hold_len > 0:
                    safe_end = len(self._pending) - hold_len
                    if safe_end > 0:
                        out_parts.append(self._pending[:safe_end])
                        self._pending = self._pending[safe_end:]
                else:
                    if self._pending:
                        out_parts.append(self._pending)
                        self._pending = ""
                break
            else:
                lower_ops = self._ops_buf.lower()
                close_idx = lower_ops.find(_CLOSE_TAG)
                if close_idx != -1:
                    raw_block = self._ops_buf[:close_idx].strip()
                    if raw_block:
                        self.raw_ops_blocks.append(raw_block)
                    rest = self._ops_buf[close_idx + _CLOSE_TAG_LEN :]
                    self._ops_buf = ""
                    self._in_ops = False
                    self._pending = rest
                    continue
                break

        return "".join(out_parts)

    def finalize(self) -> str:
        """Flush any remaining safe Markdown and capture any unclosed ops payload."""
        if self._in_ops:
            raw_block = self._ops_buf.strip()
            if raw_block:
                self.raw_ops_blocks.append(raw_block)
            self._ops_buf = ""
            self._in_ops = False
            return ""

        rem = self._pending
        self._pending = ""
        return rem

    @staticmethod
    def _partial_suffix_len(text: str, needle: str) -> int:
        max_check = min(len(text), len(needle) - 1)
        for length in range(max_check, 0, -1):
            if text.endswith(needle[:length]):
                return length
        return 0


def sanitize_canvas_op(
    raw_text: str,
    *,
    existing_node_ids: set[str] | None = None,
) -> dict[str, Any] | None:
    """Parse and defensively sanitize a `<canvas_ops>` JSON block.

    Supports both ``spawn_cluster`` (backward compatible) and wider tentative
    ``propose_ops`` referencing existing card IDs (``targetNodeIds``),
    tentative annotation arrows, tentative frames, and selection arrangements.
    """
    if not raw_text or not isinstance(raw_text, str):
        return None

    cleaned = raw_text.strip()
    fence_match = _CODE_FENCE_RE.match(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    try:
        parsed = json.loads(cleaned)
    except Exception:
        logger.warning("canvas.convo.invalid_canvas_ops_json: snippet=%s", cleaned[:180])
        return None

    if not isinstance(parsed, dict):
        return None

    op_name = str(parsed.get("op") or "spawn_cluster").strip()
    if op_name not in ("spawn_cluster", "propose_ops"):
        return None

    known_existing_ids: set[str] = set()
    if existing_node_ids:
        for eid in existing_node_ids:
            s_eid = str(eid or "").strip()[:120]
            if s_eid:
                known_existing_ids.add(s_eid)

    raw_target_ids = parsed.get("targetNodeIds")
    target_node_ids: list[str] = []
    if isinstance(raw_target_ids, list):
        for tid in raw_target_ids[:24]:
            s_tid = str(tid or "").strip()[:120]
            if not s_tid or s_tid in target_node_ids:
                continue
            if existing_node_ids is not None and s_tid not in known_existing_ids:
                continue
            target_node_ids.append(s_tid)
            known_existing_ids.add(s_tid)

    raw_nodes = parsed.get("nodes")
    sanitized_nodes: list[dict[str, Any]] = []
    valid_temp_ids: set[str] = set()

    if isinstance(raw_nodes, list):
        for idx, item in enumerate(raw_nodes[:_MAX_SPAWN_NODES]):
            if not isinstance(item, dict):
                continue
            temp_id = str(item.get("tempId") or f"tmp_{idx + 1}").strip()[:48]
            if not temp_id:
                temp_id = f"tmp_{idx + 1}"
            if temp_id in valid_temp_ids:
                temp_id = f"{temp_id}_{idx + 1}"

            node_type = str(item.get("nodeType") or "mindmap").strip().lower()
            if node_type not in _ALLOWED_NODE_TYPES:
                node_type = "mindmap"

            title = str(item.get("title") or "").strip()[:120]
            markdown = str(item.get("markdown") or "").strip()[:4000]
            if not title and not markdown:
                continue
            if not title:
                title = markdown.splitlines()[0].lstrip("#").strip()[:80] or f"Idea {idx + 1}"

            suggested_rdf_type = str(item.get("suggestedRdfType") or "").strip()[:120]
            raw_color = str(item.get("color") or "").strip()
            if raw_color and _SAFE_COLOR_RE.match(raw_color):
                color = raw_color
            else:
                color = "amber" if node_type == "sticky" else "teal"

            valid_temp_ids.add(temp_id)
            node_out: dict[str, Any] = {
                "tempId": temp_id,
                "nodeType": node_type,
                "title": title,
                "markdown": markdown,
                "suggestedRdfType": suggested_rdf_type,
                "color": color,
                "tentative": True,
                "provenance": "ai",
            }
            if item.get("discourseRole"):
                node_out["discourseRole"] = str(item["discourseRole"]).strip()[:40]
            if item.get("shape"):
                node_out["shape"] = str(item["shape"]).strip()[:32]
            sanitized_nodes.append(node_out)

    all_ref_ids = valid_temp_ids | known_existing_ids

    raw_edges = parsed.get("edges")
    sanitized_edges: list[dict[str, Any]] = []
    if isinstance(raw_edges, list):
        for edge in raw_edges[:_MAX_SPAWN_EDGES]:
            if not isinstance(edge, dict):
                continue
            src = str(edge.get("from") or edge.get("source") or "").strip()[:120]
            tgt = str(edge.get("to") or edge.get("target") or "").strip()[:120]
            if not src or not tgt or src == tgt:
                continue
            src_lower = src.lower()
            if src_lower in ("root", "convo"):
                src = src_lower
            if tgt not in all_ref_ids:
                continue
            if src not in all_ref_ids and src not in ("root", "convo"):
                continue

            edge_kind = str(edge.get("edgeKind") or "mindmap-branch").strip().lower()
            if edge_kind not in _ALLOWED_EDGE_KINDS:
                edge_kind = "mindmap-branch"

            label = str(edge.get("label") or "").strip()[:60]
            sanitized_edges.append(
                {
                    "from": src,
                    "to": tgt,
                    "edgeKind": edge_kind,
                    "label": label or ("related" if edge_kind == "annotation" else "branch"),
                }
            )

    raw_frames = parsed.get("frames")
    sanitized_frames: list[dict[str, Any]] = []
    if isinstance(raw_frames, list):
        for idx, fr in enumerate(raw_frames[:_MAX_SPAWN_FRAMES]):
            if not isinstance(fr, dict):
                continue
            fr_title = str(fr.get("title") or "").strip()[:120]
            if not fr_title:
                continue
            fr_mode = str(fr.get("mode") or "group").strip().lower()
            if fr_mode not in _ALLOWED_FRAME_MODES:
                fr_mode = "group"
            raw_fc = str(fr.get("color") or "").strip()
            fr_color = raw_fc if (raw_fc and _SAFE_COLOR_RE.match(raw_fc)) else "5"
            fr_node_ids = [
                str(nid).strip()[:120]
                for nid in (fr.get("nodeIds") or [])
                if str(nid).strip()[:120] in all_ref_ids
            ]
            fr_obj: dict[str, Any] = {
                "tempId": str(fr.get("tempId") or f"frame_tmp_{idx + 1}").strip()[:48],
                "title": fr_title,
                "mode": fr_mode,
                "color": fr_color,
                "nodeIds": fr_node_ids,
                "tentative": True,
                "provenance": "ai",
            }
            for coord_key in ("x", "y", "width", "height"):
                val = fr.get(coord_key)
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    fr_obj[coord_key] = float(val)
            sanitized_frames.append(fr_obj)

    raw_arrangements = parsed.get("arrangements")
    sanitized_arrangements: list[dict[str, Any]] = []
    if isinstance(raw_arrangements, list):
        for arr in raw_arrangements[:_MAX_ARRANGEMENTS]:
            if not isinstance(arr, dict):
                continue
            nid = str(arr.get("nodeId") or "").strip()[:120]
            if not nid or nid not in all_ref_ids:
                continue
            arr_obj: dict[str, Any] = {
                "nodeId": nid,
                "tentative": True,
                "provenance": "ai",
            }
            for num_key in ("x", "y", "dx", "dy"):
                val = arr.get(num_key)
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    arr_obj[num_key] = float(val)
            if arr.get("role"):
                arr_obj["role"] = str(arr["role"]).strip()[:40]
            if any(k in arr_obj for k in ("x", "y", "dx", "dy")):
                sanitized_arrangements.append(arr_obj)

    if not sanitized_nodes and not sanitized_edges and not sanitized_frames and not sanitized_arrangements:
        return None

    result: dict[str, Any] = {
        "op": op_name,
        "nodes": sanitized_nodes,
        "edges": sanitized_edges,
        "tentative": True,
        "provenance": "ai",
    }
    if target_node_ids:
        result["targetNodeIds"] = target_node_ids
    if sanitized_frames:
        result["frames"] = sanitized_frames
    if sanitized_arrangements:
        result["arrangements"] = sanitized_arrangements
    return result


def _summarize_wired_node_line(node: dict[str, Any]) -> str:
    """Format a compact one-line summary of a wired canvas node."""
    nid = str(node.get("id") or "").strip()
    title = str(node.get("title") or node.get("label") or node.get("uri") or nid or "Untitled").strip()[:100]
    type_label = str(node.get("typeLabel") or node.get("nodeType") or "").strip()[:40]
    uri = str(node.get("uri") or "").strip()
    md_text = str(node.get("markdown") or node.get("body") or "").strip()
    snippet = " ".join(md_text.split())[:180] if md_text else ""

    header = f"**{title}**"
    if nid:
        header += f" [id:{nid}]"
    if type_label:
        header += f" ({type_label})"
    if uri:
        header += f" `{uri}`"
    if snippet:
        header += f" — {snippet}"
    return header


def build_convo_system_prompt(
    wired_nodes: list[dict[str, Any]],
    context_mode: str,
    spawn_nodes: bool,
) -> str:
    """Build the system prompt for Spatial Canvas AI Convo Note turns."""
    sections: list[str] = [
        "You are SemPKM's Spatial Canvas AI synthesis assistant.",
        "Respond with clear, concise, structured Markdown suitable for a growing canvas note.",
        f"Context scope mode: {context_mode}.",
    ]

    if context_mode != "isolated" and wired_nodes:
        ctx_lines = ["## Connected Canvas Context"]
        for node in wired_nodes[:25]:
            if isinstance(node, dict):
                ctx_lines.append(f"- {_summarize_wired_node_line(node)}")
        sections.append("\n".join(ctx_lines))
    elif context_mode == "isolated":
        sections.append("Respond strictly from the user's prompt and conversation history without external canvas cards.")

    if spawn_nodes:
        sections.append(
            "## Optional Spatial Canvas Card Synthesis\n"
            "When the user's prompt benefits from spawning or arranging tentative canvas items, "
            "append ONE valid JSON block wrapped in <canvas_ops>...</canvas_ops> at the very end of your response "
            "(never mention the XML tag in prose). You may reference existing card IDs via `targetNodeIds`, "
            "propose tentative `annotation` arrows, `frames`, and `arrangements`. Use this schema:\n"
            "<canvas_ops>\n"
            '{"op": "spawn_cluster", "targetNodeIds": ["existing_id"], '
            '"nodes": [{"tempId": "c1", "nodeType": "mindmap", '
            '"title": "Concise Title", "markdown": "- Bullet point", "suggestedRdfType": "Note", "color": "teal"}], '
            '"edges": [{"from": "c1", "to": "existing_id", "edgeKind": "annotation", "label": "informs"}], '
            '"frames": [{"tempId": "f1", "title": "Cluster Frame", "mode": "group", "nodeIds": ["c1", "existing_id"]}], '
            '"arrangements": [{"nodeId": "existing_id", "dx": 48, "dy": 0}]}\n'
            "</canvas_ops>"
        )

    return "\n\n".join(sections)


def _derive_topic_from_prompt(prompt: str) -> str:
    """Extract a crisp short topic title from a user prompt."""
    clean = " ".join(prompt.strip().split())
    clean = clean.rstrip("?!.:;")
    if len(clean) <= 56:
        return clean or "Canvas Synthesis"
    return clean[:53].rstrip() + "..."


def build_heuristic_fallback_response(
    req: ConvoTurnRequest,
) -> tuple[list[str], dict[str, Any] | None]:
    """Build deterministic Markdown chunks + optional heuristic `canvas_op` when no LLM is configured."""
    topic = _derive_topic_from_prompt(req.prompt)
    active_nodes = (
        [n for n in req.wiredNodes if isinstance(n, dict)]
        if req.contextMode != "isolated"
        else []
    )

    chunks: list[str] = []
    chunks.append(f"### Synthesis: {topic}\n\n")

    if active_nodes:
        node_lines = [f"- {_summarize_wired_node_line(n)}" for n in active_nodes[:8]]
        chunks.append(
            f"**Wired Context ({len(active_nodes)} card{'s' if len(active_nodes) != 1 else ''}):**\n"
            + "\n".join(node_lines)
            + "\n\n"
        )
    elif req.contextMode == "isolated":
        chunks.append("_Running in Isolated mode — synthesizing directly from your prompt._\n\n")
    else:
        chunks.append("_No wired canvas cards attached yet — wire cards onto this Convo Note for richer context._\n\n")

    chunks.append(
        "> **Note:** Configure an LLM in Settings → AI to enable live LLM responses. "
        "Showing a local structured synthesis so you can continue mapping ideas on the canvas.\n"
    )

    canvas_op: dict[str, Any] | None = None
    if req.spawnNodes:
        wired_titles = [
            str(n.get("title") or n.get("label") or n.get("id") or "Card").strip()[:60]
            for n in active_nodes[:4]
        ]
        summary_bullets = [f"- Prompt focus: {topic}"]
        for wt in wired_titles:
            summary_bullets.append(f"- Incorporates context from **{wt}**")
        if not wired_titles:
            summary_bullets.append("- Wire related RDF objects or drafts to enrich this synthesis")

        nodes: list[dict[str, Any]] = [
            {
                "tempId": "synth_1",
                "nodeType": "mindmap",
                "title": f"Key Takeaways: {topic}"[:120],
                "markdown": "\n".join(summary_bullets),
                "suggestedRdfType": "Note",
                "color": "teal",
            },
            {
                "tempId": "synth_2",
                "nodeType": "sticky",
                "title": "Next Steps",
                "markdown": (
                    f"- [ ] Review synthesis for **{topic}**\n"
                    "- [ ] Promote validated insights to RDF objects"
                ),
                "suggestedRdfType": "Task",
                "color": "amber",
            },
        ]
        edges: list[dict[str, Any]] = [
            {
                "from": "synth_1",
                "to": "synth_2",
                "edgeKind": "mindmap-branch",
                "label": "action items",
            }
        ]
        target_ids = [str(n.get("id")).strip() for n in active_nodes if n.get("id")]
        if target_ids:
            edges.append(
                {
                    "from": "synth_1",
                    "to": target_ids[0],
                    "edgeKind": "annotation",
                    "label": "synthesizes",
                }
            )
        canvas_op = {
            "op": "spawn_cluster",
            "nodes": nodes,
            "edges": edges,
            "tentative": True,
            "provenance": "ai",
        }
        if target_ids:
            canvas_op["targetNodeIds"] = target_ids

    return chunks, canvas_op


def _completions_url(base_url: str) -> str:
    cleaned = base_url.rstrip("/")
    if cleaned.endswith("/v1"):
        return f"{cleaned}/chat/completions"
    return f"{cleaned}/v1/chat/completions"


async def stream_convo_turn(
    req: ConvoTurnRequest,
    db: AsyncSession,
    *,
    llm_config_service: LLMConfigService | None = None,
) -> AsyncGenerator[str, None]:
    """Stream typed SSE events for a single Spatial Canvas AI Convo turn."""
    svc = llm_config_service or LLMConfigService()
    config: dict[str, Any] = {"api_base_url": "", "api_key_set": False, "default_model": ""}
    try:
        config = await svc.get_config(db)
    except Exception:
        logger.warning("canvas.convo.config_load_failed; falling back to heuristic synthesis", exc_info=True)

    base_url = (config.get("api_base_url") or "").strip().rstrip("/")

    # Graceful unconfigured-LLM fallback (never crash with 500)
    if not base_url:
        chunks, fallback_op = build_heuristic_fallback_response(req)
        for chunk in chunks:
            yield format_sse("markdown_delta", {"delta": chunk})
        spawned_count = 0
        if req.spawnNodes and fallback_op:
            spawned_count = len(fallback_op.get("nodes", []))
            yield format_sse("canvas_op", fallback_op)
        yield format_sse("done", {"model": "heuristic-fallback", "spawnedCount": spawned_count})
        return

    requested_model = (req.model or "").strip()
    if requested_model and requested_model.lower() != "default":
        model = requested_model
    else:
        model = (config.get("default_model") or "").strip() or "gpt-4o"

    api_key: str | None = None
    try:
        api_key = await svc.get_decrypted_api_key(db)
    except Exception:
        logger.warning("canvas.convo.api_key_decrypt_failed", exc_info=True)

    system_prompt = build_convo_system_prompt(
        req.wiredNodes,
        req.contextMode,
        req.spawnNodes,
    )
    messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
    for item in req.history[-20:]:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").strip().lower()
        content = str(item.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content[:8000]})
    messages.append({"role": "user", "content": req.prompt})

    headers: dict[str, str] = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload = {
        "model": model,
        "messages": messages,
        "stream": True,
    }

    parser = CanvasOpsStreamParser()
    spawned_count = 0

    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_LLM) as http_client:
            async with http_client.stream(
                "POST",
                _completions_url(base_url),
                headers=headers,
                json=payload,
            ) as response:
                if response.status_code != 200:
                    error_body = ""
                    async for err_chunk in response.aiter_text():
                        error_body += err_chunk
                        if len(error_body) >= 300:
                            break
                    logger.warning(
                        "canvas.convo.llm_http_error: status=%d, body=%s",
                        response.status_code,
                        error_body[:300],
                    )
                    yield format_sse(
                        "markdown_delta",
                        {
                            "delta": (
                                f"\n\n> **LLM Provider Error ({response.status_code}):** "
                                "Could not stream a live response. Check your LLM settings in Settings → AI.\n"
                            )
                        },
                    )
                    yield format_sse("done", {"model": model, "spawnedCount": 0})
                    return

                async for line in response.aiter_lines():
                    if not line:
                        continue
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str or data_str == "[DONE]":
                        continue
                    try:
                        chunk_obj = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    choices = chunk_obj.get("choices")
                    if not isinstance(choices, list) or not choices:
                        continue
                    delta_obj = choices[0].get("delta") or {}
                    content_token = delta_obj.get("content")
                    if not content_token or not isinstance(content_token, str):
                        continue

                    visible = parser.feed(content_token)
                    if visible:
                        yield format_sse("markdown_delta", {"delta": visible})

    except Exception as exc:
        logger.warning("canvas.convo.stream_exception: %s", str(exc), exc_info=True)
        yield format_sse(
            "markdown_delta",
            {
                "delta": (
                    "\n\n> **Connection Notice:** Unable to reach the configured LLM endpoint. "
                    "Verify the URL and credentials in Settings → AI.\n"
                )
            },
        )
        yield format_sse("done", {"model": model, "spawnedCount": 0})
        return

    trailing = parser.finalize()
    if trailing:
        yield format_sse("markdown_delta", {"delta": trailing})

    existing_ids = {
        str(n.get("id")).strip()
        for n in req.wiredNodes
        if isinstance(n, dict) and n.get("id")
    }
    if req.spawnNodes:
        for raw_block in parser.raw_ops_blocks:
            sanitized = sanitize_canvas_op(raw_block, existing_node_ids=existing_ids)
            if sanitized:
                spawned_count += len(sanitized.get("nodes", []))
                yield format_sse("canvas_op", sanitized)

    yield format_sse("done", {"model": model, "spawnedCount": spawned_count})
