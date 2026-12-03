"""OpenAI or in-process Nomic embeddings, plus deterministic test embeddings."""

from __future__ import annotations

import hashlib
import re
import json
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from desk.config import DeskConfig
from desk.llm import create_raw_openai_client

OFFLINE_DIM = 384
_MODEL_LOCK = threading.Lock()


@lru_cache(maxsize=2)
def _load_nomic_model(model_name: str, device: str):
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:
        raise RuntimeError(
            'Local Nomic embeddings require: python -m pip install -e ".[local-embeddings]"'
        ) from exc
    return SentenceTransformer(model_name, device=device, trust_remote_code=False)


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
        if self.config.embed_provider not in {"openai", "nomic"}:
            raise ValueError("DESK_EMBED_PROVIDER must be openai or nomic.")
        self._mock = self.config.mock_llm and client is None
        self._client = client
        if client is None and not self._mock and self.config.embed_provider == "openai":
            self._client = create_raw_openai_client(self.config, required=True)

    @property
    def identity(self) -> dict[str, str]:
        if self._mock:
            return {"provider": "mock", "model": "feature-hash-v1"}
        return {"provider": self.config.embed_provider, "model": self.config.embed_model}

    def write_index_manifest(self, path: Path, dimensions: int) -> None:
        path.write_text(json.dumps({**self.identity, "dimensions": dimensions}), encoding="utf-8")

    def validate_index(self, path: Path, dimensions: int) -> None:
        if path.exists():
            saved = json.loads(path.read_text(encoding="utf-8"))
            if any(saved.get(k) != v for k, v in self.identity.items()) or saved.get("dimensions") != dimensions:
                raise ValueError("Embedding model differs from this index. Re-run desk ingest for this index and mode.")
        elif self.identity["provider"] == "nomic":
            raise ValueError("Index has no embedding model metadata. Re-run desk ingest before using Nomic.")

    def embed_texts(self, texts: list[str], *, input_type: str = "document") -> np.ndarray:
        if input_type not in {"document", "query"}:
            raise ValueError("Embedding input_type must be document or query.")
        if not texts:
            return np.zeros((0, OFFLINE_DIM), dtype=np.float32)
        if self._mock:
            mat = np.vstack([_local_embed(t) for t in texts]).astype(np.float32)
            return mat

        if self.config.embed_provider == "nomic":
            # Reuse one model across retrievers/requests; do not create an OpenAI client.
            with _MODEL_LOCK:
                model = _load_nomic_model(self.config.embed_model, self.config.embed_device)
                prefix = "search_query: " if input_type == "query" else "search_document: "
                arr = np.asarray(model.encode(
                    [prefix + text for text in texts], batch_size=32,
                    normalize_embeddings=True, convert_to_numpy=True, show_progress_bar=False,
                ), dtype=np.float32)
        else:
            resp = self._client.embeddings.create(model=self.config.embed_model, input=texts)
            arr = np.array([item.embedding for item in sorted(resp.data, key=lambda item: item.index)], dtype=np.float32)
        if arr.ndim != 2 or arr.shape[0] != len(texts) or not np.isfinite(arr).all():
            raise ValueError("Embedding provider returned invalid vectors.")
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return arr / norms
