"""Wires every component together and runs Agents 1-4 in sequence per
incident. This is the one place that knows about all four agents, both
sources, and every integration -- everything else (main.py, tests,
demo_service.py) depends on `Orchestrator`, never on the pieces inside
it directly.
"""

from __future__ import annotations

import logging

from app.agents.agent1_detect import Agent1Detector
from app.agents.agent2_investigate import Agent2Investigator
from app.agents.agent3_respond import Agent3Responder
from app.agents.agent4_recover import Agent4Recovery
from app.config import Settings
from app.contracts import (
    DeviceStatus,
    IncidentEvent,
    LogEvent,
    RecoveryPlanStatus,
    SensorReading,
    Severity,
    utcnow,
)
from app.integrations.actuator_client import ActuatorClient
from app.integrations.jira_client import JiraClient
from app.integrations.llm_client import LLMClient
from app.integrations.slack_client import SlackClient
from app.rag.faiss_store import build_index
from app.services.health_score import HealthScoreService
from app.services.learning_service import LearningService
from app.sources.log_source import get_log_source
from app.sources.sensor_source import get_sensor_source
from app.store.incident_store import IncidentStore

logger = logging.getLogger("labmate.orchestrator")

BENCH_IDS = ("B1", "B2", "B3")
_INCIDENT_COOLDOWN_SECONDS = 60.0


class Orchestrator:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.store = IncidentStore(settings.db_path)

        self.sensor_source = get_sensor_source(settings)
        self.log_source = get_log_source(settings)

        self.index = build_index(settings)
        self.llm_client = LLMClient(settings)
        self.jira_client = JiraClient(settings)
        self.slack_client = SlackClient(settings)
        self.actuator_client = ActuatorClient(settings)

        self.agent1 = Agent1Detector(settings)
        self.agent2 = Agent2Investigator(settings, self.index, self.llm_client)
        self.agent3 = Agent3Responder(self.jira_client, self.slack_client, self.actuator_client)
        self.agent4 = Agent4Recovery(self.actuator_client)

        self.health_service = HealthScoreService(self.store)
        self.learning_service = LearningService(settings, self.store, self.index)

        self._last_incident_at: dict[str, float] = {}

        self._register_devices()
        self.health_service.recompute_all(list(BENCH_IDS))

    # -- device roster ------------------------------------------------------

    def _register_devices(self) -> None:
        s = self.settings
        devices = [
            DeviceStatus(
                device_id="arduino-unoq",
                display_name="Arduino UNO Q",
                type="sensor_node",
                status="simulated" if s.sensor_source == "simulated" else "online",
                role="Streams bench temperature/humidity/motion; drives LED + buzzer",
                mode=s.sensor_source,
            ),
            DeviceStatus(
                device_id="ai-pc",
                display_name="AI PC (this host)",
                type="compute",
                status="online",
                role="Runs Agents 1-4, orchestration, dashboard backend",
                mode="real",
            ),
            DeviceStatus(
                device_id="cirrascale-llm",
                display_name=f"Cirrascale AI Suite ({s.inference_cloud_model})",
                type="llm_provider",
                status="online" if s.llm_backend == "cirrascale" else "simulated",
                role="Grounded root-cause reasoning (Agent 2) and response drafting (Agent 3)",
                mode="real" if s.llm_backend == "cirrascale" else "simulated",
            ),
            DeviceStatus(
                device_id="cloud-ai-100",
                display_name="Qualcomm Cloud AI 100",
                type="cloud_accelerator",
                status="simulated",
                role="Deferred deep-reasoning pass (stretch goal, not wired yet)",
                mode="simulated",
            ),
            DeviceStatus(
                device_id="web-dashboard",
                display_name="GitHub Web Dashboard",
                type="dashboard",
                status="online",
                role="Live + demo-replay command center",
                mode="real",
            ),
            DeviceStatus(
                device_id="actuator",
                display_name="LED / Buzzer Actuator",
                type="actuator",
                status="simulated" if s.actuator_mode == "simulated" else "online",
                role="Physical incident signaling",
                mode=s.actuator_mode,
            ),
        ]
        for device in devices:
            self.store.save_device(device)

    # -- main loop ------------------------------------------------------------

    def tick(self) -> list[IncidentEvent]:
        """Advances both sources one step, persists everything, and runs
        the full agent pipeline for any newly detected incident."""
        new_incidents: list[IncidentEvent] = []

        readings = self.sensor_source.tick()
        for reading in readings:
            self.store.save_sensor_reading(reading)

        logs = self.log_source.tick()
        for log in logs:
            self.store.save_log_event(log)

        for reading in readings:
            incident = self._evaluate_reading(reading)
            if incident is not None:
                new_incidents.append(incident)

        return new_incidents

    def _evaluate_reading(self, reading: SensorReading) -> IncidentEvent | None:
        s = self.settings
        now_ts = reading.timestamp.timestamp()
        last = self._last_incident_at.get(reading.bench_id)
        if last is not None and now_ts - last < _INCIDENT_COOLDOWN_SECONDS:
            return None  # cooldown: don't spam a new incident every tick for an ongoing anomaly

        recent_logs: list[LogEvent] = [
            log
            for log in self.store.list("log_event", LogEvent, bench_id=reading.bench_id)
            if abs((reading.timestamp - log.timestamp).total_seconds()) <= s.correlation_window_seconds
        ]

        result = self.agent1.detect(reading, recent_logs)
        if result is None:
            return None

        incident, explanation = result
        self._last_incident_at[reading.bench_id] = now_ts
        self.run_pipeline(incident, explanation)
        return incident

    def run_pipeline(self, incident: IncidentEvent, explanation) -> None:
        """Agent 1's output -> persist -> Agent 2 -> Agent 3 -> (Agent 4
        plan, if critical) -> refreshed bench health. Extracted from
        `_evaluate_reading` so `demo_service.py` can drive the exact same
        pipeline from scripted inputs instead of the live sources."""
        self.store.save_incident(incident)
        self.store.save_explanation(explanation)
        logger.info("incident_detected id=%s bench=%s severity=%s", incident.incident_id, incident.bench_id, incident.severity.value)

        report = self.agent2.investigate(incident, explanation)
        self.store.save_root_cause_report(report)

        response_plan = self.agent3.respond(incident, report)
        self.store.save_response_plan(response_plan)

        if incident.severity == Severity.CRITICAL:
            recovery_plan = self.agent4.create_plan(incident)
            self.store.save_recovery_plan(recovery_plan)

        self.health_service.recompute(incident.bench_id)

    def inject_sensor_anomaly(self, bench_id: str, **kwargs) -> SensorReading:
        reading = self.sensor_source.inject_anomaly(bench_id, **kwargs)
        self.store.save_sensor_reading(reading)
        return reading

    def inject_log_failure(self, bench_id: str, event_type: str = "timeout") -> LogEvent:
        event = self.log_source.inject_failure(bench_id, event_type)
        self.store.save_log_event(event)
        return event

    def reset(self) -> None:
        self.store.delete_all()
        self._last_incident_at.clear()
        self._register_devices()
        self.health_service.recompute_all(list(BENCH_IDS))
