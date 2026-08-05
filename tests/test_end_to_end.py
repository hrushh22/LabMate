"""Full E2E: the Bench B3 overheating scenario, driven entirely through
the HTTP API exactly as the dashboard would, from a cold reset to a
closed, learned-from incident. This is the acceptance bar PLAN.md sets
("pytest tests/ -q ... full E2E Bench B3 overheating scenario test")."""

from __future__ import annotations

from app.contracts import RecoveryPlanStatus
from app.services.demo_service import DemoService
from tests.conftest import raise_bench_b3_incident


def test_bench_b3_overheating_end_to_end(client):
    client.post("/api/demo/reset")

    incident_id = raise_bench_b3_incident(client)

    incident = client.get(f"/api/incidents/{incident_id}").json()
    assert incident["severity"] == "critical"
    assert incident["bench_id"] == "B3"

    root_cause = client.get(f"/api/incidents/{incident_id}/root-cause").json()
    assert "fan" in root_cause["root_cause"].lower()

    similar = client.get(f"/api/incidents/{incident_id}/similar").json()
    assert len(similar) > 0

    response_plan = client.get(f"/api/incidents/{incident_id}/response").json()
    action_types = {a["type"] for a in response_plan["actions"]}
    assert {"dashboard_alert", "jira_ticket", "slack_alert", "recovery_request"} <= action_types

    recovery = client.post(f"/api/incidents/{incident_id}/recovery/plan").json()
    assert recovery["status"] == "awaiting_authorization"

    recovery = client.post(f"/api/incidents/{incident_id}/recovery/authorize").json()
    assert recovery["status"] == "in_progress"

    for _ in range(len(recovery["steps"])):
        recovery = client.post(f"/api/incidents/{incident_id}/recovery/step").json()

    assert recovery["status"] == RecoveryPlanStatus.SUCCEEDED.value
    assert recovery["final_result"] == "recovered"

    feedback = client.post(
        f"/api/incidents/{incident_id}/feedback",
        json={
            "recommendation_correct": True,
            "final_resolution": "Cooling fan replaced; pipeline reran clean.",
            "should_store_in_rag": True,
        },
    ).json()
    assert feedback["recommendation_correct"] is True

    health = next(h for h in client.get("/api/benches/health").json() if h["bench_id"] == "B3")
    assert health["health_score"] < 100.0  # the incident history is reflected

    ack = client.post(f"/api/incidents/{incident_id}/ack").json()
    assert ack["acknowledged"] is True
    closed = client.post(f"/api/incidents/{incident_id}/close").json()
    assert closed["closed"] is True


def test_warning_only_incident_does_not_get_a_recovery_plan(client):
    client.post("/api/demo/reset")
    client.post("/api/demo/inject/sensor", json={"bench_id": "B1", "temperature_c": 41.0})
    result = client.post("/api/demo/run").json()
    incident_id = result["new_incidents"][0]["incident_id"]

    assert client.get(f"/api/incidents/{incident_id}/recovery").status_code == 404


def test_unknown_incident_returns_404(client):
    assert client.get("/api/incidents/INC-doesnotexist").status_code == 404
    assert client.get("/api/incidents/INC-doesnotexist/root-cause").status_code == 404


def test_demo_service_runs_the_full_scripted_story(orchestrator):
    result = DemoService(orchestrator).run_bench_b3_overheating()

    assert result["incidents"], "expected the deterministic story to raise an incident"
    assert result["recovery"][0]["status"] == RecoveryPlanStatus.SUCCEEDED.value
    assert result["feedback"][0]["recommendation_correct"] is True
    assert result["bench_health_final"]["bench_id"] == "B3"
    assert len(result["log"]) >= 10  # every narrated step from PLAN.md's story is present


# ---------------------------------------------------------------------------
# Regression tests for bug fixes
# ---------------------------------------------------------------------------


def test_bug4_severity_upgrade_breaks_through_cooldown(client):
    """Bug #4 regression: a WARNING followed immediately by a CRITICAL
    (physical+digital) must NOT be suppressed by the 60s cooldown."""
    client.post("/api/demo/reset")

    # Step 1: inject temperature spike only -> WARNING
    client.post("/api/demo/inject/sensor", json={"bench_id": "B3", "temperature_c": 41.0})
    result1 = client.post("/api/demo/run").json()
    assert result1["new_incidents"], "expected a WARNING incident from temperature spike"
    assert result1["new_incidents"][0]["severity"] == "warning"

    # Step 2: immediately inject a digital failure too (within cooldown window)
    # The CRITICAL upgrade must break through the cooldown.
    client.post("/api/demo/inject/sensor", json={"bench_id": "B3", "temperature_c": 41.0})
    client.post("/api/demo/inject/log", json={"bench_id": "B3", "event_type": "timeout"})
    result2 = client.post("/api/demo/run").json()
    assert result2["new_incidents"], "CRITICAL upgrade must break through the cooldown"
    assert result2["new_incidents"][0]["severity"] == "critical"


def test_bug4_same_severity_within_cooldown_is_suppressed(client):
    """Bug #4 regression: a second WARNING within the cooldown window must
    still be suppressed (cooldown still works for same/lower severity)."""
    client.post("/api/demo/reset")

    client.post("/api/demo/inject/sensor", json={"bench_id": "B3", "temperature_c": 41.0})
    result1 = client.post("/api/demo/run").json()
    assert result1["new_incidents"]

    # Second WARNING immediately after -- must be suppressed
    client.post("/api/demo/inject/sensor", json={"bench_id": "B3", "temperature_c": 41.0})
    result2 = client.post("/api/demo/run").json()
    assert result2["new_incidents"] == [], "duplicate WARNING within cooldown must be suppressed"


def test_bug5_sensor_source_failure_falls_back_to_simulated(settings):
    """Bug #5 regression: a broken sensor source must not crash Orchestrator.__init__;
    it must fall back to simulated and the server must start cleanly."""
    from app.orchestrator import Orchestrator
    from app.config import Settings

    bad_settings = Settings(
        db_path=settings.db_path,
        faiss_index_path=settings.faiss_index_path,
        seed_incidents_path=settings.seed_incidents_path,
        sensor_source="real",   # real source with no hardware -> should fail gracefully
        arduino_serial_port="COM_NONEXISTENT_PORT_XYZ",
        llm_backend="mock",
        jira_mode="mock",
        slack_mode="mock",
        actuator_mode="simulated",
    )
    # Must not raise -- falls back to simulated
    o = Orchestrator(bad_settings)
    from app.sources.sensor_source import SimulatedSensorSource
    assert isinstance(o.sensor_source, SimulatedSensorSource)
    o.stop()
    o.store.close()


def test_bug8_execute_response_is_idempotent(client):
    """Bug #8 regression: calling /response/execute twice must return the
    same plan and must NOT create a second Jira ticket."""
    client.post("/api/demo/reset")
    incident_id = raise_bench_b3_incident(client)

    plan1 = client.post(f"/api/incidents/{incident_id}/response/execute").json()
    plan2 = client.post(f"/api/incidents/{incident_id}/response/execute").json()

    # Same plan returned both times
    assert plan1["incident_id"] == plan2["incident_id"]
    # Exactly one Jira ticket action -- not two
    jira_actions = [a for a in plan2["actions"] if a["type"] == "jira_ticket"]
    assert len(jira_actions) == 1
    # The ticket ID must be identical (not a new one)
    assert plan1["actions"] == plan2["actions"]
