"""Challenge 05: Hybrid BM25 + Dense RRF + Reranking + Effective-Date Filtering."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import faiss

from desk.llm import LLMClient
from desk.rag.bm25 import BM25Index
from desk.rag.chunker import load_all_structured_chunks
from desk.rag.embeddings import EmbeddingClient
from desk.rag.reranker import rerank_candidates, rewrite_query


class HybridRetriever:
    def __init__(self, index_dir: Path, embedder: EmbeddingClient | None = None) -> None:
        self.index_dir = index_dir
        self.embedder = embedder or EmbeddingClient()
        self.index_path = index_dir / "hybrid.faiss"
        self.meta_path = index_dir / "hybrid_chunks.json"
        self.embedding_meta_path = index_dir / "hybrid_embedding.json"
        self._chunks: list[dict[str, Any]] = []
        self._faiss_index: faiss.IndexFlatIP | None = None
        self._bm25: BM25Index | None = None

    def ingest(self, policies_dir: Path) -> dict[str, int]:
        self.index_dir.mkdir(parents=True, exist_ok=True)
        structured = load_all_structured_chunks(policies_dir)
        ordered = [c.to_dict() for c in sorted(structured, key=lambda x: x.chunk_id)]
        vecs = self.embedder.embed_texts([c["text"] for c in ordered])
        dim = vecs.shape[1] if vecs.size else 384
        index = faiss.IndexFlatIP(dim)
        if vecs.size:
            index.add(vecs)

        faiss.write_index(index, str(self.index_path))
        self.meta_path.write_text(json.dumps(ordered, indent=2), encoding="utf-8")
        self.embedder.write_index_manifest(self.embedding_meta_path, dim)
        self._chunks = []
        self._faiss_index = None
        self._bm25 = None
        self._load()
        return {"total_vectors": index.ntotal, "chunks_stored": len(ordered)}

    def _load(self) -> None:
        if not self._chunks and self.meta_path.exists() and self.index_path.exists():
            self._chunks = json.loads(self.meta_path.read_text(encoding="utf-8"))
            self._faiss_index = faiss.read_index(str(self.index_path))
            self.embedder.validate_index(self.embedding_meta_path, self._faiss_index.d)
            self._bm25 = BM25Index([c["text"] for c in self._chunks])

    def dense_search(self, query: str, top_k: int = 20) -> list[dict[str, Any]]:
        self._load()
        if not self._chunks or self._faiss_index is None:
            return []
        q_vec = self.embedder.embed_texts([query], input_type="query")
        if q_vec.shape[1] != self._faiss_index.d:
            raise ValueError("Embedding dimensions changed. Re-run desk ingest --mode hybrid.")
        scores, idxs = self._faiss_index.search(q_vec, min(top_k, len(self._chunks)))
        out: list[dict[str, Any]] = []
        for s, i in zip(scores[0], idxs[0]):
            if 0 <= i < len(self._chunks):
                row = dict(self._chunks[i])
                row["dense_score"] = float(s)
                out.append(row)
        return out

    def bm25_search(self, query: str, top_k: int = 20) -> list[dict[str, Any]]:
        self._load()
        if not self._chunks or self._bm25 is None:
            return []
        out: list[dict[str, Any]] = []
        for i, s in self._bm25.search(query, top_k=min(top_k, len(self._chunks))):
            row = dict(self._chunks[i])
            row["bm25_score"] = float(s)
            out.append(row)
        return out

    def rrf_search(self, query: str, top_k: int = 20, rrf_k: int = 60) -> list[dict[str, Any]]:
        dense_hits = self.dense_search(query, top_k=top_k)
        bm25_hits = self.bm25_search(query, top_k=top_k)

        scores: dict[str, float] = {}
        payloads: dict[str, dict[str, Any]] = {}
        for rank, h in enumerate(dense_hits, start=1):
            cid = h["chunk_id"]
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (rrf_k + rank)
            payloads[cid] = dict(h)
        for rank, h in enumerate(bm25_hits, start=1):
            cid = h["chunk_id"]
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (rrf_k + rank)
            payloads.setdefault(cid, dict(h))

        merged: list[dict[str, Any]] = []
        for cid, rrf_score in sorted(scores.items(), key=lambda x: x[1], reverse=True):
            row = payloads[cid]
            row["rrf_score"] = round(rrf_score, 6)
            merged.append(row)
        return merged[:top_k]

    @staticmethod
    def filter_superseded(hits: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
        """Deprioritize/exclude documents explicitly superseded by newer effective_date docs."""
        superseded_sources: dict[str, str] = {}
        for h in hits:
            sup = h.get("supersedes")
            if sup:
                superseded_sources[sup] = f"{h['source']} (effective {h['effective_date']})"

        filtered = [h for h in hits if h["source"] not in superseded_sources]
        notes = [f"{old} superseded by {new}" for old, new in superseded_sources.items()]
        return (filtered if filtered else hits), notes

    def retrieve(
        self,
        query: str,
        *,
        history: list[dict[str, str]] | None = None,
        client: LLMClient | None = None,
        top_k: int = 5,
        prefer_latest: bool = True,
    ) -> dict[str, Any]:
        rewritten = rewrite_query(query, history=history, client=client)
        candidates = self.rrf_search(rewritten, top_k=20)
        superseded_notes: list[str] = []
        if prefer_latest:
            # Supersession is a corpus property, even if the new document missed top 20.
            self._load()
            superseded = {c["supersedes"] for c in self._chunks if c.get("supersedes")}
            candidates = [h for h in candidates if h["source"] not in superseded]
            candidates, superseded_notes = self.filter_superseded(candidates)
        reranked = rerank_candidates(rewritten, candidates, top_k=top_k, client=client)
        top_sources = {h["source"] for h in reranked[:2]}
        relevant_notes = [
            f"{h['supersedes']} superseded by {h['source']} (effective {h['effective_date']})"
            for h in reranked[:2]
            if h.get("supersedes") and h["source"] in top_sources
        ]
        # Deduplicate preserving order
        seen_n: set[str] = set()
        superseded_notes = [n for n in relevant_notes if not (n in seen_n or seen_n.add(n))]
        return {
            "original_query": query,
            "rewritten_query": rewritten,
            "superseded_notes": superseded_notes,
            "hits": reranked,
        }


def answer_with_advanced_rag(
    query: str,
    client: LLMClient,
    retriever: HybridRetriever,
    history: list[dict[str, str]] | None = None,
    top_k: int = 5,
) -> dict[str, Any]:
    res = retriever.retrieve(query, history=history, client=client, top_k=top_k, prefer_latest=True)
    hits = res["hits"]
    if not hits or (hits[0].get("rerank_score", 0.0) < 0.25 and hits[0].get("bm25_score", 0.0) == 0.0):
        return {
            "answer": "not in the documents",
            "rewritten_query": res["rewritten_query"],
            "superseded_notes": res["superseded_notes"],
            "hits": hits,
        }

    if client._client is None:
        top = hits[0]
        parts = [f"According to {top['source']} (effective {top['effective_date']}) [{top['chunk_id']}]:"]
        parts.append(top["raw_text"])
        if res["superseded_notes"]:
            parts.append("Note: " + "; ".join(res["superseded_notes"]) + ".")
        answer = "\n".join(parts)
    else:
        ctx = "\n\n".join(f"[{h['chunk_id']}]\n{h['text']}" for h in hits)
        sup_note = f"\nSuperseding metadata: {res['superseded_notes']}" if res["superseded_notes"] else ""
        prompt = (
            "Answer strictly from the retrieved policy chunks. Cite [chunk_id] inline. "
            "When one policy supersedes an older one, answer from the newer effective date and explicitly mention the superseding date. "
            "If absent, say 'not in the documents'.\n\n"
            f"{ctx}{sup_note}\n\nQuestion: {res['rewritten_query']}"
        )
        answer = client.complete([{"role": "user", "content": prompt}], temperature=0.0).text

    return {
        "answer": answer,
        "rewritten_query": res["rewritten_query"],
        "superseded_notes": res["superseded_notes"],
        "hits": hits,
    }
