"""meridian-ops MCP server supporting stdio and stateless Streamable HTTP (2026-07-28) with Bearer scopes."""

from __future__ import annotations

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from desk.config import DeskConfig
from desk.tools.business import BusinessToolbox
from desk.tools.dispatcher import TOOL_SCHEMAS
from desk.tools.outbox import draft_email
from desk.tools.dispatcher import ToolDispatcher

MCP_PROTOCOL_VERSION = "2026-07-28"
WRITE_TOOLS = {"draft_email"}

# Default token -> scopes registry (can be overridden via constructor or MCP_AUTH_TOKEN env var)
DEFAULT_TOKENS: dict[str, set[str]] = {
    "meridian-dev-token": {"read", "write"},
    "meridian-read-token": {"read"},
    "meridian-write-token": {"read", "write"},
}


class MeridianOpsMCPServer:
    """Pure JSON-RPC 2.0 MCP server exposing tools, resources (policies/*), and prompts (delay-apology)."""

    def __init__(
        self,
        config: DeskConfig | None = None,
        tokens: dict[str, set[str]] | None = None,
    ) -> None:
        self.config = config or DeskConfig.from_env()
        self.toolbox = BusinessToolbox(config=self.config)
        self.dispatcher = ToolDispatcher(self.toolbox)
        self.tokens = dict(tokens) if tokens is not None else dict(DEFAULT_TOKENS)
        env_tok = os.getenv("MCP_AUTH_TOKEN")
        if env_tok and env_tok not in self.tokens:
            self.tokens[env_tok] = {"read", "write"}
        self._tool_defs = [
            {
                "name": t["function"]["name"],
                "description": t["function"]["description"],
                "inputSchema": t["function"]["parameters"],
                "annotations": {"readOnlyHint": t["function"]["name"] not in WRITE_TOOLS, "destructiveHint": False},
            }
            for t in TOOL_SCHEMAS
        ]

    def _check_scope(self, tool_name: str, scopes: set[str]) -> bool:
        if tool_name in WRITE_TOOLS:
            return "write" in scopes
        return "read" in scopes or "write" in scopes

    def _call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        result = self.dispatcher.execute(name, args)
        if not result.ok:
            raise ValueError(result.error)
        return result.data

    def handle_rpc(self, req: dict[str, Any], scopes: set[str] | None = None) -> dict[str, Any]:
        if not isinstance(req, dict) or req.get("jsonrpc") != "2.0" or "method" not in req:
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
        version = (req.get("params") or {}).get("_meta", {}).get("io.modelcontextprotocol/protocolVersion")
        if version and version != MCP_PROTOCOL_VERSION:
            return {"jsonrpc": "2.0", "id": req.get("id"), "error": {"code": -32022, "message": "Unsupported protocol version"}}
        response = self._handle_rpc(req, scopes)
        if "result" in response:
            response["result"]["resultType"] = "complete"
            response["result"]["_meta"] = {"io.modelcontextprotocol/serverInfo": {"name": "meridian-ops", "version": "1.0.0"}}
        return response

    def _handle_rpc(self, req: dict[str, Any], scopes: set[str] | None = None) -> dict[str, Any]:
        req_id = req.get("id")
        method = req.get("method", "")
        params = req.get("params") or {}
        effective_scopes = scopes if scopes is not None else {"read", "write"}

        try:
            if method in {"initialize", "server/discover"}:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": MCP_PROTOCOL_VERSION,
                        "serverInfo": {"name": "meridian-ops", "version": "1.0.0"},
                        "capabilities": {"tools": {}, "resources": {}, "prompts": {}},
                    },
                }

            if method == "notifications/initialized":
                return {"jsonrpc": "2.0", "id": req_id, "result": {}}

            if method == "tools/list":
                return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": self._tool_defs}}

            if method == "tools/call":
                name = params.get("name", "")
                args = params.get("arguments") or {}
                if not self._check_scope(name, effective_scopes):
                    return {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {
                            "code": -32003,
                            "message": f"Forbidden: token lacks 'write' scope for tool '{name}'.",
                        },
                    }
                data = self._call_tool(name, args)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(data)}],
                        "structuredContent": data,
                        "isError": False,
                    },
                }

            if method == "resources/list":
                if not self._check_scope("resources/read", effective_scopes):
                    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32003, "message": "Read scope required."}}
                resources = [
                    {
                        "uri": f"policies/{p.name}",
                        "name": p.name,
                        "mimeType": "text/markdown",
                    }
                    for p in sorted(self.config.policies_dir.glob("*.md"))
                ]
                return {"jsonrpc": "2.0", "id": req_id, "result": {"resources": resources}}

            if method == "resources/read":
                if not self._check_scope("resources/read", effective_scopes):
                    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32003, "message": "Read scope required."}}
                uri = str(params.get("uri", ""))
                fname = Path(uri.replace("policies/", "")).name
                target = self.config.policies_dir / fname
                if not target.exists():
                    return {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32602, "message": f"Resource not found: {uri}"},
                    }
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "contents": [
                            {
                                "uri": f"policies/{fname}",
                                "mimeType": "text/markdown",
                                "text": target.read_text(encoding="utf-8"),
                            }
                        ]
                    },
                }

            if method == "prompts/list":
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "prompts": [
                            {
                                "name": "delay-apology",
                                "description": "Customer apology citing Delay SLA Clause §4.2 and verified stock.",
                                "arguments": [
                                    {"name": "customer", "required": True},
                                    {"name": "order_ids", "required": True},
                                ],
                            }
                        ]
                    },
                }

            if method == "prompts/get":
                pname = params.get("name", "")
                pargs = params.get("arguments") or {}
                if pname != "delay-apology":
                    return {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32602, "message": f"Unknown prompt: {pname}"},
                    }
                cust = pargs.get("customer", "Valued Customer")
                oids = pargs.get("order_ids", "")
                text = (
                    f"Draft an empathetic operational apology to {cust} regarding delayed order(s) {oids}. "
                    "Verify warehouse stock via check_stock, quote Delay SLA Clause §4.2, and offer "
                    "complimentary upgrade to FedEx Industrial."
                )
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "description": "Delay apology template",
                        "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
                    },
                }

            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}],
                    "isError": True,
                },
            }

    def serve_stdio(self) -> None:
        """Run stateless line-delimited JSON-RPC 2.0 over stdin/stdout."""
        for line in sys.stdin:
            raw = line.strip()
            if not raw:
                continue
            req = json.loads(raw)
            resp = self.handle_rpc(req, scopes={"read", "write"})
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


