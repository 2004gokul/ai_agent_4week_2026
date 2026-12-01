"""Dense embedding provider (raw OpenAI embeddings + deterministic offline projection)."""

from __future__ import annotations

import hashlib
import math
import re
from typing import Any

import numpy as np
from openai import OpenAI

from desk.config import DeskConfig

OFFLINE_DIM = 384


def _local_embed(text: str, dim: int = OFFLINE_DIM) -> np.ndarray:
    """Deterministic feature-hashed dense vector (char n-grams + normalized tokens)."""
    vec = np.zeros(dim, dtype=np.float32)
    low = text.lower()
    tokens = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", low)
    # Word unigrams + character 3-grams for semantic/fuzzy similarity
    features: list[tuple[str, float]] = [(f"w:{t}", 1.0) for t in tokens]
    for tok in tokens:
        if len(tok) >= 3:
            for i in range(len(tok) - 2):
                features.append((f"c:{tok[i:i+3]}", 0.35))
    for feat, weight in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "little") % dim
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[idx] += sign * weight
    norm = float(np.linalg.norm(vec))
    if norm > 0:
        vec /= norm
    return vec


class EmbeddingClient:
    def __init__(self, config: DeskConfig | None = None, client: Any | None = None) -> None:
        self.config = config or DeskConfig.from_env()
        if client is not None:
            self._client = client
        elif self.config.mock_llm or not self.config.api_key:
            self._client = None
        else:
            kwargs: dict[str, Any] = {"api_key": self.config.api_key}
            if self.config.base_url:
                kwargs["base_url"] = self.config.base_url
            self._client = OpenAI(**kwargs)

    def embed_texts(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, OFFLINE_DIM), dtype=np.float32)
        if self._client is None:
            mat = np.vstack([_local_embed(t) for t in texts]).astype(np.float32)
            return mat

        resp = self._client.embeddings.create(model=self.config.embed_model, input=texts)
        arr = np.array([item.embedding for item in resp.data], dtype=np.float32)
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return arr / norms
