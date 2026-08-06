"""Slack boundary. Same primary-with-mock-fallback shape as
jira_client.py -- see that module's docstring for the rationale.

The real provider posts to a Slack Incoming Webhook -- unlike Teams,
Slack has not retired classic Incoming Webhooks, so this is just a plain
POST to a webhook URL with no OAuth app/bot token needed.
"""

from __future__ import annotations

import logging
from typing import Protocol

import httpx

from app.config import Settings
from app.contracts import IncidentEvent, RootCauseReport

logger = logging.getLogger("labmate.slack")


class SlackProvider(Protocol):
    name: str

    def send_alert(self, incident: IncidentEvent, report: RootCauseReport) -> dict: ...


class MockSlackProvider:
    name = "mock"

    def __init__(self) -> None:
        self._sent: list[dict] = []

    def send_alert(self, incident: IncidentEvent, report: RootCauseReport) -> dict:
        message = (
            f":rotating_light: *Bench {incident.bench_id}* ({incident.severity.value}) -- {report.root_cause}. "
            f"Suggested fix: {report.recommended_fix}"
        )
        payload = {"status": "sent", "channel": "#lab-incidents", "message": message}
        self._sent.append(payload)
        return payload


class RealSlackProvider:
    name = "real"

    def __init__(self, settings: Settings) -> None:
        if not settings.slack_webhook_url:
            raise RuntimeError("SLACK_MODE=real requires SLACK_WEBHOOK_URL")
        self._webhook_url = settings.slack_webhook_url
        self._client = httpx.Client(timeout=10.0)

    def send_alert(self, incident: IncidentEvent, report: RootCauseReport) -> dict:
        message = (
            f":rotating_light: Bench {incident.bench_id} ({incident.severity.value}) -- {report.root_cause}. "
            f"Suggested fix: {report.recommended_fix}"
        )
        response = self._client.post(self._webhook_url, json={"text": message})
        response.raise_for_status()
        return {"status": "sent", "channel": "webhook", "message": message}


def get_slack_provider(settings: Settings) -> SlackProvider:
    if settings.slack_mode == "real":
        return RealSlackProvider(settings)
    return MockSlackProvider()


class SlackClient:
    def __init__(self, settings: Settings) -> None:
        try:
            self._primary: SlackProvider = get_slack_provider(settings)
        except Exception as exc:
            logger.warning("primary Slack provider unavailable (%s); using mock", exc)
            self._primary = MockSlackProvider()
        self._fallback = MockSlackProvider()

    def send_alert(self, incident: IncidentEvent, report: RootCauseReport) -> dict:
        try:
            result = self._primary.send_alert(incident, report)
            logger.info("slack_alert provider=%s status=%s", self._primary.name, result["status"])
            return result
        except Exception as exc:
            logger.warning("slack_alert provider=%s failed (%s); falling back to mock", self._primary.name, exc)
            return self._fallback.send_alert(incident, report)
