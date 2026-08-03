# LabMate — Build Plan

## Context

`Labmate/` (cloned from `github.com/hrushh22/LabMate`) currently contains only two Word docs:
- `PRD_LabMate.docx` — the team's product/architecture plan for **LabMate — AI Lab Incident Commander**, a 3-agent pipeline that correlates physical lab-bench sensor signals (temp/humidity/motion) with digital failures (CI/CD logs, Jira tickets) to detect, investigate (via FAISS RAG + LLM), and respond to lab incidents.
- `24-LabMate-AI-Lab-Incident-Commander.docx` — a one-page hackathon ticket mapping this idea onto the `QUAD` platform's tooling, flagging **gap G6** (Arduino UNO Q sensor/actuator + GPIO codegen) as **not implemented** in QUAD today.

No code exists yet anywhere in the repo. The PRD's own calendar (finish by Aug 2, on-site integration Aug 3–7) is stale — per team decision, this plan drops all calendar dates and treats the PRD's "Phase 1 gate" (full 3-agent pipeline, 100% simulated, zero manual steps) as the immediate first build target, started now.

Decisions locked in:
- **Location/conventions:** standalone FastAPI app inside `Labmate/`, following the PRD's own tech stack (Section 4) — not a `QUAD-Client-main/samples/` app. QUAD's skills are only invoked later for the genuinely Snapdragon-hardware-specific pieces.
- **LLM backend:** Cirrascale AI Suite (`https://aisuite.cirrascale.com/apis/v2`, key via `INFERENCE_CLOUD_API_KEY`) instead of Anthropic or Qualcomm Genie — model **Llama-3.3-70B**, chosen over the two "thinking" models on the account (DeepSeek-R1-Distill-Llama-70B, Qwen-QwQ-32B) because their long, unpredictable chain-of-thought traces risk blowing the PRD's own ~5–10s per-incident timeline (§5's example timeline) and complicate reliable JSON extraction for `RootCauseReport`/`ResponsePlan`. Llama-3.1-8B stays available as a faster fallback if 70B latency becomes an issue in rehearsal. Credentials referenced only via env var, never committed.
- **Simulation vs. real hardware:** every external interface (sensors, logs, LLM inference, Jira, Slack, LED/buzzer) is built with a **swappable backend** from day one, selected by config — exactly the PRD's own Section 6 pattern — so real hardware can be dropped in later without touching agent logic.
- **G6 gap:** confirmed real (QUAD's Arduino codegen has TODO bodies, no UNO Q sample exists). The Arduino sketch will be **hand-written** (it's a small, well-scoped sensor-read + GPIO-drive sketch) rather than generated via QUAD's `generate_code` — this is a one-line risk note, not a blocker.

## Architecture

Single FastAPI service, agents as internal modules called in sequence (per PRD §4), matching the six-layer diagram in PRD §3 and the frozen contracts in PRD §5.

```
Labmate/
├── app/
│   ├── main.py                 # FastAPI app: dashboard/mobile endpoints, orchestration loop
│   ├── config.py                # env-driven backend selection (SENSOR_SOURCE=simulated|real, etc.)
│   ├── contracts.py             # pydantic models: SensorReading, LogEvent, IncidentEvent,
│   │                            #   RootCauseReport, ResponsePlan — verbatim from PRD §5
│   ├── sources/
│   │   ├── sensor_source.py     # SimulatedSensorSource (timer + injectable anomalies) /
│   │   │                        #   RealSensorSource (Arduino UNO Q serial/HTTP)
│   │   └── log_source.py        # SimulatedLogSource (synthetic timeout/error lines) /
│   │                            #   RealLogSource (tails real CI/CD logs)
│   ├── agents/
│   │   ├── agent1_detect.py     # threshold detection + bench/time correlation → IncidentEvent
│   │   ├── agent2_investigate.py# FAISS retrieval + Cirrascale/Llama-3.3-70B-grounded → RootCauseReport
│   │   └── agent3_respond.py    # ResponsePlan generation + dispatch
│   ├── rag/
│   │   ├── embeddings.py        # sentence-transformers (all-MiniLM-L6-v2), CPU/offline
│   │   └── faiss_store.py       # local FAISS index, seeded with 30-50 synthetic incidents
│   ├── integrations/
│   │   ├── llm_client.py        # CirrascaleProvider (Llama-3.3-70B, live) / NPUProvider (stub, wired later)
│   │   ├── jira_client.py       # local mock REST service / real Jira REST API
│   │   ├── slack_client.py      # local mock webhook receiver / real incoming webhook
│   │   └── actuator_client.py   # console/dashboard log line / real Arduino GPIO trigger
│   └── static/                  # single-page dashboard (HTML+JS) + mobile ack page
├── arduino/
│   └── labmate_sensor_node/     # hand-written UNO Q sketch (sensor read + LED/buzzer drive),
│                                 #   posts SensorReading JSON matching contracts.py
├── tests/                        # pytest: contracts, each agent, one full simulated E2E run
├── requirements.txt
├── run.ps1                       # uv-based venv + install, one-command setup
├── .env.example                  # INFERENCE_CLOUD_API_KEY, INFERENCE_CLOUD_ENDPOINT, *_SOURCE flags, mock endpoint ports
└── README.md
```

