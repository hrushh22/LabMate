"""Shared fixtures.

Every fixture that touches storage or the RAG corpus is rooted in
`tmp_path` -- no test may read or write `app/rag/seed_incidents.json`,
`app/rag/faiss_index.npz`, or `app/store/labmate.db` directly. That distinction
is exactly what `Settings.seed_incidents_path` / `faiss_index_path` /
`db_path` exist to make possible (see app/config.py) -- learn from the
mistake once made in this project's own history: an early manual smoke
test polluted the real seed_incidents.json before those fields were
made configurable.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.orchestrator import Orchestrator

REAL_RAG_DIR = Path(__file__).resolve().parent.parent / "app" / "rag"
ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def prediction_model_paths(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """Train once with the active scikit-learn version for isolated tests."""
    from scripts.train_prediction_model import train

    output_dir = tmp_path_factory.mktemp("prediction_model")
    model_path = output_dir / "test_success_logistic.joblib"
    metadata_path = output_dir / "test_success_logistic.metadata.json"
    train(
        ROOT / "app" / "models" / "test_success_training.json",
        model_path,
        metadata_path,
    )
    return model_path, metadata_path


@pytest.fixture
def isolated_seed_path(tmp_path: Path) -> Path:
    """A private copy of the real, checked-in synthetic corpus so
    retrieval-quality tests see realistic data without risking a write
    to the actual repo file."""
    dest = tmp_path / "seed_incidents.json"
    shutil.copy(REAL_RAG_DIR / "seed_incidents.json", dest)
    return dest


@pytest.fixture
def settings(
    tmp_path: Path,
    isolated_seed_path: Path,
    prediction_model_paths: tuple[Path, Path],
) -> Settings:
    model_path, metadata_path = prediction_model_paths
    return Settings(
        db_path=str(tmp_path / "labmate_test.db"),
        faiss_index_path=str(tmp_path / "faiss_index.npz"),
        seed_incidents_path=str(isolated_seed_path),
        llm_backend="mock",
        jira_mode="mock",
        slack_mode="mock",
        actuator_mode="simulated",
        sensor_source="simulated",
        log_source="simulated",
        prediction_model_path=str(model_path),
        prediction_metadata_path=str(metadata_path),
        prediction_training_data_path=str(ROOT / "app" / "models" / "test_success_training.json"),
    )


@pytest.fixture
def orchestrator(settings: Settings) -> Orchestrator:
    o = Orchestrator(settings)
    yield o
    o.store.close()


@pytest.fixture
def app(settings: Settings):
    from app.main import create_app

    application = create_app(settings)
    yield application
    application.state.orchestrator.store.close()


@pytest.fixture
def client(app) -> TestClient:
    return TestClient(app)


def raise_bench_b3_incident(client: TestClient) -> str:
    """Shared helper: drives the standard overheating+timeout scenario
    through the live API and returns the resulting incident_id."""
    client.post("/api/demo/inject/sensor", json={"bench_id": "B3", "temperature_c": 41.2, "humidity_pct": 38})
    client.post("/api/demo/inject/log", json={"bench_id": "B3", "event_type": "timeout"})
    response = client.post("/api/demo/run")
    incidents = response.json()["new_incidents"]
    assert incidents, "expected the scripted overheating scenario to raise an incident"
    return incidents[0]["incident_id"]
