"""Sandboxed 3rd-party-style filesystem MCP server over stdio."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from desk.config import ROOT_DIR


class FilesystemMCPServer:
    def __init__(self, root: Path = ROOT_DIR) -> None:
        self.root = root.resolve()

    def _safe_path(self, rel: str) -> Path:
        target = (self.root / rel).resolve()
        if target != self.root and self.root not in target.parents:
            raise PermissionError(f"Path escapes workspace root: {rel}")
        sensitive = {".env", ".git", ".aws", ".codex", ".ssh", ".agents"}
        parts = target.relative_to(self.root).parts
        if any(part.lower() in sensitive or part.lower().startswith(".env.") or part.lower().endswith((".pem", ".key", ".pfx")) for part in parts):
            raise PermissionError("Credential and configuration paths are not available to agents.")
        if target == self.root:
            raise PermissionError("Filesystem tools require a data or skill subdirectory.")
        if parts and parts[0] not in {"data", "skills"}:
            raise PermissionError("Only data/ and skills/ may be read by filesystem tools.")
        return target

    def handle_rpc(self, req: dict[str, Any]) -> dict[str, Any]:
        req_id = req.get("id")
        method = req.get("method", "")
        params = req.get("params") or {}
        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2026-07-28",
                    "serverInfo": {"name": "filesystem", "version": "1.0.0"},
                    "capabilities": {"tools": {}},
                },
            }
        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "tools": [
                        {
                            "name": "fs_list_dir",
                            "description": "List files inside a workspace-relative directory.",
                            "inputSchema": {
                                "type": "object",
                                "properties": {"path": {"type": "string"}},
                                "required": ["path"],
                            },
                        },
                        {
                            "name": "fs_read_file",
                            "description": "Read a UTF-8 file inside the workspace.",
                            "inputSchema": {
                                "type": "object",
                                "properties": {"path": {"type": "string"}},
                                "required": ["path"],
                            },
                        },
                    ]
                },
            }
        if method == "tools/call":
            name = params.get("name", "")
            args = params.get("arguments") or {}
            try:
                p = self._safe_path(str(args.get("path", ".")))
                if name == "fs_list_dir":
                    data = sorted(x.name for x in p.iterdir())
                elif name == "fs_read_file":
                    data = p.read_text(encoding="utf-8")[:4000]
                else:
                    raise KeyError(f"Unknown tool: {name}")
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(data)}],
                        "structuredContent": data,
                        "isError": False,
                    },
                }
            except Exception as exc:  # noqa: BLE001
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": str(exc)}], "isError": True},
                }
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Unknown: {method}"}}

    def serve_stdio(self) -> None:
        for line in sys.stdin:
            raw = line.strip()
            if not raw:
                continue
            sys.stdout.write(json.dumps(self.handle_rpc(json.loads(raw))) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    FilesystemMCPServer().serve_stdio()
