"""A2A (Agent2Agent) protocol exposure for PricingAuditor with Agent Card + JSON-RPC endpoint."""

from __future__ import annotations

import json
import uuid
import httpx
from typing import Any

from desk.agents.workers import PricingAuditor
from desk.config import DeskConfig
from desk.schemas import SubagentReport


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
            "protocolVersion": "0.3.0",
            "defaultInputModes": ["application/json"],
            "defaultOutputModes": ["application/json"],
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
        if method == "GET" and path in {"/.well-known/agent.json", "/.well-known/agent-card.json"}:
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

            if rpc_method in {"tasks/send", "message/send"}:
                task_id = params.get("id") or f"task-{uuid.uuid4().hex[:8]}"
                data = params
                if rpc_method == "message/send":
                    parts = params.get("message", {}).get("parts", [])
                    data = next((p["data"] for p in parts if p.get("kind") == "data"), {})
                    task_id = data.get("batch_id", task_id)
                orders = data.get("orders") or []
                report = self.auditor.run(task_id, orders)
                task_obj = {
                    "id": task_id,
                    "kind": "task",
                    "contextId": task_id,
                    "status": {"state": "completed"},
                    "artifacts": [{"artifactId": task_id, "name": "SubagentReport", "parts": [{"kind": "data", "type": "data", "data": report.model_dump()}]}],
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


class PricingAuditorA2AClient:
    """Discover and call a separately hosted pricing auditor over A2A JSON-RPC."""
    def __init__(self, url, *, token=None, http_client=None, timeout=30):
        self.url = url.rstrip("/")
        self.http = http_client or httpx.Client(timeout=timeout)
        self.owns_http = http_client is None
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}

    def run(self, batch_id, orders):
        card_response = self.http.get(self.url + "/.well-known/agent-card.json", headers=self.headers)
        card_response.raise_for_status()
        card = card_response.json()
        if not any(s["id"] == "audit-order-pricing" for s in card.get("skills", [])):
            raise ValueError("Remote A2A agent lacks pricing skill.")
        response = self.http.post(self.url + "/a2a", headers=self.headers, json={
            "jsonrpc": "2.0", "id": uuid.uuid4().hex, "method": "message/send",
            "params": {"message": {"kind": "message", "role": "user", "messageId": uuid.uuid4().hex,
                       "parts": [{"kind": "data", "data": {"batch_id": batch_id, "orders": orders}}]}}})
        response.raise_for_status()
        result = response.json()
        if "error" in result:
            raise RuntimeError(result["error"]["message"])
        return SubagentReport.model_validate(result["result"]["artifacts"][0]["parts"][0]["data"])

    def close(self):
        if self.owns_http:
            self.http.close()
