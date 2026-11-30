"""FastAPI HTTP and SSE transports for the SemPKM MCP server."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from app.auth.dependencies import get_current_user_or_api
from app.auth.models import User
from app.config import TIMEOUT_DEFAULT, settings
from app.mcp.server import JSONRPC_PARSE_ERROR, MCPServer, jsonrpc_error
from app.mcp.tools import MCPAuthContext, MCPServices

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/mcp", tags=["mcp"])

_mcp_server = MCPServer()


@dataclass
class MCPSession:
    """Active SSE transport session state."""

    session_id: str
    user_id: str
    queue: asyncio.Queue[str] = field(default_factory=lambda: asyncio.Queue(maxsize=128))
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class MCPSessionManager:
    """In-memory registry for active /api/mcp/sse sessions."""

    def __init__(self) -> None:
        self._sessions: dict[str, MCPSession] = {}

    def create_session(self, user_id: str) -> MCPSession:
        session_id = uuid.uuid4().hex
        session = MCPSession(session_id=session_id, user_id=user_id)
        self._sessions[session_id] = session
        return session

    def get_session(self, session_id: str) -> MCPSession | None:
        return self._sessions.get(session_id)

    def remove_session(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)


def _get_session_manager(request: Request) -> MCPSessionManager:
    mgr = getattr(request.app.state, "mcp_sessions", None)
    if mgr is None:
        mgr = MCPSessionManager()
        request.app.state.mcp_sessions = mgr
    return mgr


def _build_auth_context(request: Request, user: User) -> MCPAuthContext:
    auth_method = getattr(request.state, "auth_method", "session")
    scopes = getattr(request.state, "api_token_scopes", None)
    return MCPAuthContext(
        user=user,
        auth_method=auth_method,
        scopes=set(scopes) if scopes is not None else None,
    )


def _build_services(request: Request) -> MCPServices:
    state = request.app.state
    return MCPServices(
        triplestore_client=state.triplestore_client,
        shapes_service=state.shapes_service,
        label_service=state.label_service,
        search_service=state.search_service,
        lint_service=state.lint_service,
        validation_service=state.validation_service,
        validation_queue=getattr(state, "validation_queue", None),
        model_service=getattr(state, "model_service", None),
        webhook_service=getattr(state, "webhook_service", None),
        lint_broadcast=getattr(state, "lint_broadcast", None),
        lint_filter_service=getattr(state, "lint_filter_service", None),
        base_namespace=settings.base_namespace,
    )


# ---------------------------------------------------------------------------
# Streamable HTTP Transport: POST /api/mcp (plus DELETE /api/mcp)
# ---------------------------------------------------------------------------


@router.post("")
async def mcp_streamable_http(
    request: Request,
    user: User = Depends(get_current_user_or_api),
) -> Response:
    """MCP Streamable HTTP endpoint (JSON-RPC 2.0 request/response)."""
    session_id = request.headers.get("mcp-session-id") or uuid.uuid4().hex
    raw_body = await request.body()
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception:
        return JSONResponse(
            status_code=400,
            content=jsonrpc_error(None, JSONRPC_PARSE_ERROR, "Parse error: invalid JSON"),
            headers={"Mcp-Session-Id": session_id},
        )

    ctx = _build_auth_context(request, user)
    services = _build_services(request)
    result = await _mcp_server.handle_payload(payload, services, ctx)

    if result is None:
        return Response(status_code=202, headers={"Mcp-Session-Id": session_id})

    return JSONResponse(
        status_code=200,
        content=result,
        headers={"Mcp-Session-Id": session_id},
    )


@router.delete("")
async def mcp_streamable_http_delete(
    request: Request,
    user: User = Depends(get_current_user_or_api),
) -> Response:
    """Close an MCP Streamable HTTP session."""
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# SSE Transport: GET /api/mcp/sse & POST /api/mcp/messages
# ---------------------------------------------------------------------------


@router.get("/sse")
async def mcp_sse_stream(
    request: Request,
    user: User = Depends(get_current_user_or_api),
) -> StreamingResponse:
    """Open an MCP SSE stream and emit the /api/mcp/messages endpoint event."""
    mgr = _get_session_manager(request)
    session = mgr.create_session(str(user.id))
    shutdown_event = getattr(request.app.state, "shutdown_event", None)

    async def event_generator():
        try:
            # First SSE event per MCP 2024-11-05 SSE specification
            yield f"event: endpoint\ndata: /api/mcp/messages?session_id={session.session_id}\n\n"

            while not (shutdown_event and shutdown_event.is_set()):
                if await request.is_disconnected():
                    break
                try:
                    get_task = asyncio.ensure_future(session.queue.get())
                    wait_tasks = {get_task}
                    shutdown_task = None
                    if shutdown_event is not None:
                        shutdown_task = asyncio.ensure_future(shutdown_event.wait())
                        wait_tasks.add(shutdown_task)

                    done, pending = await asyncio.wait(
                        wait_tasks,
                        timeout=TIMEOUT_DEFAULT,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for task in pending:
                        task.cancel()
                    if shutdown_task is not None and shutdown_task in done:
                        break
                    if get_task in done:
                        msg_json = get_task.result()
                        yield f"event: message\ndata: {msg_json}\n\n"
                    else:
                        yield ": keepalive\n\n"
                except asyncio.CancelledError:
                    break
        finally:
            mgr.remove_session(session.session_id)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/messages")
async def mcp_sse_messages(
    request: Request,
    session_id: str = Query(..., min_length=1, description="SSE session ID"),
    user: User = Depends(get_current_user_or_api),
) -> Response:
    """Receive JSON-RPC 2.0 messages for an active /api/mcp/sse session."""
    mgr = _get_session_manager(request)
    session = mgr.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Unknown or expired MCP SSE session")
    if session.user_id != str(user.id):
        raise HTTPException(status_code=403, detail="MCP session belongs to another user")

    raw_body = await request.body()
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception:
        err_json = json.dumps(
            jsonrpc_error(None, JSONRPC_PARSE_ERROR, "Parse error: invalid JSON")
        )
        await session.queue.put(err_json)
        return JSONResponse(status_code=400, content={"error": "Invalid JSON"})

    ctx = _build_auth_context(request, user)
    services = _build_services(request)
    result = await _mcp_server.handle_payload(payload, services, ctx)

    if result is not None:
        await session.queue.put(json.dumps(result, default=str))

    return JSONResponse(status_code=202, content={"accepted": True})
