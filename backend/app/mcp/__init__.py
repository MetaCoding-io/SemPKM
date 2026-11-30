"""SemPKM Model Context Protocol (MCP) server package.

Provides a zero-dependency JSON-RPC 2.0 MCP server supporting stdio,
Streamable HTTP (POST /api/mcp), and SSE (GET /api/mcp/sse +
POST /api/mcp/messages) transports.
"""

from app.mcp.router import router
from app.mcp.server import MCPServer
from app.mcp.tools import MCPAuthContext, MCPServices, MCPToolExecutor

__all__ = [
    "MCPAuthContext",
    "MCPServer",
    "MCPServices",
    "MCPToolExecutor",
    "router",
]
