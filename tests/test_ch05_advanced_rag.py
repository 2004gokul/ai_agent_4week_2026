import json
import tempfile
import unittest
from pathlib import Path

from desk.config import DeskConfig
from desk.llm import LLMClient
from desk.rag.embeddings import EmbeddingClient
from desk.rag.eval import run_ablation_suite
from desk.rag.hybrid import HybridRetriever, answer_with_advanced_rag


class TestCh05AdvancedRag(unittest.TestCase):
    def _mock_cfg(self) -> DeskConfig:
        base = DeskConfig.from_env()
        return DeskConfig(**{**base.__dict__, "mock_llm": True})

    def test_ablation_recall_at_5_above_085(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = self._mock_cfg()
            client = LLMClient(config=cfg)
            report = run_ablation_suite(
                Path("data/evals/rag_golden_40.json"),
                cfg.policies_dir,
                Path(td),
                client=client,
            )
            self.assertEqual(report["golden_questions"], 40)
            final_stage = report["ablation"][-1]
            self.assertGreaterEqual(final_stage["recall@5"], 0.85)
            self.assertGreaterEqual(final_stage["mrr"], 0.70)
            self.assertGreaterEqual(final_stage["faithfulness"], 0.85)

    def test_exact_sku_contradicting_policy_and_followup_rewrite(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = self._mock_cfg()
            client = LLMClient(config=cfg)
            retriever = HybridRetriever(Path(td), embedder=EmbeddingClient(config=cfg))
            retriever.ingest(cfg.policies_dir)

            # 1) Exact SKU succeeds
            sku_out = answer_with_advanced_rag("MS-VLV-0200", client, retriever)
            self.assertIn("600 WOG", sku_out["answer"])
            self.assertIn("valve_specs_bulletin.md#featured-sku-ms-vlv-0200", sku_out["answer"])

            # 2) Contradicting policy answers from 2026 doc and notes superseding date
            ret_out = answer_with_advanced_rag("What is the opened-item return window?", client, retriever)
            self.assertIn("30 calendar day", ret_out["answer"])
            self.assertIn("2026-01-01", ret_out["answer"])
            self.assertIn("returns_2024.md superseded by returns_2026.md", ret_out["answer"])

            # 3) Conversational follow-up rewrites cleanly
            hist = [{"role": "user", "content": "Tell me about 2-inch brass valves"}]
            fu = answer_with_advanced_rag("what about for bulk?", client, retriever, history=hist)
            self.assertIn("bulk", fu["rewritten_query"].lower())
            self.assertIn("12%", fu["answer"])


if __name__ == "__main__":
    unittest.main()
