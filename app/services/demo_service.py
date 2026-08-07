"""Drives the deterministic "Bench B3 overheating" story (PLAN.md,
"Demo replay mode") through the REAL orchestrator/agent pipeline rather
than faking the output -- so the live demo and the recorded script are
guaranteed to produce the same shape of result. `scripts/run_demo_scenario.py`
is a thin CLI wrapper around this.
"""

from __future__ import annotations

import time
from datetime import timedelta

from app.contracts import RecoveryPlanStatus, SensorReading, TestOutcome, TestRun, utcnow
from app.orchestrator import Orchestrator

BENCH_ID = "B3"
PIPELINE_ID = "4421"
_BASELINE_READING_COUNT = 20


class DemoService:
    def __init__(self, orchestrator: Orchestrator) -> None:
        self._o = orchestrator

    def _seed_healthy_baseline(self) -> None:
        """A stable pre-existing sensor history, well before the story
        starts, so the Isolation Forest prediction has a real population to
        isolate the overheating spike against -- without this, the very
        first reading of the story is trivially "normal" no matter its
        value (there is nothing yet to compare it to)."""
        anchor = utcnow() - timedelta(minutes=60)
        for i in range(_BASELINE_READING_COUNT):
            self._o.store.save_sensor_reading(
                SensorReading(
                    bench_id=BENCH_ID,
                    temperature_c=24.0 + (i % 3) * 0.2,
                    humidity_pct=40.0 + (i % 2),
                    timestamp=anchor + timedelta(minutes=i),
                )
            )

    def run_bench_b3_overheating(self, step_delay_seconds: float = 0.0) -> dict:
        """Runs the full scripted story end-to-end and returns every
        artifact produced, in order, for the caller to inspect or dump
        as demo_data (see `scripts/run_demo_scenario.py`)."""
        o = self._o
        o.reset()
        self._seed_healthy_baseline()

        log: list[str] = []

        def note(msg: str) -> None:
            log.append(msg)
            if step_delay_seconds:
                time.sleep(step_delay_seconds)

        note(f"Thermal validation pipeline #{PIPELINE_ID} starts on Bench {BENCH_ID}")
        test_run = o.create_test_run(
            TestRun(
                test_run_id="RUN-B3-DEMO",
                pipeline_id=PIPELINE_ID,
                bench_id=BENCH_ID,
                test_type="thermal_validation",
                metadata={"demo_story": "bench_b3_overheating"},
            )
        )

        note(f"Bench {BENCH_ID} starts healthy with a high success estimate")
        o.inject_sensor_anomaly(BENCH_ID, temperature_c=24.0, humidity_pct=40.0, motion=False)

        note("Temperature begins rising before the warning threshold")
        o.inject_sensor_anomaly(BENCH_ID, temperature_c=33.0, humidity_pct=42.0, motion=False)

        note("Temperature rises to 41.2C")
        o.inject_sensor_anomaly(BENCH_ID, temperature_c=41.2, humidity_pct=38.0)

        note(f"Pipeline #{PIPELINE_ID} times out")
        o.inject_log_failure(BENCH_ID, event_type="timeout", pipeline_id=PIPELINE_ID)

        note("Agent 1 correlates physical and digital anomaly")
        new_incidents = o.tick()
        if not new_incidents:
            raise RuntimeError("demo scenario failed: Agent 1 did not detect the scripted incident")
        incident = new_incidents[0]

        note("Agent 2 retrieves similar incident and produces a root-cause report")
        explanation = o.store.get_explanation(incident.incident_id)
        report = o.agent2.investigate(incident, explanation)
        o.store.save_root_cause_report(report)

        note("Agent 3 triggers LED red, buzzer on, ticket draft, and response plan")
        response_plan = o.store.get_response_plan(incident.incident_id)

        note("User authorizes recovery")
        recovery_plan = o.authorize_recovery(incident.incident_id)

        note("LabMate begins cooldown and pipeline rerun")
        while recovery_plan.status == RecoveryPlanStatus.IN_PROGRESS:
            recovery_plan = o.step_recovery(incident.incident_id)
            completed_action = next(
                (step.action for step in reversed(recovery_plan.steps) if step.completed_at is not None),
                None,
            )
            if completed_action == "wait_for_cooldown":
                note("Temperature falls to 31.0C during cooldown")
                o.inject_sensor_anomaly(BENCH_ID, temperature_c=31.0, humidity_pct=39.0, motion=False)
            elif completed_action == "rerun_pipeline":
                note("Temperature returns to 26.0C while the pipeline reruns")
                o.inject_sensor_anomaly(BENCH_ID, temperature_c=26.0, humidity_pct=40.0, motion=False)

        note("Recovery succeeds" if recovery_plan.final_result == "recovered" else "Recovery did not complete")

        if recovery_plan.status == RecoveryPlanStatus.SUCCEEDED:
            o.close_incident(incident.incident_id)
            note("The rerun passes and the actual outcome is recorded")
            test_run = o.update_test_run(test_run.test_run_id, outcome=TestOutcome.PASSED)

        note("User confirms recommendation was correct")
        feedback = o.learning_service.submit_feedback(
            incident.incident_id,
            recommendation_correct=True,
            final_resolution=report.recommended_fix if report else "Cooling fan replaced and airflow path cleaned.",
        )

        note("Incident memory updates and bench health score improves")
        bench_health = o.health_service.recompute(BENCH_ID)

        prediction_current = o.prediction_service.current_envelope(BENCH_ID, test_run.test_run_id)
        prediction_history = o.prediction_service.history_envelope(BENCH_ID, minutes=15, test_run_id=test_run.test_run_id)

        return {
            "log": log,
            "device_status": [d.model_dump(mode="json") for d in o.store.list_devices()],
            "bench_health": [h.model_dump(mode="json") for h in o.store.list_bench_health()],
            "sensor_readings": [r.model_dump(mode="json") for r in o.store.latest_sensor_readings()],
            "log_events": [e.model_dump(mode="json") for e in o.store.latest_log_events()],
            "incidents": [i.model_dump(mode="json") for i in o.store.list_incidents()],
            "root_cause_reports": [report.model_dump(mode="json")] if report else [],
            "response_plans": [response_plan.model_dump(mode="json")] if response_plan else [],
            "recovery": [recovery_plan.model_dump(mode="json")],
            "feedback": [feedback.model_dump(mode="json")],
            "bench_health_final": bench_health.model_dump(mode="json"),
            "test_runs": [run.model_dump(mode="json") for run in o.store.list_test_runs(BENCH_ID)],
            "prediction_current": prediction_current,
            "prediction_history": prediction_history,
        }
