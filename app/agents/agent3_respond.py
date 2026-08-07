"""Agent 3 -- Respond.

Turns a `RootCauseReport` into a `ResponsePlan`: a dashboard alert, a
drafted Jira ticket, a Slack alert, an LED/buzzer actuation matching
severity, and (for critical incidents only) a recovery-plan request that
Agent 4 picks up. Every integration goes through its Client wrapper, so
a missing credential or unreachable service degrades to a mock action
instead of failing the response.
"""

from __future__ import annotations

import threading

from app.config import Settings
from app.contracts import IncidentEvent, ResponseAction, ResponsePlan, RootCauseReport, Severity, utcnow
from app.integrations.actuator_client import ActuatorClient
from app.integrations.jira_client import JiraClient
from app.integrations.slack_client import SlackClient

_LED_BY_SEVERITY = {
    Severity.CRITICAL: "red",
    Severity.FAILURE: "red",
    Severity.WARNING: "yellow",
    Severity.INFO: "green",
}


def _humidity_pct(incident: IncidentEvent) -> float | None:
    physical = incident.signals.get("physical")
    return physical.get("humidity_pct") if physical else None


class Agent3Responder:
    def __init__(
        self,
        jira_client: JiraClient,
        slack_client: SlackClient,
        actuator_client: ActuatorClient,
        settings: Settings,
    ) -> None:
        self._jira = jira_client
        self._slack = slack_client
        self._actuator = actuator_client
        self._settings = settings
        self._buzzer_off_timer: threading.Timer | None = None

    def respond(self, incident: IncidentEvent, report: RootCauseReport) -> ResponsePlan:
        timeline: list[str] = []
        actions: list[ResponseAction] = []

        def stamp(label: str) -> None:
            timeline.append(f"{utcnow().isoformat()} {label}")

        stamp("root_cause_found")

        actions.append(
            ResponseAction(
                type="dashboard_alert",
                status="sent",
                detail={"summary": f"Bench {incident.bench_id}: {report.root_cause}"},
            )
        )

        led_color = _LED_BY_SEVERITY.get(incident.severity, "green")
        led_result = self._actuator.set_led(led_color)
        actions.append(ResponseAction(type="arduino_led", status=led_result["status"], detail=led_result))

        # Buzzer is driven purely by the humidity_buzzer_threshold_pct
        # (~80%) crossing, not by severity in general -- a CRITICAL incident
        # correlating a merely-warm bench (just above humidity_threshold_pct,
        # 60%) with an unrelated pipeline failure would otherwise trip the
        # audible alarm well before things are actually dangerous. Any
        # reading above this threshold is already >= humidity_critical_
        # threshold_pct too, so it always lands CRITICAL/red-LED on its own.
        #
        # It's a fixed-duration pulse (buzzer_pulse_seconds), not a
        # persistent on/off tied to the incident's lifecycle: this app
        # polls every ~0.5s, so a state that just tracks "is this still
        # above threshold" can flip on and back off within a fraction of a
        # second -- too fast to actually hear -- or stay on indefinitely
        # depending on whatever happens next. A timed pulse always sounds
        # for the same audible duration, full stop.
        humidity_pct = _humidity_pct(incident)
        humidity_buzzer_trip = (
            humidity_pct is not None and humidity_pct >= self._settings.humidity_buzzer_threshold_pct
        )
        if humidity_buzzer_trip:
            buzzer_result = self._actuator.set_buzzer(True)
            self._pulse_buzzer_off()
        else:
            if self._buzzer_off_timer is not None:
                self._buzzer_off_timer.cancel()
                self._buzzer_off_timer = None
            buzzer_result = self._actuator.set_buzzer(False)
        actions.append(ResponseAction(type="arduino_buzzer", status=buzzer_result["status"], detail=buzzer_result))
        stamp("response_dispatched")

        ticket = self._jira.create_ticket(incident, report)
        actions.append(ResponseAction(type="jira_ticket", status=ticket["status"], detail=ticket))

        slack_result = self._slack.send_alert(incident, report)
        actions.append(ResponseAction(type="slack_alert", status=slack_result["status"], detail=slack_result))

        if incident.severity == Severity.CRITICAL:
            actions.append(ResponseAction(type="recovery_request", status="requested", detail={}))
        else:
            actions.append(
                ResponseAction(
                    type="recovery_request",
                    status="skipped",
                    detail={"reason": f"severity '{incident.severity.value}' does not require autonomous recovery"},
                )
            )
        stamp("response_complete")

        return ResponsePlan(incident_id=incident.incident_id, actions=actions, timeline=timeline)

    def _pulse_buzzer_off(self) -> None:
        """(Re)schedule turning the buzzer off buzzer_pulse_seconds from
        now. Cancels any timer already pending so a fresh trigger while
        one pulse is still sounding extends it into one continuous beep
        instead of a stale timer cutting the new pulse short."""
        if self._buzzer_off_timer is not None:
            self._buzzer_off_timer.cancel()
        timer = threading.Timer(self._settings.buzzer_pulse_seconds, self._actuator.set_buzzer, args=(False,))
        timer.daemon = True
        timer.start()
        self._buzzer_off_timer = timer