Every boundary in the diagram is implemented twice (simulated + real) behind one interface, selected by a single config value per component — agent code never knows which backend is active. This is what makes the later hardware swap a config change, not a rewrite.

## Build order

1. **Freeze data contracts** (`app/contracts.py`) — `SensorReading`, `LogEvent`, `IncidentEvent`, `RootCauseReport`, `ResponsePlan`, copied 1:1 from PRD §5's JSON examples as pydantic models. Everything else depends on these; get them right first.
2. **Scaffold the service + swap plumbing** (`app/config.py`, `app/main.py`, `app/sources/`, `app/integrations/` interfaces) — build the simulated/real selection pattern before any agent, so Agent 1–3 are written once against the interface.
3. **Simulated sensor + log sources** — timer-driven `SensorReading`/`LogEvent` emitters with injectable anomaly spikes (PRD §6).
4. **Agent 1** (detect + correlate) — turns simulated anomalies into `IncidentEvent`s, visible on a minimal dashboard.
5. **FAISS seed data + Agent 2** — embed and index 30–50 synthetic historical incidents; Agent 2 retrieves similar incidents and calls Cirrascale's Llama-3.3-70B for a grounded `RootCauseReport`.
6. **Agent 3 + mocks** — `ResponsePlan` generation, mock Jira ticket creation, mock Slack webhook, console-simulated LED/buzzer, mobile ack page served by the same FastAPI backend.
7. **Wire the full loop + hardening pass** — run 10+ injected incident scenarios back-to-back unattended on 100% simulated backends; this is the PRD's own Phase-1 gate (§8), just done now instead of on a calendar. Fix bugs until it's clean.
8. **Real-hardware backends (only after step 7 is solid)**:
   - Hand-write the Arduino UNO Q sketch (`arduino/labmate_sensor_node/`) for real sensor streaming + LED/buzzer GPIO, matching the frozen contract — skip QUAD's `generate_code` for this piece (G6 gap).
   - Wire the Snapdragon on-device LLM swap for Agent 2/3 via QUAD's `quad-npu-prereqs` → `quad-convert` skills — this requires first registering the QUAD MCP server in this Claude Code session (`claude mcp add --transport http quad "<url>" -H "Authorization: Bearer $QUAD_MCP_TOKEN"`, token from the `QUAD MCP Token` file) since it isn't connected yet.
   - Real Jira/Slack wiring behind the same `jira_client.py`/`slack_client.py` interfaces, if/when credentials are available.

## Verification

- `pytest tests/ -q` — contracts round-trip, each agent's pure logic, one full simulated end-to-end run producing a valid `RootCauseReport` + `ResponsePlan`.
- Manual run: `run.ps1` then start the FastAPI app, open the dashboard, inject a simulated anomaly, confirm it flows through Detect → Investigate → Respond and appears correctly on both the dashboard and the mobile ack page — the same "10 scenarios, zero manual steps" bar the PRD sets for its own gate.
- Cleanup: delete the scratch text files (`labmate_prd_*.txt`, `labmate_incident_*.txt`) left in the QUAD root from reading the two docs — they aren't part of any repo.
