"""Vector index over the synthetic incident/runbook corpus.

Named `faiss_store` for continuity with PLAN.md, but implemented as an
exact brute-force numpy search rather than a real FAISS index. At this
corpus size (~100-150 records) brute force is exact and takes single-
digit milliseconds -- there's no accuracy or meaningful latency to trade
away. It also sidesteps a real portability risk: `faiss-cpu` does not
reliably ship wheels for Windows-on-ARM64 (the exact class of machine
this project targets), so taking a hard dependency on it would risk
breaking installs on this project's own primary dev hardware. If the
corpus ever grows large enough that brute force stops being "instant",
swap the `search()` implementation for a real ANN library behind this
same interface -- nothing above this module needs to change.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app.config import Settings
from app.rag.embeddings import EmbeddingProvider, get_embedder

RAG_DIR = Path(__file__).resolve().parent


@dataclass
class SearchHit:
    record: dict
    similarity: float


class VectorIndex:
    def __init__(self, embedder: EmbeddingProvider) -> None:
        self._embedder = embedder
        self._records: list[dict] = []
        self._vectors: np.ndarray | None = None

    @property
    def size(self) -> int:
        return len(self._records)

    def build(self, records: list[dict]) -> None:
        self._records = records
        texts = [r["text"] for r in records]
        self._vectors = self._embedder.embed(texts) if texts else np.zeros((0, self._embedder.dimension), dtype=np.float32)

    def search(self, query: str, top_k: int = 3) -> list[SearchHit]:
        if self._vectors is None or self.size == 0:
            return []
        query_vec = self._embedder.embed([query])[0]
        scores = self._vectors @ query_vec  # cosine similarity: both sides are L2-normalized
        top_k = min(top_k, self.size)
        top_indices = np.argsort(-scores)[:top_k]
        return [SearchHit(record=self._records[i], similarity=float(scores[i])) for i in top_indices]

    def save(self, path: str) -> None:
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(out, vectors=self._vectors)
        out.with_suffix(".meta.json").write_text(json.dumps(self._records), encoding="utf-8")

    def load(self, path: str) -> bool:
        vec_path = Path(path)
        meta_path = vec_path.with_suffix(".meta.json")
        if not vec_path.exists() or not meta_path.exists():
            return False
        self._vectors = np.load(vec_path)["vectors"]
        self._records = json.loads(meta_path.read_text(encoding="utf-8"))
        return True


def load_seed_incidents(settings: Settings) -> list[dict]:
    return json.loads(Path(settings.seed_incidents_path).read_text(encoding="utf-8"))


def build_index(settings: Settings) -> VectorIndex:
    """Loads a persisted index if present, otherwise builds fresh from
    `seed_incidents_path` and persists it for next startup."""
    index = VectorIndex(get_embedder(settings))
    if index.load(settings.faiss_index_path):
        return index
    index.build(load_seed_incidents(settings))
    index.save(settings.faiss_index_path)
    return index
