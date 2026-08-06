"""Drives the deterministic "Bench B3 overheating" story (PLAN.md,
"Demo replay mode") through the REAL orchestrator/agent pipeline rather
than faking the output -- so the live demo and the recorded script are
guaranteed to produce the same shape of result. `scripts/run_demo_scenario.py`
is a thin CLI wrapper around this.
"""

from __future__ import annotations

import time

from app.contracts import RecoveryPlanStatus
from app.orchestrator import Orchestrator

BENCH_ID = "B3"


class DemoService:
    def __init__(self, orchestrator: Orchestrator) -> None:
        self._o = orchestrator

    def run_bench_b3_overheating(self, step_delay_seconds: float = 0.0) -> dict:
        """Runs the full scripted story end-to-end and returns every
        artifact produced, in order, for the caller to inspect or dump
        as demo_data (see `scripts/run_demo_scenario.py`)."""
        o = self._o
        o.reset()

        log: list[str] = []

        def note(msg: str) -> None:
            log.append(msg)
            if step_delay_seconds:
                time.sleep(step_delay_seconds)

        note(f"Bench {BENCH_ID} starts healthy")
        o.inject_sensor_anomaly(BENCH_ID, temperature_c=24.0, humidity_pct=40.0, motion=False)

        note("Temperature rises to 41.2C")
        o.inject_sensor_anomaly(BENCH_ID, temperature_c=41.2, humidity_pct=38.0)

        note("Pipeline #4421 times out")
        o.inject_log_failure(BENCH_ID, event_type="timeout")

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
        recovery_plan = o.store.get_recovery_plan(incident.incident_id)
        recovery_plan = o.agent4.authorize(recovery_plan)
        o.store.save_recovery_plan(recovery_plan)

        note("LabMate simulates cooldown and pipeline rerun")
        while recovery_plan.status == RecoveryPlanStatus.IN_PROGRESS:
            recovery_plan = o.agent4.execute_next_step(recovery_plan)
            o.store.save_recovery_plan(recovery_plan)

        note("Recovery succeeds" if recovery_plan.final_result == "recovered" else "Recovery did not complete")

        note("User confirms recommendation was correct")
        feedback = o.learning_service.submit_feedback(
            incident.incident_id,
            recommendation_correct=True,
            final_resolution=report.recommended_fix if report else "Cooling fan replaced and airflow path cleaned.",
        )

        note("Incident memory updates and bench health score improves")
        bench_health = o.health_service.recompute(BENCH_ID)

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
        }
