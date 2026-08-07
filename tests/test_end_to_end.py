"""Full E2E: the Bench B3 overheating scenario, driven entirely through
the HTTP API exactly as the dashboard would, from a cold reset to a
closed, learned-from incident. This is the acceptance bar PLAN.md sets
("pytest tests/ -q ... full E2E Bench B3 overheating scenario test")."""

from __future__ import annotations

from app.contracts import IncidentEvent, RecoveryPlanStatus, Severity
from app.services.demo_service import DemoService
from tests.conftest import raise_bench_b3_incident


def test_bench_b3_overheating_end_to_end(client):
    client.post("/api/demo/reset")

    incident_id = raise_bench_b3_incident(client)

    incident = client.get(f"/api/incidents/{incident_id}").json()
    assert incident["severity"] == "critical"
    assert incident["bench_id"] == "B3"

    # The automatic pipeline no longer calls the LLM -- root cause starts as
    # a free, rule-based placeholder until a human asks about it via chat.
    # RAG similarity search is still free (no LLM), so it runs immediately.
    root_cause = client.get(f"/api/incidents/{incident_id}/root-cause").json()
    assert root_cause["generated_by"] == "pending"
    assert len(root_cause["similar_incidents"]) > 0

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

    # The real, grounded investigation only ever happens on demand, via chat.
    chat = client.post(
        f"/api/incidents/{incident_id}/chat", json={"question": "What is the root cause of this incident?"}
    ).json()
    assert "fan" in chat["grounded_answer"].lower()
    assert len(chat["citations"]) > 0
    assert chat["generated_by"] == "mock"
    assert chat["capability_answer"]

    history = client.get(f"/api/incidents/{incident_id}/chat").json()
    assert len(history) == 1
    assert history[0]["turn_id"] == chat["turn_id"]


def test_automatic_pipeline_never_calls_the_llm(orchestrator, monkeypatch):
    """Regression test for the whole point of this change: Agent 2's real
    LLM+RAG investigation must never run automatically from a plain tick()
    -- only `ChatService.ask` (a human-triggered question) may call it.
    Plain RAG similarity search (no LLM) is allowed and expected to run
    automatically -- it costs nothing and needs no LLM call."""

    def _fail_if_called(*args, **kwargs):
        raise AssertionError("agent2.investigate must not be called automatically by run_pipeline")

    monkeypatch.setattr(orchestrator.agent2, "investigate", _fail_if_called)

    orchestrator.inject_sensor_anomaly("B3", temperature_c=41.2, humidity_pct=38)
    orchestrator.inject_log_failure("B3", event_type="timeout")
    incidents = orchestrator.tick()

    assert incidents, "expected the scripted overheating scenario to raise an incident"
    report = orchestrator.store.get_root_cause_report(incidents[0].incident_id)
    assert report.generated_by == "pending"
    assert len(report.similar_incidents) > 0


def test_recovery_clears_led_and_closes_incident(orchestrator):
    """When a bench's reading goes back within threshold, the shared
    actuator must reset to green/off and the incident must auto-close --
    otherwise the LED and dashboard stay stuck on a stale alert forever."""
    orchestrator.inject_sensor_anomaly("B3", temperature_c=24.0, humidity_pct=65.0)
    incidents = orchestrator.tick()
    assert incidents, "expected a WARNING incident from the humidity spike"
    incident_id = incidents[0].incident_id
    assert orchestrator.actuator_client._primary.led_color == "yellow"
    assert orchestrator.store.is_incident_closed(incident_id) is False

    orchestrator.inject_sensor_anomaly("B3", temperature_c=24.0, humidity_pct=40.0)
    recovered = orchestrator.tick()

    assert recovered == [], "a healthy reading is not itself a new incident"
    assert orchestrator.actuator_client._primary.led_color == "green"
    assert orchestrator.actuator_client._primary.buzzer_on is False
    assert orchestrator.store.is_incident_closed(incident_id) is True


