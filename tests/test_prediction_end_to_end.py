"""Acceptance story for the live Bench B3 prediction board."""

from __future__ import annotations

import time
from datetime import datetime, timezone


def _probability(client, run_id="RUN-B3-STORY") -> float:
    response = client.get(
        "/api/benches/B3/prediction",
        params={"test_run_id": run_id},
    )
    assert response.status_code == 200, response.text
    prediction = response.json()["prediction"]
    assert prediction is not None
    return prediction["success_probability"]


def _inject_sensor(client, temperature: float, humidity: float = 40.0):
    response = client.post(
        "/api/demo/inject/sensor",
        json={"bench_id": "B3", "temperature_c": temperature, "humidity_pct": humidity},
    )
    assert response.status_code == 200, response.text


def test_bench_b3_prediction_falls_on_heat_and_failure_then_recovers_and_records_pass(client, app):
    client.post("/api/demo/reset")
    run_id = "RUN-B3-STORY"
    create = client.post(
        "/api/test-runs",
        json={
            "test_run_id": run_id,
            "pipeline_id": "4421",
            "bench_id": "B3",
            "test_type": "thermal-integration",
            "started_at": datetime.now(timezone.utc).isoformat(),
            "metadata": {"story": "Bench B3"},
        },
    )
    assert create.status_code == 201, create.text
    assert client.get("/api/benches/B3/prediction").json()["state"] == "collecting"

    _inject_sensor(client, 24.0)
    healthy = _probability(client, run_id)

    _inject_sensor(client, 35.0)
    rising = _probability(client, run_id)

    _inject_sensor(client, 41.2, 38.0)
    overheating = _probability(client, run_id)

    log_response = client.post(
        "/api/demo/inject/log",
        json={"bench_id": "B3", "pipeline_id": "4421", "event_type": "timeout"},
    )
    assert log_response.status_code == 200, log_response.text
    digital_failure = _probability(client, run_id)

    incident_result = client.post("/api/demo/run")
    assert incident_result.status_code == 200
    incidents = incident_result.json()["new_incidents"]
    assert incidents and incidents[0]["severity"] == "critical"
    incident_id = incidents[0]["incident_id"]
    with_incident = _probability(client, run_id)

    recovery = client.post(f"/api/incidents/{incident_id}/recovery/authorize")
    assert recovery.status_code == 200
    assert recovery.json()["status"] == "in_progress"
    recovery_started = _probability(client, run_id)

    for _ in recovery.json()["steps"]:
        recovery = client.post(f"/api/incidents/{incident_id}/recovery/step")
        assert recovery.status_code == 200
    assert recovery.json()["status"] == "succeeded"
    recovery_completed = _probability(client, run_id)

    # Successful recovery plus falling temperature should improve the
    # outlook even while the recent digital failure remains visible.
    _inject_sensor(client, 24.0, 40.0)
    cooled = _probability(client, run_id)

    assert healthy > rising > overheating > digital_failure
    assert with_incident < overheating
    # Recovery lifecycle status is not a direct model feature. Improvement
    # appears once recovery changes an included feature (the cooled sensor
    # reading and recomputed Bench Health).
    assert cooled > min(with_incident, recovery_started, recovery_completed)

    before_outcome = client.get(
        "/api/benches/B3/prediction", params={"test_run_id": run_id}
    ).json()["prediction"]
    complete = client.patch(f"/api/test-runs/{run_id}", json={"outcome": "passed"})
    assert complete.status_code == 200, complete.text
    assert complete.json()["status"] == "completed"
    assert complete.json()["outcome"] == "passed"

    final = client.get(
        "/api/benches/B3/prediction", params={"test_run_id": run_id}
    ).json()
    assert final["state"] == "completed"
    assert final["prediction"]["prediction_id"] == before_outcome["prediction_id"]
    assert final["prediction"]["model_status"] == "synthetic_only"

    history = client.get(
        "/api/benches/B3/prediction/history",
        params={"minutes": 15, "test_run_id": run_id},
    ).json()
    event_types = {event["event_type"] for event in history["events"]}
    assert {
        "test_started",
        "sensor_threshold",
        "pipeline_failure",
        "incident_opened",
        "recovery_started",
        "recovery_completed",
        "test_passed",
    } <= event_types
    assert [point["generated_at"] for point in history["points"]] == sorted(
        point["generated_at"] for point in history["points"]
    )

    # These three values answer different questions and remain independent.
    bench_health = next(
        health for health in client.get("/api/benches/health").json() if health["bench_id"] == "B3"
    )
    incident = client.get(f"/api/incidents/{incident_id}").json()
    root_cause = client.get(f"/api/incidents/{incident_id}/root-cause").json()
    assert final["prediction"]["success_probability"] * 100 != bench_health["health_score"]
    assert final["prediction"]["success_probability"] != incident["correlation_confidence"]
    assert final["prediction"]["success_probability"] != root_cause["confidence"]


def test_relevant_local_change_reaches_prediction_journal_within_latency_target(client, app):
    client.post(
        "/api/test-runs",
        json={
            "test_run_id": "RUN-LATENCY",
            "pipeline_id": "latency",
            "bench_id": "B3",
            "test_type": "latency-check",
        },
    )
    service = app.state.orchestrator.prediction_service
    existing = service.events_after()
    cursor = existing[-1]["event_id"] if existing else "0"

    started = time.perf_counter()
    _inject_sensor(client, 26.0)
    elapsed = time.perf_counter() - started
    delivered = service.events_after(cursor)

    assert elapsed <= 2.5
    assert delivered
    assert delivered[-1]["prediction"] is not None
    assert delivered[-1]["timeline_event"]["event_type"] == "sensor_reading"
