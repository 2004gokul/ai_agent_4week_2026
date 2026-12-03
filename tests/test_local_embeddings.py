"""Nomic routing, task prefixes and vector-index compatibility regressions."""
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from desk.config import DeskConfig
from desk.rag.embeddings import EmbeddingClient, _load_nomic_model
from desk.rag.hybrid import HybridRetriever
from desk.rag.naive import NaiveVectorStore


class TestLocalEmbeddings(unittest.TestCase):
    def config(self, **kwargs):
        return replace(DeskConfig.from_env(), **{
            "api_key": "", "mock_llm": False, "embed_provider": "nomic",
            "embed_model": "nomic-ai/nomic-embed-text-v1.5", **kwargs,
        })

    def model(self):
        model = Mock()
        model.encode.side_effect = lambda texts, **kw: np.array([[3., 4., 0.] for _ in texts], dtype=np.float32)
        return model

    def test_local_model_uses_no_openai_key_and_correct_task_prefixes(self):
        model = self.model()
        with patch("desk.rag.embeddings._load_nomic_model", return_value=model) as load, patch("desk.rag.embeddings.create_raw_openai_client") as openai:
            embedder = EmbeddingClient(config=self.config())
            docs = embedder.embed_texts(["returns policy", "shipping policy"])
            query = embedder.embed_texts(["return window?"], input_type="query")
        openai.assert_not_called()
        load.assert_called_with("nomic-ai/nomic-embed-text-v1.5", "cpu")
        self.assertEqual(model.encode.call_args_list[0].args[0], ["search_document: returns policy", "search_document: shipping policy"])
        self.assertEqual(model.encode.call_args_list[1].args[0], ["search_query: return window?"])
        self.assertEqual(docs.dtype, np.float32)
        np.testing.assert_allclose(np.linalg.norm(docs, axis=1), 1)
        self.assertEqual(query.shape, (1, 3))

    def test_mock_mode_does_not_load_model_or_download_weights(self):
        with patch("desk.rag.embeddings._load_nomic_model") as load:
            result = EmbeddingClient(config=self.config(mock_llm=True)).embed_texts(["test"])
        load.assert_not_called()
        self.assertEqual(result.shape, (1, 384))

    def test_both_retrievers_embed_documents_and_queries_differently(self):
        for store_class in (NaiveVectorStore, HybridRetriever):
            with self.subTest(store=store_class.__name__), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                policies = root / "policies"
                policies.mkdir()
                (policies / "returns.md").write_text("# Returns\n**Effective Date:** 2026-01-01\n\n## Window\nReturn window is 30 days.", encoding="utf-8")
                model = self.model()
                with patch("desk.rag.embeddings._load_nomic_model", return_value=model):
                    store = store_class(root / "index", embedder=EmbeddingClient(config=self.config()))
                    if store_class is NaiveVectorStore:
                        store.ingest_policies(policies)
                    else:
                        store.ingest(policies)
                    store.retrieve("return window")
                self.assertTrue(all(t.startswith("search_document: ") for t in model.encode.call_args_list[0].args[0]))
                self.assertEqual(model.encode.call_args_list[-1].args[0], ["search_query: return window"])
                manifest = json.loads(store.embedding_meta_path.read_text())
                self.assertEqual(manifest["provider"], "nomic")
                self.assertEqual(manifest["dimensions"], 3)

    def test_indexes_reject_different_models_even_with_same_dimensions(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "embedding.json"
            first = EmbeddingClient(config=self.config())
            first.write_index_manifest(path, 768)
            other = EmbeddingClient(config=self.config(embed_model="different-model"))
            with self.assertRaisesRegex(ValueError, "Re-run desk ingest"):
                other.validate_index(path, 768)
            with self.assertRaisesRegex(ValueError, "Re-run desk ingest"):
                first.validate_index(path, 384)

    def test_nomic_rejects_legacy_indexes_without_model_metadata(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(ValueError, "Re-run desk ingest"):
                EmbeddingClient(config=self.config()).validate_index(Path(td) / "missing.json", 768)

    def test_invalid_provider_is_reported(self):
        with self.assertRaisesRegex(ValueError, "DESK_EMBED_PROVIDER"):
            EmbeddingClient(config=self.config(embed_provider="invalid"))

    def test_invalid_vectors_are_rejected(self):
        model = self.model()
        model.encode.return_value = np.array([[np.nan, 1.]])
        model.encode.side_effect = None
        with patch("desk.rag.embeddings._load_nomic_model", return_value=model):
            with self.assertRaisesRegex(ValueError, "invalid vectors"):
                EmbeddingClient(config=self.config()).embed_texts(["test"])

    def test_model_loader_caches_one_instance_without_remote_code(self):
        import sys
        from types import SimpleNamespace
        constructor = Mock(return_value=self.model())
        _load_nomic_model.cache_clear()
        try:
            with patch.dict(sys.modules, {"sentence_transformers": SimpleNamespace(SentenceTransformer=constructor)}):
                first = _load_nomic_model("model", "cpu")
                self.assertIs(first, _load_nomic_model("model", "cpu"))
            constructor.assert_called_once_with("model", device="cpu", trust_remote_code=False)
        finally:
            _load_nomic_model.cache_clear()
