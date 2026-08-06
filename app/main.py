"""FastAPI entrypoint. `create_app()` is a factory (not a module-level
singleton) so tests can spin up isolated instances with their own temp
database and mock LLM backend without touching a shared global.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.config import Settings, get_settings
from app.contracts import RecoveryPlanStatus, utcnow
from app.orchestrator import BENCH_IDS, Orchestrator

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

WEB_DIR = Path(__file__).resolve().parent.parent / "web"


# ---------------------------------------------------------------------------
# Request bodies
# ---------------------------------------------------------------------------


class InjectSensorRequest(BaseModel):
    bench_id: str
    temperature_c: Optional[float] = None
    humidity_pct: Optional[float] = None
    motion: Optional[bool] = None


class InjectLogRequest(BaseModel):
    bench_id: str
    event_type: str = "timeout"


class FeedbackRequest(BaseModel):
    recommendation_correct: bool
    final_resolution: str
    should_store_in_rag: bool = True


class ChatRequest(BaseModel):
    question: str = Field(min_length=1)


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        app.state.orchestrator.stop()

    app = FastAPI(
        title="LabMate",
        description="Autonomous AI Incident Commander for Engineering Labs",
        lifespan=lifespan,
    )
    app.state.orchestrator = Orchestrator(settings)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_allow_origins),
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def orch(request: Request) -> Orchestrator:
        return request.app.state.orchestrator

    def _incident_or_404(o: Orchestrator, incident_id: str):
        incident = o.store.get_incident(incident_id)
        if incident is None:
            raise HTTPException(status_code=404, detail=f"incident {incident_id!r} not found")
        return incident

    # -- Status ---------------------------------------------------------

    @app.get("/api/status")
    def get_status(request: Request):
        o = orch(request)
        s = o.settings
        return {
            "service": "labmate",
            "status": "ok",
            "time": utcnow().isoformat(),
            "backends": {
                "sensor_source": s.sensor_source,
                "log_source": s.log_source,
                "llm_backend": s.llm_backend,
                "jira_mode": s.jira_mode,
                "slack_mode": s.slack_mode,
                "actuator_mode": s.actuator_mode,
            },
        }

    @app.get("/api/devices/status")
    def get_devices(request: Request):
        return [d.model_dump(mode="json") for d in orch(request).store.list_devices()]

    @app.get("/api/benches/health")
    def get_benches_health(request: Request):
        return [h.model_dump(mode="json") for h in orch(request).store.list_bench_health()]

    # -- Sensors / logs ---------------------------------------------------

    @app.get("/api/sensors/latest")
    def get_latest_sensors(request: Request):
        o = orch(request)
        latest_by_bench = {}
        for reading in o.store.latest_sensor_readings(limit=200):
            latest_by_bench.setdefault(reading.bench_id, reading)
        return [r.model_dump(mode="json") for r in latest_by_bench.values()]

    @app.get("/api/sensors/stream")
    def stream_sensors(request: Request):
        """Server-Sent Events stream of live sensor readings.
        The dashboard subscribes to this in Live mode so the Sensor panel
        updates in real time without polling."""
        import asyncio, json as _json

        o = orch(request)

        async def _generate():
            while True:
                if await request.is_disconnected():
                    break
                latest_by_bench = {}
                for reading in o.store.latest_sensor_readings(limit=200):
                    latest_by_bench.setdefault(reading.bench_id, reading)
                data = _json.dumps([r.model_dump(mode="json") for r in latest_by_bench.values()])
                yield f"data: {data}\n\n"
                await asyncio.sleep(2)

        return StreamingResponse(_generate(), media_type="text/event-stream")

    @app.get("/api/logs/latest")
    def get_latest_logs(request: Request, limit: int = 20):
        return [e.model_dump(mode="json") for e in orch(request).store.latest_log_events(limit=limit)]

    @app.post("/api/demo/inject/sensor")
    def inject_sensor(body: InjectSensorRequest, request: Request):
        o = orch(request)
        try:
            reading = o.inject_sensor_anomaly(
                body.bench_id, temperature_c=body.temperature_c, humidity_pct=body.humidity_pct, motion=body.motion
            )
        except NotImplementedError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return reading.model_dump(mode="json")

    @app.post("/api/demo/inject/log")
    def inject_log(body: InjectLogRequest, request: Request):
        o = orch(request)
        event = o.inject_log_failure(body.bench_id, body.event_type)
        return event.model_dump(mode="json")

    @app.post("/api/demo/run")
    def demo_run(request: Request):
        o = orch(request)
        new_incidents = o.tick()
        return {"new_incidents": [i.model_dump(mode="json") for i in new_incidents]}

    @app.post("/api/demo/reset")
    def demo_reset(request: Request):
        orch(request).reset()
        return {"status": "reset"}

    # -- Incidents --------------------------------------------------------

    @app.get("/api/incidents")
    def list_incidents(request: Request, bench_id: Optional[str] = None):
        o = orch(request)
        payloads = []
        for i in o.store.list_incidents(bench_id=bench_id):
            payload = i.model_dump(mode="json")
            payload["acknowledged"] = o.store.is_incident_acked(i.incident_id)
            payload["closed"] = o.store.is_incident_closed(i.incident_id)
            payloads.append(payload)
        return payloads

    @app.get("/api/incidents/{incident_id}")
    def get_incident(incident_id: str, request: Request):
        o = orch(request)
        incident = _incident_or_404(o, incident_id)
        payload = incident.model_dump(mode="json")
        payload["acknowledged"] = o.store.is_incident_acked(incident_id)
        payload["closed"] = o.store.is_incident_closed(incident_id)
        return payload

    @app.post("/api/incidents/{incident_id}/ack")
    def ack_incident(incident_id: str, request: Request):
        o = orch(request)
        _incident_or_404(o, incident_id)
        o.store.mark_incident_ack(incident_id)
        return {"incident_id": incident_id, "acknowledged": True}

    @app.post("/api/incidents/{incident_id}/close")
    def close_incident(incident_id: str, request: Request):
        o = orch(request)
        _incident_or_404(o, incident_id)
        o.store.mark_incident_closed(incident_id)
        return {"incident_id": incident_id, "closed": True}

    @app.get("/api/incidents/{incident_id}/explanation")
    def get_explanation(incident_id: str, request: Request):
        o = orch(request)
        _incident_or_404(o, incident_id)
        explanation = o.store.get_explanation(incident_id)
        if explanation is None:
            raise HTTPException(status_code=404, detail="explanation not found")
        return explanation.model_dump(mode="json")

    # -- Investigation ------------------------------------------------------

    @app.get("/api/incidents/{incident_id}/root-cause")
    def get_root_cause(incident_id: str, request: Request):
        o = orch(request)
        _incident_or_404(o, incident_id)
        report = o.store.get_root_cause_report(incident_id)
        if report is None:
            raise HTTPException(status_code=404, detail="root cause report not found")
        return report.model_dump(mode="json")

    @app.get("/api/incidents/{incident_id}/similar")
    def get_similar(incident_id: str, request: Request):
        o = orch(request)
        _incident_or_404(o, incident_id)
        report = o.store.get_root_cause_report(incident_id)
        if report is None:
            raise HTTPException(status_code=404, detail="root cause report not found")
        return [s.model_dump(mode="json") for s in report.similar_incidents]

    # -- Response -----------------------------------------------------------

    @app.get("/api/incidents/{incident_id}/response")
    def get_response(incident_id: str, request: Request):
        o = orch(request)
        _incident_or_404(o, incident_id)
        plan = o.store.get_response_plan(incident_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="response plan not found")
        return plan.model_dump(mode="json")

    @app.post("/api/incidents/{incident_id}/response/execute")
    def execute_response(incident_id: str, request: Request):
        o = orch(request)
        incident = _incident_or_404(o, incident_id)
        # Bug #8 fix: idempotent -- return the existing plan if already executed
        # to prevent duplicate Jira tickets / Slack alerts on double-click.
        existing = o.store.get_response_plan(incident_id)
        if existing is not None:
            return existing.model_dump(mode="json")
        report = o.store.get_root_cause_report(incident_id)
        if report is None:
            raise HTTPException(status_code=404, detail="root cause report not found; cannot respond yet")
        plan = o.agent3.respond(incident, report)
        o.store.save_response_plan(plan)
        return plan.model_dump(mode="json")

    # -- Recovery -------------------------------------------------------------

    @app.post("/api/incidents/{incident_id}/recovery/plan")
    def create_recovery_plan(incident_id: str, request: Request):
        o = orch(request)
        incident = _incident_or_404(o, incident_id)
        existing = o.store.get_recovery_plan(incident_id)
        if existing is not None:
            return existing.model_dump(mode="json")
        plan = o.agent4.create_plan(incident)
        o.store.save_recovery_plan(plan)
        return plan.model_dump(mode="json")

    @app.post("/api/incidents/{incident_id}/recovery/authorize")
    def authorize_recovery(incident_id: str, request: Request):
        o = orch(request)
        _incident_or_404(o, incident_id)
        plan = o.store.get_recovery_plan(incident_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="recovery plan not found; create one first")
        plan = o.agent4.authorize(plan)
        o.store.save_recovery_plan(plan)
        return plan.model_dump(mode="json")

    @app.post("/api/incidents/{incident_id}/recovery/step")
    def step_recovery(incident_id: str, request: Request):
        o = orch(request)
        incident = _incident_or_404(o, incident_id)
        plan = o.store.get_recovery_plan(incident_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="recovery plan not found; create one first")
        plan = o.agent4.execute_next_step(plan)
        o.store.save_recovery_plan(plan)
        if plan.status == RecoveryPlanStatus.SUCCEEDED:
            o.health_service.recompute(incident.bench_id)
        return plan.model_dump(mode="json")

    @app.get("/api/incidents/{incident_id}/recovery")
    def get_recovery(incident_id: str, request: Request):
        o = orch(request)
        _incident_or_404(o, incident_id)
        plan = o.store.get_recovery_plan(incident_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="recovery plan not found")
        return plan.model_dump(mode="json")

    # -- Learning -------------------------------------------------------------

    @app.post("/api/incidents/{incident_id}/feedback")
    def submit_feedback(incident_id: str, body: FeedbackRequest, request: Request):
        o = orch(request)
        incident = _incident_or_404(o, incident_id)
        feedback = o.learning_service.submit_feedback(
            incident_id, body.recommendation_correct, body.final_resolution, body.should_store_in_rag
        )
        o.health_service.recompute(incident.bench_id)
        return feedback.model_dump(mode="json")

    @app.get("/api/incidents/{incident_id}/feedback")
    def get_feedback(incident_id: str, request: Request):
        o = orch(request)
        _incident_or_404(o, incident_id)
        feedback = o.store.get_feedback(incident_id)
        if feedback is None:
            raise HTTPException(status_code=404, detail="feedback not found")
        return feedback.model_dump(mode="json")

    # -- Chat (on-demand investigation; the only place a real LLM call happens) --

    @app.post("/api/incidents/{incident_id}/chat")
    def post_chat(incident_id: str, body: ChatRequest, request: Request):
        o = orch(request)
        _incident_or_404(o, incident_id)
        turn = o.chat_service.ask(incident_id, body.question)
        return turn.model_dump(mode="json")

    @app.get("/api/incidents/{incident_id}/chat")
    def get_chat(incident_id: str, request: Request):
        o = orch(request)
        _incident_or_404(o, incident_id)
        return [t.model_dump(mode="json") for t in o.store.list_chat_turns(incident_id)]

    # -- Static dashboard (served last so /api/* always wins) -----------------

    if WEB_DIR.exists():
        app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")

    return app


app = create_app()
