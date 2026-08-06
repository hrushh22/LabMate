"""Digital boundary: simulated CI/CD log tail, or a real log file tail.

Mirrors `sensor_source.py`'s swap pattern exactly.
"""

from __future__ import annotations

import abc
import itertools
import random
import time

from app.config import Settings
from app.contracts import LogEvent

_NORMAL_LINES = (
    "INFO: pipeline #{pid} completed successfully in {secs}s",
    "INFO: test suite green, {n} cases passed",
    "DEBUG: heartbeat ok",
)

_FAILURE_TEMPLATES: dict[str, str] = {
    "timeout": "ERROR: pipeline #{pid} timed out after 300s",
    "error": "ERROR: pipeline #{pid} raised unhandled exception",
    "crash": "FATAL: test agent for pipeline #{pid} crashed (signal 11)",
    "failure": "ERROR: pipeline #{pid} failed: assertion mismatch",
    "build_failure": "ERROR: build #{pid} failed: dependency resolution error",
}


class LogSource(abc.ABC):
    @abc.abstractmethod
    def tick(self) -> list[LogEvent]:
        """Advance simulated time / poll the log tail once; return new lines."""

    def inject_failure(self, bench_id: str, event_type: str = "timeout") -> LogEvent:
        raise NotImplementedError(f"{type(self).__name__} cannot inject synthetic log lines")


class SimulatedLogSource(LogSource):
    """Emits mostly-healthy log lines, with occasional/injectable failures."""

    # Expected organic failures per second of wall-clock time -- matches
    # the original design (2% chance per 2.0s tick = 0.01/s), deliberately
    # time-based rather than per-tick, so it doesn't silently get noisier
    # just because the orchestrator's background poll interval was tuned
    # tighter for LED latency.
    _ORGANIC_FAILURE_RATE_PER_SECOND = 0.01

    def __init__(self, bench_ids: tuple[str, ...] = ("B1", "B2", "B3"), seed: int | None = 42) -> None:
        self._bench_ids = bench_ids
        self._rng = random.Random(seed)
        self._pipeline_ids = itertools.count(4400)
        self._pending_failures: list[tuple[str, str]] = []
        self._last_organic_check = time.monotonic()

    def tick(self) -> list[LogEvent]:
        events: list[LogEvent] = []

        while self._pending_failures:
            bench_id, event_type = self._pending_failures.pop(0)
            events.append(self._failure_event(bench_id, event_type))

        # Small background chance of an organic (non-injected) failure so a
        # long-running "live" demo has occasional real activity too.
        now = time.monotonic()
        elapsed = now - self._last_organic_check
        self._last_organic_check = now
        if self._rng.random() < elapsed * self._ORGANIC_FAILURE_RATE_PER_SECOND:
            bench_id = self._rng.choice(self._bench_ids)
            event_type = self._rng.choice(list(_FAILURE_TEMPLATES))
            events.append(self._failure_event(bench_id, event_type))

        return events

    def inject_failure(self, bench_id: str, event_type: str = "timeout") -> LogEvent:
        event = self._failure_event(bench_id, event_type)
        return event

    def _failure_event(self, bench_id: str, event_type: str) -> LogEvent:
        pid = str(next(self._pipeline_ids))
        template = _FAILURE_TEMPLATES.get(event_type, _FAILURE_TEMPLATES["failure"])
        return LogEvent(
            bench_id=bench_id,
            pipeline_id=pid,
            event_type=event_type,
            raw_log_line=template.format(pid=pid),
        )


class RealLogSource(LogSource):
    """Tails a real CI/CD log file, parsing lines heuristically for failures."""

    def __init__(self, log_path: str, bench_id_hint: str = "B1") -> None:
        self._path = log_path
        self._bench_id_hint = bench_id_hint
        self._offset = 0

    def tick(self) -> list[LogEvent]:
        import os

        if not os.path.exists(self._path):
            return []
        events: list[LogEvent] = []
        with open(self._path, "r", encoding="utf-8", errors="ignore") as f:
            f.seek(self._offset)
            for line in f:
                event_type = _classify(line)
                if event_type:
                    events.append(
                        LogEvent(
                            bench_id=self._bench_id_hint,
                            pipeline_id="real",
                            event_type=event_type,
                            raw_log_line=line.strip(),
                        )
                    )
            self._offset = f.tell()
        return events


def _classify(line: str) -> str | None:
    lowered = line.lower()
    for event_type in _FAILURE_TEMPLATES:
        if event_type.replace("_", " ") in lowered or event_type in lowered:
            return event_type
    if "error" in lowered or "fatal" in lowered:
        return "error"
    return None


def get_log_source(settings: Settings) -> LogSource:
    if settings.log_source == "real":
        return RealLogSource(log_path="ci.log")
    return SimulatedLogSource()
