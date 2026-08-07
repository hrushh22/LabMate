"""Persistence layer.

A single generic SQLite table (`kind`, `id`, `bench_id`, `data`,
`created_at`, `updated_at`) backs every entity type. This is a
deliberate simplification over one-table-per-model: LabMate has no
relational queries that need joins or foreign keys, every entity is
already a self-contained pydantic model, and a generic store means
adding a new contract never requires a migration. Ordering is by
`created_at`/`updated_at` (ISO-8601 strings sort lexicographically).

Thread-safety: SQLite's own locking is sufficient here -- this app runs
as a single uvicorn worker process, and `check_same_thread=False` lets
FastAPI's threadpool-executed sync endpoints share one connection.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Callable, Optional, TypeVar

from pydantic import BaseModel

from app.contracts import (
    BenchHealth,
    ChatTurn,
    DeviceStatus,
    IncidentEvent,
    IncidentExplanation,
    LearningFeedback,
    LogEvent,
    RecoveryPlan,
    ResponsePlan,
    RootCauseReport,
    SensorReading,
    Prediction,
    PredictionOutcomeRecord,
    PredictionTimelineEvent,
    TestRun,
    TestRunStatus,
    utcnow,
)

M = TypeVar("M", bound=BaseModel)


class _Flag(BaseModel):
    """Internal marker for ack/close state -- not one of PLAN.md's 11
    frozen contracts, just plumbing for two boolean incident flags."""

    value: bool = True

_SCHEMA = """
CREATE TABLE IF NOT EXISTS entities (
    kind TEXT NOT NULL,
    id TEXT NOT NULL,
    bench_id TEXT,
    data TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (kind, id)
);
CREATE INDEX IF NOT EXISTS idx_entities_kind ON entities (kind, created_at);
CREATE INDEX IF NOT EXISTS idx_entities_bench ON entities (kind, bench_id, created_at);
"""


class IncidentStore:
    """Generic, pydantic-aware persistence for every LabMate entity."""

    def __init__(self, db_path: str = "app/store/labmate.db") -> None:
        path = Path(db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    # -- generic primitives ------------------------------------------------

    def put(self, kind: str, id_: str, model: BaseModel, bench_id: Optional[str] = None) -> None:
        now = utcnow().isoformat()
        payload = model.model_dump_json()
        with self._lock:
            existing = self._conn.execute(
                "SELECT created_at FROM entities WHERE kind = ? AND id = ?", (kind, id_)
            ).fetchone()
            created_at = existing[0] if existing else now
            self._conn.execute(
                """
                INSERT INTO entities (kind, id, bench_id, data, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(kind, id) DO UPDATE SET
                    bench_id = excluded.bench_id,
                    data = excluded.data,
                    updated_at = excluded.updated_at
                """,
                (kind, id_, bench_id, payload, created_at, now),
            )
            self._conn.commit()

    def get(self, kind: str, id_: str, model_cls: Callable[..., M]) -> Optional[M]:
        with self._lock:
            row = self._conn.execute(
                "SELECT data FROM entities WHERE kind = ? AND id = ?", (kind, id_)
            ).fetchone()
        if row is None:
            return None
        return model_cls.model_validate_json(row[0])

    def list(
        self,
        kind: str,
        model_cls: Callable[..., M],
        bench_id: Optional[str] = None,
        newest_first: bool = True,
    ) -> list[M]:
        order = "DESC" if newest_first else "ASC"
        with self._lock:
            if bench_id is not None:
                rows = self._conn.execute(
                    f"SELECT data FROM entities WHERE kind = ? AND bench_id = ? ORDER BY created_at {order}",
                    (kind, bench_id),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    f"SELECT data FROM entities WHERE kind = ? ORDER BY created_at {order}", (kind,)
                ).fetchall()
        return [model_cls.model_validate_json(r[0]) for r in rows]

    def delete_all(self) -> None:
        """Used by the demo `/api/demo/reset` endpoint."""
        with self._lock:
            self._conn.execute("DELETE FROM entities")
            self._conn.commit()

    # -- typed convenience wrappers -----------------------------------------

    def save_sensor_reading(self, reading: SensorReading) -> None:
        self.put("sensor_reading", f"{reading.bench_id}:{reading.timestamp.isoformat()}", reading, reading.bench_id)

    def latest_sensor_readings(self, limit: int = 50) -> list[SensorReading]:
        return self.list("sensor_reading", SensorReading)[:limit]

    def save_log_event(self, event: LogEvent) -> None:
        self.put("log_event", f"{event.bench_id}:{event.timestamp.isoformat()}", event, event.bench_id)

    def latest_log_events(self, limit: int = 50) -> list[LogEvent]:
        return self.list("log_event", LogEvent)[:limit]

    def save_incident(self, incident: IncidentEvent) -> None:
        self.put("incident", incident.incident_id, incident, incident.bench_id)

    def get_incident(self, incident_id: str) -> Optional[IncidentEvent]:
        return self.get("incident", incident_id, IncidentEvent)

    def list_incidents(self, bench_id: Optional[str] = None) -> list[IncidentEvent]:
        return self.list("incident", IncidentEvent, bench_id=bench_id)

    def save_explanation(self, explanation: IncidentExplanation) -> None:
        self.put("explanation", explanation.incident_id, explanation)

    def get_explanation(self, incident_id: str) -> Optional[IncidentExplanation]:
        return self.get("explanation", incident_id, IncidentExplanation)

    def save_root_cause_report(self, report: RootCauseReport) -> None:
        self.put("root_cause_report", report.incident_id, report)

    def get_root_cause_report(self, incident_id: str) -> Optional[RootCauseReport]:
        return self.get("root_cause_report", incident_id, RootCauseReport)

    def save_response_plan(self, plan: ResponsePlan) -> None:
        self.put("response_plan", plan.incident_id, plan)

    def get_response_plan(self, incident_id: str) -> Optional[ResponsePlan]:
        return self.get("response_plan", incident_id, ResponsePlan)

    def save_recovery_plan(self, plan: RecoveryPlan) -> None:
        self.put("recovery_plan", plan.incident_id, plan)

    def get_recovery_plan(self, incident_id: str) -> Optional[RecoveryPlan]:
        return self.get("recovery_plan", incident_id, RecoveryPlan)

    def save_feedback(self, feedback: LearningFeedback) -> None:
        self.put("feedback", feedback.incident_id, feedback)

    def get_feedback(self, incident_id: str) -> Optional[LearningFeedback]:
        return self.get("feedback", incident_id, LearningFeedback)

    def save_device(self, device: DeviceStatus) -> None:
        self.put("device", device.device_id, device)

    def list_devices(self) -> list[DeviceStatus]:
        return self.list("device", DeviceStatus, newest_first=False)

    def save_bench_health(self, health: BenchHealth) -> None:
        self.put("bench_health", health.bench_id, health, health.bench_id)

    def get_bench_health(self, bench_id: str) -> Optional[BenchHealth]:
        return self.get("bench_health", bench_id, BenchHealth)

    def list_bench_health(self) -> list[BenchHealth]:
        return self.list("bench_health", BenchHealth, newest_first=False)

    def mark_incident_ack(self, incident_id: str) -> None:
        self.put("incident_ack", incident_id, _Flag())

    def is_incident_acked(self, incident_id: str) -> bool:
        return self.get("incident_ack", incident_id, _Flag) is not None

    def mark_incident_closed(self, incident_id: str) -> None:
        self.put("incident_closed", incident_id, _Flag())

    def is_incident_closed(self, incident_id: str) -> bool:
        return self.get("incident_closed", incident_id, _Flag) is not None

    def closed_incident_ids(self) -> set[str]:
        """Bulk equivalent of calling `is_incident_closed` per incident --
        one query instead of N. Used by health scoring, which otherwise
        does an N+1 query per recompute (and recompute runs on nearly
        every tick), noticeably slowing the app once a bench accumulates
        dozens of historical incidents."""
        with self._lock:
            rows = self._conn.execute("SELECT id FROM entities WHERE kind = ?", ("incident_closed",)).fetchall()
        return {r[0] for r in rows}

    def save_chat_turn(self, turn: ChatTurn) -> None:
        self.put("chat_turn", turn.turn_id, turn, turn.incident_id)

    def list_chat_turns(self, incident_id: str) -> list[ChatTurn]:
        return self.list("chat_turn", ChatTurn, bench_id=incident_id, newest_first=False)

    # -- test runs and success predictions ---------------------------------

    def save_test_run(self, test_run: TestRun) -> None:
        self.put("test_run", test_run.test_run_id, test_run, test_run.bench_id)

    def get_test_run(self, test_run_id: str) -> Optional[TestRun]:
        return self.get("test_run", test_run_id, TestRun)

    def list_test_runs(self, bench_id: Optional[str] = None) -> list[TestRun]:
        runs = self.list("test_run", TestRun, bench_id=bench_id)
        return sorted(runs, key=lambda run: run.started_at, reverse=True)

    def list_active_test_runs(self, bench_id: str) -> list[TestRun]:
        return [run for run in self.list_test_runs(bench_id) if run.status == TestRunStatus.RUNNING]

    def save_prediction(self, prediction: Prediction) -> None:
        self.put("prediction", prediction.prediction_id, prediction, prediction.bench_id)

    def prune_prediction_history(self, bench_id: str, maximum: int) -> None:
        """Bound prediction/event rows per bench without touching run outcomes."""
        maximum = max(1, int(maximum))
        with self._lock:
            for kind in ("prediction", "prediction_event"):
                self._conn.execute(
                    """
                    DELETE FROM entities
                    WHERE kind = ? AND bench_id = ? AND id IN (
                        SELECT id FROM entities
                        WHERE kind = ? AND bench_id = ?
                        ORDER BY created_at DESC
                        LIMIT -1 OFFSET ?
                    )
                    """,
                    (kind, bench_id, kind, bench_id, maximum),
                )
            self._conn.commit()

    def save_prediction_outcome(self, outcome: PredictionOutcomeRecord) -> None:
        self.put("prediction_outcome", outcome.test_run_id, outcome, outcome.bench_id)

    def list_prediction_outcomes(self) -> list[PredictionOutcomeRecord]:
        return self.list("prediction_outcome", PredictionOutcomeRecord, newest_first=False)

    def get_prediction(self, prediction_id: str) -> Optional[Prediction]:
        return self.get("prediction", prediction_id, Prediction)

    def list_predictions(
        self,
        bench_id: Optional[str] = None,
        test_run_id: Optional[str] = None,
    ) -> list[Prediction]:
        predictions = self.list("prediction", Prediction, bench_id=bench_id)
        if test_run_id is not None:
            predictions = [item for item in predictions if item.test_run_id == test_run_id]
        return sorted(predictions, key=lambda item: item.generated_at)

    def latest_prediction(
        self,
        bench_id: str,
        test_run_id: Optional[str] = None,
    ) -> Optional[Prediction]:
        predictions = self.list_predictions(bench_id, test_run_id)
        return predictions[-1] if predictions else None

    def save_prediction_event(self, event: PredictionTimelineEvent) -> None:
        self.put("prediction_event", event.event_id, event, event.bench_id)

    def list_prediction_events(
        self,
        bench_id: Optional[str] = None,
        test_run_id: Optional[str] = None,
    ) -> list[PredictionTimelineEvent]:
        events = self.list("prediction_event", PredictionTimelineEvent, bench_id=bench_id)
        if test_run_id is not None:
            events = [item for item in events if item.test_run_id == test_run_id]
        return sorted(events, key=lambda item: item.timestamp)
