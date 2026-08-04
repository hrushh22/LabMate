"""Text embedding boundary.

Default is `HashingEmbedder`: dependency-free (numpy only), deterministic,
and fast -- good enough for exact nearest-neighbor search over LabMate's
~100-record synthetic corpus. `SentenceTransformerEmbedder` is available
as an opt-in upgrade for real semantic embeddings, but is NOT the
default: `sentence-transformers` pulls in `torch`, which has no win-arm64
wheel -- installing it by default would break this exact class of
Snapdragon X Elite dev machine. See docs/SWAP_GUIDE.md.
"""

from __future__ import annotations

import hashlib
import re
from typing import Protocol

import numpy as np

from app.config import Settings

_TOKEN_RE = re.compile(r"[a-z0-9]+")


class EmbeddingProvider(Protocol):
    dimension: int

    def embed(self, texts: list[str]) -> np.ndarray:
        """Returns an (n, dimension) float32 array, L2-normalized per row."""
        ...


class HashingEmbedder:
    """Bag-of-words embedding via the hashing trick.

    Each token is hashed into one of `dimension` buckets; term frequency
    per bucket forms the vector, which is then L2-normalized so dot
    product == cosine similarity. Collisions are an acceptable, well-
    understood tradeoff at this corpus size and dimension.
    """

    def __init__(self, dimension: int = 512) -> None:
        self.dimension = dimension

    def embed(self, texts: list[str]) -> np.ndarray:
        vectors = np.zeros((len(texts), self.dimension), dtype=np.float32)
        for row, text in enumerate(texts):
            for token in _TOKEN_RE.findall(text.lower()):
                bucket = int(hashlib.md5(token.encode("utf-8")).hexdigest(), 16) % self.dimension
                vectors[row, bucket] += 1.0
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return vectors / norms


class SentenceTransformerEmbedder:
    """Real semantic embeddings via `sentence-transformers` (opt-in).

    Import is deferred to `__init__` so simply having this class in the
    module doesn't require the dependency to be installed.
    """

    def __init__(self, model_name: str = "all-MiniLM-L6-v2") -> None:
        try:
            from sentence_transformers import SentenceTransformer  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "EMBEDDING_BACKEND=sentence_transformers requires the optional "
                "'sentence-transformers' package (and, on most platforms, torch). "
                "Install it or set EMBEDDING_BACKEND=hashing."
            ) from exc
        self._model = SentenceTransformer(model_name)
        self.dimension = self._model.get_sentence_embedding_dimension()

    def embed(self, texts: list[str]) -> np.ndarray:
        vectors = self._model.encode(texts, normalize_embeddings=True, convert_to_numpy=True)
        return vectors.astype(np.float32)


def get_embedder(settings: Settings) -> EmbeddingProvider:
    if settings.embedding_backend == "sentence_transformers":
        return SentenceTransformerEmbedder()
    return HashingEmbedder()
