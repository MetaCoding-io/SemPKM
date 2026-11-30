"""Stdio MCP transport bridge for SemPKM (`python -m app.mcp.stdio`).

Reads newline-delimited JSON-RPC 2.0 messages from stdin, forwards them to
the SemPKM Streamable HTTP endpoint (`{SEMPKM_URL}/api/mcp`) with Bearer token
authentication (`SEMPKM_API_TOKEN`), and writes responses to stdout.

All diagnostics are logged strictly to stderr so stdout remains clean JSON-RPC.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from typing import Any, TextIO

import httpx

from app.mcp.server import (
    JSONRPC_INTERNAL_ERROR,
    JSONRPC_PARSE_ERROR,
    jsonrpc_error,
)

MCP_AUTH_ERROR = -32001
MCP_FORBIDDEN_ERROR = -32003


class MCPStdioBridge:
    """Bridges newline-delimited stdio JSON-RPC messages to HTTP /api/mcp."""

    def __init__(
        self,
        base_url: str,
        api_token: str,
        *,
        timeout: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_token = api_token
        self.timeout = timeout
        self._transport = transport
        self._session_id: str | None = None

    def _endpoint_url(self) -> str:
        if self.base_url.endswith("/api/mcp"):
            return self.base_url
        return f"{self.base_url}/api/mcp"

    async def process_line(
        self,
        line: str,
        client: httpx.AsyncClient,
    ) -> str | None:
        """Process a single raw JSON-RPC line and return JSON response text or None."""
        stripped = line.strip()
        if not stripped:
            return None

        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError as exc:
            return json.dumps(
                jsonrpc_error(None, JSONRPC_PARSE_ERROR, f"Parse error: {exc}")
            )

        req_id = payload.get("id") if isinstance(payload, dict) else None
        is_notification = isinstance(payload, dict) and (
            "id" not in payload or payload["id"] is None
        )

        if not self.api_token:
            if is_notification:
                return None
            return json.dumps(
                jsonrpc_error(
                    req_id,
                    MCP_AUTH_ERROR,
                    "SEMPKM_API_TOKEN environment variable is not set",
                )
            )

        headers: dict[str, str] = {
            "Authorization": f"Bearer {self.api_token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id

        try:
            resp = await client.post(
                self._endpoint_url(),
                content=json.dumps(payload),
                headers=headers,
            )
        except Exception as exc:
            if is_notification:
                return None
            return json.dumps(
                jsonrpc_error(
                    req_id,
                    JSONRPC_INTERNAL_ERROR,
                    f"Connection error calling {self._endpoint_url()}: {exc}",
                )
            )

        session_hdr = resp.headers.get("mcp-session-id")
        if session_hdr:
            self._session_id = session_hdr

        if resp.status_code == 202:
            return None

        if resp.status_code == 401:
            if is_notification:
                return None
            return json.dumps(
                jsonrpc_error(
                    req_id,
                    MCP_AUTH_ERROR,
                    f"Authentication failed (HTTP 401): {resp.text}",
                )
            )

        if resp.status_code == 403:
            if is_notification:
                return None
            return json.dumps(
                jsonrpc_error(
                    req_id,
                    MCP_FORBIDDEN_ERROR,
                    f"Forbidden (HTTP 403): {resp.text}",
                )
            )

        if resp.status_code >= 400:
            try:
                body = resp.json()
                if isinstance(body, dict) and "jsonrpc" in body:
                    return json.dumps(body)
            except Exception:
                pass
            if is_notification:
                return None
            return json.dumps(
                jsonrpc_error(
                    req_id,
                    JSONRPC_INTERNAL_ERROR,
                    f"HTTP {resp.status_code}: {resp.text}",
                )
            )

        if not resp.content:
            return None

        try:
            body_json: Any = resp.json()
        except Exception as exc:
            if is_notification:
                return None
            return json.dumps(
                jsonrpc_error(
                    req_id,
                    JSONRPC_INTERNAL_ERROR,
                    f"Invalid JSON response from server: {exc}",
                )
            )
        return json.dumps(body_json)

    async def run(
        self,
        stdin: TextIO | None = None,
        stdout: TextIO | None = None,
    ) -> None:
        """Read lines from *stdin*, dispatch to /api/mcp, write responses to *stdout*."""
        in_stream = stdin or sys.stdin
        out_stream = stdout or sys.stdout

        client_kwargs: dict[str, Any] = {"timeout": self.timeout}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport

        async with httpx.AsyncClient(**client_kwargs) as client:
            while True:
                line = await asyncio.to_thread(in_stream.readline)
                if line == "":
                    break
                response_text = await self.process_line(line, client)
                if response_text is not None:
                    out_stream.write(response_text + "\n")
                    out_stream.flush()


def main() -> int:
    """CLI entrypoint for `python -m app.mcp.stdio`."""
    sempkm_url = os.environ.get("SEMPKM_URL", "http://localhost:8000").strip()
    api_token = os.environ.get("SEMPKM_API_TOKEN", "").strip()
    try:
        timeout = float(os.environ.get("SEMPKM_MCP_TIMEOUT", "30.0"))
    except ValueError:
        timeout = 30.0

    if not api_token:
        print(
            "Warning: SEMPKM_API_TOKEN is not set; MCP requests will fail with -32001.",
            file=sys.stderr,
        )

    bridge = MCPStdioBridge(sempkm_url, api_token, timeout=timeout)
    try:
        asyncio.run(bridge.run())
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
