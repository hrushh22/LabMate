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
    Prediction,
    PredictionDirection,
    PredictionFactor,
    PredictionModelStatus,
    PredictionTimelineEvent,
    PredictionEventType,
    TestOutcome as RunOutcome,
    TestRun as RunContract,
    TestRunStatus as RunStatus,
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


def test_prediction_contracts_round_trip_with_structured_factors_and_events():
    run = RunContract(
        test_run_id="RUN-B3-001",
        pipeline_id="4421",
        bench_id="B3",
        test_type="thermal-soak",
        status=RunStatus.RUNNING,
        outcome=RunOutcome.UNKNOWN,
        metadata={"suite": "Bench B3 demo"},
    )
    factor = PredictionFactor(
        name="temperature",
        display_name="Bench temperature",
        observed_value=41.2,
        impact_percentage_points=-28.0,
        direction=PredictionDirection.NEGATIVE,
        reason="Temperature is above the configured warning threshold.",
    )
    event = PredictionTimelineEvent(
        event_id="PEVT-1",
        test_run_id=run.test_run_id,
        pipeline_id=run.pipeline_id,
        bench_id=run.bench_id,
        event_type=PredictionEventType.SENSOR_THRESHOLD,
        label="Temperature threshold crossed",
        detail="41.2 C",
    )
    prediction = Prediction(
        prediction_id="PRED-1",
        test_run_id=run.test_run_id,
        pipeline_id=run.pipeline_id,
        bench_id=run.bench_id,
        success_probability=0.54,
        confidence_lower=0.39,
        confidence_upper=0.69,
        model_confidence=0.64,
        model_status=PredictionModelStatus.UNCALIBRATED,
        contributing_factors=[factor],
        sample_count=0,
        input_data_age_seconds=0.4,
        model_version="baseline-v1",
        trigger_event_id=event.event_id,
    )

    for model in (run, factor, event, prediction):
        assert _round_trip(model) == model
    assert prediction.model_status == PredictionModelStatus.UNCALIBRATED
    assert prediction.test_run_id == event.test_run_id == run.test_run_id


def test_prediction_contract_rejects_out_of_range_probabilities_and_unknown_fields():
    import pytest
    from pydantic import ValidationError

    base = {
        "test_run_id": "RUN-1",
        "pipeline_id": "4421",
        "bench_id": "B3",
        "success_probability": 0.8,
        "confidence_lower": 0.6,
        "confidence_upper": 0.9,
        "model_confidence": 0.7,
    }
    with pytest.raises(ValidationError):
        Prediction(**{**base, "success_probability": 1.01})
    with pytest.raises(ValidationError):
        Prediction(**{**base, "model_confidence": -0.01})
    with pytest.raises(ValidationError):
        Prediction(**{**base, "success_probability": 0.8, "confidence_upper": 0.7})
    with pytest.raises(ValidationError):
        Prediction(**{**base, "secret_raw_log": "must not leak"})


def test_test_run_defaults_to_an_active_unknown_outcome():
    run = RunContract(pipeline_id="4421", bench_id="B3", test_type="integration")

    assert run.test_run_id.startswith("RUN-")
    assert run.status == RunStatus.RUNNING
    assert run.outcome == RunOutcome.UNKNOWN
    assert run.completed_at is None
    assert run.duration_seconds is None


def test_test_run_contract_enforces_structured_terminal_outcomes():
    from datetime import datetime, timezone

    import pytest
    from pydantic import ValidationError

    started_at = datetime(2026, 8, 6, 12, 0, tzinfo=timezone.utc)
    completed_at = datetime(2026, 8, 6, 12, 5, tzinfo=timezone.utc)
    with pytest.raises(ValidationError):
        RunContract(
            pipeline_id="4421",
            bench_id="B3",
            test_type="integration",
            started_at=started_at,
            status=RunStatus.COMPLETED,
            outcome=RunOutcome.UNKNOWN,
            completed_at=completed_at,
        )
    with pytest.raises(ValidationError):
        RunContract(
            pipeline_id="4421",
            bench_id="B3",
            test_type="integration",
            started_at=started_at,
            status=RunStatus.RUNNING,
            outcome=RunOutcome.PASSED,
        )

    passed = RunContract(
        pipeline_id="4421",
        bench_id="B3",
        test_type="integration",
        started_at=started_at,
        status=RunStatus.COMPLETED,
        outcome=RunOutcome.PASSED,
        completed_at=completed_at,
        duration_seconds=300,
    )
    assert passed.outcome == RunOutcome.PASSED
