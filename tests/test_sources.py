"""Simulated sensor/log sources: injected anomalies are consumed
exactly once, and normal ticks stay within healthy bounds."""

from __future__ import annotations

from app.sources.log_source import SimulatedLogSource
from app.sources.sensor_source import SimulatedSensorSource


def test_injected_temperature_is_consumed_on_next_tick():
    source = SimulatedSensorSource(bench_ids=("B3",), seed=1)
    source.inject_anomaly("B3", temperature_c=90.0)

    readings = source.tick()
    b3 = next(r for r in readings if r.bench_id == "B3")
    assert b3.temperature_c == 90.0

    # The override does not persist -- the next tick is back to baseline-ish noise.
    readings_after = source.tick()
    b3_after = next(r for r in readings_after if r.bench_id == "B3")
    assert b3_after.temperature_c < 50.0


def test_every_bench_gets_a_reading_each_tick():
    source = SimulatedSensorSource(bench_ids=("B1", "B2", "B3"), seed=1)
    readings = source.tick()
    assert {r.bench_id for r in readings} == {"B1", "B2", "B3"}


def test_log_failure_injection_produces_the_requested_event_type():
    source = SimulatedLogSource(bench_ids=("B3",), seed=1)
    event = source.inject_failure("B3", event_type="crash")
    assert event.bench_id == "B3"
    assert event.event_type == "crash"
    assert "crash" in event.raw_log_line.lower() or "FATAL" in event.raw_log_line
