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
