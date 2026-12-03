"""Challenge 04: Naive fixed-size RAG over policies/ using FAISS."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import faiss

from desk.llm import LLMClient, count_tokens
from desk.rag.embeddings import EmbeddingClient

RAG_SYSTEM_PROMPT = (
    "Answer ONLY from the provided Meridian Supply Co. policy context chunks. "
    "Cite every claim inline with [chunk_id] (e.g. [returns_2026.md#0]). "
    "If the answer is not present in the retrieved chunks, output exactly: not in the documents."
)


@dataclass
class Chunk:
    chunk_id: str
    source: str
    index: int
    text: str
    metadata: dict[str, Any]


def fixed_size_chunk(text: str, source: str, chunk_tokens: int = 500, overlap_tokens: int = 50) -> list[Chunk]:
    """Fixed-size token-window chunker (~500 tokens, 50 overlap) with deterministic IDs."""
    words = text.split()
    if not words:
        return []
    # Approximate ~1.3 tokens/word => step sized by token target
    chunks: list[Chunk] = []
    start = 0
    idx = 0
    while start < len(words):
        end = start
        tok_acc = 0
        while end < len(words) and tok_acc < chunk_tokens:
            tok_acc += max(1, count_tokens(words[end]))
            end += 1
        chunk_text = " ".join(words[start:end])
        chunks.append(
            Chunk(
                chunk_id=f"{source}#{idx}",
                source=source,
                index=idx,
                text=chunk_text,
                metadata={"source": source, "chunk_index": idx},
            )
        )
        if end >= len(words):
            break
        # Walk backwards by overlap_tokens
        overlap_acc = 0
        back = end
        while back > start and overlap_acc < overlap_tokens:
            back -= 1
            overlap_acc += max(1, count_tokens(words[back]))
        start = max(start + 1, back)
        idx += 1
    return chunks


class NaiveVectorStore:
    """Idempotent FAISS IndexFlatIP store keyed by deterministic chunk_id."""

    def __init__(self, index_dir: Path, embedder: EmbeddingClient | None = None) -> None:
        self.index_dir = index_dir
        self.embedder = embedder or EmbeddingClient()
        self.index_path = index_dir / "naive.faiss"
        self.meta_path = index_dir / "naive_chunks.json"
        self.embedding_meta_path = index_dir / "naive_embedding.json"

    def ingest_policies(self, policies_dir: Path, chunk_tokens: int = 500, overlap_tokens: int = 50) -> dict[str, int]:
        self.index_dir.mkdir(parents=True, exist_ok=True)
        existing: dict[str, dict[str, Any]] = {}
        if self.meta_path.exists():
            for row in json.loads(self.meta_path.read_text(encoding="utf-8")):
                existing[row["chunk_id"]] = row

        all_chunks: dict[str, dict[str, Any]] = {}
        new_count = 0
        for p in sorted(policies_dir.glob("*.md")):
            chunks = fixed_size_chunk(p.read_text(encoding="utf-8"), p.name, chunk_tokens, overlap_tokens)
            for ch in chunks:
                if ch.chunk_id not in existing:
                    new_count += 1
                # Idempotent upsert: overwrite by deterministic chunk_id
                all_chunks[ch.chunk_id] = {
                    "chunk_id": ch.chunk_id,
                    "source": ch.source,
                    "index": ch.index,
                    "text": ch.text,
                    "metadata": ch.metadata,
                }

        ordered = [all_chunks[k] for k in sorted(all_chunks.keys())]
        texts = [c["text"] for c in ordered]
        vecs = self.embedder.embed_texts(texts)
        dim = vecs.shape[1] if vecs.size else 384
        index = faiss.IndexFlatIP(dim)
        if vecs.size:
            index.add(vecs)

        faiss.write_index(index, str(self.index_path))
        self.meta_path.write_text(json.dumps(ordered, indent=2), encoding="utf-8")
        self.embedder.write_index_manifest(self.embedding_meta_path, dim)
        return {
            "total_vectors": index.ntotal,
            "chunks_stored": len(ordered),
            "new_chunks_added": new_count,
        }

    def retrieve(self, query: str, top_k: int = 4) -> list[dict[str, Any]]:
        if not self.index_path.exists() or not self.meta_path.exists():
            return []
        chunks = json.loads(self.meta_path.read_text(encoding="utf-8"))
        if not chunks:
            return []
        index = faiss.read_index(str(self.index_path))
        self.embedder.validate_index(self.embedding_meta_path, index.d)
        q_vec = self.embedder.embed_texts([query], input_type="query")
        if q_vec.shape[1] != index.d:
            raise ValueError("Embedding dimensions changed. Re-run desk ingest --mode naive.")
        scores, idxs = index.search(q_vec, min(top_k, len(chunks)))
        results: list[dict[str, Any]] = []
        for score, idx in zip(scores[0], idxs[0]):
            if idx < 0 or idx >= len(chunks):
                continue
            row = dict(chunks[idx])
            row["score"] = float(score)
            results.append(row)
        return results


def answer_with_naive_rag(
    query: str,
    client: LLMClient,
    store: NaiveVectorStore,
    top_k: int = 4,
    min_score: float = 0.14,
) -> tuple[str, list[dict[str, Any]]]:
    hits = store.retrieve(query, top_k=top_k)
    if not hits or hits[0]["score"] < min_score:
        return "not in the documents", hits

    context = "\n\n".join(f"[{h['chunk_id']}]\n{h['text']}" for h in hits)
    if client._client is None:
        # Offline grounded answer strictly from retrieved chunks
        q_terms = set(re.findall(r"[a-z0-9\-]+", query.lower()))
        best_lines: list[str] = []
        for h in hits[:2]:
            for sent in re.split(r"(?<=[.\n])\s+", h["text"]):
                s_terms = set(re.findall(r"[a-z0-9\-]+", sent.lower()))
                if len(q_terms & s_terms) >= 2:
                    best_lines.append(f"{sent.strip()} [{h['chunk_id']}]")
                    break
        if not best_lines:
            return "not in the documents", hits
        return " ".join(best_lines), hits

    messages = [
        {"role": "system", "content": RAG_SYSTEM_PROMPT},
        {"role": "user", "content": f"Context:\n{context}\n\nQuestion: {query}"},
    ]
    res = client.complete(messages, temperature=0.0)
    return res.text, hits