def test_recovery_closes_all_accumulated_incidents_for_a_bench(orchestrator):
    """Regression test: a bench can accumulate more than one open incident
    before going healthy again (e.g. a WARNING followed by an unrelated
    digital FAILURE). The original `_active_incidents` mapping only ever
    tracked one incident_id per bench, so a second incident silently
    overwrote/orphaned the first -- it never got closed and stayed
    "current" on the dashboard forever, even once the bench was healthy.
    Recovery must close ALL of them, not just the most recently tracked one."""
    o = orchestrator
    incident_a = IncidentEvent(bench_id="B3", severity=Severity.WARNING)
    incident_b = IncidentEvent(bench_id="B3", severity=Severity.FAILURE)
    o.store.save_incident(incident_a)
    o.store.save_incident(incident_b)
    o._active_incidents["B3"] = {incident_a.incident_id, incident_b.incident_id}

    o._maybe_clear_recovery("B3")

    assert o.store.is_incident_closed(incident_a.incident_id) is True
    assert o.store.is_incident_closed(incident_b.incident_id) is True
    assert "B3" not in o._active_incidents
    assert o.actuator_client._primary.led_color == "green"
    assert o.actuator_client._primary.buzzer_on is False


def test_open_incident_survives_a_restart_and_still_auto_clears(settings):
    """Regression test: `_active_incidents` is in-memory, so a plain empty
    dict at startup would silently orphan any incident that was still
    open at the moment of a server restart -- invisible to this process's
    tracking, but genuinely still open in the database, permanently
    blocking the shared-LED all-clear and the health score for that
    bench forever. Orchestrator must rebuild this state from the store
    on construction, not assume a fresh empty slate."""
    from app.orchestrator import Orchestrator
    from app.store.incident_store import IncidentStore

    pre_existing_store = IncidentStore(settings.db_path)
    incident = IncidentEvent(bench_id="B3", severity=Severity.FAILURE)
    pre_existing_store.save_incident(incident)
    pre_existing_store.close()

    o = Orchestrator(settings)  # simulates a fresh server process starting up
    try:
        assert incident.incident_id in o._active_incidents.get("B3", set())

        o._maybe_clear_recovery("B3")

        assert o.store.is_incident_closed(incident.incident_id) is True
        assert o.actuator_client._primary.led_color == "green"
    finally:
        o.stop()
        o.store.close()
    assert o.actuator_client._primary.buzzer_on is False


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


def test_bug4_severity_downgrade_also_breaks_through_cooldown(client):
    """Regression test: cooling down from CRITICAL through WARNING back to
    healthy must pass through a real WARNING incident (and LED yellow),
    not sit stuck on CRITICAL/red until it's fully healthy and jump
    straight to green. The cooldown must only suppress a truly UNCHANGED
    severity, not every same-OR-LOWER one -- a downgrade is real
    information too."""
    client.post("/api/demo/reset")

    # Step 1: humidity above the critical threshold alone -> CRITICAL
    client.post("/api/demo/inject/sensor", json={"bench_id": "B3", "temperature_c": 24.0, "humidity_pct": 80.0})
    result1 = client.post("/api/demo/run").json()
    assert result1["new_incidents"]
    assert result1["new_incidents"][0]["severity"] == "critical"

    # Step 2: cooling into the warning band, still within the 60s cooldown
    # -- a real severity CHANGE (down), must NOT be suppressed.
    client.post("/api/demo/inject/sensor", json={"bench_id": "B3", "temperature_c": 24.0, "humidity_pct": 65.0})
    result2 = client.post("/api/demo/run").json()
    assert result2["new_incidents"], "a severity downgrade must break through the cooldown, not be silently eaten"
    assert result2["new_incidents"][0]["severity"] == "warning"


def test_severity_downgrade_closes_the_superseded_physical_incident(client):
    """Regression test: cooling from CRITICAL to WARNING must close the
    old CRITICAL incident (superseded by the new one), not leave it open
    forever -- otherwise Bench Health stays floored at CRITICAL even
    after the LED/Current Incident have already moved on to WARNING."""
    client.post("/api/demo/reset")

    client.post("/api/demo/inject/sensor", json={"bench_id": "B3", "temperature_c": 24.0, "humidity_pct": 80.0})
    result1 = client.post("/api/demo/run").json()
    critical_id = result1["new_incidents"][0]["incident_id"]

    client.post("/api/demo/inject/sensor", json={"bench_id": "B3", "temperature_c": 24.0, "humidity_pct": 65.0})
    result2 = client.post("/api/demo/run").json()
    warning_id = result2["new_incidents"][0]["incident_id"]

    old_incident = client.get(f"/api/incidents/{critical_id}").json()
    assert old_incident["closed"] is True
    new_incident = client.get(f"/api/incidents/{warning_id}").json()
    assert new_incident["closed"] is False

    health = next(h for h in client.get("/api/benches/health").json() if h["bench_id"] == "B3")
    assert health["risk_level"] == "watch"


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
