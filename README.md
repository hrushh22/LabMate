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
The LLM is never called automatically -- it only runs when a human asks
a question via the dashboard's chat panel (typed or by voice). Chat
always answers something: a question about the scoped incident gets two
linked answers (one grounded strictly in retrieved historical Jira
tickets/runbooks, one combining that evidence with the model's own
broader engineering knowledge); a question about incidents in general
without naming one gets the same, plus a note saying which incident it
defaulted to; anything unrelated (a greeting, small talk) just gets a
plain answer, with no incident data dragged in.

See [`PLAN.md`](PLAN.md) for the full build specification this
implementation follows.

## Team

- Hrushik Mehta — hrushikmehta22@gmail.com
- Jusung Han — jusunghan2@gmail.com
- Amol Dhamane — amol24d@gmail.com
- Sridhar Gopa — sridhargopa@gmail.com

## Highlights

- **Correlated incident detection** -- a physical anomaly (temperature/
  humidity) and a digital failure (pipeline timeout, crash, ...) on the
  same bench within a time window are treated as one incident, with a
  confidence score, not two unrelated alerts.
- **Real physical response** -- the Arduino UNO Q's LED reacts to
  severity automatically (green/yellow/red); the buzzer sounds a fixed
  2.5s pulse specifically when humidity crosses its own tunable
  threshold, alongside a dashboard alert and drafted Jira ticket/Slack
  message.
- **On-demand LLM chat that always answers, on-topic or not** -- ask
  about an incident (typed or by voice) and get two linked answers, one
  grounded strictly in retrieved historical Jira tickets/runbooks and
  one combining that evidence with the model's broader knowledge, kept
  visibly separate so it's clear what's retrieved fact versus model
  judgment; ask something general about incidents and it says which one
  it's answering about; say "hi" and it just chats back, no Jira
  citations dragged in for no reason. Supports image/document
  attachments too.
- **Live test-success prediction** -- a pure-numpy Isolation Forest scores
  each bench's rolling sensor history in real time, rendered as a
  color-banded (likely/watch/high-risk) probability chart with a live
  SSE stream, 5/15/60-minute windows, and per-factor driver breakdown.
- **Autonomous, bounded recovery** -- Agent 4 only engages for CRITICAL
  incidents, runs a step-by-step recovery plan, and stops itself rather
  than looping forever.
- **Simulated by default, one flag from real** -- every external
  boundary (sensors, logs, LLM, Jira, Slack, actuators) has a mock/sim
  implementation and a real one behind the same interface; see
  [`docs/SWAP_GUIDE.md`](docs/SWAP_GUIDE.md).
- **Responsive dashboard, light/dark theme, works offline** -- a
  dependency-free static frontend (no build step, no CDN calls) that
  runs equally well from the local backend, a phone on the same network,
  or a public GitHub Pages link with automatic demo-data fallback.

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
│   ├── services/                bench health, local ML prediction, learning, demo scenario
│   └── store/                   SQLite persistence
├── web/                          static dashboard (GitHub Pages-hostable, demo + live modes)
├── arduino/labmate_sensor_node/  hand-written UNO Q sketch
├── scripts/                      dataset generation, FAISS indexing, demo scenario runner
├── tests/                        pytest suite (137 tests)
└── docs/                         SWAP_GUIDE, GITHUB_PAGES, DEMO_SCRIPT
```

Every agent talks only to the contracts in `contracts.py` and the
`*Client` wrappers in `integrations/` -- never to a concrete
simulated/real implementation directly. See
[`docs/SWAP_GUIDE.md`](docs/SWAP_GUIDE.md) for the full swap table.

## Setup

### Prerequisites

LabMate's primary target is a Copilot+ PC running Windows 11 on ARM64. Before
starting, install:

- [Git for Windows](https://git-scm.com/download/win)
- [Python 3.12 for Windows ARM64](https://www.python.org/downloads/windows/),
  with `python` added to `PATH`
- Windows PowerShell 5.1 or PowerShell 7

No API keys, external services, Arduino, Node.js, or C/C++ build tools are
required for the default simulated application. Internet access is required
the first time Python installs the packages in `requirements.txt`.

### Install from scratch

Open PowerShell and run:

```powershell
git clone https://github.com/hrushh22/LabMate.git
cd LabMate
.\run.ps1
```

If Windows prevents local scripts from running, enable them only for the
current PowerShell process and retry setup:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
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
# Reachable from other devices on the same network (phone, tablet, ...):
.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 0.0.0.0
```
Open **http://localhost:8000/** -- the backend serves the dashboard
directly. **Live** mode (the default) drives the dashboard from the real
backend; if it's ever unreachable, the dashboard automatically falls
back to the static, deterministic **Demo** scenario instead of showing a
broken page. The layout is responsive (full-width on a laptop, stacks to
a single column on a phone), supports a light/dark theme toggle (top
bar), and chat lives behind a floating button (bottom-right, visible on
scroll) that opens a slide-in panel accepting voice input via the
browser's Web Speech API (Chrome/Edge; the mic button hides itself on
unsupported browsers), typed questions, and image/document attachments.

