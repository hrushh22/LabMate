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
