"""Deterministic, explainable baseline prediction behavior."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.contracts import (
    BenchHealth,
    DeviceStatus,
    IncidentEvent,
    LogEvent,
    PredictionDirection,
    PredictionEventType,
    PredictionModelStatus,
    RecoveryPlan,
    RecoveryPlanStatus,
    RiskLevel,
    RootCauseReport,
    SensorReading,
    Severity,
    TestOutcome as RunOutcome,
    TestRun as RunContract,
    TestRunStatus as RunStatus,
    utcnow,
)
from app.services.prediction_service import PredictionService
from app.store.incident_store import IncidentStore


@pytest.fixture
def prediction_service(settings):
    store = IncidentStore(settings.db_path)
    service = PredictionService(store, settings)
    yield service, store
    store.close()


def _start_run(service: PredictionService, bench_id: str, now, *, run_id: str | None = None, test_type="integration"):
    run = RunContract(
        test_run_id=run_id or f"RUN-{bench_id}",
        pipeline_id=f"pipe-{bench_id}",
        bench_id=bench_id,
        test_type=test_type,
        started_at=now - timedelta(minutes=5),
    )
    service.create_test_run(run)
    return run


def _reading(store: IncidentStore, bench_id: str, temperature: float, humidity: float, timestamp) -> None:
    store.save_sensor_reading(
        SensorReading(
            bench_id=bench_id,
            temperature_c=temperature,
            humidity_pct=humidity,
            timestamp=timestamp,
        )
    )


def _refresh(service: PredictionService, bench_id: str, now):
    predictions = service.refresh(
        bench_id,
        event_type=PredictionEventType.SENSOR_READING,
        label="Sensor reading",
        timestamp=now,
    )
    assert len(predictions) == 1
    return predictions[0]


def _factor_text(prediction) -> str:
    return " ".join(
        f"{factor.name} {factor.display_name} {factor.reason}" for factor in prediction.contributing_factors
    ).lower()


def test_missing_readings_produce_collecting_state_instead_of_a_fabricated_percentage(prediction_service):
    service, _ = prediction_service
    now = utcnow()
    _start_run(service, "B3", now)

    envelope = service.current_envelope("B3")

    assert envelope["state"] == "collecting"
    assert envelope["test_run"]["test_run_id"] == "RUN-B3"
    assert envelope["prediction"] is None


def test_healthy_stable_readings_predict_better_than_overheating(prediction_service):
    service, store = prediction_service
    now = utcnow()
    _start_run(service, "B1", now)
    _start_run(service, "B3", now)
    _reading(store, "B1", 24.0, 40.0, now)
    _reading(store, "B3", 41.2, 38.0, now)

    healthy = _refresh(service, "B1", now)
    hot = _refresh(service, "B3", now)

    assert healthy.success_probability > hot.success_probability
    assert hot.model_status == PredictionModelStatus.UNCALIBRATED
    assert "temperature" in _factor_text(hot)


def test_rising_temperature_reduces_estimate_before_threshold_crossing(prediction_service):
    service, store = prediction_service
    now = utcnow()
    _start_run(service, "B1", now)
    _start_run(service, "B3", now)
    # Both benches end at 37 C, below the default 38 C incident threshold;
    # only B3 has a steep upward slope.
    _reading(store, "B1", 37.0, 40.0, now - timedelta(minutes=2))
    _reading(store, "B1", 37.0, 40.0, now)
    _reading(store, "B3", 25.0, 40.0, now - timedelta(minutes=2))
    _reading(store, "B3", 37.0, 40.0, now)

    stable = _refresh(service, "B1", now)
    rising = _refresh(service, "B3", now)

    assert rising.success_probability < stable.success_probability
    assert any(
        factor.direction == PredictionDirection.NEGATIVE and "slope" in factor.name.lower()
        for factor in rising.contributing_factors
    )


def test_rising_humidity_reduces_estimate_before_threshold_crossing(prediction_service):
    service, store = prediction_service
    now = utcnow()
    _start_run(service, "B1", now)
    _start_run(service, "B3", now)
    # Both finish at 59%, below the default 60% warning threshold; only B3
    # is trending sharply upward.
    _reading(store, "B1", 24.0, 59.0, now - timedelta(minutes=2))
    _reading(store, "B1", 24.0, 59.0, now)
    _reading(store, "B3", 24.0, 40.0, now - timedelta(minutes=2))
    _reading(store, "B3", 24.0, 59.0, now)

    stable = _refresh(service, "B1", now)
    rising = _refresh(service, "B3", now)

    assert rising.success_probability < stable.success_probability
    humidity_trend = next(factor for factor in rising.contributing_factors if factor.name == "humidity_slope")
    assert humidity_trend.direction == PredictionDirection.NEGATIVE
    assert humidity_trend.impact_percentage_points < 0


def test_pipeline_failure_log_reduces_probability_and_explains_driver(prediction_service):
    service, store = prediction_service
    now = utcnow()
    run = _start_run(service, "B3", now)
    _reading(store, "B3", 24.0, 40.0, now)
    baseline = _refresh(service, "B3", now)
    store.save_log_event(
        LogEvent(
            bench_id="B3",
            pipeline_id=run.pipeline_id,
            event_type="timeout",
            raw_log_line="<untrusted timeout detail>",
            timestamp=now + timedelta(seconds=1),
        )
    )

    failed = service.refresh(
        "B3",
        event_type=PredictionEventType.PIPELINE_FAILURE,
        label="Pipeline timeout",
        timestamp=now + timedelta(seconds=1),
    )[0]

    assert failed.success_probability < baseline.success_probability
    assert any(
        factor.direction == PredictionDirection.NEGATIVE
        and ("pipeline" in factor.name.lower() or "failure" in factor.name.lower())
        for factor in failed.contributing_factors
    )


def test_pipeline_warning_reduces_less_than_a_failure(prediction_service):
    service, store = prediction_service
    now = utcnow()
    runs = {bench: _start_run(service, bench, now) for bench in ("B1", "B2", "B3")}
    for bench in runs:
        _reading(store, bench, 24.0, 40.0, now)
    store.save_log_event(
        LogEvent(
            bench_id="B2",
            pipeline_id=runs["B2"].pipeline_id,
            event_type="warning",
            raw_log_line="WARN: retrying a flaky test",
            timestamp=now,
        )
    )
    store.save_log_event(
        LogEvent(
            bench_id="B3",
            pipeline_id=runs["B3"].pipeline_id,
            event_type="timeout",
            raw_log_line="ERROR: pipeline timed out",
            timestamp=now,
        )
    )

    baseline = _refresh(service, "B1", now)
    warning = service.refresh(
        "B2", PredictionEventType.PIPELINE_WARNING, "Pipeline warning", timestamp=now
    )[0]
    failure = service.refresh(
        "B3", PredictionEventType.PIPELINE_FAILURE, "Pipeline failure", timestamp=now
    )[0]

    assert failure.success_probability < warning.success_probability < baseline.success_probability
    warning_factor = next(factor for factor in warning.contributing_factors if factor.name == "pipeline_warning")
    failure_factor = next(factor for factor in failure.contributing_factors if factor.name == "pipeline_failure")
    assert 0 > warning_factor.impact_percentage_points > failure_factor.impact_percentage_points


def test_successful_recovery_improves_the_estimate(prediction_service):
    service, store = prediction_service
    now = utcnow()
    _start_run(service, "B3", now)
    _reading(store, "B3", 41.2, 38.0, now)
    incident = IncidentEvent(
        incident_id="INC-RECOVERY",
        bench_id="B3",
        severity=Severity.CRITICAL,
        timestamp=now,
    )
    store.save_incident(incident)
    awaiting = RecoveryPlan(
        incident_id=incident.incident_id,
        status=RecoveryPlanStatus.AWAITING_AUTHORIZATION,
        created_at=now,
        updated_at=now,
    )
    store.save_recovery_plan(awaiting)
    before = service.refresh(
        "B3",
        event_type=PredictionEventType.INCIDENT_OPENED,
        label="Critical incident opened",
        timestamp=now,
    )[0]

    completed = awaiting.model_copy(
        update={
            "status": RecoveryPlanStatus.SUCCEEDED,
            "final_result": "recovered",
            "updated_at": now + timedelta(seconds=30),
        }
    )
    store.save_recovery_plan(completed)
    after = service.refresh(
        "B3",
        event_type=PredictionEventType.RECOVERY_COMPLETED,
        label="Recovery completed",
        timestamp=now + timedelta(seconds=30),
    )[0]

    assert after.success_probability > before.success_probability
    assert "recovery" in _factor_text(after)


def test_identical_inputs_are_numerically_deterministic(prediction_service):
    service, store = prediction_service
    now = utcnow()
    _start_run(service, "B3", now)
    _reading(store, "B3", 31.0, 52.0, now)

    first = _refresh(service, "B3", now)
    second = _refresh(service, "B3", now)

    assert second.success_probability == first.success_probability
    assert second.confidence_lower == first.confidence_lower
    assert second.confidence_upper == first.confidence_upper
    assert second.model_confidence == first.model_confidence
    assert [
        (factor.name, factor.impact_percentage_points, factor.direction) for factor in second.contributing_factors
    ] == [
        (factor.name, factor.impact_percentage_points, factor.direction) for factor in first.contributing_factors
    ]


def test_extreme_risk_inputs_are_clamped_to_valid_probability_and_confidence_bounds(prediction_service):
    service, store = prediction_service
    now = utcnow()
    run = _start_run(service, "B3", now)
    _reading(store, "B3", 200.0, 100.0, now)
    for index in range(20):
        store.save_log_event(
            LogEvent(
                bench_id="B3",
                pipeline_id=run.pipeline_id,
                event_type="failure",
                raw_log_line=f"failure {index}",
                timestamp=now - timedelta(seconds=index),
            )
        )
    store.save_incident(IncidentEvent(bench_id="B3", severity=Severity.CRITICAL, timestamp=now))

    result = _refresh(service, "B3", now)

    assert 0.0 <= result.confidence_lower <= result.success_probability <= result.confidence_upper <= 1.0
    assert 0.0 <= result.model_confidence <= 1.0


def test_driver_directions_match_impact_signs_and_account_for_the_estimate(prediction_service):
    service, store = prediction_service
    now = utcnow()
    _start_run(service, "B3", now)
    _reading(store, "B3", 41.2, 80.0, now)

    result = _refresh(service, "B3", now)

    assert result.contributing_factors
    for factor in result.contributing_factors:
        if factor.impact_percentage_points < 0:
            assert factor.direction == PredictionDirection.NEGATIVE
        elif factor.impact_percentage_points > 0:
            assert factor.direction == PredictionDirection.POSITIVE
        else:
            assert factor.direction == PredictionDirection.NEUTRAL
        assert factor.reason.strip()
    # Every displayed percentage-point impact, including the explicit
    # baseline factor, must reconcile to the displayed estimate after clamp.
    accounted = max(0.0, min(100.0, sum(f.impact_percentage_points for f in result.contributing_factors)))
    assert result.success_probability * 100 == pytest.approx(accounted, abs=0.011)


def test_stale_sensor_data_lowers_confidence_but_keeps_last_explainable_estimate(prediction_service):
    service, store = prediction_service
    now = utcnow()
    _start_run(service, "B1", now)
    _start_run(service, "B3", now)
    _reading(store, "B1", 24.0, 40.0, now)
    _reading(store, "B3", 24.0, 40.0, now - timedelta(seconds=30))

    fresh = _refresh(service, "B1", now)
    stale = _refresh(service, "B3", now)

    assert stale.model_confidence < fresh.model_confidence
    assert stale.input_data_age_seconds >= 30
    assert "stale" in _factor_text(stale) or "freshness" in _factor_text(stale)


def test_offline_sensor_device_lowers_input_confidence_without_changing_probability(prediction_service):
    service, store = prediction_service
    now = utcnow()
    _start_run(service, "B3", now)
    _reading(store, "B3", 24.0, 40.0, now)
    online = DeviceStatus(
        device_id="arduino-unoq",
        display_name="Arduino UNO Q",
        type="sensor_node",
        status="online",
        role="Streams bench telemetry",
        mode="real",
        last_seen=now,
    )
    store.save_device(online)
    connected = _refresh(service, "B3", now)

    store.save_device(online.model_copy(update={"status": "offline"}))
    disconnected = _refresh(service, "B3", now)

    assert disconnected.success_probability == connected.success_probability
    assert disconnected.model_confidence < connected.model_confidence
    device_factor = next(
        factor for factor in disconnected.contributing_factors if factor.name == "sensor_device_status"
    )
    assert device_factor.observed_value == "offline"
    assert device_factor.direction == PredictionDirection.NEUTRAL


def test_sample_count_includes_labeled_pass_and_fail_for_matching_test_type(prediction_service):
    service, store = prediction_service
    now = utcnow()
    for run_id, outcome, minutes in (("RUN-PASS", RunOutcome.PASSED, 30), ("RUN-FAIL", RunOutcome.FAILED, 20)):
        started = now - timedelta(minutes=minutes)
        store.save_test_run(
            RunContract(
                test_run_id=run_id,
                pipeline_id=run_id.lower(),
                bench_id="B3",
                test_type="integration",
                started_at=started,
                completed_at=started + timedelta(minutes=5),
                status=RunStatus.COMPLETED,
                outcome=outcome,
                duration_seconds=300,
            )
        )
    # Labeled run of another test type must not inflate this model's count.
    other_started = now - timedelta(minutes=10)
    store.save_test_run(
        RunContract(
            test_run_id="RUN-OTHER-TYPE",
            pipeline_id="other",
            bench_id="B3",
            test_type="firmware",
            started_at=other_started,
            completed_at=other_started + timedelta(minutes=1),
            status=RunStatus.COMPLETED,
            outcome=RunOutcome.PASSED,
            duration_seconds=60,
        )
    )
    _start_run(service, "B3", now, run_id="RUN-LIVE", test_type="integration")
    _reading(store, "B3", 24.0, 40.0, now)

    result = _refresh(service, "B3", now)

    assert result.sample_count == 2


def test_probability_is_separate_from_health_and_agent_confidence_values(prediction_service):
    service, store = prediction_service
    now = utcnow()
    for bench_id, correlation, root_confidence, health_score in (
        ("B1", 0.17, 0.23, 12.0),
        ("B3", 0.93, 0.97, 98.0),
    ):
        _start_run(service, bench_id, now)
        _reading(store, bench_id, 24.0, 40.0, now)
        incident = IncidentEvent(
            incident_id=f"INC-{bench_id}",
            bench_id=bench_id,
            severity=Severity.WARNING,
            timestamp=now,
            correlation_confidence=correlation,
        )
        store.save_incident(incident)
        store.save_root_cause_report(
            RootCauseReport(
                incident_id=incident.incident_id,
                root_cause="same categorical warning",
                confidence=root_confidence,
                recommended_fix="inspect",
            )
        )
        store.save_bench_health(
            BenchHealth(
                bench_id=bench_id,
                health_score=health_score,
                risk_level=RiskLevel.WATCH,
                updated_at=now,
            )
        )

    low_confidence_sources = _refresh(service, "B1", now)
    high_confidence_sources = _refresh(service, "B3", now)

    assert low_confidence_sources.success_probability == high_confidence_sources.success_probability
    assert low_confidence_sources.model_confidence == high_confidence_sources.model_confidence
