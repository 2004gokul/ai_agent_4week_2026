import tempfile
import unittest
from pathlib import Path

from desk.config import DeskConfig
from desk.workflows.refund_graph import RefundWorkflowRunner, audit_500_orders_single_agent_baseline


class TestCh11Workflows(unittest.TestCase):
    def _mock_cfg(self, outbox_dir: Path) -> DeskConfig:
        base = DeskConfig.from_env()
        return DeskConfig(**{**base.__dict__, "mock_llm": True, "outbox_dir": outbox_dir})

    def test_kill_worker_during_hitl_restart_and_idempotent_payout(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "wf.sqlite"
            outbox = Path(td) / "outbox"
            cfg = self._mock_cfg(outbox)

            # Worker 1 starts refund > 5000 and pauses at HITL gate
            w1 = RefundWorkflowRunner(db, config=cfg, outbox_dir=outbox)
            started = w1.start_refund("REF-101", "MS-10422", 7500.0)
            self.assertTrue(started["paused"])
            self.assertEqual(started["next"], ["human_approval_gate"])
            del w1  # Simulate worker crash / process exit

            # Worker 2 restarts fresh against same SQLite DB and approves
            w2 = RefundWorkflowRunner(db, config=cfg, outbox_dir=outbox)
            resumed = w2.resume_webhook("REF-101", "approve", note="Approved by finance lead")
            self.assertFalse(resumed["paused"])
            self.assertTrue(resumed["state"]["payout_executed"])
            self.assertEqual(w2.ledger.count_payouts("idem-REF-101-MS-10422"), 1)

            # Re-executing idempotency key does NOT double-pay
            second_attempt = w2.ledger.record_payout_once("idem-REF-101-MS-10422", "REF-101", "MS-10422", 7500.0)
            self.assertFalse(second_attempt)
            self.assertEqual(w2.ledger.count_payouts("idem-REF-101-MS-10422"), 1)

    def test_10_runs_follow_identical_step_order(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "wf10.sqlite"
            outbox = Path(td) / "outbox"
            runner = RefundWorkflowRunner(db, config=self._mock_cfg(outbox), outbox_dir=outbox)
            timelines = []
            for i in range(10):
                res = runner.start_refund(f"AUTO-{i}", "MS-10422", 2500.0)
                self.assertFalse(res["paused"])
                timelines.append(tuple(res["state"]["timeline"]))
            self.assertEqual(len(set(timelines)), 1)
            self.assertEqual(
                timelines[0],
                (
                    "1.intake_validate",
                    "2.parallel_fraud_and_policy_check",
                    "3.route_decision",
                    "5.execute_payout",
                    "6.evaluator_optimizer_email",
                ),
            )

    def test_edit_amount_and_reject_over_10k_and_timeline(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "wf_edit.sqlite"
            outbox = Path(td) / "outbox"
            runner = RefundWorkflowRunner(db, config=self._mock_cfg(outbox), outbox_dir=outbox)

            runner.start_refund("REF-EDIT", "MS-10422", 8000.0)
            edited = runner.resume_webhook("REF-EDIT", "edit", amount=6200.0, note="10% restocking deducted")
            self.assertEqual(edited["state"]["approval_status"], "edited")
            self.assertEqual(edited["state"]["approved_amount"], 6200.0)
            self.assertIn("6,200.00", edited["state"]["email_body"])
            self.assertIn("returns_2026.md", edited["state"]["email_body"])
            self.assertEqual(edited["state"]["critique_rounds"], 2)
            self.assertGreaterEqual(len(runner.get_timeline("REF-EDIT")), 6)

            rejected = runner.start_refund("REF-OVER10K", "MS-10422", 12500.0)
            self.assertFalse(rejected["paused"])
            self.assertEqual(rejected["state"]["route"], "reject")
            self.assertFalse(rejected["state"]["payout_executed"])

    def test_break_it_500_order_single_agent_baseline(self) -> None:
        res = audit_500_orders_single_agent_baseline(self._mock_cfg(Path("outbox")))
        self.assertEqual(res["orders_scanned"], 500)
        self.assertEqual(res["mismatches_found"], 10)
        self.assertGreater(res["order_300_context_tokens"], res["order_3_context_tokens"] * 50)


if __name__ == "__main__":
    unittest.main()
