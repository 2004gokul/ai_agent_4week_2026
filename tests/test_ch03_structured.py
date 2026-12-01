import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from click.testing import CliRunner

from desk.cli import main
from desk.config import DeskConfig
from desk.extract import extract_order_request, process_email_batch
from desk.llm import LLMClient


class _RepairingFakeSDK:
    """Fails schema validation once, then succeeds on repair prompt."""

    def __init__(self, always_fail: bool = False) -> None:
        self.always_fail = always_fail
        self.calls = 0
        self.chat = SimpleNamespace(completions=self)

    def create(self, **kwargs):
        self.calls += 1
        if self.always_fail or self.calls == 1:
            bad = json.dumps({"customer": "Apex", "intent": "bad_intent", "confidence": 2.5})
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=bad))],
                usage=SimpleNamespace(prompt_tokens=20, completion_tokens=10),
            )
        good = json.dumps(
            {
                "customer": "Apex Industries",
                "intent": "order",
                "secondary_intents": ["status"],
                "line_items": [{"sku_or_desc": "2-inch brass valve", "qty": 10, "unit": "pcs"}],
                "requested_date": "2026-12-10",
                "urgency": "high",
                "confidence": 0.92,
                "order_ids": ["MS-10422"],
            }
        )
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=good))],
            usage=SimpleNamespace(prompt_tokens=30, completion_tokens=20),
        )


class TestCh03Structured(unittest.TestCase):
    def test_repair_loop_succeeds_within_two_repairs(self) -> None:
        sdk = _RepairingFakeSDK(always_fail=False)
        client = LLMClient(config=DeskConfig.from_env(), client=sdk)
        req, errs, attempts = extract_order_request("Order 10 brass valves", client, max_repairs=2)
        self.assertIsNotNone(req)
        self.assertEqual(attempts, 2)
        self.assertEqual(len(errs), 1)
        self.assertEqual(req.secondary_intents, ["status"])

    def test_exhausted_repairs_routes_to_needs_review(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            edir = Path(td) / "emails"
            edir.mkdir()
            (edir / "email_bad.txt").write_text("From: a@b.com\nBroken order", encoding="utf-8")
            sdk = _RepairingFakeSDK(always_fail=True)
            client = LLMClient(config=DeskConfig.from_env(), client=sdk)
            summary = process_email_batch(
                client,
                emails_dir=edir,
                output_path=Path(td) / "results.jsonl",
                needs_review_dir=Path(td) / "needs_review",
            )
            self.assertEqual(summary.total, 1)
            self.assertEqual(summary.validated, 0)
            self.assertEqual(summary.needs_review, 1)
            self.assertTrue((Path(td) / "needs_review" / "email_bad.json").exists())

    def test_cli_extract_30_emails_and_accuracy(self) -> None:
        runner = CliRunner()
        env = {**os.environ, "DESK_MOCK_LLM": "1"}
        res = runner.invoke(main, ["extract"], env=env)
        self.assertEqual(res.exit_code, 0, res.output)
        payload = json.loads(res.output)
        self.assertEqual(payload["total"], 30)
        self.assertEqual(payload["validated"] + payload["needs_review"], 30)
        self.assertGreaterEqual(payload["accuracy"]["overall_accuracy"], 0.85)
        self.assertGreater(payload["sku_audit"]["hallucinated_count"], 0)


if __name__ == "__main__":
    unittest.main()
