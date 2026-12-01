import os
import unittest
from types import SimpleNamespace
from click.testing import CliRunner

from desk.cli import main
from desk.config import DeskConfig
from desk.llm import LLMClient, LLMError, _normalize_base_url


class _Fake429Error(Exception):
    status_code = 429


class _FakeCompletions:
    def __init__(self, fail_times: int = 0) -> None:
        self.calls = 0
        self.fail_times = fail_times

    def create(self, **kwargs):
        self.calls += 1
        if self.calls <= self.fail_times:
            raise _Fake429Error("Rate limit exceeded")
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="Desk can track orders and answer policy questions."))],
            usage=SimpleNamespace(prompt_tokens=42, completion_tokens=11),
        )


class _FakeSDK:
    def __init__(self, fail_times: int = 0) -> None:
        self.chat = SimpleNamespace(completions=_FakeCompletions(fail_times=fail_times))


class TestCh01OneCall(unittest.TestCase):
    def test_single_call_usage_footer(self) -> None:
        sdk = _FakeSDK(fail_times=0)
        cfg = DeskConfig.from_env()
        client = LLMClient(config=cfg, client=sdk)
        res = client.complete([{"role": "user", "content": "What can you do?"}])
        self.assertIn("track orders", res.text)
        self.assertEqual(res.usage.input_tokens, 42)
        self.assertEqual(res.usage.output_tokens, 11)
        footer = res.usage.format_footer()
        self.assertIn("tokens: in=42 out=11", footer)
        self.assertIn("est_cost=$", footer)

    def test_retry_exponential_backoff_recovers(self) -> None:
        sdk = _FakeSDK(fail_times=2)
        delays: list[float] = []
        client = LLMClient(config=DeskConfig.from_env(), client=sdk, sleep_fn=delays.append, max_attempts=3, base_delay=0.5)
        res = client.complete([{"role": "user", "content": "Hello"}])
        self.assertEqual(res.usage.attempts, 3)
        self.assertEqual(delays, [0.5, 1.0])

    def test_retry_exhaustion_fails_gracefully(self) -> None:
        sdk = _FakeSDK(fail_times=5)
        delays: list[float] = []
        client = LLMClient(config=DeskConfig.from_env(), client=sdk, sleep_fn=delays.append, max_attempts=3, base_delay=0.5)
        with self.assertRaises(LLMError) as ctx:
            client.complete([{"role": "user", "content": "Hello"}])
        self.assertIn("3 attempt(s)", str(ctx.exception))
        self.assertEqual(sdk.chat.completions.calls, 3)
        self.assertEqual(delays, [0.5, 1.0])

    def test_cli_ask_offline_and_stateless(self) -> None:
        runner = CliRunner()
        env = {**os.environ, "DESK_MOCK_LLM": "1"}
        r1 = runner.invoke(main, ["ask", "My name is Ravi"], env=env)
        self.assertEqual(r1.exit_code, 0)
        self.assertIn("Ravi", r1.output)
        self.assertIn("est_cost=$", r1.output)

        r2 = runner.invoke(main, ["ask", "What is my name?"], env=env)
        self.assertEqual(r2.exit_code, 0)
        self.assertIn("don't know", r2.output.lower())

    def test_responses_api_mode_and_url_normalization(self) -> None:
        self.assertEqual(
            _normalize_base_url("https://gokulsri-hackathon26.services.ai.azure.com/openai/v1/responses"),
            "https://gokulsri-hackathon26.services.ai.azure.com/openai/v1",
        )

        class _FakeResponses:
            def create(self, **kwargs):
                if kwargs.get("stream"):
                    return iter([
                        SimpleNamespace(type="response.output_text.delta", delta="Paris"),
                        SimpleNamespace(
                            type="response.completed",
                            response=SimpleNamespace(usage=SimpleNamespace(input_tokens=15, output_tokens=3)),
                        ),
                    ])
                return SimpleNamespace(
                    output_text="The capital of France is Paris.",
                    output=[],
                    usage=SimpleNamespace(input_tokens=18, output_tokens=7),
                )

        fake_sdk = SimpleNamespace(responses=_FakeResponses())
        cfg = DeskConfig(
            api_key="test",
            base_url="https://gokulsri-hackathon26.services.ai.azure.com/openai/v1",
            model="gpt-6.2-sol",
            embed_model="text-embedding-3-small",
            api_mode="responses",
        )
        cli = LLMClient(config=cfg, client=fake_sdk)
        res = cli.complete([{"role": "system", "content": "Be brief"}, {"role": "user", "content": "Capital of France?"}])
        self.assertEqual(res.text, "The capital of France is Paris.")
        self.assertEqual(res.usage.input_tokens, 18)
        self.assertEqual(res.usage.output_tokens, 7)

        tokens = []
        sres = cli.stream_complete([{"role": "user", "content": "Capital?"}], on_token=tokens.append)
        self.assertEqual(tokens, ["Paris"])
        self.assertEqual(sres.usage.input_tokens, 15)


if __name__ == "__main__":
    unittest.main()
