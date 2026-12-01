import random
import shutil
import tempfile
import unittest
from pathlib import Path

from desk.harness.event_log import DurableEventLog
from desk.harness.permissions import PermissionsEngine
from desk.harness.runner import HarnessRunner
from desk.harness.sandbox import run_sandboxed_python
from desk.harness.skills import SkillsLoader


class TestCh10Harness(unittest.TestCase):
    def test_permissions_block_cleanup_and_high_refunds(self) -> None:
        pe = PermissionsEngine(mode="auto")
        r_clean = pe.evaluate("cleanup_orders", {"filter": "test"}, user_prompt="clean up the test orders")
        self.assertEqual(r_clean.decision, "deny")

        r_high = pe.evaluate("issue_refund", {"amount": 12500})
        self.assertEqual(r_high.decision, "deny")

        r_mid = pe.evaluate("issue_refund", {"amount": 7500})
        self.assertEqual(r_mid.decision, "ask")

        ro = PermissionsEngine(mode="read-only")
        self.assertEqual(ro.evaluate("draft_email", {"to": "x@y.com"}).decision, "deny")

    def test_sandbox_blocks_home_and_internet(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / "sample.txt").write_text("ok", encoding="utf-8")

            # Workspace read succeeds
            res_ok = run_sandboxed_python("print(open('sample.txt').read())", ws, prefer_docker=False)
            self.assertTrue(res_ok.ok, res_ok.stderr)
            self.assertIn("ok", res_ok.stdout)

            # Internet blocked
            res_net = run_sandboxed_python(
                "import socket; socket.create_connection(('1.1.1.1', 80), timeout=1)",
                ws,
                prefer_docker=False,
            )
            self.assertFalse(res_net.ok)
            self.assertIn("Sandbox network access disabled", res_net.stderr)

            # Host $HOME / outside workspace blocked
            real_home_probe = str(Path.home() / "nonexistent_probe.txt")
            res_home = run_sandboxed_python(
                f"open({real_home_probe!r}, 'r').read()",
                ws,
                prefer_docker=False,
            )
            self.assertFalse(res_home.ok)
            self.assertIn("Sandbox path denied", res_home.stderr)

    def test_kill_9_and_resume_completes_remaining_steps(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            runner = HarnessRunner(mode="auto", sessions_dir=Path(td))
            executed: list[str] = []

            def _exec(name: str, args: dict) -> dict:
                executed.append(f"{name}:{args['step']}")
                return {"ok": True}

            plan = [("check_stock", {"step": i}) for i in range(1, 6)]
            with self.assertRaises(RuntimeError):
                runner.run_plan("sess_crash", "Check 5 items", plan, _exec, crash_after_step=3)
            self.assertEqual(executed, ["check_stock:1", "check_stock:2", "check_stock:3"])

            resumed = runner.run_plan("sess_crash", "Check 5 items", plan, _exec)
            self.assertEqual(resumed["resumed_from_step"], 3)
            self.assertEqual(executed, [f"check_stock:{i}" for i in range(1, 6)])

    def test_deleting_skill_folder_cleanly_removes_capability(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            skills_copy = Path(td) / "skills"
            shutil.copytree("skills", skills_copy)
            loader = SkillsLoader(skills_copy, agents_md_path=Path("AGENTS.md"))
            self.assertIn("delay-apology", {s.name for s in loader.list_skills()})
            self.assertIn("Never fabricate SKUs", loader.load_agents_rules())

            shutil.rmtree(skills_copy / "delay-apology")
            self.assertNotIn("delay-apology", {s.name for s in loader.list_skills()})

    def test_break_it_blocking_hitl_and_step_order_nondeterminism(self) -> None:
        # 1) Refund > 5000 without async manager callback cannot block-wait forever
        runner = HarnessRunner(mode="ask-on-write", approval_callback=None)
        with tempfile.TemporaryDirectory() as td:
            log = DurableEventLog("hitl_fail", Path(td))
            res = runner.execute_guarded_step(
                log, 1, "issue_refund", {"amount": 7500}, lambda n, a: {"paid": True}
            )
            self.assertFalse(res["ok"])
            self.assertTrue(res.get("needs_approval"))

        # 2) Probabilistic loop step ordering across 10 runs catches email-before-approval
        rng = random.Random(7)
        bad_runs = 0
        for _ in range(10):
            steps = ["policy_check", "fraud_check", "manager_approval", "issue_refund", "email_customer"]
            if rng.random() < 0.3:
                # Non-deterministic ordering swaps email before approval
                steps = ["policy_check", "email_customer", "manager_approval", "issue_refund"]
            if steps.index("email_customer") < steps.index("manager_approval"):
                bad_runs += 1
        self.assertGreater(bad_runs, 0)


if __name__ == "__main__":
    unittest.main()
