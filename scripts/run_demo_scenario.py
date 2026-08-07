"""Runs the deterministic Bench B3 overheating story end-to-end through
the real agent pipeline and writes the result to `web/demo_data/*.json`
-- the static snapshots the dashboard's "demo mode" loads directly, with
no backend required (works from GitHub Pages).

    .venv/Scripts/python.exe scripts/run_demo_scenario.py
"""

import json
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import Settings
from app.orchestrator import Orchestrator
from app.services.demo_service import DemoService
from scripts.train_prediction_model import train as train_prediction_model

DEMO_DATA_DIR = ROOT / "web" / "demo_data"

_FILE_MAP = {
    "device_status": "device_status.json",
    "bench_health": "bench_health.json",
    "sensor_readings": "sensor_readings.json",
    "log_events": "log_events.json",
    "incidents": "incidents.json",
    "root_cause_reports": "root_cause_reports.json",
    "response_plans": "response_plans.json",
    "recovery": "recovery.json",
    "test_runs": "test_runs.json",
    "prediction_current": "prediction_current.json",
    "prediction_history": "prediction_history.json",
}

_PREDICTION_DEMO_START = datetime(2026, 8, 6, 16, 0, tzinfo=timezone.utc)
_PREDICTION_DEMO_SPAN = timedelta(minutes=12)


def _iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _space_prediction_timeline(result: dict) -> None:
    """Give the static graph a deterministic, readable 12-minute story.

    The real demo pipeline intentionally executes without sleeps. Its
    predictions therefore arrive milliseconds apart, which is correct for
    tests but unusable in a 5/15/60-minute static chart. Normalize only the
    exported prediction artifacts; the numerical values and event ordering
    still come from the real orchestrator/service path above.
    """
    history = result["prediction_history"]
    points = history["points"]
    if not points:
        return

    step = _PREDICTION_DEMO_SPAN / max(1, len(points) - 1)
    timestamp_by_prediction_id: dict[str, str] = {}
    timestamp_by_trigger_id: dict[str, str] = {}
    for index, point in enumerate(points):
        timestamp = _iso(_PREDICTION_DEMO_START + step * index)
        point["generated_at"] = timestamp
        timestamp_by_prediction_id[point["prediction_id"]] = timestamp
        if point.get("trigger_event_id"):
            timestamp_by_trigger_id[point["trigger_event_id"]] = timestamp

    outcome_at = _PREDICTION_DEMO_START + _PREDICTION_DEMO_SPAN + timedelta(minutes=1)
    for event in history["events"]:
        if event["event_id"] in timestamp_by_trigger_id:
            event["timestamp"] = timestamp_by_trigger_id[event["event_id"]]
        elif event["event_type"] == "test_started":
            event["timestamp"] = _iso(_PREDICTION_DEMO_START)
        else:
            event["timestamp"] = _iso(outcome_at)
    history["events"].sort(key=lambda event: event["timestamp"])

    run_started_at = _iso(_PREDICTION_DEMO_START)
    run_completed_at = _iso(outcome_at)
    duration_seconds = (outcome_at - _PREDICTION_DEMO_START).total_seconds()
    for test_run in result["test_runs"]:
        test_run["started_at"] = run_started_at
        test_run["completed_at"] = run_completed_at
        test_run["duration_seconds"] = duration_seconds

    current = result["prediction_current"]
    if current.get("test_run"):
        current["test_run"]["started_at"] = run_started_at
        current["test_run"]["completed_at"] = run_completed_at
        current["test_run"]["duration_seconds"] = duration_seconds
    if current.get("prediction"):
        prediction_id = current["prediction"]["prediction_id"]
        current["prediction"]["generated_at"] = timestamp_by_prediction_id[prediction_id]


def main() -> None:
    # Isolated, throwaway DB/index -- this script's job is to produce
    # static JSON, not to mutate the app's real runtime state.
    with tempfile.TemporaryDirectory() as tmp:
        # LearningFeedback may append to the configured seed corpus. Always
        # copy it before constructing Settings so generating demo snapshots
        # can never mutate the checked-in app/rag/seed_incidents.json.
        isolated_seed_path = Path(tmp) / "seed_incidents.json"
        shutil.copy(ROOT / "app" / "rag" / "seed_incidents.json", isolated_seed_path)
        prediction_model_path = Path(tmp) / "test_success_logistic.joblib"
        prediction_metadata_path = Path(tmp) / "test_success_logistic.metadata.json"
        train_prediction_model(
            ROOT / "app" / "models" / "test_success_training.json",
            prediction_model_path,
            prediction_metadata_path,
        )
        settings = Settings(
            db_path=str(Path(tmp) / "demo_scenario.db"),
            faiss_index_path=str(Path(tmp) / "demo_scenario_index.npz"),
            seed_incidents_path=str(isolated_seed_path),
            llm_backend="mock",
            prediction_model_path=str(prediction_model_path),
            prediction_metadata_path=str(prediction_metadata_path),
        )
        orchestrator = Orchestrator(settings)
        result = DemoService(orchestrator).run_bench_b3_overheating()
        _space_prediction_timeline(result)
        orchestrator.stop()
        orchestrator.store.close()  # release the sqlite handle before the tempdir is removed (Windows)

    DEMO_DATA_DIR.mkdir(parents=True, exist_ok=True)
    timeline = {"story": "Bench B3 overheating causes pipeline timeout", "steps": result["log"]}
    (DEMO_DATA_DIR / "demo_timeline.json").write_text(json.dumps(timeline, indent=2), encoding="utf-8")

    for key, filename in _FILE_MAP.items():
        (DEMO_DATA_DIR / filename).write_text(json.dumps(result[key], indent=2), encoding="utf-8")

    print("Demo scenario steps:")
    for step in result["log"]:
        print(f"  - {step}")
    print(f"\nWrote {len(_FILE_MAP) + 1} demo_data files to {DEMO_DATA_DIR}")


if __name__ == "__main__":
    main()
