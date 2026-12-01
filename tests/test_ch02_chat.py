import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from desk.chat import ChatSession
from desk.config import DeskConfig
from desk.llm import LLMClient


class _FakeStreamSDK:
    """Simulates raw SDK stream events for token-by-token streaming tests."""

    class _Completions:
        def create(self, **kwargs):
            if kwargs.get("stream"):
                tokens = ["Order ", "MS-10422 ", "is ", "shipped."]
                events = [
                    SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=t))], usage=None)
                    for t in tokens
                ]
                events.append(SimpleNamespace(choices=[], usage=SimpleNamespace(prompt_tokens=30, completion_tokens=8)))
                return iter(events)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="Order MS-10422 is shipped."))],
                usage=SimpleNamespace(prompt_tokens=30, completion_tokens=8),
            )

    def __init__(self) -> None:
        self.chat = SimpleNamespace(completions=self._Completions())


class TestCh02Chat(unittest.TestCase):
    def _mock_cfg(self, tmp_dir: str) -> DeskConfig:
        base = DeskConfig.from_env()
        return DeskConfig(
            api_key="",
            base_url=None,
            model=base.model,
            embed_model=base.embed_model,
            price_input_per_1m=base.price_input_per_1m,
            price_output_per_1m=base.price_output_per_1m,
            data_dir=base.data_dir,
            db_path=base.db_path,
            catalog_path=base.catalog_path,
            policies_dir=base.policies_dir,
            emails_dir=base.emails_dir,
            sessions_dir=Path(tmp_dir),
            outbox_dir=base.outbox_dir,
            mock_llm=True,
        )

    def test_streaming_tokens_and_cumulative_usage(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            client = LLMClient(config=self._mock_cfg(td), client=_FakeStreamSDK())
            session = ChatSession(client=client, sessions_dir=Path(td))
            chunks: list[str] = []
            text, stats = session.send("Status of MS-10422?", on_token=chunks.append)
            self.assertEqual(chunks, ["Order ", "MS-10422 ", "is ", "shipped."])
            self.assertEqual(text, "Order MS-10422 is shipped.")
            self.assertEqual(stats["cum_in"], 30)
            self.assertEqual(stats["cum_out"], 8)

    def test_pronoun_resolution_and_save_load_reset(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            client = LLMClient(config=self._mock_cfg(td))
            session = ChatSession(client=client, sessions_dir=Path(td))
            session.send("Check order MS-10422 and second order MS-10105.")
            reply, _ = session.send("What about the second one?")
            self.assertIn("second item", reply.lower())

            msg = session.handle_command("/save apex_check")
            self.assertIn("Saved session", msg)

            session.handle_command("/reset")
            self.assertEqual(len(session.messages), 1)

            session.handle_command("/load apex_check")
            self.assertEqual(len(session.messages), 5)
            reply2, _ = session.send("My name is Ravi")
            self.assertIn("Ravi", reply2)

    def test_break_it_format_drift_and_40_turn_amnesia(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            client = LLMClient(config=self._mock_cfg(td))
            # 1) Unstructured 5-email extraction format drift across 3 runs
            emails = "\n\n".join(
                (Path("data/emails") / f"email_{i:02d}.txt").read_text(encoding="utf-8")
                for i in range(1, 6)
            )
            json_successes = 0
            for run_idx in range(3):
                s = ChatSession(client=client, sessions_dir=Path(td))
                for _ in range(run_idx):
                    s.messages.append({"role": "user", "content": "warmup"})
                out, _ = s.send(f"Extract order lines as JSON from these emails:\n{emails}")
                try:
                    json.loads(out)
                    json_successes += 1
                except json.JSONDecodeError:
                    pass
            self.assertLess(json_successes, 3)

            # 2) 40-turn sliding-window amnesia
            long_sess = ChatSession(client=client, max_window_turns=10, sessions_dir=Path(td))
            long_sess.send("Turn 1 hello")
            long_sess.send("Turn 2 codeword is TITANIUM-VALVE-99")
            for t in range(3, 41):
                long_sess.send(f"Turn {t} routine status ping")
            ans, _ = long_sess.send("What was the codeword from turn 2?")
            self.assertIn("no longer in my context window", ans.lower())
            self.assertGreater(long_sess.truncated_messages_count, 0)


if __name__ == "__main__":
    unittest.main()
