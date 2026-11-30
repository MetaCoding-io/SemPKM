"""JSON-RPC 2.0 Model Context Protocol (MCP) server implementation."""

from __future__ import annotations

import json
import logging
from typing import Any

from app.config import settings
from app.mcp.tools import (
    TOOL_DEFINITIONS,
    InvalidToolParamsError,
    MCPAuthContext,
    MCPServices,
    MCPToolExecutor,
    ToolExecutionError,
    ToolPermissionError,
)

logger = logging.getLogger(__name__)

SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2025-03-26"

# JSON-RPC 2.0 standard error codes
JSONRPC_PARSE_ERROR = -32700
JSONRPC_INVALID_REQUEST = -32600
JSONRPC_METHOD_NOT_FOUND = -32601
JSONRPC_INVALID_PARAMS = -32602
JSONRPC_INTERNAL_ERROR = -32603

# MCP / application error codes
MCP_RESOURCE_NOT_FOUND = -32002
MCP_FORBIDDEN = -32003

STATIC_RESOURCES: list[dict[str, str]] = [
    {
        "uri": "sempkm://types",
        "name": "Installed Types",
        "description": "All RDF object types defined by installed Mental Models and custom types.",
        "mimeType": "application/json",
    },
    {
        "uri": "sempkm://lint/status",
        "name": "SHACL Validation Status",
        "description": "Summary of the latest SHACL validation run (conforms, violation/warning counts).",
        "mimeType": "application/json",
    },
]

RESOURCE_TEMPLATES: list[dict[str, str]] = [
    {
        "uriTemplate": "sempkm://object/{iri}",
        "name": "Knowledge Graph Object",
        "description": "Full properties, Markdown body + body_hash, and relations for a SemPKM object.",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "sempkm://shape/{type_iri}",
        "name": "Type SHACL Shape",
        "description": "SHACL NodeShape property constraints and form metadata for a type IRI.",
        "mimeType": "application/json",
    },
]


def jsonrpc_result(req_id: Any, result: Any) -> dict[str, Any]:
    """Construct a JSON-RPC 2.0 success response."""
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def jsonrpc_error(
    req_id: Any, code: int, message: str, data: Any = None
) -> dict[str, Any]:
    """Construct a JSON-RPC 2.0 error response."""
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


