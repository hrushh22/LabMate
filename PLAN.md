# LabMate — Build Plan

## Context

`Labmate/` (cloned from `github.com/hrushh22/LabMate`) started with only two Word docs (`PRD_LabMate.docx`, `24-LabMate-AI-Lab-Incident-Commander.docx`) and this `PLAN.md`. No implementation code exists yet. This document is the **current source of truth** — it supersedes the original PRD's scope and calendar (which are stale) and folds in a follow-up build spec that substantially expands the pipeline from 3 agents to 4, adds a persistent store, a bench health score, a learning feedback loop, a synthetic Jira/incident knowledge base, and a GitHub-Pages-hostable demo dashboard with a fully deterministic replay mode.

Locked decisions (unchanged from the original plan):
- **Location/conventions:** standalone FastAPI app inside `Labmate/`, not a `QUAD-Client-main/samples/` app. QUAD's skills/MCP tools are only invoked later, for the genuinely Snapdragon-hardware-specific pieces.
- **LLM backend:** Cirrascale AI Suite (`https://aisuite.cirrascale.com/apis/v2`, key via `INFERENCE_CLOUD_API_KEY`) — model **Llama-3.3-70B**, chosen over the account's "thinking" models (DeepSeek-R1-Distill-Llama-70B, Qwen-QwQ-32B) because their long, unpredictable chain-of-thought traces risk blowing the per-incident timing budget and complicate strict JSON extraction. **Llama-3.1-8B** stays available as a faster fallback if 70B latency becomes an issue in rehearsal. Credentials referenced only via env var, never committed.
- **Simulation vs. real hardware:** every external boundary (sensors, logs, LLM inference, Jira, Slack, LED/buzzer) has both a simulated and a real implementation behind one interface, selected by config — so hardware drops in later as a config change, not a rewrite.
- **G6 gap:** QUAD's Arduino codegen has TODO bodies and no UNO Q sample exists, so the Arduino sketch is **hand-written** — a small, well-scoped sensor-read + GPIO-drive sketch, not a blocker.
- **No native mobile app.** The primary and only UI is a responsive web dashboard — no separate mobile-specific page.
- **No real Jira access.** RAG memory is powered entirely by a synthetic, realistic enterprise incident dataset (tickets, runbooks, maintenance logs) built as part of this project, not an afterthought.

## Final product

**LabMate: Autonomous AI Incident Commander for Engineering Labs.** Detects, investigates, responds to, recovers from, and learns from lab incidents by connecting physical bench telemetry, digital test logs, historical incident memory, LLM reasoning, and physical actuation.

**Final demo arc:**
1. A bench sensor reports a temperature anomaly.
2. A digital test/CI log reports a timeout or failure.
3. Agent 1 correlates physical + digital signals into an incident.
4. Agent 2 retrieves similar historical incidents from FAISS/RAG and calls the LLM for a grounded root-cause report.
5. Agent 3 generates a response plan and triggers LED/buzzer via a mock or real actuator.
6. Agent 4 runs a safe autonomous recovery workflow.
7. The system captures human feedback and updates its incident memory.
8. A GitHub-hosted web dashboard shows the full story in demo mode or live backend mode.

## Architecture

