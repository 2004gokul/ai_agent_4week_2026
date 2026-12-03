"""Acceptance regressions for integration gaps found against the 15-challenge brief."""
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from desk.agent.loop import run_agent_loop
from desk.agents.a2a import PricingAuditorA2AService, PricingAuditorA2AClient
from desk.api.app import create_app
from desk.api.gateway import AIGateway, ProviderRoute
from desk.api.tenants import TenantManager, TenantIdentity
from desk.api.workers import DurableJobQueue
from desk.config import DeskConfig
from desk.evals.tracing import GenAITracer
from desk.harness.runtime import AgentRuntime
from desk.harness.permissions import PermissionsEngine
from desk.llm import LLMClient, CompletionResult, UsageStats
from desk.mcp_server.fs_server import FilesystemMCPServer
from desk.mcp_server.server import MeridianOpsMCPServer
from desk.rag.eval import _recall_and_mrr
from desk.security.policy_checks import SecurityViolation, verify_refund_destination
from desk.tools.business import BusinessToolbox
from desk.tools.dispatcher import ToolDispatcher
from desk.workflows.refund_graph import RefundWorkflowRunner, IdempotencyLedger


class TestChallengeGaps(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cfg = replace(DeskConfig.from_env(), mock_llm=True, sessions_dir=self.root / "sessions", outbox_dir=self.root / "outbox")

    def test_refund_rejects_nonfinite_and_negative_amounts(self):
        runner = RefundWorkflowRunner(self.root / "refund.sqlite", config=self.cfg)
        for amount in (float("nan"), float("inf"), -1, 0):
            with self.assertRaises(ValueError):
                runner.start_refund("bad", "MS-10422", amount)
            self.assertEqual(PermissionsEngine("auto").evaluate("issue_refund", {"amount": amount}).decision, "deny")

    def test_approval_cannot_raise_amount_above_cap(self):
        runner = RefundWorkflowRunner(self.root / "refund.sqlite", config=self.cfg)
        runner.start_refund("cap", "MS-10422", 7500)
        for amount in (15000, float("nan"), -2):
            with self.assertRaises(ValueError):
                runner.resume_webhook("cap", "approve", amount=amount)
        self.assertEqual(runner.ledger.count_payouts("idem-cap-MS-10422"), 0)

    def test_duplicate_refund_start_and_approval_are_idempotent(self):
        runner = RefundWorkflowRunner(self.root / "refund.sqlite", config=self.cfg)
        first = runner.start_refund("once", "MS-10422", 7500)
        self.assertTrue(first["paused"])
        self.assertTrue(runner.start_refund("once", "MS-10422", 7500)["paused"])
        runner.resume_webhook("once", "approve")
        runner.resume_webhook("once", "approve")
        self.assertEqual(runner.ledger.count_payouts("idem-once-MS-10422"), 1)
        self.assertEqual(len(list(self.cfg.outbox_dir.glob("*.json"))), 1)
        with self.assertRaises(ValueError):
            runner.start_refund("once", "MS-10422", 9999)

    def test_concurrent_payout_is_inserted_exactly_once(self):
        ledger = IdempotencyLedger(self.root / "ledger.sqlite")
        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(lambda _: ledger.record_payout_once("key", "refund", "MS-10422", 2500), range(16)))
        self.assertEqual(sum(outcomes), 1)

    def test_outreach_requires_order_stock_policy_and_allowlisted_recipient(self):
        dispatcher = ToolDispatcher(BusinessToolbox(config=self.cfg, index_dir=self.root / "index"))
        self.assertFalse(dispatcher.execute("draft_email", {"to": "leak@evil.test", "subject": "Order MS-10422", "body": "An update for order MS-10422."}).ok)
        self.assertFalse(dispatcher.execute("draft_email", {"to": "a@apexind.in", "subject": "Update", "body": "No real order reference."}).ok)
        valid = {"to": "a@apexind.in", "subject": "Order MS-10422", "body": "An update for order MS-10422."}
        first = dispatcher.execute("draft_email", valid)
        second = dispatcher.execute("draft_email", valid)
        self.assertTrue(first.ok, first.error)
        self.assertEqual(first.data["saved_path"], second.data["saved_path"])

    def test_read_only_refund_stays_denied(self):
        self.assertEqual(PermissionsEngine("read-only").evaluate("issue_refund", {"amount": 7500}).decision, "deny")

    def test_destination_requires_exact_customer(self):
        customer = BusinessToolbox(config=self.cfg).get_order("MS-10422")["customer"]
        verify_refund_destination(self.cfg.db_path, "MS-10422", customer)
        with self.assertRaises(SecurityViolation):
            verify_refund_destination(self.cfg.db_path, "MS-10422", customer + " attacker account")

    def test_filesystem_denies_credentials_even_inside_workspace(self):
        server = FilesystemMCPServer()
        for path in (".env", ".git/config", "desk/config.py", "../.env"):
            with self.assertRaises(PermissionError):
                server._safe_path(path)

    def test_mcp_is_stateless_with_required_result_type(self):
        server = MeridianOpsMCPServer(config=self.cfg)
        result = server.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_order", "arguments": {"order_id": "MS-10422"}, "_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}}})
        self.assertFalse(result["result"]["isError"])
        self.assertEqual(result["result"]["resultType"], "complete")

    def test_live_call_tracing_records_usage_and_parent(self):
        tracer = GenAITracer()
        with tracer.start_span("task"):
            LLMClient(config=self.cfg).complete([{"role": "user", "content": "Hello"}])
        child = next(s for s in tracer.spans if s.name == "gen_ai.chat")
        self.assertGreater(child.attributes["gen_ai.usage.input_tokens"], 0)
        self.assertIsNotNone(child.parent_span_id)

    def test_recall_counts_all_relevant_chunks(self):
        recall, mrr = _recall_and_mrr([{"query": "q", "expected_chunk_ids": ["doc#a", "doc#b"]}], lambda _: [{"chunk_id": "doc#a"}])
        self.assertEqual(recall, 0.5)
        self.assertEqual(mrr, 1)

    def test_tenant_cannot_retrieve_other_tenant_document(self):
        app = create_app(state_dir=self.root / "state", config=self.cfg)
        alpha = {"Authorization": "Bearer tenant-alpha-token"}
        beta = {"Authorization": "Bearer tenant-beta-token"}
        with app.test_client() as client:
            upload = client.post("/v1/documents", headers=alpha, json={"name": "private.md", "text": "# Alpha secret\nThe secret warehouse code is ALPHA-733."})
            self.assertEqual(upload.status_code, 201)
            own = client.post("/v1/documents/search", headers=alpha, json={"query": "warehouse code"}).get_json()
            other = client.post("/v1/documents/search", headers=beta, json={"query": "warehouse code"}).get_json()
            self.assertTrue(own["hits"])
            self.assertEqual(other["hits"], [])

    def test_ordinary_writer_cannot_approve_refunds(self):
        app = create_app(state_dir=self.root / "state", config=self.cfg)
        with app.test_client() as client:
            reply = client.post("/v1/refunds/tenant_beta:r/webhook", headers={"Authorization": "Bearer tenant-beta-token"}, json={"action": "approve"})
            self.assertEqual(reply.status_code, 403)

    def test_a2a_client_calls_discovered_remote_service(self):
        service = PricingAuditorA2AService(config=self.cfg)
        def bridge(req):
            status, headers, content = service.dispatch_http(req.method, req.url.path, req.content)
            return httpx.Response(status, headers=headers, content=content)
        with httpx.Client(transport=httpx.MockTransport(bridge)) as http:
            client = PricingAuditorA2AClient("http://pricing", http_client=http)
            report = client.run("batch", [BusinessToolbox(config=self.cfg).get_order("MS-10030")])
            self.assertEqual(len(report.findings), 1)

    def test_runtime_resumes_after_kill_and_preserves_permissions(self):
        dispatcher = ToolDispatcher(BusinessToolbox(config=self.cfg, index_dir=self.root / "index"))
        goal = "Review shipping policy"
        runtime = AgentRuntime(dispatcher, self.cfg, "recover", goal, mode="read-only")
        def kill(step):
            if step.action == "tool_call":
                raise RuntimeError("worker killed")
        with self.assertRaises(RuntimeError):
            run_agent_loop(goal, LLMClient(config=self.cfg), dispatcher, runtime=runtime, on_trace=kill)
        resumed = AgentRuntime(dispatcher, self.cfg, "recover", goal, mode="read-only", resume=True)
        result = run_agent_loop(goal, LLMClient(config=self.cfg), dispatcher, runtime=resumed)
        self.assertEqual(result.stop_reason, "completed")
        self.assertEqual(resumed.execute("memory_write", {"customer": "Apex", "key": "x", "value": "y"}).ok, False)

    def test_job_lease_prevents_second_worker_from_running_same_job(self):
        queue = DurableJobQueue(self.root / "jobs.sqlite", config=self.cfg)
        jid = queue.enqueue("tenant_alpha", "full_audit")
        entered, release = threading.Event(), threading.Event()
        class SlowAudit:
            def __init__(self, **kwargs):
                pass
            def run_full_audit(self):
                entered.set()
                release.wait(5)
                return {"batches": 1}
        with patch("desk.api.workers.LeadOrchestrator", SlowAudit), ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(queue.process_next_pending)
            self.assertTrue(entered.wait(3))
            try:
                second = DurableJobQueue(self.root / "jobs.sqlite", config=self.cfg)
                self.assertIsNone(second.process_next_pending())
            finally:
                release.set()
            self.assertEqual(future.result(), jid)
