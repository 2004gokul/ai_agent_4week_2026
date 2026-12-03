import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import httpx
from desk.agent.loop import run_agent_loop
from desk.config import DeskConfig
from desk.llm import LLMClient, count_tokens
from desk.mcp_server.client import MCPRegistryClient
from desk.mcp_server.server import (
    MCP_PROTOCOL_VERSION,
    MeridianOpsMCPServer,
    dispatch_http_request,
)


class TestCh08MCP(unittest.TestCase):
    def _mock_cfg(self, outbox_dir: Path | None = None) -> DeskConfig:
        base = DeskConfig.from_env()
        return DeskConfig(
            **{
                **base.__dict__,
                "mock_llm": True,
                "outbox_dir": outbox_dir or base.outbox_dir,
            }
        )

    def test_agent_has_zero_hardcoded_business_tools(self) -> None:
        src = Path("desk/agent/loop.py").read_text(encoding="utf-8")
        self.assertNotIn("desk.tools", src)
        self.assertNotIn("BusinessToolbox", src)
        self.assertNotIn("draft_email(", src)

    def test_stdio_mcp_registry_and_filesystem_server(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            outbox = Path(td) / "outbox"
            env_backup = os.environ.get("DESK_OUTBOX_DIR")
            os.environ["DESK_OUTBOX_DIR"] = str(outbox)
            try:
                mcp_client = MCPRegistryClient(registry_path=Path("mcp_servers.json"))
                try:
                    schemas = mcp_client.tool_schemas
                    names = {s["function"]["name"] for s in schemas}
                    self.assertTrue({"get_order", "check_stock", "search_policies", "draft_email", "fs_list_dir"}.issubset(names))

                    resources = mcp_client.list_resources("meridian-ops")
                    self.assertGreaterEqual(len(resources), 12)
                    doc_text = mcp_client.read_resource("policies/returns_2026.md", "meridian-ops")
                    self.assertIn("30 calendar day", doc_text)

                    prompt_txt = mcp_client.get_prompt(
                        "delay-apology",
                        {"customer": "Apex Industries", "order_ids": "MS-10105"},
                        "meridian-ops",
                    )
                    self.assertIn("Delay SLA Clause §4.2", prompt_txt)

                    fs_res = mcp_client.execute("fs_list_dir", {"path": "data/policies"})
                    self.assertTrue(fs_res.ok)
                    self.assertIn("returns_2026.md", fs_res.data)

                    # Run full agent purely via MCP client
                    llm = LLMClient(config=self._mock_cfg(outbox))
                    run_res = run_agent_loop(
                        "For every Apex Industries order delayed >5 days, check if items are back in stock and draft an apology quoting the policy clause.",
                        llm,
                        mcp_client,
                    )
                    self.assertEqual(run_res.stop_reason, "completed")
                    self.assertEqual(len(list(outbox.glob("*.json"))), 1)
                finally:
                    mcp_client.close()
            finally:
                if env_backup is None:
                    os.environ.pop("DESK_OUTBOX_DIR", None)
                else:
                    os.environ["DESK_OUTBOX_DIR"] = env_backup

    def test_streamable_http_bearer_scopes_and_protocol_version(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = self._mock_cfg(Path(td) / "outbox")
            srv = MeridianOpsMCPServer(config=cfg)

            def _asgi_bridge(request: httpx.Request) -> httpx.Response:
                status, hdrs, body = dispatch_http_request(
                    srv,
                    request.url.path,
                    dict(request.headers.items()),
                    request.content,
                )
                return httpx.Response(status, headers=hdrs, content=body)

            transport = httpx.MockTransport(_asgi_bridge)
            http_cli = httpx.Client(transport=transport)
            try:
                url = "http://127.0.0.1:8765/mcp"
                read_client = MCPRegistryClient(
                    servers={
                        "meridian-ops": {
                            "transport": "http",
                            "url": url,
                            "token": "meridian-read-token",
                            "http_client": http_cli,
                        }
                    }
                )
                ok_order = read_client.execute("get_order", {"order_id": "MS-10422"})
                self.assertTrue(ok_order.ok)
                self.assertEqual(ok_order.data["status"], "shipped")

                denied_write = read_client.execute(
                    "draft_email",
                    {"to": "a@b.com", "subject": "Test", "body": "Blocked write check"},
                )
                self.assertFalse(denied_write.ok)
                self.assertIn("403", denied_write.error)

                write_client = MCPRegistryClient(
                    servers={
                        "meridian-ops": {
                            "transport": "http",
                            "url": url,
                            "token": "meridian-write-token",
                            "http_client": http_cli,
                        }
                    }
                )
                ok_write = write_client.execute(
                    "draft_email",
                    {"to": "accounts@apexind.in", "subject": "Update MS-10422", "body": "Status update for order MS-10422."},
                )
                self.assertTrue(ok_write.ok)
                self.assertEqual(MCP_PROTOCOL_VERSION, "2026-07-28")
            finally:
                http_cli.close()

    def test_break_it_50_tools_token_bloat(self) -> None:
        mcp_client = MCPRegistryClient(registry_path=Path("mcp_servers.json"))
        try:
            base_schemas = mcp_client.tool_schemas
        finally:
            mcp_client.close()
        # Simulate 5 MCP servers totaling 55 tools
        bloated = [
            {
                "type": "function",
                "function": {
                    "name": f"srv{i // 11}_tool_{i}",
                    "description": base_schemas[i % len(base_schemas)]["function"]["description"] + " Detailed enterprise integration parameters.",
                    "parameters": base_schemas[i % len(base_schemas)]["function"]["parameters"],
                },
            }
            for i in range(55)
        ]
        bloat_tokens = count_tokens(json.dumps(bloated))
        self.assertGreater(bloat_tokens, 2500)


if __name__ == "__main__":
    unittest.main()
