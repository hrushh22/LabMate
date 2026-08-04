"""Jira boundary. No real Jira access exists for this project (PLAN.md),
so `MockJiraProvider` -- realistic ticket IDs, in-memory ticket log -- is
the default and the only one exercised in tests. `RealJiraProvider` is
wired for when/if credentials show up, behind the same interface.
"""

from __future__ import annotations

import itertools
import logging
from typing import Protocol

import httpx

from app.config import Settings
from app.contracts import IncidentEvent, RootCauseReport

logger = logging.getLogger("labmate.jira")


class JiraProvider(Protocol):
    name: str

    def create_ticket(self, incident: IncidentEvent, report: RootCauseReport) -> dict: ...


class MockJiraProvider:
    name = "mock"
    _counter = itertools.count(231)

    def __init__(self) -> None:
        self._created: list[dict] = []

    def create_ticket(self, incident: IncidentEvent, report: RootCauseReport) -> dict:
        ticket = {
            "ticket_id": f"LAB-{next(self._counter)}",
            "status": "drafted",
            "summary": f"[{incident.severity.value.upper()}] Bench {incident.bench_id}: {report.root_cause}",
            "url": None,
        }
        self._created.append(ticket)
        return ticket


class RealJiraProvider:
    name = "real"

    def __init__(self, settings: Settings) -> None:
        if not (settings.jira_base_url and settings.jira_api_token):
            raise RuntimeError("JIRA_MODE=real requires JIRA_BASE_URL and JIRA_API_TOKEN")
        self._settings = settings
        self._client = httpx.Client(
            base_url=settings.jira_base_url,
            headers={"Authorization": f"Bearer {settings.jira_api_token}"},
            timeout=10.0,
        )

    def create_ticket(self, incident: IncidentEvent, report: RootCauseReport) -> dict:
        response = self._client.post(
            "/rest/api/2/issue",
            json={
                "fields": {
                    "project": {"key": self._settings.jira_project_key},
                    "summary": f"[{incident.severity.value.upper()}] Bench {incident.bench_id}: {report.root_cause}",
                    "description": report.recommended_fix,
                    "issuetype": {"name": "Bug"},
                }
            },
        )
        response.raise_for_status()
        body = response.json()
        return {"ticket_id": body["key"], "status": "created", "url": body.get("self")}


def get_jira_provider(settings: Settings) -> JiraProvider:
    if settings.jira_mode == "real":
        return RealJiraProvider(settings)
    return MockJiraProvider()


class JiraClient:
    """Tries the configured provider, falls back to mock on any failure."""

    def __init__(self, settings: Settings) -> None:
        try:
            self._primary: JiraProvider = get_jira_provider(settings)
        except Exception as exc:
            logger.warning("primary Jira provider unavailable (%s); using mock", exc)
            self._primary = MockJiraProvider()
        self._fallback = MockJiraProvider()

    def create_ticket(self, incident: IncidentEvent, report: RootCauseReport) -> dict:
        try:
            ticket = self._primary.create_ticket(incident, report)
            logger.info("jira_ticket provider=%s ticket_id=%s", self._primary.name, ticket["ticket_id"])
            return ticket
        except Exception as exc:
            logger.warning("jira_ticket provider=%s failed (%s); falling back to mock", self._primary.name, exc)
            return self._fallback.create_ticket(incident, report)
