import json
import unittest
from types import SimpleNamespace

from desk.config import DeskConfig
from desk.llm import LLMClient
from desk.tools.business import BusinessToolbox
from desk.tools.dispatcher import ToolDispatcher, run_single_round_tools
from desk.tools.math_eval import safe_calculate


class _FakeParallelToolSDK:
    def __init__(self) -> None:
        self.turn = 0
        self.chat = SimpleNamespace(completions=self)

    def create(self, **kwargs):
        self.turn += 1
        if self.turn == 1:
            tc1 = SimpleNamespace(
                id="call_1",
                function=SimpleNamespace(name="get_order", arguments='{"order_id": "MS-10422"}'),
            )
            tc2 = SimpleNamespace(
                id="call_2",
                function=SimpleNamespace(name="calculate", arguments='{"expression": "340 * 1875 * 0.88"}'),
            )
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="", tool_calls=[tc1, tc2]))],
                usage=SimpleNamespace(prompt_tokens=60, completion_tokens=20),
            )
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="Order MS-10422 is shipped; discounted total is 561000.0."))],
            usage=SimpleNamespace(prompt_tokens=90, completion_tokens=15),
        )


class TestCh06Tools(unittest.TestCase):
    def _mock_cfg(self) -> DeskConfig:
        base = DeskConfig.from_env()
        return DeskConfig(**{**base.__dict__, "mock_llm": True})

    def test_safe_ast_calculator_blocks_code_injection(self) -> None:
        self.assertEqual(safe_calculate("340 * 1875 * (1 - 0.12)"), 561000.0)
        with self.assertRaises(ValueError):
            safe_calculate("__import__('os').system('echo hi')")
        with self.assertRaises(ValueError):
            safe_calculate("10 / 0")

    def test_live_order_unknown_order_and_parallel_dispatch(self) -> None:
        cfg = self._mock_cfg()
        dispatcher = ToolDispatcher(BusinessToolbox(config=cfg))

        # Live order
        res = dispatcher.execute("get_order", {"order_id": "MS-10422"})
        self.assertTrue(res.ok)
        self.assertEqual(res.data["status"], "shipped")
        self.assertEqual(res.data["carrier"], "BlueDart Freight")

        # Unknown order graceful error dict
        missing = dispatcher.execute("get_order", {"order_id": "MS-99999"})
        self.assertFalse(missing.ok)
        self.assertIn("not found", missing.error)

        # Parallel SDK tool round
        client = LLMClient(config=cfg, client=_FakeParallelToolSDK())
        out = run_single_round_tools("Check MS-10422 and compute discount", client, dispatcher)
        self.assertEqual(len(out["tool_calls"]), 2)
        self.assertIn("561000", out["answer"])

    def test_break_it_single_round_bottleneck(self) -> None:
        cfg = self._mock_cfg()
        client = LLMClient(config=cfg)
        dispatcher = ToolDispatcher(BusinessToolbox(config=cfg))
        out = run_single_round_tools(
            "For every Apex Industries order delayed >5 days, check if items are back in stock and draft an apology quoting the policy clause.",
            client,
            dispatcher,
        )
        self.assertIn("single-round bottleneck", out["answer"].lower())


if __name__ == "__main__":
    unittest.main()