To reach the dashboard from a phone or other device on the same network,
start the backend with `--host 0.0.0.0` (see below) and open
`http://<your-machine's-LAN-IP>:8000/` -- `web/config.js`'s `apiBaseUrl`
defaults to `window.location.origin`, so Live mode works from whatever
address actually reached the page, with no manual edit needed.

## Running with Docker

Build and start LabMate with Docker Compose:

```bash
docker compose up --build -d
docker compose ps
```

Open **http://localhost:8000/**. Stop the service with:

```bash
docker compose down
```

The `labmate-data` named volume persists the SQLite database, learned incident
corpus, and vector index across container replacements. `docker compose down`
keeps this volume; only add `--volumes` when you intentionally want to erase
all persisted LabMate data.

The simulated/mock configuration works without a `.env` file. To enable live
integrations, copy `.env.example` to `.env` and add credentials locally. The
Docker build excludes `.env`, so secrets are supplied at runtime rather than
stored in the image.

### Run the image on another machine

For machines with the same CPU architecture, transfer the image as a file:

```bash
# Build and export on the source machine.
docker build -t labmate:latest .
docker save -o labmate.tar labmate:latest

# Copy labmate.tar and compose.yaml to the target machine, then run:
docker load -i labmate.tar
docker compose up -d --no-build
```

Alternatively, publish a multi-platform image to a container registry:

```bash
docker login
docker buildx build --platform linux/amd64,linux/arm64 \
  -t YOUR_REGISTRY_USER/labmate:latest --push .
```

On the target machine, replace `image: labmate:latest` in `compose.yaml` with
the registry image name, remove the `build` section, and run:

```bash
docker compose pull
docker compose up -d
```

For a one-off run without Compose:

```bash
docker run -d --name labmate --restart unless-stopped \
  -p 8000:8000 -v labmate-data:/data \
  --env-file .env labmate:latest
```

Omit `--env-file .env` when using the default simulated/mock configuration.

The dashboard keeps two deliberately separate measures:

- **Bench Health** describes whether the bench is operationally healthy now.
- **Estimated success likelihood** estimates whether the selected active test
  will pass. It is produced by `PredictionService`, never by an LLM and never
  from Agent 1 correlation confidence or root-cause confidence.

## Live test-success prediction

The Prediction Board runs a pure-numpy Isolation Forest
(`app/services/isolation_forest.py`) -- no scipy, no scikit-learn. That's
deliberate: scipy's compiled extensions are blocked outright by a Windows
Application Control policy on some development machines, which made
scikit-learn permanently unusable there regardless of version. The forest is
fit fresh on every prediction from each bench's own rolling sensor history
(temperature, humidity, motion) -- there is no persisted model artifact, no
training script, and nothing to go stale or become version-incompatible.

A bench needs some history before its estimate is meaningful: with only one
or two readings, every point trivially looks "normal" (there is nothing yet
to compare it against), which is reported honestly via
`data_quality_status: "limited"` and a small `sample_count`. As more readings
accumulate, the estimate reflects how anomalous the current reading is
relative to that bench's own recent baseline. `model_status` is always
`uncalibrated`: this is an anomaly score, not a statistically validated
probability. The strongest positive and negative drivers are computed by
re-scoring with each input (temperature, humidity, motion) neutralized to
the baseline mean and reporting the resulting shift -- the same
"recompute without this feature" technique the earlier fitted-model version
used, generalized to a black-box scorer instead of a linear one.

