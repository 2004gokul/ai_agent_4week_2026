import json
import tempfile
import unittest
from pathlib import Path

from desk.agent.loop import run_agent_loop
from desk.config import DeskConfig
from desk.llm import LLMClient
from desk.tools.business import BusinessToolbox
from desk.tools.dispatcher import ToolDispatcher


class TestCh07AgentLoop(unittest.TestCase):
    def _mock_cfg(self, outbox_dir: Path) -> DeskConfig:
        base = DeskConfig.from_env()
        return DeskConfig(**{**base.__dict__, "mock_llm": True, "outbox_dir": outbox_dir})

    def test_apex_industries_multistep_completes_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            outbox = Path(td) / "outbox"
            cfg = self._mock_cfg(outbox)
            client = LLMClient(config=cfg)
            dispatcher = ToolDispatcher(BusinessToolbox(config=cfg))
            steps_seen = []
            res = run_agent_loop(
                "For every Apex Industries order delayed >5 days, check if items are back in stock and draft an apology quoting the policy clause.",
                client,
                dispatcher,
                on_trace=steps_seen.append,
            )
            self.assertEqual(res.stop_reason, "completed")
            self.assertGreaterEqual(res.steps, 4)
            self.assertEqual(len(steps_seen), len(res.trace))
            drafts = list(outbox.glob("*.json"))
            self.assertEqual(len(drafts), 1)
            mail = json.loads(drafts[0].read_text(encoding="utf-8"))
            self.assertIn("Delay SLA Clause §4.2", mail["body"])
            self.assertIn("MS-10105", mail["body"])
            self.assertIn("MS-VLV-0200", mail["body"])

    def test_impossible_task_halts_cleanly_on_duplicate_or_budget(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = self._mock_cfg(Path(td) / "outbox")
            client = LLMClient(config=cfg)
            dispatcher = ToolDispatcher(BusinessToolbox(config=cfg))

            dup_res = run_agent_loop(
                "Find impossible quantum flux capacitor SKU",
                client,
                dispatcher,
                max_steps=10,
                max_duplicate_calls=2,
            )
            self.assertEqual(dup_res.stop_reason, "duplicate_loop")
            self.assertIn("partial trace", dup_res.answer.lower())

            budget_res = run_agent_loop(
                "Find impossible quantum flux capacitor SKU",
                client,
                dispatcher,
                max_steps=10,
                max_cost_usd=0.00001,
            )
            self.assertEqual(budget_res.stop_reason, "budget_cap")


if __name__ == "__main__":
    unittest.main()
