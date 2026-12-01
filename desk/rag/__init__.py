"""Stage 2 (Ch04–Ch05): Naive FAISS and Advanced Hybrid BM25+Dense RRF RAG."""

from desk.rag.bm25 import BM25Index
from desk.rag.chunker import StructuredChunk, load_all_structured_chunks, parse_markdown_policy
from desk.rag.embeddings import EmbeddingClient
from desk.rag.eval import run_ablation_suite
from desk.rag.hybrid import HybridRetriever, answer_with_advanced_rag
from desk.rag.naive import NaiveVectorStore, answer_with_naive_rag
from desk.rag.reranker import rerank_candidates, rewrite_query

__all__ = [
    "BM25Index",
    "EmbeddingClient",
    "HybridRetriever",
    "NaiveVectorStore",
    "StructuredChunk",
    "answer_with_advanced_rag",
    "answer_with_naive_rag",
    "load_all_structured_chunks",
    "parse_markdown_policy",
    "rerank_candidates",
    "rewrite_query",
    "run_ablation_suite",
]
