"""Agent 1 must support all four documented outcomes (PLAN.md):
physical+digital, physical-only, digital-only, and no incident."""

from __future__ import annotations

from app.agents.agent1_detect import Agent1Detector
from app.config import Settings
from app.contracts import LogEvent, Severity, SensorReading


def make_detector() -> Agent1Detector:
    return Agent1Detector(Settings(llm_backend="mock"))


def test_physical_and_digital_incident_is_critical():
    detector = make_detector()
    reading = SensorReading(bench_id="B3", temperature_c=41.2, humidity_pct=38, motion=False)
    log = LogEvent(bench_id="B3", pipeline_id="4421", event_type="timeout", raw_log_line="x")

    result = detector.detect(reading, [log])

    assert result is not None
    incident, explanation = result
    assert incident.severity == Severity.CRITICAL
    assert incident.bench_id == "B3"
    assert "physical" in incident.signals and "digital" in incident.signals
    assert incident.correlation_confidence > 0.5
    assert explanation.physical_reason is not None
    assert explanation.digital_reason is not None
    assert explanation.bench_match is True


def test_physical_only_is_a_warning():
    detector = make_detector()
    reading = SensorReading(bench_id="B3", temperature_c=41.2, humidity_pct=38, motion=False)

    result = detector.detect(reading, recent_logs=[])

    assert result is not None
    incident, explanation = result
    assert incident.severity == Severity.WARNING
    assert "physical" in incident.signals
    assert "digital" not in incident.signals
    assert explanation.digital_reason is None


def test_digital_only_is_a_failure():
    detector = make_detector()
    reading = SensorReading(bench_id="B3", temperature_c=24.0, humidity_pct=40, motion=False)
    log = LogEvent(bench_id="B3", pipeline_id="4421", event_type="timeout", raw_log_line="x")

    result = detector.detect(reading, [log])

    assert result is not None
    incident, explanation = result
    assert incident.severity == Severity.FAILURE
    assert "digital" in incident.signals
    assert "physical" not in incident.signals
    assert explanation.physical_reason is None


def test_humidity_between_warning_and_critical_thresholds_is_a_warning():
    """60-75% humidity (default thresholds): warning/yellow, not critical."""
    detector = make_detector()
    reading = SensorReading(bench_id="B3", temperature_c=24.0, humidity_pct=65.0, motion=False)

    result = detector.detect(reading, recent_logs=[])

    assert result is not None
    incident, explanation = result
    assert incident.severity == Severity.WARNING
    assert incident.correlation_confidence == 0.0


def test_humidity_above_critical_threshold_alone_is_critical():
    """Above 75% humidity (default): critical/red on its own -- no digital
    failure needed to reach critical, unlike the correlated path."""
    detector = make_detector()
    reading = SensorReading(bench_id="B3", temperature_c=24.0, humidity_pct=80.0, motion=False)

    result = detector.detect(reading, recent_logs=[])

    assert result is not None
    incident, explanation = result
    assert incident.severity == Severity.CRITICAL
    assert "digital" not in incident.signals
    # Not a correlated critical -- no digital signal exists to correlate with.
    assert incident.correlation_confidence == 0.0
    assert explanation.bench_match is False


def test_no_anomaly_returns_none():
    detector = make_detector()
    reading = SensorReading(bench_id="B3", temperature_c=24.0, humidity_pct=40, motion=False)

    assert detector.detect(reading, recent_logs=[]) is None


def test_logs_from_a_different_bench_are_ignored():
    detector = make_detector()
    reading = SensorReading(bench_id="B3", temperature_c=41.2, humidity_pct=38, motion=False)
    log = LogEvent(bench_id="B1", pipeline_id="1", event_type="timeout", raw_log_line="x")

    result = detector.detect(reading, [log])

    assert result is not None
    incident, _ = result
    assert incident.severity == Severity.WARNING  # only the physical anomaly counts


# ---------------------------------------------------------------------------
# Regression tests for bug #3
# ---------------------------------------------------------------------------


def test_bug3_digital_only_has_zero_correlation_confidence():
    """Bug #3 regression: a pure digital failure (normal temperature) must
    report correlation_confidence=0.0 and bench_match=False -- not a
    fabricated 0.8 implying physical+digital correlation that never happened."""
    detector = make_detector()
    reading = SensorReading(bench_id="B3", temperature_c=24.0, humidity_pct=40, motion=False)
    log = LogEvent(bench_id="B3", pipeline_id="4421", event_type="timeout", raw_log_line="x")

    result = detector.detect(reading, [log])

    assert result is not None
    incident, explanation = result
    assert incident.severity == Severity.FAILURE
    assert incident.correlation_confidence == 0.0
    assert explanation.bench_match is False
    assert explanation.correlation_confidence == 0.0
    assert explanation.confidence_factors == {}


def test_bug3_physical_only_has_zero_correlation_confidence():
    """Bug #3 regression: a physical-only warning must also report 0.0/False."""
    detector = make_detector()
    reading = SensorReading(bench_id="B3", temperature_c=41.2, humidity_pct=38, motion=False)

    result = detector.detect(reading, recent_logs=[])

    assert result is not None
    incident, explanation = result
    assert incident.severity == Severity.WARNING
    assert incident.correlation_confidence == 0.0
    assert explanation.bench_match is False


def test_bug3_critical_path_has_nonzero_confidence_and_bench_match():
    """Bug #3 regression: only the physical+digital (CRITICAL) path should
    have bench_match=True and a nonzero correlation_confidence."""
    detector = make_detector()
    reading = SensorReading(bench_id="B3", temperature_c=41.2, humidity_pct=38, motion=False)
    log = LogEvent(bench_id="B3", pipeline_id="4421", event_type="timeout", raw_log_line="x")

    result = detector.detect(reading, [log])

    assert result is not None
    incident, explanation = result
    assert incident.severity == Severity.CRITICAL
    assert incident.correlation_confidence > 0.0
    assert explanation.bench_match is True
    assert explanation.correlation_confidence > 0.0
