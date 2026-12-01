"""BM25Okapi lexical retriever preserving exact SKUs and technical terms."""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Iterable


def tokenize(text: str) -> list[str]:
    """Tokenize preserving hyphenated SKUs (e.g., ms-vlv-0200) and splitting sub-tokens."""
    low = text.lower()
    whole = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", low)
    parts: list[str] = []
    for tok in whole:
        parts.append(tok)
        if "-" in tok:
            parts.extend(p for p in tok.split("-") if p)
    return parts


class BM25Index:
    def __init__(self, docs: Iterable[str], k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self.corpus_tokens = [tokenize(d) for d in docs]
        self.n_docs = len(self.corpus_tokens)
        self.doc_lens = [len(t) for t in self.corpus_tokens]
        self.avgdl = (sum(self.doc_lens) / self.n_docs) if self.n_docs else 1.0
        self.tf = [Counter(t) for t in self.corpus_tokens]

        df: Counter[str] = Counter()
        for t_set in (set(t) for t in self.corpus_tokens):
            for term in t_set:
                df[term] += 1

        self.idf: dict[str, float] = {}
        for term, freq in df.items():
            self.idf[term] = math.log(1.0 + (self.n_docs - freq + 0.5) / (freq + 0.5))

    def score_all(self, query: str) -> list[float]:
        q_tokens = tokenize(query)
        scores = [0.0] * self.n_docs
        for idx in range(self.n_docs):
            dl = self.doc_lens[idx]
            tf_doc = self.tf[idx]
            score = 0.0
            for term in q_tokens:
                if term not in tf_doc:
                    continue
                f = tf_doc[term]
                idf = self.idf.get(term, 0.0)
                denom = f + self.k1 * (1.0 - self.b + self.b * (dl / self.avgdl))
                score += idf * (f * (self.k1 + 1.0)) / denom
            scores[idx] = score
        return scores

    def search(self, query: str, top_k: int = 20) -> list[tuple[int, float]]:
        scores = self.score_all(query)
        ranked = sorted(enumerate(scores), key=lambda x: x[1], reverse=True)
        return ranked[:top_k]
