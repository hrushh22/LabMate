"""Agent 1 -- Detect & Correlate.

Reads the latest `SensorReading` for a bench plus any `LogEvent`s recent
enough to plausibly be related, applies physical/digital anomaly rules,
and -- if warranted -- emits an `IncidentEvent` with a matching
`IncidentExplanation`. Five outcomes are possible:

  physical + digital       -> critical incident (correlated)
  humidity alone, extreme  -> critical incident (humidity above the
                               critical threshold on its own -- no digital
                               failure needed; e.g. >75% is critical even
                               with nothing else wrong)
  physical alone, mild     -> warning (bench looks unwell, nothing's failed yet)
  digital only             -> failure (something broke, no physical signal seen)
  neither                   -> None (nothing to report)
"""

from __future__ import annotations

from app.config import Settings
from app.contracts import IncidentEvent, IncidentExplanation, LogEvent, Severity, SensorReading


class Agent1Detector:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def detect(
        self, reading: SensorReading, recent_logs: list[LogEvent]
    ) -> tuple[IncidentEvent, IncidentExplanation] | None:
        s = self._settings
        bench_logs = [log for log in recent_logs if log.bench_id == reading.bench_id]

        humidity_critical = reading.humidity_pct > s.humidity_critical_threshold_pct
        physical_anomaly = (
            reading.temperature_c > s.temperature_threshold_c
            or reading.humidity_pct > s.humidity_threshold_pct
        )
        physical_reason = None
        if reading.temperature_c > s.temperature_threshold_c:
            physical_reason = (
                f"temperature {reading.temperature_c:.1f}C exceeds "
                f"{s.temperature_threshold_c:.1f}C threshold"
            )
        elif reading.humidity_pct > s.humidity_threshold_pct:
            physical_reason = (
                f"humidity {reading.humidity_pct:.1f}% exceeds "
                f"{s.humidity_threshold_pct:.1f}% threshold"
            )
            if humidity_critical:
                physical_reason += f" (above the {s.humidity_critical_threshold_pct:.1f}% critical level)"

        digital_event = next(
            (log for log in bench_logs if log.event_type in s.digital_failure_event_types), None
        )
        digital_anomaly = digital_event is not None
        digital_reason = (
            f"pipeline {digital_event.pipeline_id} reported '{digital_event.event_type}'"
            if digital_event
            else None
        )

        if not physical_anomaly and not digital_anomaly:
            return None

        time_gap_seconds = None
        if digital_event is not None:
            time_gap_seconds = abs((reading.timestamp - digital_event.timestamp).total_seconds())

        confidence, factors = self._confidence(reading, digital_event, time_gap_seconds, s)

        if physical_anomaly and digital_anomaly:
            severity = Severity.CRITICAL
            severity_reason = "physical anomaly and digital failure correlated on the same bench"
            summary = (
                f"Bench {reading.bench_id}: {physical_reason}, and {digital_reason} "
                f"within {time_gap_seconds:.0f}s -- treated as a single incident."
            )
        elif humidity_critical:
            severity = Severity.CRITICAL
            severity_reason = f"humidity above the {s.humidity_critical_threshold_pct:.1f}% critical level"
            summary = (
                f"Bench {reading.bench_id}: {physical_reason}. No digital failure observed, "
                "but the reading alone is in the critical range."
            )
        elif physical_anomaly:
            severity = Severity.WARNING
            severity_reason = "physical anomaly with no corroborating digital failure yet"
            summary = f"Bench {reading.bench_id}: {physical_reason}. No digital failure observed yet."
        else:
            severity = Severity.FAILURE
            severity_reason = "digital failure with no corroborating physical anomaly"
            summary = f"Bench {reading.bench_id}: {digital_reason}. No physical anomaly observed."

        signals: dict = {}
        if physical_anomaly:
            signals["physical"] = {
                "temperature_c": reading.temperature_c,
                "humidity_pct": reading.humidity_pct,
                "threshold_c": s.temperature_threshold_c,
            }
        if digital_event is not None:
            signals["digital"] = {
                "pipeline_id": digital_event.pipeline_id,
                "event_type": digital_event.event_type,
            }

        # bench_match and a nonzero correlation_confidence only mean something
        # when BOTH physical and digital signals are present (CRITICAL path).
        correlated = physical_anomaly and digital_anomaly
        incident = IncidentEvent(
            bench_id=reading.bench_id,
            timestamp=reading.timestamp,
            severity=severity,
            signals=signals,
            correlation_confidence=confidence if correlated else 0.0,
        )
        explanation = IncidentExplanation(
            incident_id=incident.incident_id,
            summary=summary,
            physical_reason=physical_reason,
            digital_reason=digital_reason,
            time_gap_seconds=time_gap_seconds,
            bench_match=correlated,
            correlation_confidence=confidence if correlated else 0.0,
            severity_reason=severity_reason,
            confidence_factors=factors if correlated else {},
        )
        return incident, explanation

    @staticmethod
    def _confidence(
        reading: SensorReading,
        digital_event: LogEvent | None,
        time_gap_seconds: float | None,
        settings: Settings,
    ) -> tuple[float, dict[str, float]]:
        if digital_event is None:
            return 0.0, {}

        time_score = max(0.0, 1 - min(time_gap_seconds or 0.0, settings.correlation_window_seconds) / settings.correlation_window_seconds)
        temp_margin = max(
            0.0,
            min(1.0, (reading.temperature_c - settings.temperature_threshold_c) / settings.temperature_threshold_c),
        )
        confidence = min(0.99, round(0.5 + 0.3 * time_score + 0.2 * temp_margin, 2))
        return confidence, {"time_proximity": round(time_score, 2), "temperature_margin": round(temp_margin, 2)}