```
Labmate/
├── app/
│   ├── main.py                     # FastAPI app, wires routers + orchestrator
│   ├── config.py                   # env-driven backend selection (SENSOR_SOURCE=simulated|real, LLM_BACKEND=mock|cirrascale|groq|npu, etc.)
│   ├── contracts.py                 # all pydantic models — see Data Contracts below
│   ├── orchestrator.py              # runs Agent 1→2→3→4 in sequence per incident, updates store
│   ├── sources/
│   │   ├── sensor_source.py         # SimulatedSensorSource (timer + injectable anomalies) / RealSensorSource (Arduino UNO Q serial/HTTP)
│   │   └── log_source.py            # SimulatedLogSource (synthetic timeout/error lines) / RealLogSource (tails real CI/CD logs)
│   ├── agents/
│   │   ├── agent1_detect.py         # threshold detection + bench/time correlation → IncidentEvent + IncidentExplanation
│   │   ├── agent2_investigate.py    # FAISS retrieval + LLM-grounded → RootCauseReport
│   │   ├── agent3_respond.py        # ResponsePlan generation + dispatch (Jira/Slack/actuator)
│   │   └── agent4_recover.py        # RecoveryPlan generation + safe simulated execution
│   ├── rag/
│   │   ├── embeddings.py            # sentence-transformers (all-MiniLM-L6-v2), CPU/offline
│   │   ├── faiss_store.py           # local FAISS index over the synthetic dataset below
│   │   ├── seed_incidents.json      # normalized incident memory used for FAISS indexing
│   │   ├── synthetic_jira_tickets.json  # 50-100 Jira-style incident tickets
│   │   ├── runbooks.json            # 20-30 diagnostic runbooks / recovery playbooks
│   │   └── maintenance_logs.json    # 20-30 bench maintenance records
│   ├── integrations/
│   │   ├── llm_client.py            # CirrascaleProvider / GroqProvider (live) / MockLLMProvider (deterministic fallback) / FutureNPUProvider (stub)
│   │   ├── jira_client.py           # local mock REST service / real Jira REST API
│   │   ├── slack_client.py          # local mock webhook receiver / real incoming webhook
│   │   └── actuator_client.py       # console/dashboard log line / real Arduino GPIO trigger
│   ├── services/
│   │   ├── health_score.py          # per-bench 0-100 health score + risk level
│   │   ├── learning_service.py      # stores LearningFeedback, updates/rebuilds RAG memory
│   │   └── demo_service.py          # drives the deterministic demo replay scenario
│   └── store/
│       ├── incident_store.py        # persistence for incidents/devices/health/recovery/feedback
│       └── labmate.db               # local SQLite (or file-based store)
├── web/
│   ├── index.html                   # single responsive dashboard (works on laptop + phone browsers)
│   ├── styles.css
│   ├── app.js
│   ├── config.js                    # mode: "demo" | "live", apiBaseUrl, demoDataPath
│   └── demo_data/                   # static JSON snapshots for demo mode (GitHub Pages, no backend)
├── arduino/
│   └── labmate_sensor_node/
│       └── labmate_sensor_node.ino  # hand-written UNO Q sketch (G6 gap — see Locked decisions)
├── scripts/
│   ├── seed_faiss.py                # builds the FAISS index from the rag/ dataset
│   ├── rebuild_faiss.py             # rebuilds after learning_service appends new resolutions
│   └── run_demo_scenario.py         # drives the deterministic Bench B3 story end-to-end
├── tests/                            # pytest — contracts, each agent, health score, learning, full E2E scenario
├── docs/
│   ├── GITHUB_PAGES.md              # static hosting + live-backend limitations
│   ├── DEMO_SCRIPT.md               # 3-4 minute judge demo script
│   └── SWAP_GUIDE.md                # simulated→real switch flags per boundary
├── requirements.txt
├── run.ps1                           # uv-based venv + install, one-command setup
├── .env.example                      # INFERENCE_CLOUD_API_KEY/ENDPOINT/MODEL, LLM_BACKEND, LLM_FALLBACK_MODEL, *_SOURCE flags
└── README.md
```

Every boundary is implemented twice (simulated + real) behind one interface, selected by a single config value per component — agent code never knows which backend is active.

## Data contracts (`app/contracts.py`)

**Original (frozen first — everything else depends on these):**
`SensorReading`, `LogEvent`, `IncidentEvent`, `RootCauseReport`, `ResponsePlan`.

**New, added on top:**

| Contract | Fields |
|---|---|
| `DeviceStatus` | `device_id, display_name, type, status, role, mode, last_seen, metrics, notes` |
| `BenchHealth` | `bench_id, health_score, risk_level, risk_reasons, recommended_prevention, updated_at` |
| `IncidentExplanation` | `incident_id, summary, physical_reason, digital_reason, time_gap_seconds, bench_match, correlation_confidence, severity_reason, rag_evidence, confidence_factors` |
| `RecoveryStep` | `step, action, label, status, started_at, completed_at, detail` |
| `RecoveryPlan` | `incident_id, requires_human_approval, status, steps, final_result, created_at, updated_at` |
| `LearningFeedback` | `incident_id, recommendation_correct, final_resolution, should_store_in_rag, submitted_at` |
| `ChatTurn` | `turn_id, incident_id, question, grounded_answer, capability_answer, citations, generated_by, created_at` |

## Agent pipeline

