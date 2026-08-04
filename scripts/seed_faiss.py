"""Builds the FAISS-equivalent vector index from app/rag/seed_incidents.json
and persists it to disk so the app doesn't re-embed the corpus on every
startup. Run once after `generate_synthetic_data.py`, and again any time
`seed_incidents.json` changes.

    .venv/Scripts/python.exe scripts/seed_faiss.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings
from app.rag.embeddings import get_embedder
from app.rag.faiss_store import VectorIndex, load_seed_incidents


def main() -> None:
    settings = get_settings()
    records = load_seed_incidents(settings)
    index = VectorIndex(get_embedder(settings))
    index.build(records)
    index.save(settings.faiss_index_path)
    print(f"Indexed {index.size} records -> {settings.faiss_index_path}")


if __name__ == "__main__":
    main()
