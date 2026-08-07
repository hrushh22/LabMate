"""Train and validate LabMate's local logistic-regression predictor."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import sklearn
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    log_loss,
    roc_auc_score,
)
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.services.prediction_features import (
    FEATURE_NAMES,
    FEATURE_SCHEMA_VERSION,
    ordered_feature_row,
)


DEFAULT_DATA = ROOT / "app" / "models" / "test_success_training.json"
DEFAULT_MODEL = ROOT / "app" / "models" / "test_success_logistic.joblib"
DEFAULT_METADATA = ROOT / "app" / "models" / "test_success_logistic.metadata.json"
MODEL_NAME = "logistic-regression"
MODEL_VERSION = "logistic-regression-v1"


def load_records(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list) or len(payload) < 20:
        raise ValueError("training data must contain at least 20 outcome records")

    seen_runs: set[str] = set()
    records: list[dict[str, Any]] = []
    for index, raw in enumerate(payload):
        if not isinstance(raw, dict):
            raise ValueError(f"record {index} must be an object")
        run_id = str(raw.get("test_run_id", "")).strip()
        if not run_id or run_id in seen_runs:
            raise ValueError(f"record {index} has a missing or duplicate test_run_id")
        seen_runs.add(run_id)
        if raw.get("outcome") not in ("passed", "failed"):
            raise ValueError(f"record {run_id} has invalid outcome")
        if raw.get("feature_schema_version") != FEATURE_SCHEMA_VERSION:
            raise ValueError(f"record {run_id} has incompatible feature schema")
        if raw.get("source") not in ("synthetic", "real"):
            raise ValueError(f"record {run_id} has invalid source")
        snapshot = raw.get("feature_snapshot")
        if not isinstance(snapshot, dict):
            raise ValueError(f"record {run_id} is missing feature_snapshot")
        ordered_feature_row(snapshot)
        try:
            completed_at = datetime.fromisoformat(str(raw["completed_at"]).replace("Z", "+00:00"))
        except (KeyError, ValueError) as exc:
            raise ValueError(f"record {run_id} has invalid completed_at") from exc
        normalized = dict(raw)
        normalized["_completed_at"] = completed_at.astimezone(timezone.utc)
        records.append(normalized)
    return sorted(records, key=lambda item: (item["_completed_at"], item["test_run_id"]))


def reliability_bins(probabilities: np.ndarray, labels: np.ndarray) -> list[dict[str, Any]]:
    bins: list[dict[str, Any]] = []
    for lower in np.arange(0.0, 1.0, 0.2):
        upper = min(1.0, lower + 0.2)
        mask = (probabilities >= lower) & (probabilities <= upper if upper == 1.0 else probabilities < upper)
        if not np.any(mask):
            continue
        bins.append(
            {
                "range_lower": round(float(lower), 1),
                "range_upper": round(float(upper), 1),
                "sample_count": int(mask.sum()),
                "mean_estimate": round(float(probabilities[mask].mean()), 6),
                "observed_pass_rate": round(float(labels[mask].mean()), 6),
            }
        )
    return bins


def train(
    data_path: Path,
    model_path: Path,
    metadata_path: Path,
) -> dict[str, Any]:
    records = load_records(data_path)
    split_index = int(len(records) * 0.8)
    if split_index <= 0 or split_index >= len(records):
        raise ValueError("time split produced an empty training or validation set")
    training = records[:split_index]
    validation = records[split_index:]

    x_train = np.asarray([ordered_feature_row(record["feature_snapshot"]) for record in training])
    y_train = np.asarray([record["outcome"] == "passed" for record in training], dtype=int)
    x_validation = np.asarray([ordered_feature_row(record["feature_snapshot"]) for record in validation])
    y_validation = np.asarray([record["outcome"] == "passed" for record in validation], dtype=int)
    if len(np.unique(y_train)) != 2 or len(np.unique(y_validation)) != 2:
        raise ValueError("training and validation splits must each contain passed and failed outcomes")

    pipeline = make_pipeline(
        StandardScaler(),
        LogisticRegression(random_state=4421, max_iter=1_000, solver="lbfgs"),
    )
    pipeline.fit(x_train, y_train)
    probabilities = pipeline.predict_proba(x_validation)[:, 1]
    metrics = {
        "brier_score": round(float(brier_score_loss(y_validation, probabilities)), 6),
        "log_loss": round(float(log_loss(y_validation, probabilities, labels=[0, 1])), 6),
        "roc_auc": round(float(roc_auc_score(y_validation, probabilities)), 6),
        "average_precision": round(float(average_precision_score(y_validation, probabilities)), 6),
        "reliability_bins": reliability_bins(probabilities, y_validation),
    }

    sources = sorted({str(record["source"]) for record in records})
    model_status = "synthetic_only" if sources == ["synthetic"] else "uncalibrated"
    metadata = {
        "model_name": MODEL_NAME,
        "model_version": MODEL_VERSION,
        # Stable dataset timestamp keeps identical training runs reproducible.
        "trained_at": max(record["_completed_at"] for record in records).isoformat(),
        "training_source": sources,
        "training_sample_count": len(records),
        "pass_count": sum(record["outcome"] == "passed" for record in records),
        "fail_count": sum(record["outcome"] == "failed" for record in records),
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "feature_names": list(FEATURE_NAMES),
        "validation_strategy": "newest_20_percent_by_completed_at",
        "validation_sample_count": len(validation),
        "validation_metrics": metrics,
        "scikit_learn_version": sklearn.__version__,
        "model_status": model_status,
    }

    model_path.parent.mkdir(parents=True, exist_ok=True)
    metadata_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(pipeline, model_path, compress=3)
    metadata_path.write_text(json.dumps(metadata, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    parser.add_argument("--metadata", type=Path, default=DEFAULT_METADATA)
    args = parser.parse_args()
    metadata = train(args.data, args.model, args.metadata)
    print(f"Trained {metadata['model_version']} on {metadata['training_sample_count']} runs")
    print(f"Status: {metadata['model_status']}; validation: {metadata['validation_strategy']}")
    print(json.dumps(metadata["validation_metrics"], indent=2))
    print(f"Model: {args.model}")
    print(f"Metadata: {args.metadata}")


if __name__ == "__main__":
    main()
