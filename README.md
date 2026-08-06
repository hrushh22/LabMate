# LabMate -- Autonomous AI Incident Commander for Engineering Labs

LabMate connects physical lab-bench telemetry (temperature, humidity,
motion) with digital test/CI failures, correlates them into incidents, and
responds with real notifications and physical actuation, runs a safe
autonomous recovery workflow, and learns from human feedback -- all built
to run 100% simulated with zero real hardware, Jira, or Slack access, with
every external boundary a single config flag away from the real thing.

Root-cause investigation is **on demand only**: detection, response
(dashboard alert, LED/buzzer, Jira/Slack drafts), recovery, and health
scoring all run automatically and for free the moment an incident fires.
The LLM is never called automatically -- it only runs when a human asks a
question about a specific incident via the dashboard's chat panel (typed
or by voice), which returns two linked answers: one grounded strictly in
retrieved historical Jira tickets/runbooks, and one combining that
evidence with the model's own broader engineering knowledge.

See [`PLAN.md`](PLAN.md) for the full build specification this
implementation follows.

## Architecture

```
Labmate/
├── app/
│   ├── main.py                 FastAPI app -- all HTTP endpoints
│   ├── config.py                env-driven backend selection (see docs/SWAP_GUIDE.md)
│   ├── contracts.py             every pydantic data contract
│   ├── orchestrator.py          wires everything together, runs Agents 1-4
│   ├── sources/                 simulated / real sensor + log sources
│   ├── agents/                  Agent 1 (detect) -> 2 (investigate) -> 3 (respond) -> 4 (recover)
│   ├── rag/                     synthetic Jira/runbook/maintenance corpus + vector search
│   ├── integrations/            LLM, Jira, Slack, actuator clients (mock + real)
│   ├── services/                bench health, deterministic prediction, learning, demo scenario
│   └── store/                   SQLite persistence
├── web/                          static dashboard (GitHub Pages-hostable, demo + live modes)
├── arduino/labmate_sensor_node/  hand-written UNO Q sketch
├── scripts/                      dataset generation, FAISS indexing, demo scenario runner
├── tests/                        pytest suite (63 tests)
└── docs/                         SWAP_GUIDE, GITHUB_PAGES, DEMO_SCRIPT
```

Every agent talks only to the contracts in `contracts.py` and the
`*Client` wrappers in `integrations/` -- never to a concrete
simulated/real implementation directly. See
[`docs/SWAP_GUIDE.md`](docs/SWAP_GUIDE.md) for the full swap table.

## Setup

```powershell
.\run.ps1
```

This creates `.venv`, installs `requirements.txt`, copies `.env.example`
to `.env` if missing, generates the synthetic RAG dataset if missing, and
builds the vector index. Every setting has a safe default -- **the app
runs with zero configuration.**

To enable the live LLM, set in `.env` (Groq recommended -- fast, and `llama-3.3-70b-versatile` has held up reliably where Cirrascale's equivalent model has been intermittently overloaded):
```
LLM_BACKEND=groq
GROQ_API_KEY=<your Groq API key>
```
Or, for Cirrascale instead:
```
LLM_BACKEND=cirrascale
INFERENCE_CLOUD_API_KEY=<your Cirrascale AI Suite key>
```

## Running

```powershell
.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```
Open **http://localhost:8000/** -- the backend serves the dashboard
directly. Toggle **Live** mode to drive it interactively; **Demo** mode
(the default) shows the static, deterministic scenario with no backend
calls at all. The layout is responsive (full-width on a laptop, stacks
to a single column on a phone) and the chat panel accepts voice input via
the browser's Web Speech API (Chrome/Edge; the mic button hides itself on
unsupported browsers) as well as typed questions.

The dashboard keeps two deliberately separate measures:

- **Bench Health** describes whether the bench is operationally healthy now.
- **Estimated success likelihood** estimates whether the selected active test
  will pass. It is produced by `PredictionService`, never by an LLM and never
  from Agent 1 correlation confidence or root-cause confidence.

## Live test-success prediction

The baseline starts at 82 percentage points and adds centralized, explainable
feature impacts before clamping the result to 0-100%:

```text
estimated_success = clamp((82 + sum(feature_impacts_pp)) / 100, 0, 1)
```

The feature impacts cover current temperature and humidity, both rolling
slopes, sensor freshness/device state, motion for motion-sensitive tests,
pipeline warnings and failures, open incident severity, recovery progress,
recent labeled outcomes for the same bench and test type, and recurring
physical/digital or root-cause patterns. The main weights are reviewed in one
immutable `BaselinePredictionConfig` in
`app/services/prediction_service.py`: temperature above 30 C is -2.2 pp/C
(capped at -28), rising temperature is capped at -10 pp, humidity excess and
rise are capped at -14/-6 pp, pipeline warning/failure/build failure are
-8/-18/-22 pp, open warning/failure/critical incidents are -6/-12/-18 pp,
and successful recovery is +12 pp. Recent comparable outcomes can move the
estimate by at most +/-6 pp.

`model_confidence` reports input completeness and freshness, not statistical
calibration. The confidence interval widens as that input confidence falls.
`sample_count` is the number of labeled passed/failed runs for the same bench
and test type. Every baseline result is explicitly `uncalibrated`, regardless
of sample count.

Prediction endpoints:

```text
GET   /api/benches/{bench_id}/prediction
GET   /api/benches/{bench_id}/prediction/history?minutes=5|15|60
GET   /api/predictions/stream
GET   /api/predictions/evaluation
POST  /api/test-runs
PATCH /api/test-runs/{test_run_id}
```

