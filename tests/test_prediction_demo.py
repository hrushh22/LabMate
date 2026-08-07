"""Static-hostable deterministic prediction story and generator safety."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
DEMO_DATA = ROOT / "web" / "demo_data"


def _load(filename: str):
    return json.loads((DEMO_DATA / filename).read_text(encoding="utf-8"))


def test_static_demo_contains_complete_b3_prediction_story():
    for filename in ("prediction_current.json", "prediction_history.json", "test_runs.json"):
        assert (DEMO_DATA / filename).is_file(), f"missing static demo artifact {filename}"

    current = _load("prediction_current.json")
    history = _load("prediction_history.json")
    runs = _load("test_runs.json")

    assert current["state"] == "completed"
    assert current["bench_id"] == "B3"
    assert current["prediction"]["model_status"] == "uncalibrated"
    assert current["prediction"]["model_name"] == "isolation-forest-numpy"
    assert len(runs) == 1
    assert runs[0]["status"] == "completed"
    assert runs[0]["outcome"] == "passed"
    assert runs[0]["test_run_id"] == current["test_run"]["test_run_id"]

    points = history["points"]
    events = history["events"]
    assert len(points) >= 6
    assert [point["generated_at"] for point in points] == sorted(point["generated_at"] for point in points)
    assert [event["timestamp"] for event in events] == sorted(event["timestamp"] for event in events)
    assert all(point["test_run_id"] == runs[0]["test_run_id"] for point in points)

    values = [point["success_probability"] for point in points]
    minimum = min(values)
    minimum_index = values.index(minimum)
    # The Isolation Forest scores sensor anomaly only, not pipeline/incident
    # signal -- the dip comes from the temperature spike itself, not from a
    # specific downstream event, so this only asserts the shape (a real dip
    # that recovers), not a fixed starting floor or an exact driving event.
    assert minimum < values[0]
    assert minimum_index > 0
    assert max(values[minimum_index + 1 :]) > minimum
    assert values[-1] > minimum

    event_types = {event["event_type"] for event in events}
    assert {"pipeline_failure", "recovery_started", "recovery_completed", "test_passed"} <= event_types

    recovery_completed_time = min(
        datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00"))
        for event in events
        if event["event_type"] == "recovery_completed"
    )
    after_recovery = [
        point
        for point in points
        if datetime.fromisoformat(point["generated_at"].replace("Z", "+00:00")) >= recovery_completed_time
    ]
    assert after_recovery
    assert min(point["success_probability"] for point in after_recovery) > minimum


def test_demo_generator_uses_an_isolated_seed_corpus(monkeypatch, tmp_path):
    """Guard the real corpus against writes while exercising the generator.

    This catches the historical bug where the demo used a temporary DB/index
    but LearningService still appended feedback to the checked-in seed file.
    """
    from scripts import run_demo_scenario

    real_seed = (ROOT / "app" / "rag" / "seed_incidents.json").resolve()
    before = real_seed.read_bytes()
    output_dir = tmp_path / "demo_data"
    monkeypatch.setattr(run_demo_scenario, "DEMO_DATA_DIR", output_dir)

    original_write_text = Path.write_text

    def guarded_write_text(path: Path, *args, **kwargs):
        assert path.resolve() != real_seed, "demo generator attempted to mutate the real seed corpus"
        return original_write_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", guarded_write_text)

    run_demo_scenario.main()

    assert real_seed.read_bytes() == before
    for filename in run_demo_scenario._FILE_MAP.values():
        assert (output_dir / filename).is_file()
    generated_current = json.loads((output_dir / "prediction_current.json").read_text(encoding="utf-8"))
    generated_history = json.loads((output_dir / "prediction_history.json").read_text(encoding="utf-8"))
    assert generated_current["state"] == "completed"
    assert generated_history["points"]
