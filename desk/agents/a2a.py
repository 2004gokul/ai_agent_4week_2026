"""A2A (Agent2Agent) protocol exposure for PricingAuditor with Agent Card + JSON-RPC endpoint."""

from __future__ import annotations

import json
import uuid
from typing import Any

from desk.agents.workers import PricingAuditor
from desk.config import DeskConfig


class PricingAuditorA2AService:
    """Exposes PricingAuditor via A2A Agent Card (/.well-known/agent.json) and JSON-RPC /a2a."""

    def __init__(self, config: DeskConfig | None = None) -> None:
        self.config = config or DeskConfig.from_env()
        self.auditor = PricingAuditor(self.config.catalog_path)
        self._tasks: dict[str, dict[str, Any]] = {}

    def agent_card(self, base_url: str = "http://127.0.0.1:8770") -> dict[str, Any]:
        return {
            "name": "PricingAuditor",
            "description": "Meridian Desk specialized subagent auditing order line prices against catalog.csv.",
            "url": f"{base_url}/a2a",
            "version": "1.0.0",
            "capabilities": {"streaming": False, "pushNotifications": False},
            "skills": [
                {
                    "id": "audit-order-pricing",
                    "name": "Audit Order Pricing",
                    "description": "Detect unit price mismatches between orders and catalog.csv.",
                    "tags": ["pricing", "audit", "meridian"],
                }
            ],
        }

    def dispatch_http(self, method: str, path: str, body: bytes = b"") -> tuple[int, dict[str, str], bytes]:
        if method == "GET" and path == "/.well-known/agent.json":
            return (
                200,
                {"Content-Type": "application/json"},
                json.dumps(self.agent_card()).encode("utf-8"),
            )
        if method == "POST" and path == "/a2a":
            req = json.loads(body.decode("utf-8"))
            rpc_id = req.get("id")
            rpc_method = req.get("method", "")
            params = req.get("params") or {}

            if rpc_method == "tasks/send":
                task_id = params.get("id") or f"task-{uuid.uuid4().hex[:8]}"
                orders = params.get("orders") or []
                report = self.auditor.run(task_id, orders)
                task_obj = {
                    "id": task_id,
                    "status": {"state": "completed"},
                    "artifacts": [{"name": "SubagentReport", "parts": [{"type": "data", "data": report.model_dump()}]}],
                }
                self._tasks[task_id] = task_obj
                return (
                    200,
                    {"Content-Type": "application/json"},
                    json.dumps({"jsonrpc": "2.0", "id": rpc_id, "result": task_obj}).encode("utf-8"),
                )

            if rpc_method == "tasks/get":
                tid = params.get("id", "")
                if tid not in self._tasks:
                    return (
                        404,
                        {"Content-Type": "application/json"},
                        json.dumps({"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32001, "message": "Task not found"}}).encode("utf-8"),
                    )
                return (
                    200,
                    {"Content-Type": "application/json"},
                    json.dumps({"jsonrpc": "2.0", "id": rpc_id, "result": self._tasks[tid]}).encode("utf-8"),
                )

            return (
                400,
                {"Content-Type": "application/json"},
                json.dumps({"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32601, "message": f"Unknown method: {rpc_method}"}}).encode("utf-8"),
            )

        return 404, {}, b""
