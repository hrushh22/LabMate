"""Agent 4's recovery workflow: create -> authorize -> step through all
five steps -> succeed, with the actuator reset to green/off on closure.
A plan must not advance before authorization."""

from __future__ import annotations

from app.agents.agent4_recover import Agent4Recovery
from app.contracts import IncidentEvent, RecoveryPlanStatus, RecoveryStepStatus, Severity
from app.integrations.actuator_client import ActuatorClient


def test_recovery_plan_has_five_ordered_steps(settings):
    agent4 = Agent4Recovery(ActuatorClient(settings))
    incident = IncidentEvent(bench_id="B3", severity=Severity.CRITICAL)

    plan = agent4.create_plan(incident)

    assert plan.status == RecoveryPlanStatus.AWAITING_AUTHORIZATION
    assert [s.action for s in plan.steps] == [
        "pause_pipeline",
        "wait_for_cooldown",
        "rerun_pipeline",
        "verify_result",
        "close_incident",
    ]
    assert all(s.status == RecoveryStepStatus.PENDING for s in plan.steps)


def test_steps_do_not_advance_before_authorization(settings):
    agent4 = Agent4Recovery(ActuatorClient(settings))
    incident = IncidentEvent(bench_id="B3", severity=Severity.CRITICAL)
    plan = agent4.create_plan(incident)

    plan = agent4.execute_next_step(plan)

    assert plan.status == RecoveryPlanStatus.AWAITING_AUTHORIZATION
    assert all(s.status == RecoveryStepStatus.PENDING for s in plan.steps)


def test_full_recovery_succeeds_and_resets_actuator(settings):
    actuator = ActuatorClient(settings)
    actuator.set_led("red")
    actuator.set_buzzer(True)
    agent4 = Agent4Recovery(actuator)
    incident = IncidentEvent(bench_id="B3", severity=Severity.CRITICAL)

    plan = agent4.create_plan(incident)
    plan = agent4.authorize(plan)
    assert plan.status == RecoveryPlanStatus.IN_PROGRESS

    for _ in range(len(plan.steps)):
        plan = agent4.execute_next_step(plan)

    assert plan.status == RecoveryPlanStatus.SUCCEEDED
    assert plan.final_result == "recovered"
    assert all(s.status == RecoveryStepStatus.DONE for s in plan.steps)
    assert actuator._primary.led_color == "green"
    assert actuator._primary.buzzer_on is False


def test_extra_steps_after_completion_are_a_no_op(settings):
    agent4 = Agent4Recovery(ActuatorClient(settings))
    incident = IncidentEvent(bench_id="B3", severity=Severity.CRITICAL)
    plan = agent4.authorize(agent4.create_plan(incident))
    for _ in range(len(plan.steps) + 3):  # run well past completion
        plan = agent4.execute_next_step(plan)

    assert plan.status == RecoveryPlanStatus.SUCCEEDED