- **Agent 1 — Detect & Correlate** (`agent1_detect.py`): reads `SensorReading`/`LogEvent`, applies physical + digital anomaly rules, correlates by bench ID + timestamp proximity, emits `IncidentEvent` + `IncidentExplanation`. Must support all four paths: physical+digital incident, physical-only warning, digital-only failure, normal/no incident.
- **Agent 2 — Investigate** (`agent2_investigate.py`): converts the incident into a retrieval query, searches FAISS over the synthetic tickets/runbooks/maintenance logs/seed incidents, calls `llm_client.py` for a strict-JSON `RootCauseReport`. Falls back to `MockLLMProvider` (deterministic) if the live provider fails or credentials are missing. Must not hallucinate unsupported similar incidents. **Not called automatically** by the live pipeline (see below) — only by `demo_service.py`'s scripted narrative and by `ChatService` on demand.
- **Agent 3 — Respond** (`agent3_respond.py`): turns a `RootCauseReport` into a `ResponsePlan` — dashboard alert, mock Jira ticket, mock Slack/Teams alert, LED color, buzzer state, recovery-plan request. Actuator boundary supports console/mock and real Arduino mode. Only reads `root_cause`/`recommended_fix` (plain strings), so it runs identically whether that report is a real investigation or the free placeholder below.
- **Agent 4 — Recover** (`agent4_recover.py`): generates and executes a safe `RecoveryPlan`. Real physical actions are limited to LED/buzzer; everything else is a deterministic simulation. Steps: `pause_pipeline → wait_for_cooldown → rerun_pipeline → verify_result → close_incident`. Dashboard state updates after each step.

`orchestrator.py` runs the live pipeline per incident and persists state via `store/incident_store.py`: Agent 1 → a free, rule-based **placeholder** `RootCauseReport` (`generated_by="pending"`, no LLM call) → Agent 3 → Agent 4 (if critical) → health score. This keeps detection, physical actuation, and notifications real-time and free even when anomalies fire repeatedly. The real, LLM-grounded investigation only ever runs on demand, via `ChatService.ask` (below) or the scripted demo.

## On-demand chat (`services/chat_service.py`)

The only place a real LLM call happens — triggered exclusively by a human asking a question about a specific incident (typed or via voice input in the dashboard), never automatically. `ChatService.ask(incident_id, question)` builds a retrieval query from the question plus the incident's own explanation/signals, searches the same shared `VectorIndex` Agent 2 uses, and calls `LLMClient.answer_chat(...)` for a strict-JSON `{"grounded_answer", "capability_answer"}` — the first sticking only to retrieved evidence, the second combining that evidence with the model's own general engineering knowledge. Each question/answer round-trip persists as a `ChatTurn`, listed chronologically per incident. Exposed via `POST`/`GET /api/incidents/{id}/chat`.

## Synthetic Jira & incident knowledge base

Not an afterthought — this dataset is the RAG memory that makes Agent 2 useful, since there's no real Jira access.

| File | Purpose |
|---|---|
| `app/rag/synthetic_jira_tickets.json` | 50-100 Jira-style incident tickets |
| `app/rag/runbooks.json` | 20-30 diagnostic runbooks / recovery playbooks |
| `app/rag/maintenance_logs.json` | 20-30 bench maintenance records |
| `app/rag/seed_incidents.json` | normalized incident memory used for FAISS indexing |

**Ticket schema:**
```json
{
  "ticket_id": "LAB-001",
  "title": "Bench B3 pipeline timeout during PA validation",
  "created_date": "2026-05-12",
  "bench_id": "B3",
  "priority": "High",
  "status": "Resolved",
  "symptoms": ["Pipeline timed out after 300 seconds", "Temperature exceeded threshold"],
  "physical_signals": {"temperature_c": 41.1, "humidity_pct": 36, "motion": false},
  "digital_signals": {"pipeline_id": "4421", "event_type": "timeout", "raw_log_line": "ERROR: pipeline timed out"},
  "root_cause": "Cooling fan degradation",
  "investigation_notes": "Temperature rise consistently precedes timeout events.",
  "resolution": "Cooling fan replaced and airflow path cleaned.",
  "preventive_action": "Fan inspection every 30 days.",
  "time_to_resolution_hours": 4,
  "tags": ["overheating", "timeout", "fan"]
}
```

**Incident categories:** Hardware (fan degradation, PSU instability, DUT disconnect, cable issues, sensor failure, board overheating, thermal throttling) · Environment (high humidity, excessive temperature, unexpected motion, lab door left open) · CI/CD (pipeline timeout, agent crash, build failure, storage exhaustion, Docker failure) · Test infrastructure (instrument comm loss, ADS job failure, simulation crash, data corruption) · Software (config mismatch, driver incompatibility, broken dependency, invalid firmware deployment) · RF-lab specific (PA thermal runaway, VSA/VSG comm failure, calibration drift, load-pull setup failure, DPD training job crash, measurement sync failure).

