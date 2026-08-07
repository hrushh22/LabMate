"""Training, artifact compatibility, and outcome-capture tests."""

from __future__ import annotations

import json
from pathlib import Path

import joblib
import pytest

from app.contracts import SensorReading, TestOutcome as RunOutcome, TestRun as RunContract, utcnow
from app.services.prediction_features import FEATURE_NAMES, FEATURE_SCHEMA_VERSION, ordered_feature_row
from app.services.prediction_model import PredictionModelError, load_prediction_model
from app.services.prediction_service import PredictionService
from app.store.incident_store import IncidentStore
from scripts.generate_prediction_training_data import build_records
from scripts.train_prediction_model import load_records, train


def test_ordered_schema_rejects_missing_extra_and_non_numeric_features():
    snapshot = build_records(100)[0]["feature_snapshot"]
    assert len(ordered_feature_row(snapshot)) == len(FEATURE_NAMES)
    with pytest.raises(ValueError, match="missing"):
        ordered_feature_row({key: value for key, value in snapshot.items() if key != FEATURE_NAMES[0]})
    with pytest.raises(ValueError, match="extra"):
        ordered_feature_row({**snapshot, "future_outcome": 1})
    with pytest.raises(ValueError, match="numeric"):
        ordered_feature_row({**snapshot, FEATURE_NAMES[0]: "hot"})


def test_training_rejects_invalid_labels_and_schema(tmp_path: Path):
    records = build_records(100)
    records[0]["outcome"] = "unknown"
    data_path = tmp_path / "invalid.json"
    data_path.write_text(json.dumps(records), encoding="utf-8")
    with pytest.raises(ValueError, match="invalid outcome"):
        load_records(data_path)

    records = build_records(100)
    records[0]["feature_schema_version"] = "future-v99"
    data_path.write_text(json.dumps(records), encoding="utf-8")
    with pytest.raises(ValueError, match="incompatible feature schema"):
        load_records(data_path)


def test_reloaded_artifact_is_deterministic_and_metadata_matches_schema(tmp_path: Path):
    data_path = tmp_path / "training.json"
    data_path.write_text(json.dumps(build_records(160)), encoding="utf-8")
    model_path = tmp_path / "model.joblib"
    metadata_path = tmp_path / "metadata.json"
    metadata = train(data_path, model_path, metadata_path)
    before = joblib.load(model_path)
    row = ordered_feature_row(build_records(100)[12]["feature_snapshot"])
    first = before.predict_proba([row])[0, 1]
    bundle = load_prediction_model(str(model_path), str(metadata_path))

    assert bundle.pipeline.predict_proba([row])[0, 1] == first
    assert metadata["feature_schema_version"] == FEATURE_SCHEMA_VERSION
    assert tuple(metadata["feature_names"]) == FEATURE_NAMES
    assert metadata["model_status"] == "synthetic_only"
    assert {"brier_score", "log_loss", "roc_auc", "average_precision", "reliability_bins"} <= set(
        metadata["validation_metrics"]
    )


def test_loader_rejects_incompatible_metadata(tmp_path: Path, prediction_model_paths):
    model_path, source_metadata = prediction_model_paths
    metadata = json.loads(source_metadata.read_text(encoding="utf-8"))
    metadata["feature_names"] = list(reversed(metadata["feature_names"]))
    bad_metadata = tmp_path / "metadata.json"
    bad_metadata.write_text(json.dumps(metadata), encoding="utf-8")

    with pytest.raises(PredictionModelError, match="feature order"):
        load_prediction_model(str(model_path), str(bad_metadata))


def test_missing_model_returns_unavailable_without_a_heuristic(settings, tmp_path: Path):
    unavailable_settings = settings.model_copy(
        update={
            "prediction_model_path": str(tmp_path / "missing.joblib"),
            "prediction_metadata_path": str(tmp_path / "missing.json"),
        }
    )
    store = IncidentStore(str(tmp_path / "unavailable.db"))
    try:
        service = PredictionService(store, unavailable_settings)
        service.create_test_run(
            RunContract(test_run_id="RUN-NO-MODEL", pipeline_id="pipe", bench_id="B3", test_type="integration")
        )
        store.save_sensor_reading(SensorReading(bench_id="B3", temperature_c=24, humidity_pct=40))
        service.refresh("B3")
        envelope = service.current_envelope("B3")
        assert envelope["state"] == "unavailable"
        assert envelope["prediction"] is None
        assert "artifact is missing" in envelope["error"]
    finally:
        store.close()


def test_completed_run_captures_final_pre_outcome_features(settings, tmp_path: Path):
    store = IncidentStore(str(tmp_path / "outcomes.db"))
    try:
        service = PredictionService(store, settings)
        run = RunContract(test_run_id="RUN-REAL", pipeline_id="pipe", bench_id="B3", test_type="integration")
        service.create_test_run(run)
        store.save_sensor_reading(
            SensorReading(bench_id="B3", temperature_c=27, humidity_pct=43, timestamp=utcnow())
        )
        final_prediction = service.refresh("B3")[0]
        service.update_test_run(run.test_run_id, outcome=RunOutcome.PASSED)

        outcomes = store.list_prediction_outcomes()
        assert len(outcomes) == 1
        assert outcomes[0].prediction_id == final_prediction.prediction_id
        assert outcomes[0].feature_snapshot == final_prediction.feature_snapshot
        assert outcomes[0].source == "real"
    finally:
        store.close()
