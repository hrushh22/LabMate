"""Deterministic, explainable test-success prediction service.

This service deliberately answers a different question from Bench Health:
it estimates whether a *running test* will pass.  The numerical estimate is
calculated locally from structured telemetry and events; it never calls an
LLM and never reuses incident/root-cause confidence as a probability.

The baseline is an uncalibrated weighted estimate.  We persist both sides of
the future calibration dataset -- predictions and pass/fail test outcomes --
but do not claim calibration until an offline validation process supports it.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import Counter, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional

from app.config import Settings
from app.contracts import (
    DeviceStatus,
    IncidentEvent,
    LogEvent,
    Prediction,
    PredictionDirection,
    PredictionEventType,
    PredictionFactor,
    PredictionModelStatus,
    PredictionTimelineEvent,
    RecoveryPlanStatus,
    SensorReading,
    Severity,
    TestOutcome,
    TestRun,
    TestRunStatus,
    utcnow,
)
from app.store.incident_store import IncidentStore

logger = logging.getLogger("labmate.prediction")


@dataclass(frozen=True)
class BaselinePredictionConfig:
    """All baseline weights live here so changes are reviewable and testable.

    Impacts are percentage points.  These are product heuristics, not fitted
    coefficients, which is why every produced prediction stays explicitly
    ``uncalibrated``.
    """

    model_version: str = "baseline-v1"
    base_probability_points: float = 82.0
    comfortable_temperature_c: float = 30.0
    healthy_temperature_bonus_points: float = 4.0
    temperature_penalty_per_degree_points: float = 2.2
    temperature_penalty_cap_points: float = 28.0
    rising_temperature_penalty_per_c_per_minute: float = 4.0
    rising_temperature_penalty_cap_points: float = 10.0
    healthy_humidity_bonus_points: float = 2.0
    humidity_penalty_per_point: float = 0.8
    humidity_penalty_cap_points: float = 14.0
    rising_humidity_penalty_per_pct_per_minute: float = 1.5
    rising_humidity_penalty_cap_points: float = 6.0
    no_recent_failure_bonus_points: float = 3.0
    pipeline_warning_penalty_points: float = 8.0
    pipeline_failure_penalty_points: float = 18.0
    build_failure_penalty_points: float = 22.0
    incident_warning_penalty_points: float = 6.0
    incident_failure_penalty_points: float = 12.0
    incident_critical_penalty_points: float = 18.0
    recovery_started_bonus_points: float = 4.0
    recovery_step_bonus_points: float = 1.5
    recovery_completed_bonus_points: float = 12.0
    recovery_failed_penalty_points: float = 12.0
    recent_outcome_adjustment_cap_points: float = 6.0
    recurring_pattern_penalty_cap_points: float = 6.0
    motion_sensitive_penalty_points: float = 4.0
    sensor_window_minutes: int = 15
    digital_window_minutes: int = 15
    stale_after_seconds: float = 10.0
    history_max_points: int = 600
    journal_max_events: int = 1_000
    outcome_sample_limit: int = 20


_ROOT_CAUSE_NORMALIZE_RE = re.compile(r"[^a-z0-9 ]+")
_SENSITIVE_METADATA_RE = re.compile(
    r"api[_-]?key|authorization|cookie|credential|password|secret|token",
    re.IGNORECASE,
)


def _aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _safe_context(value: str, limit: int = 240) -> str:
    """Keep stream/factor context compact and free of raw multiline logs."""
    return " ".join(str(value).replace("\x00", "").split())[:limit]


def _public_metadata(value: Any, *, key: str = "", depth: int = 0) -> Any:
    """Redact secret-like metadata before it enters prediction/SSE payloads."""
    if key and _SENSITIVE_METADATA_RE.search(key):
        return "[redacted]"
    if depth >= 4:
        return "[truncated]"
    if isinstance(value, dict):
        return {
            str(item_key)[:80]: _public_metadata(item_value, key=str(item_key), depth=depth + 1)
            for item_key, item_value in list(value.items())[:50]
        }
    if isinstance(value, (list, tuple)):
        return [_public_metadata(item, depth=depth + 1) for item in list(value)[:25]]
    if isinstance(value, str):
        return _safe_context(value, 240)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return _safe_context(str(value), 240)


def _clamp(value: float, lower: float, upper: float) -> float:
    return max(lower, min(upper, value))


class PredictionService:
    def __init__(
        self,
        store: IncidentStore,
        settings: Settings,
        config: BaselinePredictionConfig | None = None,
    ) -> None:
        self._store = store
        self._settings = settings
        self.config = config or BaselinePredictionConfig()
        self._lock = threading.RLock()
        self._journal: deque[dict[str, Any]] = deque(maxlen=self.config.journal_max_events)
        self._last_event_id = 0

    # -- test-run lifecycle -------------------------------------------------

    def create_test_run(self, test_run: TestRun) -> TestRun:
        with self._lock:
            if self._store.get_test_run(test_run.test_run_id) is not None:
                raise ValueError(f"test run {test_run.test_run_id!r} already exists")
            self._store.save_test_run(test_run)
            if test_run.status == TestRunStatus.RUNNING:
                event = self._record_timeline_event(
                    test_run,
                    PredictionEventType.TEST_STARTED,
                    "Test started",
                    f"{test_run.test_type} started on bench {test_run.bench_id}",
                    test_run.started_at,
                )
                prediction = self._calculate_and_persist(test_run, event)
                self._publish(self._envelope_for_run(test_run, prediction, timeline_event=event))
            else:
                self._publish(self.current_envelope(test_run.bench_id))
            return test_run

    def update_test_run(
        self,
        test_run_id: str,
        *,
        status: TestRunStatus | None = None,
        outcome: TestOutcome | None = None,
        completed_at: datetime | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> TestRun:
        with self._lock:
            existing = self._store.get_test_run(test_run_id)
            if existing is None:
                raise KeyError(test_run_id)

            target_status = status or existing.status
            target_outcome = outcome or existing.outcome
            if outcome in (TestOutcome.PASSED, TestOutcome.FAILED) and status is None:
                target_status = TestRunStatus.COMPLETED
            terminal = target_status in (TestRunStatus.COMPLETED, TestRunStatus.ABORTED)
            target_completed_at = completed_at
            if terminal and target_completed_at is None:
                target_completed_at = existing.completed_at or utcnow()
            if not terminal:
                target_completed_at = None

            # Preserve a final prediction based only on pre-outcome evidence.
            final_prediction = self._store.latest_prediction(existing.bench_id, existing.test_run_id)
            if terminal and final_prediction is None and existing.status == TestRunStatus.RUNNING:
                final_prediction = self._calculate_and_persist(existing, event=None)

            merged_metadata = dict(existing.metadata)
            if metadata is not None:
                merged_metadata.update(metadata)
            duration = existing.duration_seconds
            if target_completed_at is not None:
                duration = max(0.0, (_aware_utc(target_completed_at) - _aware_utc(existing.started_at)).total_seconds())

            updated = existing.model_copy(
                update={
                    "status": target_status,
                    "outcome": target_outcome,
                    "completed_at": target_completed_at,
                    "duration_seconds": duration,
                    "metadata": merged_metadata,
                }
            )
            # model_copy does not revalidate updates in Pydantic v2.
            updated = TestRun.model_validate(updated.model_dump())
            self._store.save_test_run(updated)

            if terminal:
                event_type = {
                    TestOutcome.PASSED: PredictionEventType.TEST_PASSED,
                    TestOutcome.FAILED: PredictionEventType.TEST_FAILED,
                }.get(updated.outcome, PredictionEventType.TEST_ABORTED)
                label = {
                    PredictionEventType.TEST_PASSED: "Actual outcome: passed",
                    PredictionEventType.TEST_FAILED: "Actual outcome: failed",
                    PredictionEventType.TEST_ABORTED: "Test aborted",
                }[event_type]
                event = self._record_timeline_event(updated, event_type, label, label, updated.completed_at)
                logger.info(
                    "prediction_outcome run=%s bench=%s final_prediction=%s actual_outcome=%s",
                    updated.test_run_id,
                    updated.bench_id,
                    (
                        f"{final_prediction.success_probability:.4f}"
                        if final_prediction is not None
                        else "none"
                    ),
                    updated.outcome.value,
                )
                self._publish(
                    self._envelope_for_run(
                        updated,
                        final_prediction,
                        forced_state="completed",
                        timeline_event=event,
                    )
                )
            elif existing.status != TestRunStatus.RUNNING and updated.status == TestRunStatus.RUNNING:
                event = self._record_timeline_event(
                    updated,
                    PredictionEventType.TEST_STARTED,
                    "Test started",
                    f"{updated.test_type} started on bench {updated.bench_id}",
                    updated.started_at,
                )
                prediction = self._calculate_and_persist(updated, event)
                self._publish(self._envelope_for_run(updated, prediction, timeline_event=event))
            else:
                prediction = self._calculate_and_persist(updated, event=None)
                self._publish(self._envelope_for_run(updated, prediction))
            return updated

    # -- refresh and retrieval ---------------------------------------------

    def refresh(
        self,
        bench_id: str,
        event_type: PredictionEventType | None = None,
        label: str = "Context updated",
        detail: str = "",
        timestamp: datetime | None = None,
    ) -> list[Prediction]:
        """Recalculate every running test on a bench after a relevant event."""
        started = time.perf_counter()
        with self._lock:
            runs = self._store.list_active_test_runs(bench_id)
            if not runs:
                self._publish(self.current_envelope(bench_id))
                return []

            predictions: list[Prediction] = []
            for test_run in runs:
                event = None
                if event_type is not None:
                    event = self._record_timeline_event(test_run, event_type, label, detail, timestamp)
                prediction = self._calculate_and_persist(test_run, event)
                if prediction is not None:
                    predictions.append(prediction)
                self._publish(self._envelope_for_run(test_run, prediction, timeline_event=event))

            elapsed_ms = (time.perf_counter() - started) * 1_000.0
            logger.info(
                "prediction_refresh bench=%s runs=%d generated=%d latency_ms=%.2f",
                bench_id,
                len(runs),
                len(predictions),
                elapsed_ms,
            )
            return predictions

    def current_envelope(self, bench_id: str, test_run_id: str | None = None) -> dict[str, Any]:
        with self._lock:
            active = self._store.list_active_test_runs(bench_id)
            available = [self._public_test_run(run) for run in active]

            selected: TestRun | None = None
            if test_run_id is not None:
                candidate = self._store.get_test_run(test_run_id)
                if candidate is not None and candidate.bench_id == bench_id:
                    selected = candidate
            elif active:
                selected = active[0]

            if selected is None:
                return {
                    "state": "no_active_test",
                    "bench_id": bench_id,
                    "test_run": None,
                    "prediction": None,
                    "available_test_runs": available,
                }

            prediction = self._store.latest_prediction(bench_id, selected.test_run_id)
            return self._envelope_for_run(selected, prediction, available=available)

    def history_envelope(
        self,
        bench_id: str,
        minutes: int = 15,
        test_run_id: str | None = None,
    ) -> dict[str, Any]:
        if minutes not in (5, 15, 60):
            raise ValueError("minutes must be one of 5, 15, or 60")
        with self._lock:
            if test_run_id is None:
                active = self._store.list_active_test_runs(bench_id)
                if active:
                    test_run_id = active[0].test_run_id
                else:
                    most_recent_completed = next(
                        (
                            run
                            for run in self._store.list_test_runs(bench_id)
                            if run.status in (TestRunStatus.COMPLETED, TestRunStatus.ABORTED)
                        ),
                        None,
                    )
                    test_run_id = (
                        most_recent_completed.test_run_id
                        if most_recent_completed is not None
                        else None
                    )

            cutoff = utcnow() - timedelta(minutes=minutes)
            points = self._store.list_predictions(bench_id, test_run_id)
            points = [point for point in points if _aware_utc(point.generated_at) >= cutoff]
            events = self._store.list_prediction_events(bench_id, test_run_id)
            events = [event for event in events if _aware_utc(event.timestamp) >= cutoff]

            limit = self.config.history_max_points
            truncated = len(points) > limit or len(events) > limit
            points = points[-limit:]
            events = events[-limit:]
            return {
                "bench_id": bench_id,
                "minutes": minutes,
                "points": [point.model_dump(mode="json") for point in points],
                "events": [event.model_dump(mode="json") for event in events],
                "truncated": truncated,
            }

    def evaluation_bins(self) -> dict[str, Any]:
        """Offline validation summary; reports sample sizes, never a claim."""
        with self._lock:
            rows: list[tuple[float, bool]] = []
            for test_run in self._store.list_test_runs():
                if test_run.status != TestRunStatus.COMPLETED:
                    continue
                if test_run.outcome not in (TestOutcome.PASSED, TestOutcome.FAILED):
                    continue
                prediction = self._store.latest_prediction(test_run.bench_id, test_run.test_run_id)
                if prediction is not None:
                    rows.append((prediction.success_probability, test_run.outcome == TestOutcome.PASSED))

            bins: list[dict[str, Any]] = []
            for lower in (0.0, 0.2, 0.4, 0.6, 0.8):
                upper = lower + 0.2
                members = [row for row in rows if lower <= row[0] <= upper] if upper == 1.0 else [
                    row for row in rows if lower <= row[0] < upper
                ]
                if not members:
                    continue
                bins.append(
                    {
                        "range_lower": lower,
                        "range_upper": round(upper, 1),
                        "sample_count": len(members),
                        "mean_estimate": round(sum(row[0] for row in members) / len(members), 4),
                        "observed_pass_rate": round(sum(1 for _, passed in members if passed) / len(members), 4),
                    }
                )
            return {
                "model_status": PredictionModelStatus.UNCALIBRATED.value,
                "total_labeled_runs": len(rows),
                "bins": bins,
                "brier_score": (
                    round(sum((estimate - float(passed)) ** 2 for estimate, passed in rows) / len(rows), 4)
                    if rows
                    else None
                ),
                "calibration_claim": None,
            }

    # -- stream journal -----------------------------------------------------

    def events_after(self, event_id: str | int | None = None) -> list[dict[str, Any]]:
        with self._lock:
            try:
                cursor = int(event_id or 0)
            except (TypeError, ValueError):
                cursor = 0
            return [dict(event) for event in self._journal if int(event["event_id"]) > cursor]

    # Explicit alias used by API/tests to make the stream intent obvious.
    stream_events_after = events_after

    def heartbeat_payload(self) -> dict[str, Any]:
        return {"type": "heartbeat", "generated_at": utcnow().isoformat()}

    def publish_snapshot(self, bench_id: str) -> dict[str, Any]:
        """Place a current-state snapshot in the journal for a new client."""
        with self._lock:
            return self._publish(self.current_envelope(bench_id))

    def reset_runtime_state(self) -> None:
        with self._lock:
            self._journal.clear()
            # Do not reset the identifier: clients may still hold the prior
            # Last-Event-ID across a demo reset.

    # -- calculation --------------------------------------------------------

    def _calculate_and_persist(
        self,
        test_run: TestRun,
        event: PredictionTimelineEvent | None,
    ) -> Prediction | None:
        if test_run.status != TestRunStatus.RUNNING:
            return self._store.latest_prediction(test_run.bench_id, test_run.test_run_id)

        now = utcnow()
        readings = self._sensor_readings_for_run(test_run)
        if not readings:
            return None

        latest = readings[-1]
        latest_timestamp = _aware_utc(latest.timestamp)
        data_age = max(0.0, (now - latest_timestamp).total_seconds())
        cfg = self.config
        factors: list[PredictionFactor] = []

        def add_factor(name: str, display: str, observed: Any, impact: float, reason: str) -> None:
            direction = PredictionDirection.NEUTRAL
            if impact > 0:
                direction = PredictionDirection.POSITIVE
            elif impact < 0:
                direction = PredictionDirection.NEGATIVE
            factors.append(
                PredictionFactor(
                    name=name,
                    display_name=display,
                    observed_value=observed,
                    impact_percentage_points=round(impact, 2),
                    direction=direction,
                    reason=_safe_context(reason),
                )
            )

        add_factor(
            "baseline",
            "Uncalibrated baseline",
            cfg.base_probability_points,
            cfg.base_probability_points,
            "Starting estimate for a running test before live evidence is applied.",
        )

        if latest.temperature_c <= cfg.comfortable_temperature_c:
            temp_impact = cfg.healthy_temperature_bonus_points
            temp_reason = "Temperature is within the stable operating range."
        else:
            temp_impact = -min(
                cfg.temperature_penalty_cap_points,
                (latest.temperature_c - cfg.comfortable_temperature_c) * cfg.temperature_penalty_per_degree_points,
            )
            temp_reason = (
                f"Temperature is {latest.temperature_c - cfg.comfortable_temperature_c:.1f} C "
                "above the stable operating range."
            )
        add_factor("temperature", "Bench temperature", round(latest.temperature_c, 2), temp_impact, temp_reason)

        slope = self._temperature_slope(readings)
        slope_impact = 0.0
        if slope > 0.05:
            slope_impact = -min(
                cfg.rising_temperature_penalty_cap_points,
                slope * cfg.rising_temperature_penalty_per_c_per_minute,
            )
            slope_reason = "Temperature is rising, which adds risk before a threshold incident fires."
        elif slope < -0.05:
            slope_impact = min(4.0, abs(slope) * 2.0)
            slope_reason = "Temperature is falling, improving the outlook."
        else:
            slope_reason = "Temperature is stable over the available sensor window."
        add_factor("temperature_slope", "Temperature trend", round(slope, 3), slope_impact, slope_reason)

        if latest.humidity_pct <= self._settings.humidity_threshold_pct:
            humidity_impact = cfg.healthy_humidity_bonus_points
            humidity_reason = "Humidity is below the configured warning threshold."
        else:
            humidity_impact = -min(
                cfg.humidity_penalty_cap_points,
                (latest.humidity_pct - self._settings.humidity_threshold_pct) * cfg.humidity_penalty_per_point,
            )
            humidity_reason = "Humidity is above the configured warning threshold."
        add_factor("humidity", "Bench humidity", round(latest.humidity_pct, 2), humidity_impact, humidity_reason)

        humidity_slope = self._humidity_slope(readings)
        humidity_slope_impact = 0.0
        if humidity_slope > 0.1:
            humidity_slope_impact = -min(
                cfg.rising_humidity_penalty_cap_points,
                humidity_slope * cfg.rising_humidity_penalty_per_pct_per_minute,
            )
            humidity_slope_reason = "Humidity is rising, which adds risk before the warning threshold is reached."
        elif humidity_slope < -0.1:
            humidity_slope_impact = min(3.0, abs(humidity_slope))
            humidity_slope_reason = "Humidity is falling, improving the outlook."
        else:
            humidity_slope_reason = "Humidity is stable over the available sensor window."
        add_factor(
            "humidity_slope",
            "Humidity trend",
            round(humidity_slope, 3),
            humidity_slope_impact,
            humidity_slope_reason,
        )

        if bool(test_run.metadata.get("motion_sensitive")) and latest.motion:
            add_factor(
                "motion",
                "Unexpected motion",
                True,
                -cfg.motion_sensitive_penalty_points,
                "Motion was detected during a motion-sensitive test.",
            )

        digital_events = self._digital_logs_for_run(test_run, now)
        failures = [
            event for event in digital_events if event.event_type in self._settings.digital_failure_event_types
        ]
        warnings = [event for event in digital_events if event.event_type.lower() in ("warning", "warn")]
        if failures:
            latest_failure = failures[-1]
            digital_impact = -(
                cfg.build_failure_penalty_points
                if latest_failure.event_type == "build_failure"
                else cfg.pipeline_failure_penalty_points
            )
            add_factor(
                "pipeline_failure",
                "Pipeline failure signal",
                latest_failure.event_type,
                digital_impact,
                f"The active pipeline reported a {latest_failure.event_type} event.",
            )
        elif warnings:
            latest_warning = warnings[-1]
            add_factor(
                "pipeline_warning",
                "Pipeline warning signal",
                latest_warning.event_type,
                -cfg.pipeline_warning_penalty_points,
                "The active pipeline reported a warning event.",
            )
        else:
            add_factor(
                "pipeline_failure",
                "Pipeline failure signal",
                "none",
                cfg.no_recent_failure_bonus_points,
                "No failure event has been recorded for the active pipeline in the recent window.",
            )

        relevant_incidents = self._incidents_for_run(test_run)
        open_incidents = [
            incident for incident in relevant_incidents if not self._store.is_incident_closed(incident.incident_id)
        ]
        if open_incidents:
            worst = max(open_incidents, key=lambda item: self._incident_rank(item.severity))
            incident_penalty = {
                Severity.WARNING: cfg.incident_warning_penalty_points,
                Severity.FAILURE: cfg.incident_failure_penalty_points,
                Severity.CRITICAL: cfg.incident_critical_penalty_points,
                Severity.INFO: 0.0,
            }[worst.severity]
            add_factor(
                "open_incident",
                "Open incident",
                worst.severity.value,
                -incident_penalty,
                f"An open {worst.severity.value} incident is associated with this bench.",
            )

        recovery_impact, recovery_observed, recovery_reason = self._recovery_factor(relevant_incidents)
        if recovery_observed is not None:
            add_factor(
                "recovery_state",
                "Recovery progress",
                recovery_observed,
                recovery_impact,
                recovery_reason,
            )

        labeled = self._labeled_outcomes(test_run)
        sample_count = len(labeled)
        if labeled:
            pass_rate = sum(1 for run in labeled if run.outcome == TestOutcome.PASSED) / sample_count
            outcome_impact = (pass_rate - 0.5) * cfg.recent_outcome_adjustment_cap_points * 2.0
            add_factor(
                "recent_outcomes",
                "Recent comparable outcomes",
                round(pass_rate, 3),
                outcome_impact,
                f"{sum(1 for run in labeled if run.outcome == TestOutcome.PASSED)} of "
                f"{sample_count} recent comparable tests passed.",
            )

        recurring_impact, recurring_count = self._recurring_pattern_factor(
            self._store.list_incidents(test_run.bench_id)[:20]
        )
        if recurring_count:
            add_factor(
                "recurring_pattern",
                "Recurring incident pattern",
                recurring_count,
                recurring_impact,
                "A repeated physical/digital or root-cause pattern increases test risk.",
            )

        add_factor(
            "sensor_freshness",
            "Sensor freshness",
            round(data_age, 2),
            0.0,
            "Freshness changes estimate confidence rather than the numerical pass estimate.",
        )

        device = self._store.get("device", "arduino-unoq", DeviceStatus)
        device_status = device.status if device is not None else "unknown"
        add_factor(
            "sensor_device_status",
            "Sensor device status",
            device_status,
            0.0,
            "Device availability changes input confidence rather than the numerical pass estimate.",
        )

        score_points = sum(factor.impact_percentage_points for factor in factors)
        probability = round(_clamp(score_points / 100.0, 0.0, 1.0), 4)

        confidence = 0.25
        confidence += 0.25  # a latest sensor reading exists
        if len(readings) >= 3:
            confidence += 0.10
        if data_age <= cfg.stale_after_seconds:
            confidence += 0.15
        confidence += min(0.15, sample_count * 0.015)
        if device is not None and device.status in ("offline", "degraded"):
            confidence -= 0.20
        confidence = round(_clamp(confidence, 0.15, 0.85), 3)
        half_width = 0.08 + (1.0 - confidence) * 0.18
        lower = round(_clamp(probability - half_width, 0.0, 1.0), 4)
        upper = round(_clamp(probability + half_width, 0.0, 1.0), 4)

        prediction = Prediction(
            test_run_id=test_run.test_run_id,
            pipeline_id=test_run.pipeline_id,
            bench_id=test_run.bench_id,
            success_probability=probability,
            confidence_lower=lower,
            confidence_upper=upper,
            model_confidence=confidence,
            model_status=PredictionModelStatus.UNCALIBRATED,
            contributing_factors=factors,
            sample_count=sample_count,
            generated_at=now,
            input_data_age_seconds=round(data_age, 3),
            model_version=cfg.model_version,
            trigger_event_id=event.event_id if event is not None else None,
        )
        self._store.save_prediction(prediction)
        logger.info(
            "prediction_generated id=%s run=%s bench=%s value=%.4f confidence=%.3f "
            "input_age_seconds=%.3f model=%s status=%s",
            prediction.prediction_id,
            prediction.test_run_id,
            prediction.bench_id,
            prediction.success_probability,
            prediction.model_confidence,
            prediction.input_data_age_seconds,
            prediction.model_version,
            prediction.model_status.value,
        )
        return prediction

    # -- feature helpers ----------------------------------------------------

    def _sensor_readings_for_run(self, test_run: TestRun) -> list[SensorReading]:
        readings = self._store.list("sensor_reading", SensorReading, bench_id=test_run.bench_id, newest_first=False)
        started_at = _aware_utc(test_run.started_at)
        readings = [reading for reading in readings if _aware_utc(reading.timestamp) >= started_at]
        readings.sort(key=lambda reading: _aware_utc(reading.timestamp))
        if not readings:
            return []
        cutoff = _aware_utc(readings[-1].timestamp) - timedelta(minutes=self.config.sensor_window_minutes)
        return [reading for reading in readings if _aware_utc(reading.timestamp) >= cutoff]

    @staticmethod
    def _temperature_slope(readings: list[SensorReading]) -> float:
        if len(readings) < 2:
            return 0.0
        # A local three-reading window responds to cooldown instead of
        # comparing the end of a run with its long-ago starting value. The
        # one-minute denominator floor prevents bursty demo/API writes from
        # producing physically meaningless hundreds-of-degrees/minute rates.
        recent = readings[-3:]
        first, latest = recent[0], recent[-1]
        elapsed_seconds = max(60.0, (_aware_utc(latest.timestamp) - _aware_utc(first.timestamp)).total_seconds())
        return (latest.temperature_c - first.temperature_c) / (elapsed_seconds / 60.0)

    @staticmethod
    def _humidity_slope(readings: list[SensorReading]) -> float:
        if len(readings) < 2:
            return 0.0
        recent = readings[-3:]
        first, latest = recent[0], recent[-1]
        elapsed_seconds = max(60.0, (_aware_utc(latest.timestamp) - _aware_utc(first.timestamp)).total_seconds())
        return (latest.humidity_pct - first.humidity_pct) / (elapsed_seconds / 60.0)

    def _digital_logs_for_run(self, test_run: TestRun, now: datetime) -> list[LogEvent]:
        cutoff = max(
            _aware_utc(test_run.started_at),
            _aware_utc(now) - timedelta(minutes=self.config.digital_window_minutes),
        )
        failures = [
            event
            for event in self._store.list("log_event", LogEvent, bench_id=test_run.bench_id, newest_first=False)
            if event.pipeline_id == test_run.pipeline_id
            and (
                event.event_type in self._settings.digital_failure_event_types
                or event.event_type.lower() in ("warning", "warn")
            )
            and _aware_utc(event.timestamp) >= cutoff
        ]
        return sorted(failures, key=lambda event: _aware_utc(event.timestamp))

    def _incidents_for_run(self, test_run: TestRun) -> list[IncidentEvent]:
        started_at = _aware_utc(test_run.started_at)
        return [
            incident
            for incident in self._store.list_incidents(test_run.bench_id)
            if _aware_utc(incident.timestamp) >= started_at
        ]

    @staticmethod
    def _incident_rank(severity: Severity) -> int:
        return {Severity.INFO: 0, Severity.WARNING: 1, Severity.FAILURE: 2, Severity.CRITICAL: 3}[severity]

    def _recovery_factor(self, incidents: Iterable[IncidentEvent]) -> tuple[float, str | None, str]:
        plans = [
            plan
            for incident in incidents
            if (plan := self._store.get_recovery_plan(incident.incident_id)) is not None
        ]
        if not plans:
            return 0.0, None, ""
        plan = max(plans, key=lambda item: _aware_utc(item.updated_at))
        cfg = self.config
        if plan.status == RecoveryPlanStatus.SUCCEEDED:
            return cfg.recovery_completed_bonus_points, plan.status.value, "Recovery completed successfully."
        if plan.status == RecoveryPlanStatus.FAILED:
            return -cfg.recovery_failed_penalty_points, plan.status.value, "The most recent recovery failed."
        if plan.status == RecoveryPlanStatus.IN_PROGRESS:
            done = sum(1 for step in plan.steps if step.status.value == "done")
            impact = min(
                cfg.recovery_completed_bonus_points - 1.0,
                cfg.recovery_started_bonus_points + done * cfg.recovery_step_bonus_points,
            )
            return impact, plan.status.value, f"Recovery is in progress ({done} step(s) completed)."
        return 0.0, plan.status.value, "Recovery is awaiting authorization."

    def _labeled_outcomes(self, test_run: TestRun) -> list[TestRun]:
        comparable = [
            run
            for run in self._store.list_test_runs(test_run.bench_id)
            if run.test_run_id != test_run.test_run_id
            and run.test_type == test_run.test_type
            and run.status == TestRunStatus.COMPLETED
            and run.outcome in (TestOutcome.PASSED, TestOutcome.FAILED)
        ]
        return comparable[: self.config.outcome_sample_limit]

    def _recurring_pattern_factor(self, incidents: Iterable[IncidentEvent]) -> tuple[float, int]:
        incidents = list(incidents)
        correlated_count = sum(
            1 for incident in incidents if "physical" in incident.signals and "digital" in incident.signals
        )
        root_causes = []
        for incident in incidents:
            report = self._store.get_root_cause_report(incident.incident_id)
            if report is not None and report.generated_by != "pending":
                root_causes.append(_ROOT_CAUSE_NORMALIZE_RE.sub("", report.root_cause.lower()).strip())
        repeated_causes = sum(1 for count in Counter(root_causes).values() if count >= 2)
        recurring_count = max(0, correlated_count - 1) + repeated_causes
        if recurring_count == 0:
            return 0.0, 0
        impact = -min(self.config.recurring_pattern_penalty_cap_points, recurring_count * 2.0)
        return impact, recurring_count

    # -- timeline and envelopes --------------------------------------------

    def _record_timeline_event(
        self,
        test_run: TestRun,
        event_type: PredictionEventType,
        label: str,
        detail: str,
        timestamp: datetime | None,
    ) -> PredictionTimelineEvent:
        event = PredictionTimelineEvent(
            test_run_id=test_run.test_run_id,
            pipeline_id=test_run.pipeline_id,
            bench_id=test_run.bench_id,
            event_type=event_type,
            label=_safe_context(label, 120),
            detail=_safe_context(detail),
            timestamp=timestamp or utcnow(),
        )
        self._store.save_prediction_event(event)
        return event

    def _envelope_for_run(
        self,
        test_run: TestRun,
        prediction: Prediction | None,
        *,
        available: Optional[list[dict[str, Any]]] = None,
        forced_state: str | None = None,
        timeline_event: PredictionTimelineEvent | None = None,
    ) -> dict[str, Any]:
        if available is None:
            available = [
                self._public_test_run(run) for run in self._store.list_active_test_runs(test_run.bench_id)
            ]
        if forced_state is not None:
            state = forced_state
        elif test_run.status in (TestRunStatus.COMPLETED, TestRunStatus.ABORTED):
            state = "completed"
        elif prediction is None:
            state = "collecting"
        else:
            age = max(
                prediction.input_data_age_seconds or 0.0,
                (utcnow() - _aware_utc(prediction.generated_at)).total_seconds(),
            )
            state = "stale" if age > self.config.stale_after_seconds else "live"
        envelope = {
            "state": state,
            "bench_id": test_run.bench_id,
            "test_run": self._public_test_run(test_run),
            "prediction": prediction.model_dump(mode="json") if prediction is not None else None,
            "available_test_runs": available,
        }
        if timeline_event is not None:
            envelope["timeline_event"] = timeline_event.model_dump(mode="json")
        return envelope

    @staticmethod
    def _public_test_run(test_run: TestRun) -> dict[str, Any]:
        payload = test_run.model_dump(mode="json")
        payload["metadata"] = _public_metadata(test_run.metadata)
        return payload

    def _publish(self, payload: dict[str, Any]) -> dict[str, Any]:
        # Epoch milliseconds remain below JavaScript's Number.MAX_SAFE_INTEGER.
        # Increment within the same millisecond to retain strict ordering.
        candidate = int(time.time() * 1_000)
        if candidate <= self._last_event_id:
            candidate = self._last_event_id + 1
        self._last_event_id = candidate
        event = dict(payload)
        event.update(
            {
                "type": "prediction",
                "event_id": str(candidate),
                "generated_at": utcnow().isoformat(),
            }
        )
        self._journal.append(event)
        return event