**Dashboard analytics from synthetic history:** top root-cause leaderboard, bench reliability scores, recurring incident patterns by bench, average time to resolution, most effective preventive actions.

## Bench health score & learning feedback (new services)

- **`services/health_score.py`**: starts each bench at 100, subtracts for recent/critical/unresolved incidents and repeated root causes, adjusts for rising temperature trend; clamps 0-100. Risk levels: `healthy | watch | high_risk | critical`. Exposed via `GET /api/benches/health`.
- **`services/learning_service.py`**: after recovery, asks whether the recommendation was correct, stores `LearningFeedback`; if `should_store_in_rag` is true, appends the final resolution to the local memory source and queues/triggers a FAISS rebuild (`scripts/rebuild_faiss.py`). Exposed via `POST`/`GET /api/incidents/{id}/feedback`.

## GitHub-hosted web app

Static-hostable under `web/`, works on GitHub Pages, responsive for laptop and phone browsers — no native app.

| Mode | Behavior |
|---|---|
| **Demo** | Loads static JSON from `web/demo_data/`. Works directly from GitHub Pages with no backend. |
| **Live** | Calls local FastAPI at `http://localhost:8000` by default. Falls back to demo replay if unavailable. |

```js
// web/config.js
window.LABMATE_CONFIG = {
  mode: "demo",              // "demo" or "live"
  apiBaseUrl: "http://localhost:8000",
  demoDataPath: "./demo_data"
};
```

**Dashboard sections:** top status bar · distributed AI device roles · bench health cards · live sensor readings · current incident · incident timeline · root cause report · RAG similar incidents · response actions · recovery workflow · learning feedback · incident details & chat (readable per-facet text plus an on-demand chat box with typed and voice input, returning grounded + LLM-capability answers) · demo control panel. Responsive layout: full-width on desktop, single-column on phone screens.

## Demo replay mode (judge-safe fallback)

Fully deterministic — must work on GitHub Pages with **zero** backend, hardware, or credentials.

**Story: Bench B3 overheating → pipeline timeout.** Bench starts healthy → temperature rises to 41.2°C → pipeline #4421 times out → Agent 1 correlates → Agent 2 retrieves the cooling-fan-degradation incident → LLM (or mock) produces the root-cause report → Agent 3 triggers LED red / buzzer on / ticket draft / response plan → user authorizes recovery → simulated cooldown + rerun → recovery succeeds → user confirms the recommendation was correct → incident memory updates and the bench health score improves.

**Static demo data files** (`web/demo_data/`): `demo_timeline.json`, `device_status.json`, `bench_health.json`, `sensor_readings.json`, `log_events.json`, `incidents.json`, `root_cause_reports.json`, `response_plans.json`, `recovery.json`.

## FastAPI endpoints

```
Status:       GET  /api/status
              GET  /api/devices/status
              GET  /api/benches/health

Sensors/logs: GET  /api/sensors/latest
              GET  /api/logs/latest
              POST /api/demo/inject/sensor
              POST /api/demo/inject/log
              POST /api/demo/run
              POST /api/demo/reset

Incidents:    GET  /api/incidents
              GET  /api/incidents/{id}
              POST /api/incidents/{id}/ack
              POST /api/incidents/{id}/close
              GET  /api/incidents/{id}/explanation

Investigate:  GET  /api/incidents/{id}/root-cause
              GET  /api/incidents/{id}/similar

Response:     GET  /api/incidents/{id}/response
              POST /api/incidents/{id}/response/execute

Recovery:     POST /api/incidents/{id}/recovery/plan
              POST /api/incidents/{id}/recovery/authorize
              POST /api/incidents/{id}/recovery/step
              GET  /api/incidents/{id}/recovery

Learning:     POST /api/incidents/{id}/feedback
              GET  /api/incidents/{id}/feedback

Chat:         POST /api/incidents/{id}/chat   -- on demand only; the only endpoint that calls the LLM
              GET  /api/incidents/{id}/chat
```

## LLM client (`integrations/llm_client.py`)

