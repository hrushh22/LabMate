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

import hashlib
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
        self._source_hash: str = ""

    @property
    def size(self) -> int:
        return len(self._records)

    def build(self, records: list[dict], source_hash: str = "") -> None:
        self._records = records
        self._source_hash = source_hash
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
        meta = {"records": self._records, "source_hash": self._source_hash}
        out.with_suffix(".meta.json").write_text(json.dumps(meta), encoding="utf-8")

    def load(self, path: str, expected_hash: str | None = None) -> bool:
        """Loads a persisted index. Returns False (triggering a rebuild)
        if the files are missing or the source hash doesn't match."""
        vec_path = Path(path)
        meta_path = vec_path.with_suffix(".meta.json")
        if not vec_path.exists() or not meta_path.exists():
            return False
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        # Bug #2 fix: reject a stale index whose source file has changed.
        stored_hash = meta.get("source_hash") if isinstance(meta, dict) else None
        if expected_hash is not None and stored_hash != expected_hash:
            return False
        self._vectors = np.load(vec_path)["vectors"]
        self._records = meta["records"] if isinstance(meta, dict) else meta
        self._source_hash = stored_hash or ""
        return True


def _hash_file(path: Path) -> str:
    """SHA-256 of the file contents -- used to detect a stale index."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_seed_incidents(settings: Settings) -> list[dict]:
    return json.loads(Path(settings.seed_incidents_path).read_text(encoding="utf-8"))


def build_index(settings: Settings) -> VectorIndex:
    """Loads a persisted index if present AND its source hash matches
    the current seed file; otherwise builds fresh and persists it."""
    index = VectorIndex(get_embedder(settings))
    seed_path = Path(settings.seed_incidents_path)
    current_hash = _hash_file(seed_path)
    if index.load(settings.faiss_index_path, expected_hash=current_hash):
        return index
    records = load_seed_incidents(settings)
    index.build(records, source_hash=current_hash)
    index.save(settings.faiss_index_path)
    return index
