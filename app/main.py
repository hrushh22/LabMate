"""FastAPI entrypoint. `create_app()` is a factory (not a module-level
singleton) so tests can spin up isolated instances with their own temp
database and mock LLM backend without touching a shared global.
"""

from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from app.config import Settings, get_settings
from app.contracts import ChatTurn, TestOutcome, TestRun, TestRunStatus, utcnow
from app.integrations.vision_client import VisionClient
from app.orchestrator import BENCH_IDS, Orchestrator
from app.services.document_extract import extract_document_text

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("labmate.api")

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
    pipeline_id: Optional[str] = None


class FeedbackRequest(BaseModel):
    recommendation_correct: bool
    final_resolution: str
    should_store_in_rag: bool = True


class ChatRequest(BaseModel):
    question: str = Field(min_length=1)


class ChatWithVisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1)
    incident_id: str
    image_base64: Optional[str] = None
    file_base64: Optional[str] = None
    file_name: Optional[str] = None


class TestRunPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Optional[TestRunStatus] = None
    outcome: Optional[TestOutcome] = None
    completed_at: Optional[datetime] = None
    metadata: Optional[dict[str, Any]] = None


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
    app.state.vision_client = VisionClient(settings)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_allow_origins),
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def orch(request: Request) -> Orchestrator:
        return request.app.state.orchestrator

    def vision(request: Request) -> VisionClient:
        return request.app.state.vision_client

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

    # -- Live test-success predictions ------------------------------------

    @app.get("/api/benches/{bench_id}/prediction")
    def get_current_prediction(bench_id: str, request: Request, test_run_id: Optional[str] = None):
        return orch(request).prediction_service.current_envelope(bench_id, test_run_id)

    @app.get("/api/benches/{bench_id}/prediction/history")
    def get_prediction_history(
        bench_id: str,
        request: Request,
        minutes: int = Query(default=15, ge=5, le=60),
        test_run_id: Optional[str] = None,
    ):
        try:
            return orch(request).prediction_service.history_envelope(bench_id, minutes, test_run_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/predictions/evaluation")
    def get_prediction_evaluation(request: Request):
        return orch(request).prediction_service.evaluation_bins()

    @app.post("/api/test-runs", status_code=201)
    def create_test_run(body: TestRun, request: Request):
        o = orch(request)
        try:
            run = o.create_test_run(body)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return run.model_dump(mode="json")

    @app.patch("/api/test-runs/{test_run_id}")
    def update_test_run(test_run_id: str, body: TestRunPatchRequest, request: Request):
        o = orch(request)
        try:
            run = o.update_test_run(
                test_run_id,
                status=body.status,
                outcome=body.outcome,
                completed_at=body.completed_at,
                metadata=body.metadata,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"test run {test_run_id!r} not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return run.model_dump(mode="json")

    @app.get("/api/predictions/stream")
    def stream_predictions(request: Request):
        """SSE journal of prediction/context changes plus five-second heartbeats."""
        import asyncio
        import json as _json

        service = orch(request).prediction_service
        last_event_id = request.headers.get("last-event-id")

        async def _generate():
            cursor = last_event_id or "0"
            request_client = getattr(request, "client", None)
            client_label = request_client.host if request_client is not None else "unknown"
            logger.info("prediction_stream_connected client=%s cursor=%s", client_label, cursor)
            try:
                yield "retry: 2000\n\n"

                # A fresh connection receives a snapshot even when no inputs
                # have changed since process start. Reconnects resume by ID.
                if cursor == "0":
                    for bench_id in BENCH_IDS:
                        service.publish_snapshot(bench_id)

                last_heartbeat = time.monotonic()
                while True:
                    if await request.is_disconnected():
                        break
                    pending = service.stream_events_after(cursor)
                    for event in pending:
                        cursor = event["event_id"]
                        data = _json.dumps(event, separators=(",", ":"))
                        yield f"id: {cursor}\nevent: prediction\ndata: {data}\n\n"

                    now_monotonic = time.monotonic()
                    if now_monotonic - last_heartbeat >= 5.0:
                        heartbeat = _json.dumps(service.heartbeat_payload(), separators=(",", ":"))
                        yield f"event: heartbeat\ndata: {heartbeat}\n\n"
                        last_heartbeat = now_monotonic
                    await asyncio.sleep(0.25)
            except asyncio.CancelledError:
                logger.info("prediction_stream_cancelled client=%s cursor=%s", client_label, cursor)
                raise
            except Exception:
                logger.exception("prediction_stream_delivery_error client=%s cursor=%s", client_label, cursor)
                raise
            finally:
                logger.info("prediction_stream_disconnected client=%s cursor=%s", client_label, cursor)

        return StreamingResponse(
            _generate(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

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
        event = o.inject_log_failure(body.bench_id, body.event_type, pipeline_id=body.pipeline_id)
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
        o.close_incident(incident_id)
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
        _incident_or_404(o, incident_id)
        plan = o.create_recovery_plan(incident_id)
        return plan.model_dump(mode="json")

    @app.post("/api/incidents/{incident_id}/recovery/authorize")
    def authorize_recovery(incident_id: str, request: Request):
        o = orch(request)
        _incident_or_404(o, incident_id)
        if o.store.get_recovery_plan(incident_id) is None:
            raise HTTPException(status_code=404, detail="recovery plan not found; create one first")
        plan = o.authorize_recovery(incident_id)
        return plan.model_dump(mode="json")

    @app.post("/api/incidents/{incident_id}/recovery/step")
    def step_recovery(incident_id: str, request: Request):
        o = orch(request)
        _incident_or_404(o, incident_id)
        if o.store.get_recovery_plan(incident_id) is None:
            raise HTTPException(status_code=404, detail="recovery plan not found; create one first")
        plan = o.step_recovery(incident_id)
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

    @app.post("/chat_with_vision")
    def post_chat_with_vision(body: ChatWithVisionRequest, request: Request):
        o = orch(request)
        _incident_or_404(o, body.incident_id)

        if body.image_base64:
            image_base64 = body.image_base64
            if "," in image_base64 and image_base64.strip().startswith("data:"):
                image_base64 = image_base64.split(",", 1)[1]
            result = vision(request).analyze_image(body.message, image_base64)
            # Persisted (not just returned) so the answer survives the
            # dashboard's ~4s poll refresh, which otherwise overwrites
            # state.chatHistory from the store and would silently discard
            # any turn that only ever existed in the browser's memory.
            turn = ChatTurn(
                incident_id=body.incident_id,
                question=body.message,
                grounded_answer=result["answer"],
                capability_answer="",
                generated_by=result["generated_by"],
                kind="vision",
            )
            o.store.save_chat_turn(turn)
            return turn.model_dump(mode="json")

        if body.file_base64:
            file_name = body.file_name or "upload.txt"
            extracted = extract_document_text(body.file_base64, file_name)
            augmented_question = f"{body.message}\n\n[Attached file: {file_name}]\n{extracted}"
            # chat_service.ask() already saves this turn with kind="text"
            # defaults; re-save the tagged copy under the same turn_id so a
            # poll refresh still shows it as a document turn, not a plain one.
            turn = o.chat_service.ask(body.incident_id, augmented_question)
            turn = turn.model_copy(update={"kind": "document", "attachment_name": file_name})
            o.store.save_chat_turn(turn)
            return turn.model_dump(mode="json")

        raise HTTPException(status_code=422, detail="image_base64 or file_base64 is required")

    # -- Static dashboard (served last so /api/* always wins) -----------------

    if WEB_DIR.exists():
        app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")

    return app


app = create_app()