class MCPServer:
    """Stateless JSON-RPC 2.0 MCP protocol dispatcher."""

    def __init__(self, server_name: str = "sempkm-mcp") -> None:
        self._server_name = server_name

    async def handle_payload(
        self,
        payload: Any,
        services: MCPServices,
        ctx: MCPAuthContext,
    ) -> dict[str, Any] | list[dict[str, Any]] | None:
        """Handle a parsed JSON-RPC 2.0 message or batch array.

        Returns None when the payload contains only notifications.
        """
        if isinstance(payload, list):
            if not payload:
                return jsonrpc_error(None, JSONRPC_INVALID_REQUEST, "Empty JSON-RPC batch")
            responses: list[dict[str, Any]] = []
            for item in payload:
                resp = await self.handle_message(item, services, ctx)
                if resp is not None:
                    responses.append(resp)
            return responses if responses else None

        if isinstance(payload, dict):
            return await self.handle_message(payload, services, ctx)

        return jsonrpc_error(None, JSONRPC_INVALID_REQUEST, "Invalid Request: expected JSON object or array")

    async def handle_message(
        self,
        msg: Any,
        services: MCPServices,
        ctx: MCPAuthContext,
    ) -> dict[str, Any] | None:
        """Process a single JSON-RPC 2.0 request or notification."""
        if not isinstance(msg, dict):
            return jsonrpc_error(None, JSONRPC_INVALID_REQUEST, "Invalid Request: message must be an object")

        has_id = "id" in msg and msg["id"] is not None
        req_id = msg.get("id")

        if msg.get("jsonrpc") != "2.0":
            return jsonrpc_error(req_id if has_id else None, JSONRPC_INVALID_REQUEST, "Invalid Request: jsonrpc must be '2.0'")

        method = msg.get("method")
        if not isinstance(method, str) or not method:
            return jsonrpc_error(req_id if has_id else None, JSONRPC_INVALID_REQUEST, "Invalid Request: missing method")

        params = msg.get("params")
        if params is not None and not isinstance(params, dict):
            if not has_id:
                return None
            return jsonrpc_error(req_id, JSONRPC_INVALID_PARAMS, "Invalid params: expected object")
        params_dict: dict[str, Any] = params or {}

        # Notifications have no id and expect no response
        if not has_id:
            if method.startswith("notifications/"):
                logger.debug("MCP notification received: %s", method)
            return None

        try:
            result = await self._dispatch_method(method, params_dict, services, ctx)
            return jsonrpc_result(req_id, result)
        except ToolPermissionError as exc:
            return jsonrpc_error(req_id, MCP_FORBIDDEN, str(exc))
        except InvalidToolParamsError as exc:
            return jsonrpc_error(req_id, JSONRPC_INVALID_PARAMS, str(exc))
        except _MethodNotFoundError as exc:
            return jsonrpc_error(req_id, JSONRPC_METHOD_NOT_FOUND, str(exc))
        except _ResourceNotFoundError as exc:
            return jsonrpc_error(req_id, MCP_RESOURCE_NOT_FOUND, str(exc))
        except Exception as exc:
            logger.exception("Unhandled error in MCP method %s", method)
            return jsonrpc_error(req_id, JSONRPC_INTERNAL_ERROR, f"Internal error: {exc}")

    async def _dispatch_method(
        self,
        method: str,
        params: dict[str, Any],
        services: MCPServices,
        ctx: MCPAuthContext,
    ) -> Any:
        if method == "initialize":
            client_version = params.get("protocolVersion")
            negotiated = (
                client_version
                if client_version in SUPPORTED_PROTOCOL_VERSIONS
                else DEFAULT_PROTOCOL_VERSION
            )
            return {
                "protocolVersion": negotiated,
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"subscribe": False, "listChanged": False},
                },
                "serverInfo": {
                    "name": self._server_name,
                    "version": settings.app_version,
                },
                "instructions": (
                    "SemPKM Knowledge Graph MCP Server. Use list_types and get_type_shape "
                    "to inspect schemas; search_objects, get_object, traverse_neighbors, "
                    "and sparql_query to explore; create_object, patch_object, set_body, "
                    "and create_edge to write; get_lint_results and trigger_validation "
                    "to check SHACL validation."
                ),
            }

        if method == "ping":
            return {}

        if method == "tools/list":
            return {"tools": TOOL_DEFINITIONS}

        if method == "tools/call":
            tool_name = params.get("name")
            if not isinstance(tool_name, str) or not tool_name:
                raise InvalidToolParamsError("Missing required parameter 'name'")
            arguments = params.get("arguments")
            if arguments is not None and not isinstance(arguments, dict):
                raise InvalidToolParamsError("'arguments' must be an object")

            executor = MCPToolExecutor(services)
            try:
                tool_result = await executor.call_tool(tool_name, arguments, ctx)
            except ToolExecutionError as exc:
                return {
                    "content": [{"type": "text", "text": str(exc)}],
                    "isError": True,
                }
            return {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(tool_result, indent=2, default=str),
                    }
                ],
                "structuredContent": tool_result,
                "isError": False,
            }

        if method == "resources/list":
            return {"resources": STATIC_RESOURCES}

        if method == "resources/templates/list":
            return {"resourceTemplates": RESOURCE_TEMPLATES}

        if method == "resources/read":
            uri = params.get("uri")
            if not isinstance(uri, str) or not uri:
                raise InvalidToolParamsError("Missing required parameter 'uri'")
            executor = MCPToolExecutor(services)
            try:
                data = await executor.read_resource(uri, ctx)
            except ToolExecutionError as exc:
                raise _ResourceNotFoundError(str(exc)) from exc
            return {
                "contents": [
                    {
                        "uri": uri,
                        "mimeType": "application/json",
                        "text": json.dumps(data, indent=2, default=str),
                    }
                ]
            }

        raise _MethodNotFoundError(f"Method not found: {method}")


class _MethodNotFoundError(Exception):
    pass


class _ResourceNotFoundError(Exception):
    pass