The SSE stream carries monotonically ordered prediction/context events and
five-second heartbeats. History is persisted in SQLite, returned in time order,
and bounded to 600 prediction points and 600 events per response.

MVP defaults for the PRD's open decisions:

- A CI/test adapter (or operator) explicitly creates and completes test runs
  through the API; no run is inferred from an incident.
- One shared baseline is used initially. `test_type` scopes prior outcomes,
  and metadata can mark a test `motion_sensitive`.
- Calibration language never changes automatically. Approval requires a
  representative labeled dataset and offline reliability/Brier evaluation.
- Prediction history has no automatic retention deletion yet; API and browser
  responses are bounded (the browser keeps 720 points and renders at most 240).
- The compact panel shows the two strongest positive and negative live drivers;
  the API and persisted prediction retain every factor.
- A score never authorizes recovery or another operational action.

## Environment variables

See [`.env.example`](.env.example) for the full list with defaults, and
[`docs/SWAP_GUIDE.md`](docs/SWAP_GUIDE.md) for what each one controls.
Every credential-shaped variable (`INFERENCE_CLOUD_API_KEY`,
`JIRA_API_TOKEN`, `SLACK_WEBHOOK_URL`) is optional -- its absence just
means that boundary stays on its mock/simulated backend. Nothing is ever
committed to git (`.env` is gitignored).

## Demo

**Interactively**, via the dashboard's Demo Control Panel in Live mode:
1. `Reset` -> `Inject Overheating (B3)` -> `Inject Pipeline Timeout (B3)`
   -> `Run Investigation`
2. Select the incident in **Incident Details & Chat** and ask a question
   (typed or via the mic button) to get the grounded + LLM-suggestion answer
3. `Authorize Recovery` -> `Step Recovery` (repeat until succeeded)
4. Submit feedback

**Or scripted**, regenerating the exact static snapshot the dashboard's
Demo mode shows:
```powershell
.venv\Scripts\python.exe scripts\run_demo_scenario.py
```

The static B3 prediction story starts at a high estimate, falls as temperature
rises and pipeline `4421` times out, marks the incident and recovery events,
improves through cooldown/rerun, and ends with a structured `passed` outcome.
The generator uses a temporary database, index, and copy of the RAG seed corpus,
so regenerating demo files cannot mutate runtime data or checked-in learning
memory.

Full narrated walkthrough: [`docs/DEMO_SCRIPT.md`](docs/DEMO_SCRIPT.md).

## Deploying the dashboard to GitHub Pages

See [`docs/GITHUB_PAGES.md`](docs/GITHUB_PAGES.md) -- in short: run
`scripts/run_demo_scenario.py` to (re)generate `web/demo_data/*.json`,
then point GitHub Pages at the `web/` folder. No backend required for
the static demo.

## Arduino UNO Q

The sensor/actuator node is hand-written (see
[`arduino/labmate_sensor_node/README.md`](arduino/labmate_sensor_node/README.md)
for wiring, and [`docs/SWAP_GUIDE.md`](docs/SWAP_GUIDE.md) for why it's
hand-written rather than QUAD-codegen'd). Set `SENSOR_SOURCE=real` and
`ACTUATOR_MODE=real` in `.env` to use real hardware instead of the
simulator.

## Tests

```powershell
.venv\Scripts\python.exe -m pytest -q
```
119 tests covering every contract, all four agents (including all of
Agent 1's four detection outcomes and Agent 4's full recovery
lifecycle), the LLM client's fallback behavior (including the dual
grounded/capability chat answer), the on-demand `ChatService`, the bench
health score, the learning feedback loop (including a regression test
proving it never mutates the real, checked-in dataset), a regression test
proving the automatic pipeline never calls the LLM, and a full end-to-end
Bench B3 overheating scenario driven through the HTTP API. Prediction coverage
includes contracts, persistence, formula behavior, API/SSE ordering and
redaction, no-build frontend helpers, responsive/accessibility checks, static
demo integrity, update latency, and the complete pass-outcome story. The nine
dependency-free Node frontend checks are invoked by pytest as part of this
total.

## What's real vs. simulated by default

Everything is simulated/mocked out of the box: `SENSOR_SOURCE=simulated`,
`LOG_SOURCE=simulated`, `LLM_BACKEND=mock`, `JIRA_MODE=mock`,
`SLACK_MODE=mock`, `ACTUATOR_MODE=simulated`. The only thing that's
"real" by default is the FastAPI backend, SQLite persistence, and vector
retrieval over the synthetic dataset -- all genuinely running code, not
faked. Flip individual flags in `.env` to bring in real hardware/services
one boundary at a time; see `docs/SWAP_GUIDE.md`.

## Known limitations

- The on-device Snapdragon NPU LLM path (`LLM_BACKEND=npu`) is a stub --
  see `docs/SWAP_GUIDE.md`'s last section for exactly what's needed to
  wire it up.
- The vector index is an exact brute-force numpy search, not a real
  FAISS index (see `app/rag/faiss_store.py`'s docstring for why -- this
  is a deliberate portability decision, not a shortcut with a downside
  at this corpus size).
- Real Jira/Slack/Arduino paths are implemented and unit-testable but
  have not been exercised against live credentials/hardware in this
  environment.
- The success estimate is an explainable heuristic, not a calibrated
  probability. Both passed and failed outcomes are now retained, and
  `/api/predictions/evaluation` reports reliability bins with sample counts,
  but representative production labels and formal calibration are still
  required before the `uncalibrated` label can be removed.
- Prediction records currently persist indefinitely in the local SQLite store;
  retention/archival policy is still an operational decision.
