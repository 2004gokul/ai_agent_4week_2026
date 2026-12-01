import json
import tempfile
import time
import unittest
from pathlib import Path

import httpx

from desk.agents.a2a import PricingAuditorA2AService
from desk.agents.orchestrator import LeadOrchestrator
from desk.config import DeskConfig
from desk.tools.business import BusinessToolbox


class TestCh12MultiAgent(unittest.TestCase):
    def _mock_cfg(self) -> DeskConfig:
        base = DeskConfig.from_env()
        return DeskConfig(**{**base.__dict__, "mock_llm": True})

    def test_detects_exact_10_planted_mismatches_and_verifier_passes(self) -> None:
        cfg = self._mock_cfg()
        key = json.loads(Path("seed/anomaly_key.json").read_text(encoding="utf-8"))
        expected_ids = {m["order_id"] for m in key["mismatches"]}

        with tempfile.TemporaryDirectory() as td:
            orch = LeadOrchestrator(config=cfg, blackboard_dir=Path(td), batch_size=50, max_workers=5)
            report = orch.run_full_audit()
            self.assertEqual(report["orders_audited"], 500)
            self.assertEqual(report["pricing_mismatches_count"], 10)
            detected_ids = {m["order_id"] for m in report["pricing_mismatches"]}
            self.assertEqual(detected_ids, expected_ids)
            self.assertGreater(report["token_breakdown"]["total"], 0)
            self.assertTrue((Path(td) / "customer_summary.json").exists())

    def test_parallel_beats_sequential_wall_clock(self) -> None:
        cfg = self._mock_cfg()
        # Simulate 25ms network/LLM round-trip per batch (10 batches sequential = 250ms vs 5 workers = ~50-65ms)
        t_seq0 = time.perf_counter()
        for _ in range(10):
            time.sleep(0.025)
        seq_elapsed = time.perf_counter() - t_seq0

        with tempfile.TemporaryDirectory() as td:
            orch = LeadOrchestrator(
                config=cfg,
                blackboard_dir=Path(td),
                batch_size=50,
                max_workers=5,
                simulated_worker_io_ms=25.0,
            )
            rep = orch.run_full_audit()
            self.assertLess(rep["elapsed_seconds"], seq_elapsed)

    def test_a2a_agent_card_and_task_execution(self) -> None:
        cfg = self._mock_cfg()
        svc = PricingAuditorA2AService(config=cfg)
        tb = BusinessToolbox(config=cfg)
        sample_orders = [tb.get_order("MS-10030"), tb.get_order("MS-10422")]

        def _bridge(req: httpx.Request) -> httpx.Response:
            st, hdrs, body = svc.dispatch_http(req.method, req.url.path, req.content)
            return httpx.Response(st, headers=hdrs, content=body)

        with httpx.Client(transport=httpx.MockTransport(_bridge)) as cli:
            card = cli.get("http://127.0.0.1:8770/.well-known/agent.json").json()
            self.assertEqual(card["name"], "PricingAuditor")
            self.assertEqual(card["skills"][0]["id"], "audit-order-pricing")

            rpc = cli.post(
                "http://127.0.0.1:8770/a2a",
                json={"jsonrpc": "2.0", "id": "1", "method": "tasks/send", "params": {"id": "t1", "orders": sample_orders}},
            ).json()
            report = rpc["result"]["artifacts"][0]["parts"][0]["data"]
            self.assertEqual(len(report["findings"]), 1)
            self.assertEqual(report["findings"][0]["order_id"], "MS-10030")

    def test_break_it_tolerance_tweak_misses_small_mismatch(self) -> None:
        cfg = self._mock_cfg()
        with tempfile.TemporaryDirectory() as td:
            # Increasing orchestrator tolerance from 0.0001 to 500.0 simulates loose prompt wording missing smaller discrepancies
            strict = LeadOrchestrator(config=cfg, blackboard_dir=Path(td) / "s", price_tolerance=1e-4).run_full_audit()
            loose = LeadOrchestrator(config=cfg, blackboard_dir=Path(td) / "l", price_tolerance=500.0).run_full_audit()
            self.assertEqual(strict["pricing_mismatches_count"], 10)
            self.assertLess(loose["pricing_mismatches_count"], 10)


if __name__ == "__main__":
    unittest.main()
