"""Contract validation: every model round-trips through JSON, and the
core PRD contracts accept the exact shapes documented in PLAN.md."""

from __future__ import annotations

from app.contracts import (
    BenchHealth,
    ChatTurn,
    DeviceStatus,
    IncidentEvent,
    IncidentExplanation,
    LearningFeedback,
    LogEvent,
    RecoveryPlan,
    RecoveryStep,
    ResponseAction,
    ResponsePlan,
    RiskLevel,
    RootCauseReport,
    SensorReading,
    Severity,
    SimilarIncident,
)


def _round_trip(model):
    cls = type(model)
    return cls.model_validate_json(model.model_dump_json())


def test_sensor_reading_defaults_bench_id_and_timestamp():
    reading = SensorReading(bench_id="B3", temperature_c=41.2, humidity_pct=38, motion=False)
    assert reading.bench_id == "B3"
    assert reading.timestamp is not None
    assert _round_trip(reading) == reading


def test_log_event_matches_prd_example_shape():
    event = LogEvent(
        bench_id="B3",
        pipeline_id="4421",
        event_type="timeout",
        raw_log_line="ERROR: pipeline #4421 timed out after 300s",
    )
    assert _round_trip(event) == event


def test_incident_event_generates_unique_ids():
    a = IncidentEvent(bench_id="B3", severity=Severity.CRITICAL)
    b = IncidentEvent(bench_id="B3", severity=Severity.CRITICAL)
    assert a.incident_id != b.incident_id
    assert a.incident_id.startswith("INC-")


def test_root_cause_report_with_similar_incidents_round_trips():
    report = RootCauseReport(
        incident_id="INC-1",
        root_cause="Cooling fan degradation",
        confidence=0.81,
        similar_incidents=[
            SimilarIncident(source="ticket", ref_id="LAB-001", title="t", resolution="r", similarity=0.9)
        ],
        recommended_fix="Replace fan",
    )
    assert _round_trip(report) == report


def test_response_plan_with_actions_round_trips():
    plan = ResponsePlan(
        incident_id="INC-1",
        actions=[ResponseAction(type="jira_ticket", status="drafted", detail={"ticket_id": "LAB-231"})],
        timeline=["10:15:04 detected"],
    )
    assert _round_trip(plan) == plan


def test_new_contracts_round_trip():
    device = DeviceStatus(device_id="d1", display_name="Board", type="sensor_node", status="online", role="r", mode="real")
    health = BenchHealth(bench_id="B1", health_score=90, risk_level=RiskLevel.HEALTHY)
    explanation = IncidentExplanation(incident_id="INC-1", summary="s")
    step = RecoveryStep(step=1, action="pause_pipeline", label="Pause")
    recovery = RecoveryPlan(incident_id="INC-1", steps=[step])
    feedback = LearningFeedback(incident_id="INC-1", recommendation_correct=True, final_resolution="fixed")
    chat_turn = ChatTurn(
        incident_id="INC-1",
        question="Why is this happening?",
        grounded_answer="Ticket LAB-001 shows a cooling fan degradation.",
        capability_answer="Likely the same fan issue; also check airflow.",
        citations=[SimilarIncident(source="ticket", ref_id="LAB-001", title="t", resolution="r", similarity=0.9)],
        generated_by="mock",
    )

    for model in (device, health, explanation, recovery, feedback, chat_turn):
        assert _round_trip(model) == model


def test_extra_fields_are_rejected():
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        SensorReading(bench_id="B1", temperature_c=1, humidity_pct=1, unexpected_field=True)
