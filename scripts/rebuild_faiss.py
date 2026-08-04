"""Rebuilds the vector index after `learning_service.py` has appended a
new resolved incident to `seed_incidents.json`. Identical to
`seed_faiss.py` except it always rebuilds from source instead of
trusting a previously persisted index -- call this, not `seed_faiss.py`,
whenever the underlying corpus has changed.

    .venv/Scripts/python.exe scripts/rebuild_faiss.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings
from app.rag.embeddings import get_embedder
from app.rag.faiss_store import VectorIndex, load_seed_incidents


def main() -> None:
    settings = get_settings()
    index_path = Path(settings.faiss_index_path)
    meta_path = index_path.with_suffix(".meta.json")
    for p in (index_path, meta_path):
        if p.exists():
            p.unlink()

    records = load_seed_incidents(settings)
    index = VectorIndex(get_embedder(settings))
    index.build(records)
    index.save(settings.faiss_index_path)
    print(f"Rebuilt index with {index.size} records -> {settings.faiss_index_path}")


if __name__ == "__main__":
    main()
