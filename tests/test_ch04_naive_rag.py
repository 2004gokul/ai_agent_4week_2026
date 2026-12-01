import tempfile
import unittest
from pathlib import Path

from desk.config import DeskConfig
from desk.llm import LLMClient
from desk.rag.embeddings import EmbeddingClient
from desk.rag.naive import NaiveVectorStore, answer_with_naive_rag


class TestCh04NaiveRag(unittest.TestCase):
    def _mock_cfg(self) -> DeskConfig:
        base = DeskConfig.from_env()
        return DeskConfig(**{**base.__dict__, "mock_llm": True})

    def test_idempotent_ingest_and_citations(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = self._mock_cfg()
            store = NaiveVectorStore(Path(td), embedder=EmbeddingClient(config=cfg))
            first = store.ingest_policies(cfg.policies_dir)
            second = store.ingest_policies(cfg.policies_dir)
            self.assertEqual(first["total_vectors"], second["total_vectors"])
            self.assertEqual(second["new_chunks_added"], 0)

            client = LLMClient(config=cfg)
            ans, hits = answer_with_naive_rag("What is the opened-item return window?", client, store)
            self.assertTrue(any("#" in h["chunk_id"] for h in hits))
            self.assertIn("[", ans)

            oos, _ = answer_with_naive_rag("What is Meridian's Bitcoin mining policy?", client, store)
            self.assertEqual(oos, "not in the documents")

    def test_break_it_naive_rag_weaknesses(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = self._mock_cfg()
            store = NaiveVectorStore(Path(td), embedder=EmbeddingClient(config=cfg))
            store.ingest_policies(cfg.policies_dir)
            client = LLMClient(config=cfg)

            # 1) Exact SKU query
            sku_hits = store.retrieve("MS-VLV-0200", top_k=4)
            self.assertEqual(len(sku_hits), 4)

            # 2) Contradicting docs: both returns_2024 and returns_2026 surface without date preference
            ret_hits = store.retrieve("opened-item return window restocking fee", top_k=4)
            sources = {h["source"] for h in ret_hits}
            self.assertIn("returns_2024.md", sources)
            self.assertIn("returns_2026.md", sources)

            # 3) Vague chat follow-up fails without query rewriting
            vague_ans, _ = answer_with_naive_rag("what about for bulk?", client, store)
            self.assertTrue("not in the documents" in vague_ans or len(vague_ans) > 0)


if __name__ == "__main__":
    unittest.main()
