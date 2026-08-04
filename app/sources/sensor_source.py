"""Sensor boundary: simulated bench telemetry, or a real Arduino UNO Q.

Both backends speak the same `SensorSource.tick()` -> `list[SensorReading]`
interface. Agent 1 and the orchestrator only ever depend on that
interface, never on which backend is active (`config.sensor_source`).
"""

from __future__ import annotations

import abc
import random
from dataclasses import dataclass, field

from app.config import Settings
from app.contracts import SensorReading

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
    """Reads `SensorReading` JSON lines streamed by the UNO Q sketch.

    See `arduino/labmate_sensor_node/labmate_sensor_node.ino` -- it prints
    one JSON object per line over serial matching this contract exactly.
    """

    def __init__(self, port: str, baud_rate: int) -> None:
        try:
            import serial  # type: ignore[import-untyped]
        except ImportError as exc:  # pragma: no cover - exercised only with real hardware
            raise RuntimeError(
                "RealSensorSource requires pyserial ('pip install pyserial') and a "
                "connected Arduino UNO Q. Set SENSOR_SOURCE=simulated to run without hardware."
            ) from exc
        self._serial = serial.Serial(port, baud_rate, timeout=1)

    def tick(self) -> list[SensorReading]:
        import json

        readings: list[SensorReading] = []
        while self._serial.in_waiting:
            line = self._serial.readline().decode("utf-8", errors="ignore").strip()
            if not line:
                continue
            try:
                readings.append(SensorReading.model_validate(json.loads(line)))
            except (ValueError, TypeError):
                continue  # malformed line from the board -- skip, don't crash the loop
        return readings


def get_sensor_source(settings: Settings) -> SensorSource:
    if settings.sensor_source == "real":
        return RealSensorSource(settings.arduino_serial_port, settings.arduino_baud_rate)
    return SimulatedSensorSource()