A companion manual linear-regression helper (`linear_trend` /
`minutes_to_threshold` in the same module) projects whether temperature or
humidity is trending toward its incident threshold and roughly how soon,
surfaced on the dashboard as the "Trend" line.

Prediction endpoints:

```text
GET   /api/benches/{bench_id}/prediction
GET   /api/benches/{bench_id}/prediction/history?minutes=5|15|60
GET   /api/predictions/stream
GET   /api/predictions/evaluation
POST  /api/test-runs
PATCH /api/test-runs/{test_run_id}
```

History and stream records remain compatible with the first Prediction Board
release. SQLite prediction history is pruned per bench, API responses are
bounded to 600 points/events, and a missing or incompatible artifact produces
an explicit unavailable state without interrupting the rest of LabMate.

## Storage & retrieval

### SQLite persistence

Every entity LabMate ever creates -- incidents, sensor readings, test
runs, predictions, chat turns, bench health, learning feedback, and more
(17 distinct types) -- lands in **one generic table**, not one table per
model:

```sql
CREATE TABLE IF NOT EXISTS entities (
    kind TEXT NOT NULL,        -- entity-type discriminator, e.g. "incident", "sensor_reading"
    id TEXT NOT NULL,          -- that entity's own natural key
    bench_id TEXT,             -- pulled out just so it can be indexed/filtered on
    data TEXT NOT NULL,        -- the full pydantic model, serialized whole as JSON
    created_at TEXT NOT NULL,  -- set once, preserved across updates
    updated_at TEXT NOT NULL,  -- refreshed on every write
    PRIMARY KEY (kind, id)
);
CREATE INDEX idx_entities_kind  ON entities (kind, created_at);
CREATE INDEX idx_entities_bench ON entities (kind, bench_id, created_at);
```

This is deliberate, not a shortcut: LabMate has no relational queries
that need joins or foreign keys, every entity is already a self-contained
pydantic model, and a generic store means **adding a new contract never
requires a migration** -- it just needs a new `kind` string. Writes go
through a single upsert (`INSERT ... ON CONFLICT(kind, id) DO UPDATE`),
reads deserialize the JSON blob straight back into the original pydantic
model.

The database lives at `app/store/labmate.db` (created automatically on
first run -- nothing to set up), overridable via `DB_PATH`. It's one
shared SQLite connection for the whole process (`check_same_thread=False`,
since FastAPI runs sync endpoints across a thread pool) guarded by a
single `threading.RLock`, not a connection pool -- appropriate for a
single-uvicorn-worker app, not a design meant to scale to many
concurrent writers. There's no WAL mode and no migrations system by
design; see `app/store/incident_store.py`'s module docstring for the
full reasoning. `/api/demo/reset` wipes the table for a clean demo
slate; the Docker Compose setup persists this file (and the vector
index below) across container replacements via the `labmate-data`
named volume.

### Retrieval-augmented chat (RAG)

When you ask the dashboard's chat a question about an incident, one of
its two answers is grounded in **retrieved historical Jira
tickets/runbooks** -- that retrieval is a small local vector-search
stack, not an external service:

1. **Corpus** -- `app/rag/seed_incidents.json`, ~250 synthetic records
   (support tickets + runbooks) covering every incident category from
   `PLAN.md` (hardware, environment, CI/CD, test infrastructure,
   software, RF-lab-specific). Generated deterministically (seeded RNG,
   zero network calls) by `scripts/generate_synthetic_data.py` -- there's
   no real Jira access, so this is LabMate's substitute institutional
   memory, built to look and read like the real thing.
2. **Embeddings** -- `EMBEDDING_BACKEND=hashing` (default): a
   dependency-free hashing-trick bag-of-words embedder (each token
   MD5-hashed into one of 512 buckets, L2-normalized so a dot product
   equals cosine similarity) -- needs only numpy. Set
   `EMBEDDING_BACKEND=sentence_transformers` for real semantic
   embeddings (`all-MiniLM-L6-v2`) instead, opt-in because it pulls in
   `torch`, which has no Windows-on-ARM64 wheel -- this project's own
   primary target hardware.
