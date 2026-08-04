"""Agent 4 -- Recover.

Generates a `RecoveryPlan` for critical incidents and executes it one
step at a time (`pause -> cooldown -> rerun -> verify -> close`), each
step advanced by its own API call so the dashboard can animate progress
rather than jumping straight to "done". Real physical output is limited
to the LED/buzzer going back to green/off on successful closure --
everything else here is a deterministic simulation, matching PLAN.md's
"safe simulated workflow" requirement.
"""

from __future__ import annotations

from app.contracts import (
    IncidentEvent,
    RecoveryPlan,
    RecoveryPlanStatus,
    RecoveryStep,
    RecoveryStepStatus,
    utcnow,
)
from app.integrations.actuator_client import ActuatorClient

_STEP_DEFS: tuple[tuple[int, str, str], ...] = (
    (1, "pause_pipeline", "Pause affected test run"),
    (2, "wait_for_cooldown", "Wait for cooldown"),
    (3, "rerun_pipeline", "Rerun failed pipeline"),
    (4, "verify_result", "Verify pipeline result"),
    (5, "close_incident", "Close incident if successful"),
)

_STEP_DETAIL: dict[str, str] = {
    "pause_pipeline": "Pipeline paused; no further test iterations will start on this bench.",
    "wait_for_cooldown": "Simulated cooldown complete; bench temperature decayed back under threshold.",
    "rerun_pipeline": "Pipeline rerun triggered; deterministic simulated pass.",
    "verify_result": "Verification complete: rerun finished with no errors.",
    "close_incident": "Incident marked resolved; bench returned to a healthy state.",
}


class Agent4Recovery:
    def __init__(self, actuator_client: ActuatorClient) -> None:
        self._actuator = actuator_client

    def create_plan(self, incident: IncidentEvent, requires_human_approval: bool = True) -> RecoveryPlan:
        steps = [RecoveryStep(step=n, action=action, label=label) for n, action, label in _STEP_DEFS]
        return RecoveryPlan(incident_id=incident.incident_id, requires_human_approval=requires_human_approval, steps=steps)

    def authorize(self, plan: RecoveryPlan) -> RecoveryPlan:
        if plan.status != RecoveryPlanStatus.AWAITING_AUTHORIZATION:
            return plan
        plan.status = RecoveryPlanStatus.IN_PROGRESS
        plan.updated_at = utcnow()
        return plan

    def execute_next_step(self, plan: RecoveryPlan) -> RecoveryPlan:
        """Advances exactly one pending step. No-op if the plan hasn't
        been authorized yet, or every step is already done."""
        if plan.status not in (RecoveryPlanStatus.IN_PROGRESS,):
            return plan

        step = next((s for s in plan.steps if s.status == RecoveryStepStatus.PENDING), None)
        if step is None:
            plan.status = RecoveryPlanStatus.SUCCEEDED
            plan.updated_at = utcnow()
            return plan

        step.status = RecoveryStepStatus.RUNNING
        step.started_at = utcnow()
        step.detail = _STEP_DETAIL[step.action]

        if step.action == "close_incident":
            self._actuator.set_led("green")
            self._actuator.set_buzzer(False)
            plan.final_result = "recovered"

        step.status = RecoveryStepStatus.DONE
        step.completed_at = utcnow()

        plan.updated_at = utcnow()
        if all(s.status == RecoveryStepStatus.DONE for s in plan.steps):
            plan.status = RecoveryPlanStatus.SUCCEEDED
        return plan
