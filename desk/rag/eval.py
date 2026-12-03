"""Evaluation & ablation suite for RAG (Recall@5, MRR, faithfulness)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from desk.config import DeskConfig
from desk.llm import LLMClient
from desk.rag.embeddings import EmbeddingClient
from desk.rag.hybrid import HybridRetriever, answer_with_advanced_rag
from desk.rag.naive import NaiveVectorStore


def _recall_and_mrr(
    golden: list[dict[str, Any]],
    search_fn: Callable[[str], list[dict[str, Any]]],
    *,
    match_source_fallback: bool = False,
) -> tuple[float, float]:
    recalls: list[float] = []
    mrrs: list[float] = []
    for item in golden:
        expected = set(item["expected_chunk_ids"])
        expected_sources = {cid.split("#")[0] for cid in expected}
        hits = search_fn(item["query"])[:5]
        rr = 0.0
        found = set()
        for rank, h in enumerate(hits, start=1):
            cid = h["chunk_id"]
            src = h.get("source", cid.split("#")[0])
            matched = (cid in expected) or (match_source_fallback and src in expected_sources)
            if matched:
                found.add(src if match_source_fallback else cid)
                if not rr:
                    rr = 1.0 / rank
        denominator = expected_sources if match_source_fallback else expected
        recalls.append(len(found) / len(denominator) if denominator else 1.0)
        mrrs.append(rr)
    n = len(golden) or 1
    return round(sum(recalls) / n, 4), round(sum(mrrs) / n, 4)


def judge_faithfulness(
    golden: list[dict[str, Any]],
    retriever: HybridRetriever,
    client: LLMClient,
) -> float:
    """Evaluate grounded faithfulness across golden queries (LLM judge or lexical ground check)."""
    faithful = 0
    for item in golden:
        out = answer_with_advanced_rag(item["query"], client, retriever, top_k=5)
        ans = out["answer"]
        ctx = " ".join(h["text"] for h in out["hits"])
        if client._client is not None:
            prompt = (
                "Rate faithfulness 1 if every factual claim in Answer is supported by Context, else 0. "
                "Output ONLY '1' or '0'.\n\n"
                f"Context:\n{ctx[:3000]}\n\nAnswer:\n{ans}"
            )
            verdict = client.complete([{"role": "user", "content": prompt}], temperature=0.0).text.strip()
            if verdict.startswith("1"):
                faithful += 1
        else:
            # Verify cited chunk exists in retrieved hits and key_facts appear in answer/context
            has_cite = any(f"[{h['chunk_id']}]" in ans for h in out["hits"])
            facts = [f.lower() for f in item.get("key_facts", [])]
            fact_ok = any(f in ans.lower() for f in facts) if facts else True
            if has_cite and fact_ok:
                faithful += 1
    return round(faithful / (len(golden) or 1), 4)


def run_ablation_suite(
    golden_path: Path,
    policies_dir: Path,
    index_dir: Path,
    client: LLMClient | None = None,
) -> dict[str, Any]:
    golden = json.loads(golden_path.read_text(encoding="utf-8"))
    cfg = client.config if client is not None else DeskConfig.from_env()
    cli = client or LLMClient(config=cfg)
    embedder = EmbeddingClient(config=cfg)

    naive = NaiveVectorStore(index_dir / "naive", embedder=embedder)
    naive.ingest_policies(policies_dir)

    hybrid = HybridRetriever(index_dir / "hybrid", embedder=embedder)
    hybrid.ingest(policies_dir)

    rows: list[dict[str, Any]] = []

    r, m = _recall_and_mrr(golden, lambda q: naive.retrieve(q, top_k=5), match_source_fallback=True)
    rows.append({"stage": "1. Naive Fixed-Size Dense (source-level)", "recall@5": r, "mrr": m})

    r, m = _recall_and_mrr(golden, lambda q: hybrid.dense_search(q, top_k=5))
    rows.append({"stage": "2. Structure-Aware Dense", "recall@5": r, "mrr": m})

    r, m = _recall_and_mrr(golden, lambda q: hybrid.bm25_search(q, top_k=5))
    rows.append({"stage": "3. Structure-Aware BM25", "recall@5": r, "mrr": m})

    r, m = _recall_and_mrr(golden, lambda q: hybrid.rrf_search(q, top_k=5))
    rows.append({"stage": "4. Hybrid BM25 + Dense (RRF)", "recall@5": r, "mrr": m})

    def _full_pipeline(q: str) -> list[dict[str, Any]]:
        return hybrid.retrieve(q, client=cli, top_k=5, prefer_latest=True)["hits"]

    r, m = _recall_and_mrr(golden, _full_pipeline)
    faithfulness = judge_faithfulness(golden, hybrid, cli)
    rows.append(
        {
            "stage": "5. Hybrid RRF + Rerank + Effective-Date Filter",
            "recall@5": r,
            "mrr": m,
            "faithfulness": faithfulness,
        }
    )

    return {"golden_questions": len(golden), "ablation": rows}
