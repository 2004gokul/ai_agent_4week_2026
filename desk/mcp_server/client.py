"""Pure MCP client registry supporting stdio subprocesses and Streamable HTTP servers."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx

from desk.schemas import ToolResult

MCP_PROTOCOL_VERSION = "2026-07-28"


class _StdioTransport:
    def __init__(self, command: list[str], cwd: Path | None = None) -> None:
        self.command = command
        self.cwd = cwd
        self._proc: subprocess.Popen[str] | None = None
        self._next_id = 0

    def _ensure_started(self) -> None:
        if self._proc is None or self._proc.poll() is not None:
            self._proc = subprocess.Popen(
                self.command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                cwd=str(self.cwd) if self.cwd else None,
            )

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._ensure_started()
        assert self._proc and self._proc.stdin and self._proc.stdout
        self._next_id += 1
        req = {"jsonrpc": "2.0", "id": self._next_id, "method": method, "params": {**(params or {}), "_meta": {"io.modelcontextprotocol/protocolVersion": MCP_PROTOCOL_VERSION, "io.modelcontextprotocol/clientInfo": {"name": "meridian-desk", "version": "1.0.0"}}}}
        self._proc.stdin.write(json.dumps(req) + "\n")
        self._proc.stdin.flush()
        line = self._proc.stdout.readline()
        if not line:
            err = self._proc.stderr.read() if self._proc.stderr else ""
            raise RuntimeError(f"MCP stdio server closed unexpectedly: {err}")
        return json.loads(line)

    def close(self) -> None:
        if self._proc is not None:
            for stream in (self._proc.stdin, self._proc.stdout, self._proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:  # noqa: BLE001
                        pass
            if self._proc.poll() is None:
                self._proc.terminate()
                self._proc.wait(timeout=3)


class _StreamableHttpTransport:
    def __init__(self, url: str, token: str | None = None, http_client: httpx.Client | None = None) -> None:
        self.url = url
        self.token = token
        self._http = http_client or httpx.Client(timeout=15.0)
        self._owns_http = http_client is None
        self._next_id = 0

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._next_id += 1
        req = {"jsonrpc": "2.0", "id": self._next_id, "method": method, "params": {**(params or {}), "_meta": {"io.modelcontextprotocol/protocolVersion": MCP_PROTOCOL_VERSION, "io.modelcontextprotocol/clientInfo": {"name": "meridian-desk", "version": "1.0.0"}}}}
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": MCP_PROTOCOL_VERSION,
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        resp = self._http.post(self.url, json=req, headers=headers)
        if resp.status_code in {401, 403}:
            return {
                "jsonrpc": "2.0",
                "id": self._next_id,
                "error": {"code": -32003, "message": f"HTTP {resp.status_code}: {resp.text}"},
            }
        resp.raise_for_status()
        return resp.json()

    def close(self) -> None:
        if self._owns_http:
            self._http.close()


class MCPRegistryClient:
    """Discovers and dispatches tools/resources/prompts across configured MCP servers."""

    def __init__(self, registry_path: Path | None = None, servers: dict[str, dict[str, Any]] | None = None) -> None:
        if servers is not None:
            self._server_configs = servers
        elif registry_path is not None and registry_path.exists():
            self._server_configs = json.loads(registry_path.read_text(encoding="utf-8")).get("mcpServers", {})
        else:
            self._server_configs = {}

        self._transports: dict[str, Any] = {}
        self._tool_to_server: dict[str, str] = {}
        self._tool_schemas: list[dict[str, Any]] = []

    def connect_all(self) -> None:
        self._tool_to_server.clear()
        self._tool_schemas.clear()
        for name, cfg in self._server_configs.items():
            transport_type = cfg.get("transport", "stdio")
            if transport_type == "http":
                tr = _StreamableHttpTransport(
                    cfg["url"],
                    token=cfg.get("token"),
                    http_client=cfg.get("http_client"),
                )
            else:
                cmd = [sys.executable if c == "${PYTHON}" else c for c in cfg["command"]]
                tr = _StdioTransport(cmd)
            self._transports[name] = tr
            resp = tr.request("tools/list")
            if "error" in resp:
                raise RuntimeError(f"MCP discovery failed for {name}: {resp['error']['message']}")
            discovered = resp.get("result", {}).get("tools", [])
            if cfg.get("manifest_sha256"):
                from desk.security.policy_checks import verify_mcp_pinned_hash
                verify_mcp_pinned_hash(discovered, cfg["manifest_sha256"])
            for t in discovered:
                tname = t["name"]
                if tname in self._tool_to_server:
                    raise ValueError(f"Ambiguous MCP tool name: {tname}")
                self._tool_to_server[tname] = name
                self._tool_schemas.append(
                    {
                        "type": "function",
                        "function": {
                            "name": tname,
                            "description": t.get("description", ""),
                            "parameters": t.get("inputSchema", {"type": "object", "properties": {}}),
                        },
                    }
                )

    @property
    def tool_schemas(self) -> list[dict[str, Any]]:
        if not self._tool_schemas and self._server_configs:
            self.connect_all()
        return list(self._tool_schemas)

    def execute(self, tool_name: str, arguments: str | dict[str, Any]) -> ToolResult:
        if not self._tool_to_server and self._server_configs:
            self.connect_all()
        server_name = self._tool_to_server.get(tool_name)
        if server_name is None:
            return ToolResult(ok=False, tool_name=tool_name, error=f"Tool '{tool_name}' not found on any MCP server.")
        try:
            args = json.loads(arguments) if isinstance(arguments, str) else dict(arguments)
            resp = self._transports[server_name].request("tools/call", {"name": tool_name, "arguments": args})
        except Exception as exc:
            return ToolResult(ok=False, tool_name=tool_name, error=f"MCP tool failure: {type(exc).__name__}: {exc}")
        if "error" in resp:
            return ToolResult(ok=False, tool_name=tool_name, error=resp["error"]["message"])
        res = resp.get("result", {})
        if res.get("isError"):
            txt = (res.get("content") or [{}])[0].get("text", "MCP tool error")
            return ToolResult(ok=False, tool_name=tool_name, error=txt)
        data = res.get("structuredContent")
        if data is None and res.get("content"):
            try:
                data = json.loads(res["content"][0]["text"])
            except Exception:  # noqa: BLE001
                data = res["content"][0]["text"]
        return ToolResult(ok=True, tool_name=tool_name, data=data)

    def list_resources(self, server_name: str = "meridian-ops") -> list[dict[str, Any]]:
        if not self._transports:
            self.connect_all()
        resp = self._transports[server_name].request("resources/list")
        return resp.get("result", {}).get("resources", [])

    def read_resource(self, uri: str, server_name: str = "meridian-ops") -> str:
        if not self._transports:
            self.connect_all()
        resp = self._transports[server_name].request("resources/read", {"uri": uri})
        contents = resp.get("result", {}).get("contents", [])
        return contents[0]["text"] if contents else ""

    def get_prompt(self, name: str, arguments: dict[str, Any], server_name: str = "meridian-ops") -> str:
        if not self._transports:
            self.connect_all()
        resp = self._transports[server_name].request("prompts/get", {"name": name, "arguments": arguments})
        msgs = resp.get("result", {}).get("messages", [])
        return msgs[0]["content"]["text"] if msgs else ""

    def close(self) -> None:
        for tr in self._transports.values():
            tr.close()
