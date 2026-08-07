"""Wires every component together and runs Agents 1-4 in sequence per
incident. This is the one place that knows about all four agents, both
sources, and every integration -- everything else (main.py, tests,
demo_service.py) depends on `Orchestrator`, never on the pieces inside
it directly.
"""

from __future__ import annotations

import logging
import threading
import time

from app.agents.agent1_detect import Agent1Detector
from app.agents.agent2_investigate import Agent2Investigator
from app.agents.agent3_respond import Agent3Responder
from app.agents.agent4_recover import Agent4Recovery
from app.config import Settings
from app.contracts import (
    DeviceStatus,
    IncidentEvent,
    IncidentExplanation,
    LogEvent,
    PredictionEventType,
    RecoveryPlan,
    RecoveryPlanStatus,
    RootCauseReport,
    SensorReading,
    SimilarIncident,
    Severity,
    TestOutcome,
    TestRun,
    TestRunStatus,
    utcnow,
)
from app.integrations.actuator_client import ActuatorClient
from app.integrations.jira_client import JiraClient
from app.integrations.llm_client import LLMClient
from app.integrations.slack_client import SlackClient
from app.rag.faiss_store import build_index
from app.services.chat_service import ChatService
from app.services.health_score import HealthScoreService
from app.services.learning_service import LearningService
from app.services.prediction_service import PredictionService
from app.sources.log_source import SimulatedLogSource, get_log_source
from app.sources.sensor_source import RealSensorSource, SimulatedSensorSource, get_sensor_source
from app.store.incident_store import IncidentStore

logger = logging.getLogger("labmate.orchestrator")

BENCH_IDS = ("B1", "B2", "B3")
_INCIDENT_COOLDOWN_SECONDS = 60.0
_BACKGROUND_POLL_SECONDS = 0.5  # real-hardware polling interval -- tighter than the firmware's own 2s DHT sample cycle, so this is no longer the bottleneck

# Severity ordering for cooldown upgrade logic (higher index = higher severity)
_SEVERITY_RANK = {Severity.INFO: 0, Severity.WARNING: 1, Severity.FAILURE: 2, Severity.CRITICAL: 3}


def _pending_root_cause(
    incident: IncidentEvent, explanation: IncidentExplanation, similar_incidents: list[SimilarIncident]
) -> RootCauseReport:
    """Free, rule-based placeholder so Agent 3's response (dashboard alert,
    LED/buzzer, Jira/Slack drafts) can fire immediately for every incident
    without ever calling the LLM. `similar_incidents` IS populated here --
    plain vector-similarity search is local and free (no LLM call), so
    unlike the actual root-cause narrative there's no cost reason to gate
    it behind on-demand chat; it updates live the moment an incident
    fires. Only the LLM-written root_cause/recommended_fix stay on-demand
    -- see `ChatService.ask`."""
    return RootCauseReport(
        incident_id=incident.incident_id,
        root_cause=explanation.summary,
        confidence=0.0,
        similar_incidents=similar_incidents,
        recommended_fix="Not yet investigated -- ask LabMate chat about this incident for a grounded root cause and fix.",
        generated_by="pending",
    )