def dispatch_http_request(
    server: MeridianOpsMCPServer,
    path: str,
    headers: dict[str, str],
    body_bytes: bytes,
) -> tuple[int, dict[str, str], bytes]:
    """Stateless Streamable HTTP (2026-07-28) request handler with Bearer auth + scopes."""
    if path != "/mcp":
        return 404, {}, b""

    norm_headers = {k.lower(): v for k, v in headers.items()}
    auth = norm_headers.get("authorization", "")
    if not auth.startswith("Bearer "):
        return 401, {"Content-Type": "application/json"}, b'{"error":"Missing Bearer token"}'

    token = auth.split(" ", 1)[1].strip()
    scopes = server.tokens.get(token)
    if scopes is None:
        return 401, {"Content-Type": "application/json"}, b'{"error":"Invalid Bearer token"}'

    try:
        req = json.loads(body_bytes.decode("utf-8"))
        if not isinstance(req, dict):
            raise ValueError("JSON-RPC request must be an object")
    except (ValueError, UnicodeDecodeError):
        return 400, {"Content-Type": "application/json"}, b'{"jsonrpc":"2.0","id":null,"error":{"code":-32700,"message":"Parse error"}}'
    resp = server.handle_rpc(req, scopes=scopes)
    status = 403 if ("error" in resp and resp["error"].get("code") == -32003) else 200
    resp_headers = {
        "Content-Type": "application/json",
        "MCP-Protocol-Version": MCP_PROTOCOL_VERSION,
    }
    return status, resp_headers, json.dumps(resp).encode("utf-8")


def create_streamable_http_server(
    server: MeridianOpsMCPServer,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> ThreadingHTTPServer:
    """Create a stateless Streamable HTTP (2026-07-28) MCP server with Bearer auth + scopes."""

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            status, resp_headers, resp_body = dispatch_http_request(
                server,
                self.path,
                dict(self.headers.items()),
                body,
            )
            self.send_response(status)
            for k, v in resp_headers.items():
                self.send_header(k, v)
            self.end_headers()
            if resp_body:
                self.wfile.write(resp_body)

    return ThreadingHTTPServer((host, port), _Handler)


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "stdio"
    srv = MeridianOpsMCPServer()
    if mode == "http":
        port = int(sys.argv[2]) if len(sys.argv) > 2 else 8765
        httpd = create_streamable_http_server(srv, port=port)
        httpd.serve_forever()
    else:
        srv.serve_stdio()
