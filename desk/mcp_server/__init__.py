"""Stage 3 (Ch08): Model Context Protocol servers (`meridian-ops`, `filesystem`) and client registry."""

from desk.mcp_server.client import MCPRegistryClient
from desk.mcp_server.fs_server import FilesystemMCPServer
from desk.mcp_server.server import (
    MCP_PROTOCOL_VERSION,
    MeridianOpsMCPServer,
    create_streamable_http_server,
    dispatch_http_request,
)

__all__ = [
    "FilesystemMCPServer",
    "MCPRegistryClient",
    "MCP_PROTOCOL_VERSION",
    "MeridianOpsMCPServer",
    "create_streamable_http_server",
    "dispatch_http_request",
]