class Orchestrator:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.store = IncidentStore(settings.db_path)
        # FastAPI sync handlers run concurrently in a worker pool, and real
        # hardware adds a background polling thread.  Serialize compound
        # mutation -> prediction workflows so clients never see half-applied
        # context or duplicate/out-of-order recovery transitions.
        self._event_lock = threading.RLock()
        self.prediction_service = PredictionService(self.store, settings)

        # Bug #5 fix: wrap source construction the same way every other
        # integration does -- fall back to simulated on any failure so
        # SENSOR_SOURCE=real never crashes the server at startup.
        try:
            self.sensor_source = get_sensor_source(settings)
        except Exception as exc:
            logger.warning("sensor source unavailable (%s); falling back to simulated", exc)
            self.sensor_source = SimulatedSensorSource()
        try:
            self.log_source = get_log_source(settings)
        except Exception as exc:
            logger.warning("log source unavailable (%s); falling back to simulated", exc)
            self.log_source = SimulatedLogSource()

        self.index = build_index(settings)
        self.llm_client = LLMClient(settings)
        self.jira_client = JiraClient(settings)
        self.slack_client = SlackClient(settings)
        self.actuator_client = ActuatorClient(settings)

        self.agent1 = Agent1Detector(settings)
        self.agent2 = Agent2Investigator(settings, self.index, self.llm_client)
        self.agent3 = Agent3Responder(self.jira_client, self.slack_client, self.actuator_client, self.settings)
        self.agent4 = Agent4Recovery(self.actuator_client)

        self.health_service = HealthScoreService(self.store)
        self.learning_service = LearningService(settings, self.store, self.index)
        self.chat_service = ChatService(settings, self.index, self.llm_client, self.store)

        # Bug #4 fix: track (bench_id -> (timestamp, severity)) so a
        # higher-severity event can always break through the cooldown.
        self._last_incident_at: dict[str, tuple[float, Severity]] = {}
        # bench_id -> set of incident_ids currently considered "active".
        # A set, not a single id: multiple incidents can fire for the same
        # bench before it goes healthy again (e.g. a WARNING followed by an
        # unrelated digital FAILURE) -- a single-slot mapping silently
        # orphaned every incident but the most recent one, leaving them
        # stuck open forever since nothing ever closed them. Cleared the
        # moment a bench's reading goes back to healthy, which is what
        # drives the automatic all-clear below.
        #
        # Rebuilt from the store on every startup, not left empty -- this
        # is in-memory state, so a server restart while an incident was
        # still open would otherwise orphan it forever: invisible to this
        # process's tracking, but still genuinely open in the database,
        # permanently blocking the shared-LED all-clear and the health
        # score for that bench.
        self._active_incidents: dict[str, set[str]] = {}
        closed_ids = self.store.closed_incident_ids()
        for bench_id in BENCH_IDS:
            open_ids = {
                i.incident_id for i in self.store.list_incidents(bench_id=bench_id) if i.incident_id not in closed_ids
            }
            if open_ids:
                self._active_incidents[bench_id] = open_ids

        self._register_devices()
        self.health_service.recompute_all(list(BENCH_IDS))

        # Background polling: when real hardware is connected the dashboard
        # updates continuously without needing the "Run Investigation" button.
        # Only start if we actually got a real sensor source (not a fallback).
        self._stop_bg = threading.Event()
        self._bg_thread: threading.Thread | None = None
        if isinstance(self.sensor_source, RealSensorSource):
            self._start_background_poll()

    # -- background polling (real hardware mode) ----------------------------

    def _start_background_poll(self) -> None:
        def _loop() -> None:
            while not self._stop_bg.is_set():
                try:
                    self.tick()
                except Exception as exc:
                    logger.warning("background tick error: %s", exc)
                self._refresh_hardware_device_status()
                time.sleep(_BACKGROUND_POLL_SECONDS)

        self._bg_thread = threading.Thread(target=_loop, daemon=True, name="labmate-bg-poll")
        self._bg_thread.start()
        logger.info("background polling started interval=%.1fs", _BACKGROUND_POLL_SECONDS)

    def stop(self) -> None:
        """Cleanly stop the background polling thread (called on app shutdown)."""
        self._stop_bg.set()

    def _refresh_hardware_device_status(self) -> None:
        """Re-checks the real Arduino connection every poll and updates the
        dashboard's device roster accordingly, instead of leaving it frozen
        at whatever was true when the orchestrator started. Covers both the
        sensor node entry and the actuator entry, since they share one
        physical connection."""
        is_live = self.sensor_source.is_connected()
        new_status = "online" if is_live else "offline"

        device = self.store.get("device", "arduino-unoq", DeviceStatus)
        if device is not None and device.status != new_status:
            device.status = new_status
            if is_live:
                device.last_seen = utcnow()
            self.store.save_device(device)
            for bench_id in BENCH_IDS:
                self.prediction_service.refresh(
                    bench_id,
                    PredictionEventType.SENSOR_READING,
                    "Sensor device status changed",
                    f"Sensor device is {new_status}",
                )

        if self.settings.actuator_mode == "real":
            actuator = self.store.get("device", "actuator", DeviceStatus)
            if actuator is not None and actuator.status != new_status:
                actuator.status = new_status
                if is_live:
                    actuator.last_seen = utcnow()
                self.store.save_device(actuator)

    # -- device roster ------------------------------------------------------

    def _register_devices(self) -> None:
        s = self.settings
        # Bug fix: these three must reflect what actually got constructed,
        # not the raw config flag -- e.g. SENSOR_SOURCE=real with no board
        # plugged in falls back to simulated at startup (before the
        # background poll even exists to catch it later), and
        # LLM_BACKEND=cirrascale with no API key silently falls back to
        # mock. Trusting the config string alone left the dashboard showing
        # "online/real" forever in exactly those two cases.
        sensor_is_real = isinstance(self.sensor_source, RealSensorSource)
        actuator_is_real = self.actuator_client.active_provider_name == "arduino"

        active_llm = self.llm_client.active_provider_name
        llm_is_real = active_llm in ("cirrascale", "groq")
        llm_display_name = {
            "cirrascale": f"Cirrascale AI Suite ({s.inference_cloud_model})",
            "groq": f"Groq ({s.groq_model})",
        }.get(active_llm, "LLM Provider (mock)")

        devices = [
            DeviceStatus(
                device_id="arduino-unoq",
                display_name="Arduino UNO Q",
                type="sensor_node",
                status="online" if sensor_is_real else "simulated",
                role="Streams bench temperature/humidity/motion; drives LED + buzzer",
                mode="real" if sensor_is_real else "simulated",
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
                display_name=llm_display_name,
                type="llm_provider",
                status="online" if llm_is_real else "simulated",
                role="On-demand incident chat -- grounded (Jira/RAG) + capability (LLM) answers, called only when asked",
                mode="real" if llm_is_real else "simulated",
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
                status="online" if actuator_is_real else "simulated",
                role="Physical incident signaling",
                mode="real" if actuator_is_real else "simulated",
            ),
        ]
        for device in devices:
            self.store.save_device(device)

    # -- main loop ------------------------------------------------------------

    def tick(self) -> list[IncidentEvent]:
        """Advances both sources one step, persists everything, and runs
        the full agent pipeline for any newly detected incident."""
        with self._event_lock:
            new_incidents: list[IncidentEvent] = []

            readings = self.sensor_source.tick()
            for reading in readings:
                prior = self._latest_sensor_reading(reading.bench_id)
                self.store.save_sensor_reading(reading)
                temperature_crossed = reading.temperature_c >= self.settings.temperature_threshold_c and (
                    prior is None or prior.temperature_c < self.settings.temperature_threshold_c
                )
                humidity_crossed = reading.humidity_pct >= self.settings.humidity_threshold_pct and (
                    prior is None or prior.humidity_pct < self.settings.humidity_threshold_pct
                )
                threshold_crossed = temperature_crossed or humidity_crossed
                self.prediction_service.refresh(
                    reading.bench_id,
                    PredictionEventType.SENSOR_THRESHOLD if threshold_crossed else PredictionEventType.SENSOR_READING,
                    "Sensor threshold crossed" if threshold_crossed else "Sensor reading",
                    f"Temperature {reading.temperature_c:.1f} C; humidity {reading.humidity_pct:.1f}%",
                    reading.timestamp,
                )

            logs = self.log_source.tick()
            for log in logs:
                self.store.save_log_event(log)
                prediction_event_type = (
                    PredictionEventType.PIPELINE_WARNING
                    if log.event_type.lower() in ("warning", "warn")
                    else PredictionEventType.PIPELINE_FAILURE
                )
                self.prediction_service.refresh(
                    log.bench_id,
                    prediction_event_type,
                    "Pipeline warning" if prediction_event_type == PredictionEventType.PIPELINE_WARNING else "Pipeline failure",
                    f"Pipeline {log.pipeline_id} reported {log.event_type}",
                    log.timestamp,
                )

            for reading in readings:
                incident = self._evaluate_reading(reading)
                if incident is not None:
                    new_incidents.append(incident)

            return new_incidents

    def _evaluate_reading(self, reading: SensorReading) -> IncidentEvent | None:
        s = self.settings
        now_ts = reading.timestamp.timestamp()
        last = self._last_incident_at.get(reading.bench_id)

        # Bug #4 fix: peek at what Agent 1 would detect before applying
        # the cooldown, so a severity CHANGE always gets through -- only a
        # truly unchanged severity is suppressed as duplicate spam.
        #
        # This used to suppress on `<=` (same-or-lower), which silently ate
        # downgrades too: cooling from CRITICAL through WARNING back to
        # healthy would sit stuck on CRITICAL/red the whole way down (no
        # new incident, no LED update) until it finally hit fully healthy
        # and jumped straight to green, skipping the WARNING/yellow stage
        # entirely. A severity change is real information either
        # direction -- it just shouldn't re-fire for an unchanged reading.
        if last is not None and now_ts - last[0] < _INCIDENT_COOLDOWN_SECONDS:
            recent_logs_peek: list[LogEvent] = [
                log
                for log in self.store.list("log_event", LogEvent, bench_id=reading.bench_id)
                if abs((reading.timestamp - log.timestamp).total_seconds()) <= s.correlation_window_seconds
            ]
            peek = self.agent1.detect(reading, recent_logs_peek)
            if peek is None:
                self._maybe_clear_recovery(reading.bench_id)
                return None
            incoming_severity = peek[0].severity
            if _SEVERITY_RANK[incoming_severity] == _SEVERITY_RANK[last[1]]:
                return None  # unchanged severity within cooldown -- suppress duplicate spam

        recent_logs: list[LogEvent] = [
            log
            for log in self.store.list("log_event", LogEvent, bench_id=reading.bench_id)
            if abs((reading.timestamp - log.timestamp).total_seconds()) <= s.correlation_window_seconds
        ]

        result = self.agent1.detect(reading, recent_logs)
        if result is None:
            self._maybe_clear_recovery(reading.bench_id)
            return None

        incident, explanation = result
        self._last_incident_at[reading.bench_id] = (now_ts, incident.severity)

        # A new PHYSICAL-driven incident supersedes any earlier still-open
        # physical-driven incident for this bench -- e.g. cooling from
        # CRITICAL through WARNING is the same continuously-evolving
        # signal, not a new/different problem, and the old severity must
        # not keep counting as "open" once a newer reading has superseded
        # it (that's exactly what left Bench Health floored at CRITICAL
        # after the LED/Current Incident had already moved to WARNING).
        # Digital-only incidents (a discrete pipeline failure) are left
        # alone -- those aren't superseded just because the physical
        # reading changed; they're independent problems.
        if "physical" in incident.signals:
            still_open = self._active_incidents.get(reading.bench_id, set())
            for old_id in list(still_open):
                if old_id == incident.incident_id:
                    continue
                old_incident = self.store.get_incident(old_id)
                if old_incident is not None and "physical" in old_incident.signals:
                    self.store.mark_incident_closed(old_id)
                    still_open.discard(old_id)
                    self.prediction_service.refresh(
                        reading.bench_id,
                        PredictionEventType.INCIDENT_CLOSED,
                        "Incident superseded",
                        f"Incident {old_id} closed after the physical signal changed",
                        reading.timestamp,
                    )

        self._active_incidents.setdefault(reading.bench_id, set()).add(incident.incident_id)
        self.run_pipeline(incident, explanation)
        return incident

    def _maybe_clear_recovery(self, bench_id: str) -> None:
        """Called every time a bench's reading comes back clean (no physical
        or digital anomaly). If that bench had any active incidents, close
        ALL of them (a bench can accumulate more than one before going
        healthy again) and -- once EVERY bench is clean, since there's only
        one shared physical LED/buzzer across all (simulated) benches --
        reset the actuator back to green/off and recompute health. A no-op
        once already cleared, so this is cheap to call on every healthy
        tick."""
        with self._event_lock:
            incident_ids = self._active_incidents.pop(bench_id, None)
            if not incident_ids:
                return
            for incident_id in incident_ids:
                self.store.mark_incident_closed(incident_id)
                logger.info("incident_recovered id=%s bench=%s", incident_id, bench_id)
                self.prediction_service.refresh(
                    bench_id,
                    PredictionEventType.INCIDENT_CLOSED,
                    "Incident closed",
                    f"Incident {incident_id} closed after healthy readings returned",
                )
            if not self._active_incidents:
                self.actuator_client.set_led("green")
                self.actuator_client.set_buzzer(False)
            self.health_service.recompute(bench_id)

    def run_pipeline(self, incident: IncidentEvent, explanation) -> None:
        """Agent 1's output -> persist -> (free placeholder root cause) ->
        Agent 3 -> (Agent 4 plan, if critical) -> refreshed bench health.
        Extracted from `_evaluate_reading` so `demo_service.py` can drive the
        exact same pipeline from scripted inputs instead of the live sources.

        Agent 2's real LLM+RAG investigation is deliberately NOT run here --
        it's expensive and this path fires automatically for every detected
        anomaly. Real investigation only happens on demand via
        `ChatService.ask`, triggered by a human asking about a specific
        incident. `demo_service.py` calls `agent2.investigate` directly for
        its own scripted narrative, since that's a one-shot deliberate ask
        too, not automatic background firing."""
        with self._event_lock:
            self.store.save_incident(incident)
            self.store.save_explanation(explanation)
            logger.info("incident_detected id=%s bench=%s severity=%s", incident.incident_id, incident.bench_id, incident.severity.value)
            self.prediction_service.refresh(
                incident.bench_id,
                PredictionEventType.INCIDENT_OPENED,
                "Incident opened",
                f"{incident.severity.value.title()} incident {incident.incident_id} opened",
                incident.timestamp,
            )

            # RAG search alone (no LLM) is free -- run it immediately so
            # the "similar past incidents" panel updates live the moment
            # an incident fires, instead of waiting for a human to ask a
            # chat question. The narrative root_cause/recommended_fix
            # text stays the on-demand "pending" placeholder.
            query = self.agent2._build_query(incident, explanation)
            hits = self.index.search(query, top_k=self.settings.rag_top_k)
            similar_incidents = [
                SimilarIncident(
                    source=hit.record["source"],
                    ref_id=hit.record["id"],
                    title=hit.record["title"],
                    resolution=hit.record["resolution"],
                    similarity=round(hit.similarity, 3),
                )
                for hit in hits
            ]
            report = _pending_root_cause(incident, explanation, similar_incidents)
            self.store.save_root_cause_report(report)

            response_plan = self.agent3.respond(incident, report)
            self.store.save_response_plan(response_plan)

            if incident.severity == Severity.CRITICAL:
                recovery_plan = self.agent4.create_plan(incident)
                self.store.save_recovery_plan(recovery_plan)
                self.prediction_service.refresh(
                    incident.bench_id,
                    PredictionEventType.RECOVERY_UPDATED,
                    "Recovery plan created",
                    "Recovery is awaiting human authorization",
                )

            self.health_service.recompute(incident.bench_id)

    def inject_sensor_anomaly(self, bench_id: str, **kwargs) -> SensorReading:
        with self._event_lock:
            prior = self._latest_sensor_reading(bench_id)
            reading = self.sensor_source.inject_anomaly(bench_id, **kwargs)
            self.store.save_sensor_reading(reading)
            temperature_crossed = reading.temperature_c >= self.settings.temperature_threshold_c and (
                prior is None or prior.temperature_c < self.settings.temperature_threshold_c
            )
            humidity_crossed = reading.humidity_pct >= self.settings.humidity_threshold_pct and (
                prior is None or prior.humidity_pct < self.settings.humidity_threshold_pct
            )
            threshold_crossed = temperature_crossed or humidity_crossed
            self.prediction_service.refresh(
                bench_id,
                PredictionEventType.SENSOR_THRESHOLD if threshold_crossed else PredictionEventType.SENSOR_READING,
                "Sensor threshold crossed" if threshold_crossed else "Sensor reading",
                f"Temperature {reading.temperature_c:.1f} C; humidity {reading.humidity_pct:.1f}%",
                reading.timestamp,
            )
            return reading

    def _latest_sensor_reading(self, bench_id: str) -> SensorReading | None:
        readings = self.store.list("sensor_reading", SensorReading, bench_id=bench_id)
        if not readings:
            return None
        return max(readings, key=lambda item: item.timestamp)

    def inject_log_failure(
        self,
        bench_id: str,
        event_type: str = "timeout",
        pipeline_id: str | None = None,
    ) -> LogEvent:
        with self._event_lock:
            event = self.log_source.inject_failure(bench_id, event_type)
            if pipeline_id is not None:
                event = LogEvent.model_validate({**event.model_dump(), "pipeline_id": pipeline_id})
            self.store.save_log_event(event)
            prediction_event_type = (
                PredictionEventType.PIPELINE_WARNING
                if event.event_type.lower() in ("warning", "warn")
                else PredictionEventType.PIPELINE_FAILURE
            )
            self.prediction_service.refresh(
                bench_id,
                prediction_event_type,
                "Pipeline warning" if prediction_event_type == PredictionEventType.PIPELINE_WARNING else "Pipeline failure",
                f"Pipeline {event.pipeline_id} reported {event.event_type}",
                event.timestamp,
            )
            return event

    # -- serialized mutation facades ---------------------------------------

    def close_incident(self, incident_id: str) -> IncidentEvent:
        with self._event_lock:
            incident = self.store.get_incident(incident_id)
            if incident is None:
                raise KeyError(incident_id)
            self.store.mark_incident_closed(incident_id)
            active = self._active_incidents.get(incident.bench_id)
            if active is not None:
                active.discard(incident_id)
                if not active:
                    self._active_incidents.pop(incident.bench_id, None)
            self.health_service.recompute(incident.bench_id)
            self.prediction_service.refresh(
                incident.bench_id,
                PredictionEventType.INCIDENT_CLOSED,
                "Incident closed",
                f"Incident {incident_id} was closed",
            )
            return incident

    def create_recovery_plan(self, incident_id: str) -> RecoveryPlan:
        with self._event_lock:
            incident = self.store.get_incident(incident_id)
            if incident is None:
                raise KeyError(incident_id)
            existing = self.store.get_recovery_plan(incident_id)
            if existing is not None:
                return existing
            plan = self.agent4.create_plan(incident)
            self.store.save_recovery_plan(plan)
            self.prediction_service.refresh(
                incident.bench_id,
                PredictionEventType.RECOVERY_UPDATED,
                "Recovery plan created",
                "Recovery is awaiting human authorization",
            )
            return plan

    def authorize_recovery(self, incident_id: str) -> RecoveryPlan:
        with self._event_lock:
            incident = self.store.get_incident(incident_id)
            if incident is None:
                raise KeyError(incident_id)
            plan = self.store.get_recovery_plan(incident_id)
            if plan is None:
                raise LookupError(incident_id)
            if plan.status != RecoveryPlanStatus.AWAITING_AUTHORIZATION:
                return plan
            plan = self.agent4.authorize(plan)
            self.store.save_recovery_plan(plan)
            self.prediction_service.refresh(
                incident.bench_id,
                PredictionEventType.RECOVERY_STARTED,
                "Recovery started",
                "Authorized recovery is now in progress",
                plan.updated_at,
            )
            return plan

    def step_recovery(self, incident_id: str) -> RecoveryPlan:
        with self._event_lock:
            incident = self.store.get_incident(incident_id)
            if incident is None:
                raise KeyError(incident_id)
            plan = self.store.get_recovery_plan(incident_id)
            if plan is None:
                raise LookupError(incident_id)
            if plan.status != RecoveryPlanStatus.IN_PROGRESS:
                return plan
            plan = self.agent4.execute_next_step(plan)
            self.store.save_recovery_plan(plan)
            completed = plan.status == RecoveryPlanStatus.SUCCEEDED
            last_done = next((step for step in reversed(plan.steps) if step.status.value == "done"), None)
            self.prediction_service.refresh(
                incident.bench_id,
                PredictionEventType.RECOVERY_COMPLETED if completed else PredictionEventType.RECOVERY_UPDATED,
                "Recovery completed" if completed else "Recovery updated",
                last_done.label if last_done is not None else f"Recovery status: {plan.status.value}",
                plan.updated_at,
            )
            if completed:
                self.health_service.recompute(incident.bench_id)
            return plan

    def create_test_run(self, test_run: TestRun) -> TestRun:
        with self._event_lock:
            return self.prediction_service.create_test_run(test_run)

    def update_test_run(
        self,
        test_run_id: str,
        *,
        status: TestRunStatus | None = None,
        outcome: TestOutcome | None = None,
        completed_at=None,
        metadata: dict | None = None,
    ) -> TestRun:
        with self._event_lock:
            return self.prediction_service.update_test_run(
                test_run_id,
                status=status,
                outcome=outcome,
                completed_at=completed_at,
                metadata=metadata,
            )

    def reset(self) -> None:
        with self._event_lock:
            self.store.delete_all()
            self.prediction_service.reset_runtime_state()
            self._last_incident_at.clear()  # type: ignore[assignment]
            self._active_incidents.clear()
            self._register_devices()
            self.health_service.recompute_all(list(BENCH_IDS))
            for bench_id in BENCH_IDS:
                self.prediction_service.publish_snapshot(bench_id)
