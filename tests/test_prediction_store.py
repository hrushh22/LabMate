"""Persistence coverage for structured test outcomes and prediction history."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.contracts import (
    Prediction,
    PredictionEventType,
    PredictionModelStatus,
    PredictionTimelineEvent,
    TestOutcome as RunOutcome,
    TestRun as RunContract,
    TestRunStatus as RunStatus,
)
from app.store.incident_store import IncidentStore


UTC = timezone.utc


def _run(
    run_id: str,
    *,
    bench_id: str = "B3",
    status: RunStatus = RunStatus.RUNNING,
    outcome: RunOutcome = RunOutcome.UNKNOWN,
    started_at: datetime | None = None,
    completed_at: datetime | None = None,
    duration_seconds: float | None = None,
) -> RunContract:
    start = started_at or datetime(2026, 8, 6, 12, 0, tzinfo=UTC)
    if status in (RunStatus.COMPLETED, RunStatus.ABORTED):
        completed_at = completed_at or start + timedelta(seconds=60)
        duration_seconds = 60 if duration_seconds is None else duration_seconds
    return RunContract(
        test_run_id=run_id,
        pipeline_id=f"pipe-{run_id}",
        bench_id=bench_id,
        test_type="integration",
        started_at=start,
        completed_at=completed_at,
        status=status,
        outcome=outcome,
        duration_seconds=duration_seconds,
    )


def _prediction(run: RunContract, prediction_id: str, probability: float, generated_at: datetime) -> Prediction:
    return Prediction(
        prediction_id=prediction_id,
        test_run_id=run.test_run_id,
        pipeline_id=run.pipeline_id,
        bench_id=run.bench_id,
        success_probability=probability,
        confidence_lower=max(0.0, probability - 0.1),
        confidence_upper=min(1.0, probability + 0.1),
        model_confidence=0.7,
        model_status=PredictionModelStatus.UNCALIBRATED,
        generated_at=generated_at,
    )


def test_pass_and_fail_outcomes_survive_store_reopen(settings):
    store = IncidentStore(settings.db_path)
    start = datetime(2026, 8, 6, 12, 0, tzinfo=UTC)
    passed = _run(
        "RUN-PASS",
        status=RunStatus.COMPLETED,
        outcome=RunOutcome.PASSED,
        started_at=start,
        completed_at=start + timedelta(seconds=90),
        duration_seconds=90,
    )
    failed = _run(
        "RUN-FAIL",
        status=RunStatus.COMPLETED,
        outcome=RunOutcome.FAILED,
        started_at=start + timedelta(minutes=2),
        completed_at=start + timedelta(minutes=2, seconds=45),
        duration_seconds=45,
    )
    store.save_test_run(passed)
    store.save_test_run(failed)
    store.close()

    reopened = IncidentStore(settings.db_path)
    try:
        assert reopened.get_test_run("RUN-PASS").outcome == RunOutcome.PASSED
        assert reopened.get_test_run("RUN-FAIL").outcome == RunOutcome.FAILED
        assert {run.outcome for run in reopened.list_test_runs("B3")} == {
            RunOutcome.PASSED,
            RunOutcome.FAILED,
        }
    finally:
        reopened.close()


def test_active_test_run_lookup_is_scoped_to_the_requested_bench(settings):
    store = IncidentStore(settings.db_path)
    try:
        running_b3 = _run("RUN-B3")
        queued_b3 = _run("RUN-B3-QUEUED", status=RunStatus.QUEUED)
        completed_b3 = _run("RUN-B3-DONE", status=RunStatus.COMPLETED, outcome=RunOutcome.PASSED)
        running_b1 = _run("RUN-B1", bench_id="B1")
        for run in (running_b3, queued_b3, completed_b3, running_b1):
            store.save_test_run(run)

        assert [run.test_run_id for run in store.list_active_test_runs("B3")] == [running_b3.test_run_id]
        assert [run.test_run_id for run in store.list_active_test_runs("B1")] == [running_b1.test_run_id]
    finally:
        store.close()


def test_prediction_history_and_timeline_events_are_time_ordered_and_run_scoped(settings):
    store = IncidentStore(settings.db_path)
    try:
        run = _run("RUN-ORDERED")
        other = _run("RUN-OTHER")
        store.save_test_run(run)
        store.save_test_run(other)
        base = datetime(2026, 8, 6, 12, 0, tzinfo=UTC)

        # Save deliberately out of order; the public store contract returns
        # chart-ready chronological data.
        for prediction in (
            _prediction(run, "PRED-3", 0.55, base + timedelta(seconds=30)),
            _prediction(run, "PRED-1", 0.91, base),
            _prediction(other, "PRED-OTHER", 0.42, base + timedelta(seconds=5)),
            _prediction(run, "PRED-2", 0.72, base + timedelta(seconds=15)),
        ):
            store.save_prediction(prediction)

        event_late = PredictionTimelineEvent(
            event_id="PEVT-2",
            test_run_id=run.test_run_id,
            pipeline_id=run.pipeline_id,
            bench_id=run.bench_id,
            event_type=PredictionEventType.PIPELINE_FAILURE,
            label="Pipeline timeout",
            timestamp=base + timedelta(seconds=20),
        )
        event_early = PredictionTimelineEvent(
            event_id="PEVT-1",
            test_run_id=run.test_run_id,
            pipeline_id=run.pipeline_id,
            bench_id=run.bench_id,
            event_type=PredictionEventType.TEST_STARTED,
            label="Test started",
            timestamp=base,
        )
        store.save_prediction_event(event_late)
        store.save_prediction_event(event_early)

        history = store.list_predictions("B3", test_run_id=run.test_run_id)
        assert [item.prediction_id for item in history] == ["PRED-1", "PRED-2", "PRED-3"]
        assert store.latest_prediction("B3", run.test_run_id).prediction_id == "PRED-3"
        events = store.list_prediction_events("B3", test_run_id=run.test_run_id)
        assert [event.event_id for event in events] == ["PEVT-1", "PEVT-2"]
    finally:
        store.close()


def test_demo_reset_primitives_remove_prediction_entities_too(settings):
    store = IncidentStore(settings.db_path)
    try:
        run = _run("RUN-RESET")
        store.save_test_run(run)
        store.save_prediction(
            _prediction(run, "PRED-RESET", 0.8, datetime(2026, 8, 6, 12, 0, tzinfo=UTC))
        )

        store.delete_all()

        assert store.list_test_runs("B3") == []
        assert store.list_predictions("B3") == []
        assert store.list_prediction_events("B3") == []
    finally:
        store.close()
