"""Agent 3 must always produce the documented action set, use the
right LED color/buzzer for severity, and only request recovery for
critical incidents."""

from __future__ import annotations

import pytest

from app.agents.agent3_respond import Agent3Responder
from app.contracts import IncidentEvent, RootCauseReport, Severity
from app.integrations.actuator_client import ActuatorClient
from app.integrations.jira_client import JiraClient
from app.integrations.slack_client import SlackClient


def make_responder(settings):
    actuator = ActuatorClient(settings)
    responder = Agent3Responder(JiraClient(settings), SlackClient(settings), actuator, settings)
    return responder, actuator


def make_report(incident_id: str) -> RootCauseReport:
    return RootCauseReport(
        incident_id=incident_id, root_cause="Cooling fan degradation", confidence=0.8, recommended_fix="Replace fan"
    )


@pytest.mark.parametrize(
    "severity,expected_led,expected_buzzer,expects_recovery",
    [
        # A CRITICAL incident with no humidity signal at all (e.g. a
        # temperature/digital-failure correlation) still lights the red LED,
        # but the buzzer is reserved for humidity actually crossing
        # humidity_buzzer_threshold_pct -- see test_buzzer_sounds_when_...
        # below for that case.
        (Severity.CRITICAL, "red", False, True),
        (Severity.WARNING, "yellow", False, False),
        (Severity.FAILURE, "red", False, False),
    ],
)
def test_response_matches_severity(settings, severity, expected_led, expected_buzzer, expects_recovery):
    responder, actuator = make_responder(settings)
    incident = IncidentEvent(bench_id="B3", severity=severity)
    report = make_report(incident.incident_id)

    plan = responder.respond(incident, report)

    action_types = {a.type for a in plan.actions}
    assert "dashboard_alert" in action_types
    assert "jira_ticket" in action_types
    assert "slack_alert" in action_types
    assert "recovery_request" in action_types

    recovery_action = next(a for a in plan.actions if a.type == "recovery_request")
    assert (recovery_action.status == "requested") == expects_recovery

    assert actuator._primary.led_color == expected_led
    assert actuator._primary.buzzer_on == expected_buzzer


def test_buzzer_sounds_when_humidity_crosses_its_own_threshold(settings):
    """The buzzer must sound above humidity_buzzer_threshold_pct (80%)
    even for an incident that isn't itself classified CRITICAL, so a
    change to the severity thresholds can never silently mute the
    audible alarm at extreme humidity."""
    responder, actuator = make_responder(settings)
    incident = IncidentEvent(
        bench_id="B3",
        severity=Severity.WARNING,
        signals={"physical": {"temperature_c": 25.0, "humidity_pct": 90.0, "threshold_c": settings.temperature_threshold_c}},
    )
    report = make_report(incident.incident_id)

    responder.respond(incident, report)

    assert actuator._primary.buzzer_on is True


def test_buzzer_sounds_at_exactly_its_threshold(settings):
    """A reading that reaches the threshold exactly must still trip the
    buzzer -- a strict `>` previously meant hitting the target number on
    the nose (rather than going a fraction past it) silently didn't
    count, which reads as "the buzzer just doesn't work" to anyone
    watching a live number climb toward the configured value."""
    responder, actuator = make_responder(settings)
    incident = IncidentEvent(
        bench_id="B3",
        severity=Severity.WARNING,
        signals={
            "physical": {
                "temperature_c": 25.0,
                "humidity_pct": settings.humidity_buzzer_threshold_pct,
                "threshold_c": settings.temperature_threshold_c,
            }
        },
    )
    report = make_report(incident.incident_id)

    responder.respond(incident, report)

    assert actuator._primary.buzzer_on is True


def test_buzzer_turns_itself_off_after_its_pulse_duration(settings):
    """The buzzer is a fixed-length pulse, not a persistent on/off state
    tied to the incident's lifecycle -- it must turn itself back off on
    its own after buzzer_pulse_seconds, without any further response
    cycle needed."""
    import time

    pulse_settings = settings.model_copy(update={"buzzer_pulse_seconds": 0.05})
    responder, actuator = make_responder(pulse_settings)
    incident = IncidentEvent(
        bench_id="B3",
        severity=Severity.WARNING,
        signals={"physical": {"temperature_c": 25.0, "humidity_pct": 90.0, "threshold_c": settings.temperature_threshold_c}},
    )
    report = make_report(incident.incident_id)

    responder.respond(incident, report)
    assert actuator._primary.buzzer_on is True, "buzzer must sound immediately"

    time.sleep(0.2)
    assert actuator._primary.buzzer_on is False, "buzzer must turn itself off after the pulse duration"


def test_buzzer_retrigger_extends_the_pulse_instead_of_cutting_it_short(settings):
    """A second trigger while a pulse is still sounding must extend the
    on-time, not have the first pulse's now-stale off-timer cut the new
    one short."""
    import time

    pulse_settings = settings.model_copy(update={"buzzer_pulse_seconds": 0.15})
    responder, actuator = make_responder(pulse_settings)

    def trigger():
        incident = IncidentEvent(
            bench_id="B3",
            severity=Severity.WARNING,
            signals={"physical": {"temperature_c": 25.0, "humidity_pct": 90.0, "threshold_c": settings.temperature_threshold_c}},
        )
        responder.respond(incident, make_report(incident.incident_id))

    trigger()
    time.sleep(0.1)
    trigger()  # re-trigger before the first pulse's 0.15s would have elapsed
    time.sleep(0.1)
    assert actuator._primary.buzzer_on is True, "the retrigger should have extended the pulse past 0.2s total"

    time.sleep(0.15)
    assert actuator._primary.buzzer_on is False


def test_buzzer_stays_off_below_its_threshold_for_a_non_critical_incident(settings):
    responder, actuator = make_responder(settings)
    incident = IncidentEvent(
        bench_id="B3",
        severity=Severity.WARNING,
        signals={"physical": {"temperature_c": 25.0, "humidity_pct": 65.0, "threshold_c": settings.temperature_threshold_c}},
    )
    report = make_report(incident.incident_id)

    responder.respond(incident, report)

    assert actuator._primary.buzzer_on is False


def test_jira_ticket_is_drafted_with_a_realistic_id(settings):
    responder, _ = make_responder(settings)
    incident = IncidentEvent(bench_id="B3", severity=Severity.CRITICAL)
    report = make_report(incident.incident_id)

    plan = responder.respond(incident, report)

    jira_action = next(a for a in plan.actions if a.type == "jira_ticket")
    assert jira_action.status == "drafted"
    assert jira_action.detail["ticket_id"].startswith("LAB-")


# ---------------------------------------------------------------------------
# Regression test for bug #9
# ---------------------------------------------------------------------------


def test_bug9_buzzer_action_is_labeled_arduino_buzzer(settings):
    """Bug #9 regression: the buzzer ResponseAction must have type='arduino_buzzer',
    not 'arduino_led' (copy-paste bug). Both LED and buzzer must be distinguishable."""
    responder, _ = make_responder(settings)
    incident = IncidentEvent(bench_id="B3", severity=Severity.CRITICAL)
    report = make_report(incident.incident_id)

    plan = responder.respond(incident, report)

    action_types = [a.type for a in plan.actions]
    assert "arduino_led" in action_types, "LED action must be present"
    assert "arduino_buzzer" in action_types, "buzzer action must be labeled arduino_buzzer, not arduino_led"
    # Must be exactly one of each -- not two arduino_led entries
    assert action_types.count("arduino_led") == 1
    assert action_types.count("arduino_buzzer") == 1
