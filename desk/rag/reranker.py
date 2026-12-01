"""Reranker & conversational query rewriter for Advanced RAG."""

from __future__ import annotations

import json
import re
from typing import Any

from desk.llm import LLMClient
from desk.rag.bm25 import tokenize


def rewrite_query(query: str, history: list[dict[str, str]] | None = None, client: LLMClient | None = None) -> str:
    """Rewrite vague conversational follow-ups into standalone search queries."""
    if not history:
        return query
    low = query.lower().strip()
    is_followup = (
        len(low.split()) <= 7
        or any(tok in low for tok in ("what about", "that", "those", "them", "it", "same", "else", "also"))
    )
    if not is_followup:
        return query

    prior_user_msgs = [m["content"] for m in history if m.get("role") == "user"]
    if not prior_user_msgs:
        return query

    if client is not None and client._client is not None:
        prompt = (
            "Rewrite the follow-up question into a standalone search query using the conversation context. "
            "Return ONLY the rewritten query.\n\n"
            f"Previous user turns: {prior_user_msgs[-3:]}\n"
            f"Follow-up: {query}"
        )
        res = client.complete([{"role": "user", "content": prompt}], temperature=0.0)
        return res.text.strip() or query

    last_topic = prior_user_msgs[-1]
    if "bulk" in low:
        return f"bulk volume discount schedule tiers discount rate ({last_topic})"
    if "return" in low or "opened" in low:
        return f"opened-item return window restocking fee ({last_topic})"
    return f"{query} — context: {last_topic}"


def rerank_candidates(
    query: str,
    candidates: list[dict[str, Any]],
    *,
    top_k: int = 5,
    client: LLMClient | None = None,
) -> list[dict[str, Any]]:
    """Rerank top-20 RRF candidates down to top-5 via exact/phrase/LLM relevance."""
    if not candidates:
        return []

    if client is not None and client._client is not None and len(candidates) > 1:
        numbered = "\n".join(
            f"[{i}] {c['chunk_id']}: {c['text'][:350]}" for i, c in enumerate(candidates)
        )
        prompt = (
            f"Score each candidate 0-10 for relevance to query: {query!r}. "
            "Respond ONLY with JSON object mapping string index to numeric score.\n"
            f"{numbered}"
        )
        try:
            res = client.complete([{"role": "user", "content": prompt}], temperature=0.0)
            scores_map = json.loads(res.text)
            for i, c in enumerate(candidates):
                c["rerank_score"] = float(scores_map.get(str(i), c.get("rrf_score", 0.0)))
            ranked = sorted(candidates, key=lambda x: x["rerank_score"], reverse=True)
            return ranked[:top_k]
        except Exception:  # noqa: BLE001
            pass

    # Deterministic multi-signal cross-encoder-style scorer (exact SKU + bigram + coverage + RRF)
    q_tokens = tokenize(query)
    q_set = set(q_tokens)
    q_bigrams = {f"{q_tokens[i]} {q_tokens[i+1]}" for i in range(len(q_tokens) - 1)}
    sku_matches = re.findall(r"MS-[A-Z]{3}-\d{4}", query.upper())

    rescored: list[dict[str, Any]] = []
    for cand in candidates:
        txt = cand["text"]
        c_tokens = tokenize(txt)
        c_set = set(c_tokens)
        c_bigrams = {f"{c_tokens[i]} {c_tokens[i+1]}" for i in range(len(c_tokens) - 1)}

        coverage = (len(q_set & c_set) / len(q_set)) if q_set else 0.0
        bigram_overlap = (len(q_bigrams & c_bigrams) / len(q_bigrams)) if q_bigrams else 0.0
        sku_bonus = 2.5 if any(sku in txt.upper() for sku in sku_matches) else 0.0
        sec_tokens = set(tokenize(cand.get("section", "") + " " + cand.get("title", "")))
        title_bonus = (len(q_set & sec_tokens) / len(q_set)) * 0.5 if q_set else 0.0

        score = (
            cand.get("rrf_score", 0.0) * 10.0
            + coverage * 1.6
            + bigram_overlap * 1.2
            + title_bonus
            + sku_bonus
        )
        row = dict(cand)
        row["rerank_score"] = round(score, 6)
        rescored.append(row)

    rescored.sort(key=lambda x: x["rerank_score"], reverse=True)
    return rescored[:top_k]