Four providers: `CirrascaleProvider` (live), `GroqProvider` (live, OpenAI-compatible, uses native `response_format: json_object` for stricter JSON enforcement than prompt-only), `MockLLMProvider` (deterministic fallback), `FutureNPUProvider` (stub, wired later for the Snapdragon on-device swap -- note: genuine Qualcomm AI Hub tokens are for the `qai-hub` model-compile/profile/inference-job SDK, not a chat-completions API, so this path needs a converted model bundle, not just a key). Env vars: `LLM_BACKEND=mock|cirrascale|groq|npu`, `INFERENCE_CLOUD_API_KEY`/`INFERENCE_CLOUD_ENDPOINT`/`INFERENCE_CLOUD_MODEL` (Cirrascale), `GROQ_API_KEY`/`GROQ_ENDPOINT`/`GROQ_MODEL` (Groq, default `llama-3.3-70b-versatile`). Falls back to mock if the key is missing or the live call fails; always extracts strict JSON; never exposes hidden chain-of-thought; logs provider/model/latency/success-or-failure.

## Arduino UNO Q sketch

`arduino/labmate_sensor_node/labmate_sensor_node.ino` — hand-written (G6 gap, see Locked decisions), intentionally simple:
- Read temperature/humidity sensor if available; read PIR motion sensor if available.
- Drive RGB LED; drive buzzer.
- Send `SensorReading` JSON over serial.
- Receive simple actuator commands over serial: LED green/yellow/red, buzzer on/off.
- Pin constants defined at the top; wiring assumptions documented in the README.

## Testing & acceptance criteria

```
pytest tests/ -q
```
Covers: contract validation · Agent 1 physical/digital correlation · Agent 2 retrieval + mock LLM · Agent 3 response + actuator mock · Agent 4 recovery · bench health score · learning feedback · on-demand `ChatService` (grounded + capability answers, works with no prior investigation, per-incident history ordering) · a regression test proving the automatic pipeline never calls the LLM · full E2E "Bench B3 overheating" scenario.

**Acceptance criteria:** FastAPI backend runs · static web dashboard runs in demo mode from `web/` · live dashboard can call FastAPI · simulated sensors/logs work · Agents 1-4 work · FAISS/RAG seed data exists · synthetic Jira/runbook/maintenance datasets exist · Cirrascale LLM provider exists with mock fallback · bench health score works · recovery workflow works · learning feedback updates the memory source · Arduino sketch exists · demo replay works without hardware · no native mobile app · no secrets committed · the LLM is never called automatically, only on demand via chat · the dashboard is responsive on both desktop and phone screens.

## Documentation deliverables

- `README.md` — architecture, setup, env vars, run commands, demo instructions, GitHub Pages setup, Arduino wiring, tests, known limitations.
- `docs/GITHUB_PAGES.md` — static hosting + live-backend limitations.
- `docs/DEMO_SCRIPT.md` — 3-4 minute judge demo script.
- `docs/SWAP_GUIDE.md` — simulated-to-real switch flags for sensors, logs, LLM, Jira, Slack, actuator, and Cloud AI 100.

## Implementation order

1. Read this file (`PLAN.md`).
2. Scaffold folders per Architecture above.
3. Implement `contracts.py` (all 11 models).
4. Implement `config.py`.
5. Implement `store/incident_store.py`.
6. Implement simulated sensor/log sources.
7. Implement Agent 1.
8. Create synthetic Jira tickets, runbooks, maintenance logs, seed incidents.
9. Implement FAISS retrieval (`rag/embeddings.py`, `rag/faiss_store.py`, `scripts/seed_faiss.py`).
10. Implement `llm_client.py` (Cirrascale + mock + NPU stub).
11. Implement Agent 2.
12. Implement Agent 3 + mock Jira/Slack/actuator integrations.
13. Implement Agent 4 recovery.
14. Implement `services/health_score.py`.
15. Implement `services/learning_service.py`.
16. Implement all FastAPI endpoints + `orchestrator.py` wiring.
17. Implement `scripts/run_demo_scenario.py` + `services/demo_service.py`.
18. Implement the static web dashboard (`web/index.html`, `styles.css`, `app.js`, `config.js`).
19. Add `web/demo_data/*.json`.
20. Add the Arduino sketch.
21. Add the full pytest suite.
22. Update README + `docs/`.
23. Run tests, then produce a final summary (see below).

**Deferred to a later phase (after step 23 is solid):** real Arduino hardware wiring, the Snapdragon on-device LLM swap via QUAD's `quad-npu-prereqs`/`quad-convert` skills (requires registering the QUAD MCP server with `QUAD_MCP_TOKEN` first, since it isn't connected in this session), and real Jira/Slack credentials if they become available.

## Final summary requirements

When implementation is done, report: summary of files created/changed · run commands · test command · how to deploy the dashboard on GitHub Pages · how to run the full demo · what is real vs. simulated · any blockers or assumptions.
