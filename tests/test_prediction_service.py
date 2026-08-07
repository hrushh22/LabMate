"""Deterministic, explainable Isolation Forest prediction behavior."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.contracts import (
    PredictionDirection,
    PredictionEventType,
    PredictionModelStatus,
    SensorReading,
    TestRun as RunContract,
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


def _reading(store: IncidentStore, bench_id: str, temperature: float, humidity: float, timestamp, motion=False) -> None:
    store.save_sensor_reading(
        SensorReading(
            bench_id=bench_id,
            temperature_c=temperature,
            humidity_pct=humidity,
            timestamp=timestamp,
            motion=motion,
        )
    )


def _seed_baseline(store: IncidentStore, bench_id: str, now, count: int = 20, temperature=24.0, humidity=40.0) -> None:
    """A stable population of readings, well before any run's started_at,
    so the forest has something meaningful to isolate against -- a
    single-point baseline trivially isolates any value at all, healthy or
    not (every point is alone, so every point scores maximally anomalous)."""
    anchor = now - timedelta(minutes=60)
    for i in range(count):
        _reading(store, bench_id, temperature + (i % 3) * 0.2, humidity + (i % 2), anchor + timedelta(minutes=i))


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


def test_a_single_reading_with_no_baseline_is_a_valid_but_low_confidence_estimate(prediction_service):
    service, store = prediction_service
    now = utcnow()
    _start_run(service, "B3", now)
    _reading(store, "B3", 24.0, 40.0, now)

    result = _refresh(service, "B3", now)

    assert 0.0 <= result.success_probability <= 1.0
    assert result.data_quality_status == "limited"
    assert result.sample_count == 1
    assert {factor.name for factor in result.contributing_factors} == {
        "temperature_c",
        "humidity_pct",
        "motion_flag",
    }


def test_an_outlier_reading_scores_worse_than_the_established_baseline(prediction_service):
    service, store = prediction_service
    now = utcnow()
    _seed_baseline(store, "B3", now)
    _start_run(service, "B3", now)
    _reading(store, "B3", 24.0, 40.0, now)
    baseline = _refresh(service, "B3", now)

    _reading(store, "B3", 55.0, 90.0, now + timedelta(seconds=1))
    outlier = _refresh(service, "B3", now + timedelta(seconds=1))

    assert outlier.success_probability < baseline.success_probability
    temperature = next(f for f in outlier.contributing_factors if f.name == "temperature_c")
    humidity = next(f for f in outlier.contributing_factors if f.name == "humidity_pct")
    assert temperature.direction == PredictionDirection.NEGATIVE
    assert humidity.direction == PredictionDirection.NEGATIVE
    assert temperature.impact_percentage_points < 0
    assert humidity.impact_percentage_points < 0


def test_healthy_stable_readings_predict_better_than_overheating(prediction_service):
    service, store = prediction_service
    now = utcnow()
    _seed_baseline(store, "B1", now)
    _seed_baseline(store, "B3", now)
    _start_run(service, "B1", now)
    _start_run(service, "B3", now)
    _reading(store, "B1", 24.0, 40.0, now + timedelta(seconds=1))
    _reading(store, "B3", 55.0, 38.0, now + timedelta(seconds=1))

    healthy = _refresh(service, "B1", now + timedelta(seconds=1))
    hot = _refresh(service, "B3", now + timedelta(seconds=1))

    assert healthy.success_probability > hot.success_probability
    assert hot.model_status == PredictionModelStatus.UNCALIBRATED
    assert hot.model_name == "isolation-forest-numpy"
    assert hot.model_version == "iforest-v1"
    assert "temperature" in _factor_text(hot)


def test_motion_flag_participates_as_an_anomaly_input(prediction_service):
    service, store = prediction_service
    now = utcnow()
    _seed_baseline(store, "B3", now)  # baseline has motion=False throughout
    _start_run(service, "B3", now)
    _reading(store, "B3", 24.0, 40.0, now + timedelta(seconds=1), motion=True)

    result = _refresh(service, "B3", now + timedelta(seconds=1))

    motion = next(f for f in result.contributing_factors if f.name == "motion_flag")
    assert motion.observed_value is True


def test_identical_bench_history_is_numerically_deterministic(prediction_service):
    service, store = prediction_service
    now = utcnow()
    _seed_baseline(store, "B3", now)
    _start_run(service, "B3", now)
    _reading(store, "B3", 31.0, 52.0, now + timedelta(seconds=1))

    first = _refresh(service, "B3", now + timedelta(seconds=1))
    second = service.refresh("B3")[0]

    assert second.success_probability == first.success_probability
    assert first.confidence_lower is None and second.confidence_lower is None
    assert first.confidence_upper is None and second.confidence_upper is None
    assert first.model_confidence is None and second.model_confidence is None
    assert [
        (factor.name, factor.impact_percentage_points, factor.direction) for factor in second.contributing_factors
    ] == [
        (factor.name, factor.impact_percentage_points, factor.direction) for factor in first.contributing_factors
    ]


def test_extreme_readings_are_clamped_to_valid_probability_and_confidence_bounds(prediction_service):
    service, store = prediction_service
    now = utcnow()
    _seed_baseline(store, "B3", now)
    _start_run(service, "B3", now)
    _reading(store, "B3", 200.0, 100.0, now + timedelta(seconds=1))

    result = _refresh(service, "B3", now + timedelta(seconds=1))

    assert 0.0 <= result.success_probability <= 1.0
    assert result.confidence_lower is None
    assert result.confidence_upper is None
    assert result.model_confidence is None


def test_driver_directions_match_impact_signs_and_cover_only_the_anomaly_inputs(prediction_service):
    service, store = prediction_service
    now = utcnow()
    _seed_baseline(store, "B3", now)
    _start_run(service, "B3", now)
    _reading(store, "B3", 41.2, 80.0, now + timedelta(seconds=1))

    result = _refresh(service, "B3", now + timedelta(seconds=1))

    assert result.contributing_factors
    for factor in result.contributing_factors:
        if factor.impact_percentage_points < 0:
            assert factor.direction == PredictionDirection.NEGATIVE
        elif factor.impact_percentage_points > 0:
            assert factor.direction == PredictionDirection.POSITIVE
        else:
            assert factor.direction == PredictionDirection.NEUTRAL
        assert factor.reason.strip()
    assert {factor.name for factor in result.contributing_factors} == {
        "temperature_c",
        "humidity_pct",
        "motion_flag",
    }


def test_stale_sensor_data_is_flagged_but_keeps_the_last_explainable_estimate(prediction_service):
    service, store = prediction_service
    now = utcnow()
    _seed_baseline(store, "B3", now)
    _start_run(service, "B3", now)
    _reading(store, "B3", 24.0, 40.0, now - timedelta(seconds=30))

    stale = _refresh(service, "B3", now)

    assert stale.data_quality_status == "stale"
    assert stale.input_data_age_seconds >= 30
    assert 0.0 <= stale.success_probability <= 1.0


def test_sample_count_reports_the_bench_rolling_baseline_size(prediction_service):
    service, store = prediction_service
    now = utcnow()
    _seed_baseline(store, "B3", now, count=17)
    _start_run(service, "B3", now)
    _reading(store, "B3", 24.0, 40.0, now + timedelta(seconds=1))

    result = _refresh(service, "B3", now + timedelta(seconds=1))

    assert result.sample_count == 18


def test_bench_wide_history_feeds_the_baseline_not_just_this_run(prediction_service):
    """Regression test: the forest trains on the WHOLE bench's rolling
    sensor history (across runs/time), not only readings captured since
    this particular test run started -- otherwise every new test run
    would restart from a meaningless single-point baseline."""
    service, store = prediction_service
    now = utcnow()
    _seed_baseline(store, "B3", now, count=25)  # all before the run starts
    _start_run(service, "B3", now)
    _reading(store, "B3", 24.0, 40.0, now + timedelta(seconds=1))

    result = _refresh(service, "B3", now + timedelta(seconds=1))

    assert result.sample_count == 26


def test_low_baseline_is_flagged_as_limited_even_with_fresh_good_readings(prediction_service):
    service, store = prediction_service
    now = utcnow()
    _seed_baseline(store, "B3", now, count=5)
    _start_run(service, "B3", now)
    _reading(store, "B3", 24.0, 40.0, now - timedelta(seconds=1))
    _reading(store, "B3", 24.0, 40.0, now)

    result = _refresh(service, "B3", now)

    assert result.data_quality_status == "limited"
    assert result.sample_count == 7


def test_trend_projects_minutes_to_threshold_when_rising(prediction_service):
    service, store = prediction_service
    now = utcnow()
    anchor = now - timedelta(minutes=10)
    for i in range(6):
        _reading(store, "B3", 24.0 + i * 2.5, 40.0, anchor + timedelta(minutes=i))

    trend = service._trend_snapshot("B3")

    assert trend is not None
    assert trend["temperature_rate_c_per_minute"] > 0
    assert trend["threshold_kind"] == "temperature"
    assert trend["minutes_to_threshold"] is not None
    assert "rising" in trend["message"].lower()


def test_trend_reports_stable_when_flat(prediction_service):
    service, store = prediction_service
    now = utcnow()
    anchor = now - timedelta(minutes=10)
    for i in range(6):
        _reading(store, "B3", 24.0, 40.0, anchor + timedelta(minutes=i))

    trend = service._trend_snapshot("B3")

    assert trend is not None
    assert trend["minutes_to_threshold"] is None
    assert trend["message"] == "Stable or falling"


def test_trend_is_none_with_too_few_readings(prediction_service):
    service, store = prediction_service
    now = utcnow()
    _reading(store, "B3", 24.0, 40.0, now)

    assert service._trend_snapshot("B3") is None


def test_evaluation_bins_never_report_a_calibration_claim(prediction_service):
    service, store = prediction_service
    now = utcnow()
    _seed_baseline(store, "B3", now)
    _start_run(service, "B3", now)
    _reading(store, "B3", 24.0, 40.0, now + timedelta(seconds=1))
    _refresh(service, "B3", now + timedelta(seconds=1))

    evaluation = service.evaluation_bins()

    assert evaluation["model_status"] == "uncalibrated"
    assert evaluation["calibration_claim"] is None
    assert evaluation["model_version"] == "iforest-v1"
