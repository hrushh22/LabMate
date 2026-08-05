"""Sensor boundary: simulated bench telemetry, or a real Arduino UNO Q.

Both backends speak the same `SensorSource.tick()` -> `list[SensorReading]`
interface. Agent 1 and the orchestrator only ever depend on that
interface, never on which backend is active (`config.sensor_source`).
"""

from __future__ import annotations

import abc
import logging
import random
from dataclasses import dataclass

from app.config import Settings
from app.contracts import SensorReading

logger = logging.getLogger("labmate.sensor")

DEFAULT_BENCH_IDS = ("B1", "B2", "B3")


class SensorSource(abc.ABC):
    @abc.abstractmethod
    def tick(self) -> list[SensorReading]:
        """Advance simulated time / poll hardware once; return new readings."""

    def inject_anomaly(
        self,
        bench_id: str,
        *,
        temperature_c: float | None = None,
        humidity_pct: float | None = None,
        motion: bool | None = None,
    ) -> SensorReading:
        """Force the next reading for `bench_id` to specific values.

        Simulated backend applies this immediately and returns it. Real
        backends cannot inject physical readings -- they raise.
        """
        raise NotImplementedError(f"{type(self).__name__} cannot inject synthetic readings")


@dataclass
class _BenchState:
    bench_id: str
    baseline_temp_c: float = 24.0
    baseline_humidity_pct: float = 40.0
    forced_temp_c: float | None = None
    forced_humidity_pct: float | None = None
    forced_motion: bool | None = None


class SimulatedSensorSource(SensorSource):
    """Timer-driven bench telemetry with injectable anomaly spikes.

    Each tick nudges every bench's temperature/humidity with small random
    noise around a healthy baseline. `inject_anomaly` overrides the next
    single tick's value for one bench -- used by the demo script and by
    `/api/demo/inject/sensor` to reproduce the deterministic Bench B3
    overheating story on demand.
    """

    def __init__(self, bench_ids: tuple[str, ...] = DEFAULT_BENCH_IDS, seed: int | None = 42) -> None:
        self._rng = random.Random(seed)
        self._benches: dict[str, _BenchState] = {b: _BenchState(bench_id=b) for b in bench_ids}

    def tick(self) -> list[SensorReading]:
        readings: list[SensorReading] = []
        for state in self._benches.values():
            if state.forced_temp_c is not None:
                temp = state.forced_temp_c
                state.forced_temp_c = None
            else:
                temp = state.baseline_temp_c + self._rng.uniform(-0.4, 0.4)

            if state.forced_humidity_pct is not None:
                humidity = state.forced_humidity_pct
                state.forced_humidity_pct = None
            else:
                humidity = state.baseline_humidity_pct + self._rng.uniform(-1.5, 1.5)

            if state.forced_motion is not None:
                motion = state.forced_motion
                state.forced_motion = None
            else:
                motion = self._rng.random() < 0.05

            readings.append(
                SensorReading(
                    bench_id=state.bench_id,
                    temperature_c=round(temp, 2),
                    humidity_pct=round(humidity, 2),
                    motion=motion,
                )
            )
        return readings

    def inject_anomaly(
        self,
        bench_id: str,
        *,
        temperature_c: float | None = None,
        humidity_pct: float | None = None,
        motion: bool | None = None,
    ) -> SensorReading:
        state = self._benches.setdefault(bench_id, _BenchState(bench_id=bench_id))
        if temperature_c is not None:
            state.forced_temp_c = temperature_c
        if humidity_pct is not None:
            state.forced_humidity_pct = humidity_pct
        if motion is not None:
            state.forced_motion = motion
        return self._reading_for(bench_id)

    def _reading_for(self, bench_id: str) -> SensorReading:
        state = self._benches[bench_id]
        return SensorReading(
            bench_id=bench_id,
            temperature_c=state.forced_temp_c if state.forced_temp_c is not None else state.baseline_temp_c,
            humidity_pct=state.forced_humidity_pct
            if state.forced_humidity_pct is not None
            else state.baseline_humidity_pct,
            motion=bool(state.forced_motion),
        )


class RealSensorSource(SensorSource):
    """Reads sensor_reading frames from the UNO Q firmware JSON protocol.

    The firmware emits newline-delimited JSON with a versioned envelope:
      {"v":1,"type":"sensor_reading","bench_id":"B3","temperature_c":24.6,...}

    Frames with null temperature/humidity (DHT failure) are stored with
    the last known good values so Agent 1 still gets a reading -- the
    degraded status is logged but doesn't drop the frame entirely.
    """

    def __init__(self, port: str, baud_rate: int) -> None:
        try:
            import serial  # type: ignore[import-untyped]
            _ = serial  # confirm import works
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError(
                "RealSensorSource requires pyserial ('pip install pyserial') and a "
                "connected Arduino UNO Q. Set SENSOR_SOURCE=simulated to run without hardware."
            ) from exc
        from app.sources.arduino_connection import get_connection
        self._conn = get_connection(port, baud_rate)
        self._pending: list[SensorReading] = []
        self._last_temp: float = 24.0
        self._last_humidity: float = 40.0
        self._conn.add_sensor_callback(self._on_frame)

    def _on_frame(self, frame: dict) -> None:
        """Called by ArduinoConnection for every sensor_reading frame."""
        bench_id = frame.get("bench_id", "B3")
        temp = frame.get("temperature_c")
        humidity = frame.get("humidity_pct")
        motion = bool(frame.get("motion", False))

        # DHT failure -> null values; keep last known good so Agent 1
        # still has a reading to evaluate.
        if temp is None or humidity is None:
            logger.warning("arduino DHT degraded bench=%s errors=%s",
                           bench_id, frame.get("errors", []))
            temp = self._last_temp
            humidity = self._last_humidity
        else:
            self._last_temp = float(temp)
            self._last_humidity = float(humidity)

        self._pending.append(SensorReading(
            bench_id=bench_id,
            temperature_c=round(float(temp), 2),
            humidity_pct=round(float(humidity), 2),
            motion=motion,
        ))

    def tick(self) -> list[SensorReading]:
        self._conn.drain()
        readings, self._pending = self._pending, []
        return readings

    def is_connected(self) -> bool:
        return self._conn.is_connected()


def get_sensor_source(settings: Settings) -> SensorSource:
    if settings.sensor_source == "real":
        return RealSensorSource(settings.arduino_serial_port, settings.arduino_baud_rate)
    return SimulatedSensorSource()
