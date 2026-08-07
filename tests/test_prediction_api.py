"""HTTP contracts and SSE journal behavior for the prediction board."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import datetime, timezone


def _run_payload(run_id: str, bench_id: str = "B3", pipeline_id: str | None = None, test_type="integration"):
    return {
        "test_run_id": run_id,
        "pipeline_id": pipeline_id or f"pipe-{bench_id}",
        "bench_id": bench_id,
        "test_type": test_type,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "status": "running",
        "outcome": "unknown",
        "metadata": {"source": "api-test"},
    }


def _create_run(client, run_id="RUN-B3", bench_id="B3", pipeline_id=None, test_type="integration"):
    response = client.post(
        "/api/test-runs",
        json=_run_payload(run_id, bench_id=bench_id, pipeline_id=pipeline_id, test_type=test_type),
    )
    assert response.status_code == 201, response.text
    return response.json()


def _inject_reading(client, bench_id="B3", temperature=24.0, humidity=40.0):
    response = client.post(
        "/api/demo/inject/sensor",
        json={"bench_id": bench_id, "temperature_c": temperature, "humidity_pct": humidity},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_current_prediction_has_clear_no_active_and_collecting_responses(client):
    no_active = client.get("/api/benches/B3/prediction")

    assert no_active.status_code == 200
    assert no_active.json() == {
        "state": "no_active_test",
        "bench_id": "B3",
        "test_run": None,
        "prediction": None,
        "available_test_runs": [],
    }

    run = _create_run(client)
    collecting = client.get("/api/benches/B3/prediction").json()
    assert collecting["state"] == "collecting"
    assert collecting["test_run"] == run
    assert collecting["prediction"] is None


def test_create_duplicate_and_invalid_test_runs_return_structured_errors(client):
    payload = _run_payload("RUN-DUPLICATE")
    assert client.post("/api/test-runs", json=payload).status_code == 201
    duplicate = client.post("/api/test-runs", json=payload)
    assert duplicate.status_code == 409
    assert "already exists" in duplicate.json()["detail"]

    invalid = client.post(
        "/api/test-runs",
        json={**_run_payload("RUN-INVALID"), "status": "completed", "outcome": "unknown"},
    )
    assert invalid.status_code == 422


def test_live_prediction_response_contains_explainable_synthetic_only_estimate(client):
    run = _create_run(client, pipeline_id="4421")
    _inject_reading(client)

    response = client.get("/api/benches/B3/prediction")

    assert response.status_code == 200
    envelope = response.json()
    assert envelope["state"] == "live"
    assert envelope["bench_id"] == "B3"
    assert envelope["test_run"]["test_run_id"] == run["test_run_id"]
    prediction = envelope["prediction"]
    assert prediction["test_run_id"] == run["test_run_id"]
    assert prediction["pipeline_id"] == "4421"
    assert 0 <= prediction["success_probability"] <= 1
    assert prediction["model_status"] == "synthetic_only"
    assert prediction["model_name"] == "logistic-regression"
    assert prediction["feature_snapshot"]
    assert prediction["contributing_factors"]


def test_multiple_active_runs_are_selectable_without_cross_run_leakage(client):
    first = _create_run(client, run_id="RUN-FIRST", pipeline_id="pipe-first")
    second = _create_run(client, run_id="RUN-SECOND", pipeline_id="pipe-second")
    _inject_reading(client)

    default = client.get("/api/benches/B3/prediction").json()
    selected = client.get(
        "/api/benches/B3/prediction", params={"test_run_id": second["test_run_id"]}
    ).json()

    assert {run["test_run_id"] for run in default["available_test_runs"]} == {
        first["test_run_id"],
        second["test_run_id"],
    }
    assert selected["test_run"]["test_run_id"] == second["test_run_id"]
    assert selected["prediction"]["test_run_id"] == second["test_run_id"]
    assert selected["prediction"]["pipeline_id"] == "pipe-second"


def test_patch_records_pass_and_fail_outcomes_and_rejects_invalid_transition(client, app):
    passed = _create_run(client, run_id="RUN-PASSED", bench_id="B3")
    failed = _create_run(client, run_id="RUN-FAILED", bench_id="B1")
    _inject_reading(client, bench_id="B3")
    _inject_reading(client, bench_id="B1")

    pass_response = client.patch(f"/api/test-runs/{passed['test_run_id']}", json={"outcome": "passed"})
    fail_response = client.patch(f"/api/test-runs/{failed['test_run_id']}", json={"outcome": "failed"})

    assert pass_response.status_code == 200
    assert pass_response.json()["status"] == "completed"
    assert pass_response.json()["outcome"] == "passed"
    assert pass_response.json()["completed_at"] is not None
    assert pass_response.json()["duration_seconds"] >= 0
    assert fail_response.status_code == 200
    assert fail_response.json()["status"] == "completed"
    assert fail_response.json()["outcome"] == "failed"
    assert app.state.orchestrator.store.get_test_run("RUN-PASSED").outcome.value == "passed"
    assert app.state.orchestrator.store.get_test_run("RUN-FAILED").outcome.value == "failed"

    invalid = _create_run(client, run_id="RUN-BAD-TRANSITION", bench_id="B2")
    invalid_response = client.patch(
        f"/api/test-runs/{invalid['test_run_id']}",
        json={"status": "running", "outcome": "passed"},
    )
    assert invalid_response.status_code == 422
    assert client.patch("/api/test-runs/RUN-MISSING", json={"outcome": "failed"}).status_code == 404


def test_completed_response_retains_final_pre_outcome_prediction_and_actual_event(client):
    run = _create_run(client, run_id="RUN-COMPLETE", pipeline_id="4421")
    _inject_reading(client, temperature=31.0)
    before = client.get("/api/benches/B3/prediction").json()["prediction"]

    client.patch(f"/api/test-runs/{run['test_run_id']}", json={"outcome": "passed"})
    completed = client.get(
        "/api/benches/B3/prediction", params={"test_run_id": run["test_run_id"]}
    ).json()
    history = client.get(
        "/api/benches/B3/prediction/history",
        params={"minutes": 15, "test_run_id": run["test_run_id"]},
    ).json()

    assert completed["state"] == "completed"
    assert completed["test_run"]["outcome"] == "passed"
    assert completed["prediction"]["prediction_id"] == before["prediction_id"]
    assert any(event["event_type"] == "test_passed" for event in history["events"])

    # Without an explicit historical run selection, a completed run must not
    # masquerade as the bench's currently active test.
    default_current = client.get("/api/benches/B3/prediction").json()
    assert default_current["state"] == "no_active_test"
    assert default_current["test_run"] is None
    assert default_current["prediction"] is None
    default_history = client.get(
        "/api/benches/B3/prediction/history", params={"minutes": 15}
    ).json()
    assert default_history["points"][-1]["test_run_id"] == run["test_run_id"]


def test_history_is_chronological_window_validated_and_response_bounded(client, app):
    run = _create_run(client, run_id="RUN-HISTORY")
    service = app.state.orchestrator.prediction_service
    service.config = replace(service.config, history_max_points=3)
    for temperature in (24.0, 27.0, 30.0, 34.0, 39.0):
        _inject_reading(client, temperature=temperature)

    response = client.get(
        "/api/benches/B3/prediction/history",
        params={"minutes": 15, "test_run_id": run["test_run_id"]},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["bench_id"] == "B3"
    assert payload["minutes"] == 15
    # Runtime retention has already pruned this bench to the configured cap,
    # so the API does not need to truncate the stored result again.
    assert payload["truncated"] is False
    assert len(payload["points"]) == 3
    assert len(payload["events"]) == 3
    assert [point["generated_at"] for point in payload["points"]] == sorted(
        point["generated_at"] for point in payload["points"]
    )
    assert [event["timestamp"] for event in payload["events"]] == sorted(
        event["timestamp"] for event in payload["events"]
    )
    assert client.get("/api/benches/B3/prediction/history", params={"minutes": 10}).status_code == 422


def test_sse_journal_payloads_have_monotonic_ids_full_envelopes_and_timeline_context(client, app):
    _create_run(client, run_id="RUN-STREAM")
    _inject_reading(client, temperature=35.0)
    service = app.state.orchestrator.prediction_service

    events = service.stream_events_after()

    assert len(events) >= 2
    ids = [int(event["event_id"]) for event in events]
    assert ids == sorted(ids)
    assert len(ids) == len(set(ids))
    for event in events:
        assert event["type"] == "prediction"
        assert event["bench_id"] == "B3"
        assert event["state"] in {"collecting", "live", "stale", "completed", "no_active_test"}
        assert {"test_run", "prediction", "available_test_runs", "generated_at"} <= event.keys()
    sensor_update = next(
        event for event in events if event.get("timeline_event", {}).get("event_type") == "sensor_reading"
    )
    timeline_event = sensor_update["timeline_event"]
    assert timeline_event["label"] == "Sensor reading"
    assert timeline_event["timestamp"]
    assert timeline_event["event_id"] == sensor_update["prediction"]["trigger_event_id"]
    assert [int(item["event_id"]) for item in service.events_after(events[0]["event_id"])] == ids[1:]


def test_prediction_envelopes_and_stream_redact_secret_shaped_test_metadata(client, app):
    payload = _run_payload("RUN-SECRET")
    payload["metadata"] = {
        "suite": "safe integration suite",
        "api_token": "secret-value",
        "nested": {"password": "another-secret"},
    }
    created = client.post("/api/test-runs", json=payload)
    assert created.status_code == 201
    # The explicit lifecycle response may round-trip operator-supplied
    # metadata; live prediction distribution must never do so.
    assert created.json()["metadata"]["api_token"] == "secret-value"
    _inject_reading(client)

    current = client.get("/api/benches/B3/prediction")
    journal = app.state.orchestrator.prediction_service.events_after()
    distributed = current.text + json.dumps(journal)

    assert "safe integration suite" in distributed
    assert "secret-value" not in distributed
    assert "another-secret" not in distributed


def test_sse_endpoint_emits_retry_and_ordered_prediction_frame_without_buffering(client, app):
    _create_run(client, run_id="RUN-SSE-FRAME")
    _inject_reading(client)

    route = next(route for route in app.routes if getattr(route, "path", None) == "/api/predictions/stream")

    class FakeRequest:
        def __init__(self):
            self.app = app
            self.headers = {}
            self.client = None

        async def is_disconnected(self):
            return False

    response = route.endpoint(FakeRequest())

    async def first_frames():
        iterator = response.body_iterator
        retry = await iterator.__anext__()
        event = await iterator.__anext__()
        await iterator.aclose()
        return retry, event

    retry, frame = asyncio.run(first_frames())
    assert retry == "retry: 2000\n\n"
    lines = frame.strip().splitlines()
    assert lines[0].startswith("id: ")
    assert lines[1] == "event: prediction"
    assert lines[2].startswith("data: ")
    payload = json.loads(lines[2][len("data: ") :])
    assert payload["event_id"] == lines[0][len("id: ") :]
    assert payload["type"] == "prediction"
    assert response.media_type == "text/event-stream"
    assert response.headers["cache-control"] == "no-cache, no-transform"


def test_evaluation_api_reports_sample_sizes_without_calibration_claim(client):
    for bench_id, outcome in (("B1", "passed"), ("B3", "failed")):
        run = _create_run(client, run_id=f"RUN-EVAL-{bench_id}", bench_id=bench_id)
        _inject_reading(client, bench_id=bench_id)
        client.patch(f"/api/test-runs/{run['test_run_id']}", json={"outcome": outcome})

    evaluation = client.get("/api/predictions/evaluation")

    assert evaluation.status_code == 200
    payload = evaluation.json()
    assert payload["model_status"] == "synthetic_only"
    assert payload["total_labeled_runs"] == 2
    assert sum(group["sample_count"] for group in payload["bins"]) == 2
    assert all("observed_pass_rate" in group for group in payload["bins"])
    assert payload["calibration_claim"] is None