3. **Index** -- `app/rag/faiss_store.py` is named for continuity with
   `PLAN.md` but is actually an **exact brute-force numpy cosine-similarity
   search**, not a real FAISS ANN index, for the same reason:
   `faiss-cpu` doesn't reliably ship Windows-on-ARM64 wheels either. At
   ~250 records, brute force is exact and takes single-digit
   milliseconds, so nothing meaningful is being traded away; if the
   corpus ever grows large enough for that to change, only
   `VectorIndex.search()` needs to be swapped for a real ANN library --
   nothing above that module would need to change.

Building the index writes two files (`FAISS_INDEX_PATH`, default
`app/rag/faiss_index.npz`, plus a matching `.meta.json` alongside it):
the embedding matrix, and the record list next to a SHA-256 hash of the
seed file used to build it -- so an index built from a stale corpus is
detected and rebuilt automatically rather than silently served. Setup
is one command, and `run.ps1` already runs it for you:

```powershell
.venv\Scripts\python.exe scripts\generate_synthetic_data.py  # only if seed_incidents.json is missing
.venv\Scripts\python.exe scripts\seed_faiss.py                # builds + persists the index
```

After the corpus changes underneath an already-built index (for
example, the learning-feedback loop appending a newly-resolved
incident), use `scripts\rebuild_faiss.py` instead of `seed_faiss.py` --
it force-rebuilds rather than trusting what's already on disk.
`scripts/run_demo_scenario.py` builds its static snapshot against a
temporary database, index, and corpus copy, so regenerating demo data
can never mutate the real database or the checked-in learning corpus.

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
2. Open the floating chat button (bottom-right) and ask a question about
   the incident shown in **Incident Details** (typed or via the mic
   button) to get the grounded + LLM-suggestion answer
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

`.github/workflows/deploy-pages.yml` publishes `web/` to GitHub Pages
automatically on every push to `main` that touches it -- no manual
branch/folder configuration needed. See
[`docs/GITHUB_PAGES.md`](docs/GITHUB_PAGES.md) for the full picture,
including how Live mode behaves when the page isn't served by the
backend itself. To refresh the static story it shows, regenerate
`web/demo_data/*.json` first:
```powershell
.venv\Scripts\python.exe scripts\run_demo_scenario.py
```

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
137 tests covering every contract, all four agents (including all of
Agent 1's four detection outcomes and Agent 4's full recovery
lifecycle), the LLM client's fallback behavior (including the dual
grounded/capability chat answer and its specific/general/smalltalk
intent classification), the on-demand `ChatService`, the bench
health score, the learning feedback loop (including a regression test
proving it never mutates the real, checked-in dataset), a regression test
proving the automatic pipeline never calls the LLM, the humidity-buzzer
threshold and its fixed-duration pulse behaving independently of general
incident severity, and a full end-to-end Bench B3 overheating scenario
driven through the HTTP API.
Prediction coverage includes contracts, persistence, model
training/inference behavior, API/SSE ordering and redaction, no-build
frontend helpers, responsive/accessibility checks, static demo integrity,
update latency, and the complete pass-outcome story. The ten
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
  FAISS index -- see the "Storage & retrieval" section above for why
  (deliberate portability decision, not a shortcut with a downside at
  this corpus size).
- Real Jira/Slack/Arduino paths are implemented and unit-testable but
  have not been exercised against live credentials/hardware in this
  environment.
- The starter success model is learned from synthetic outcomes, not calibrated
  against representative real runs. Both passed and failed outcomes are now retained, and
  `/api/predictions/evaluation` reports reliability bins with sample counts,
  but representative production labels and formal calibration are still
  required before the `synthetic_only` label can be promoted.
- Prediction history is bounded to 600 points and events per bench. A longer
  compliance/archive policy remains an operational decision.

## License

[MIT](LICENSE)

## References

- [FastAPI documentation](https://fastapi.tiangolo.com/)
- [Pydantic documentation](https://docs.pydantic.dev/)
- [NumPy documentation](https://numpy.org/doc/)
- [Arduino UNO Q documentation](https://docs.arduino.cc/hardware/uno-q/)
- [GitHub Pages documentation](https://docs.github.com/pages)
