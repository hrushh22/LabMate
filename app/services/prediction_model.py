"""Load and validate the persisted scikit-learn prediction pipeline."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.services.prediction_features import FEATURE_NAMES, FEATURE_SCHEMA_VERSION


class PredictionModelError(RuntimeError):
    """Raised when a local model artifact is missing or incompatible."""


@dataclass(frozen=True)
class PredictionModelBundle:
    pipeline: Any
    metadata: dict[str, Any]


def load_prediction_model(model_path: str, metadata_path: str) -> PredictionModelBundle:
    model_file = Path(model_path)
    metadata_file = Path(metadata_path)
    if not model_file.is_file() or not metadata_file.is_file():
        raise PredictionModelError(
            "prediction artifact is missing; run scripts/train_prediction_model.py"
        )

    try:
        import joblib
        import sklearn
    except ImportError as exc:
        raise PredictionModelError("scikit-learn runtime is not installed") from exc

    try:
        metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PredictionModelError("prediction metadata is unreadable") from exc

    if metadata.get("feature_schema_version") != FEATURE_SCHEMA_VERSION:
        raise PredictionModelError("prediction feature schema version is incompatible")
    if tuple(metadata.get("feature_names", ())) != FEATURE_NAMES:
        raise PredictionModelError("prediction feature order is incompatible")
    if metadata.get("model_status") not in ("synthetic_only", "uncalibrated", "calibrated"):
        raise PredictionModelError("prediction model status is invalid")
    if metadata.get("scikit_learn_version") != sklearn.__version__:
        raise PredictionModelError(
            "prediction artifact scikit-learn version differs from the runtime; retrain it"
        )

    try:
        pipeline = joblib.load(model_file)
    except Exception as exc:
        raise PredictionModelError("prediction artifact could not be loaded") from exc
    if not callable(getattr(pipeline, "predict_proba", None)):
        raise PredictionModelError("prediction artifact does not implement predict_proba")
    named_steps = getattr(pipeline, "named_steps", {})
    scaler = named_steps.get("standardscaler")
    estimator = named_steps.get("logisticregression")
    if scaler is None or estimator is None:
        raise PredictionModelError("prediction artifact is not the expected scaler/logistic pipeline")
    if int(getattr(estimator, "n_features_in_", -1)) != len(FEATURE_NAMES):
        raise PredictionModelError("prediction artifact feature count is incompatible")
    return PredictionModelBundle(pipeline=pipeline, metadata=metadata)
