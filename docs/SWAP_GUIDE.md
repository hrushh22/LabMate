# Swap Guide: Simulated -> Real

Every external boundary in LabMate is implemented twice -- a simulated/mock
backend and a real one -- selected by a single environment variable. Agent
code never knows which one is active. This is the mechanism that lets the
whole system be built and tested with zero hardware, then flipped to real
components one at a time without touching agent logic.

| Boundary | Env var | Values | Simulated backend | Real backend |
|---|---|---|---|---|
| Sensors | `SENSOR_SOURCE` | `simulated` \| `real` | `SimulatedSensorSource` -- timer-driven with injectable anomalies | `RealSensorSource` -- reads JSON lines from the Arduino UNO Q over serial |
| Digital logs | `LOG_SOURCE` | `simulated` \| `real` | `SimulatedLogSource` -- synthetic timeout/error lines | `RealLogSource` -- tails a real CI/CD log file |
| LLM reasoning | `LLM_BACKEND` | `mock` \| `cirrascale` \| `npu` | `MockLLMProvider` -- deterministic, derived from retrieved evidence | `CirrascaleProvider` (live, Llama-3.3-70B) today; `FutureNPUProvider` (Snapdragon on-device) is a stub -- see below |
| Jira | `JIRA_MODE` | `mock` \| `real` | `MockJiraProvider` -- in-memory drafted tickets | `RealJiraProvider` -- real Jira REST API (`JIRA_BASE_URL`, `JIRA_API_TOKEN`) |
| Slack/Teams | `SLACK_MODE` | `mock` \| `real` | `MockSlackProvider` -- in-memory sent messages | `RealSlackProvider` -- posts to `SLACK_WEBHOOK_URL` |
| LED/buzzer | `ACTUATOR_MODE` | `simulated` \| `real` | `ConsoleActuatorProvider` -- logs state, mirrored on the dashboard | `ArduinoActuatorProvider` -- sends `LED <COLOR>` / `BUZZER <ON\|OFF>` over serial |
| Embeddings | `EMBEDDING_BACKEND` | `hashing` \| `sentence_transformers` | `HashingEmbedder` -- dependency-free, deterministic (default) | `SentenceTransformerEmbedder` -- real semantic embeddings, opt-in |

All of the above are set in `.env` (copy from `.env.example`) or as real
environment variables -- see `app/config.py::Settings` for every field and
its default.

## Resilience: every real provider has a fallback, always

`llm_client.py`, `jira_client.py`, `slack_client.py`, and
`actuator_client.py` each wrap their real provider in a `*Client` class
that tries the configured backend first and **transparently falls back
to the mock/simulated implementation on any failure** -- a missing API
key, an unreachable network, a bad credential. This means:

- Setting `LLM_BACKEND=cirrascale` with no `INFERENCE_CLOUD_API_KEY` set
  does not crash the app -- it logs a warning and runs on the mock.
- A live demo never dies because a hotel Wi-Fi drops mid-incident.

## Why embeddings default to hashing, not sentence-transformers

`sentence-transformers` pulls in `torch`, which **has no win-arm64
wheel** -- installing it by default would break this exact class of
Snapdragon X Elite dev machine that this project targets. `HashingEmbedder`
needs only `numpy`, is fully deterministic, and is more than accurate
enough for exact nearest-neighbor search over LabMate's ~250-record
synthetic corpus (see `app/rag/embeddings.py`'s docstring). Set
`EMBEDDING_BACKEND=sentence_transformers` and `pip install
sentence-transformers` only if you specifically want real semantic
embeddings and your platform can install torch.

## Why the vector index is numpy, not real FAISS

`app/rag/faiss_store.py` implements an exact brute-force cosine-similarity
search rather than depending on the `faiss-cpu` package. `faiss-cpu` does
not reliably ship wheels for Windows-on-ARM64, and at this corpus size
(~250 records) brute force is exact and takes single-digit milliseconds --
there is no accuracy or meaningful latency being traded away. If the
corpus ever grows large enough that this stops being instant, swap the
`VectorIndex.search()` implementation for a real ANN library; nothing
above that module needs to change.

## The one boundary that's a stub, not a swap: on-device NPU LLM

`FutureNPUProvider` (`LLM_BACKEND=npu`) raises `NotImplementedError`
today. Wiring it up requires:

1. Registering the QUAD MCP server in a Claude Code session:
   ```
   claude mcp add --transport http quad "<url>" -H "Authorization: Bearer $QUAD_MCP_TOKEN"
   ```
   (token from the `QUAD MCP Token` file in the workspace root -- it
   isn't connected by default.)
2. Running the `quad-npu-prereqs` skill to provision the AI Hub Models
   token + arch-correct NPU wheels.
3. Running the `quad-convert` skill to build/pull a Genie-exported model
   bundle for the Snapdragon X Elite NPU.
4. Implementing `FutureNPUProvider.generate_root_cause()` against that
   bundle, following the same `{"root_cause", "confidence",
   "recommended_fix"}` contract every other provider returns.

## Arduino UNO Q: hand-written, not QUAD-codegen'd

`arduino/labmate_sensor_node/labmate_sensor_node.ino` is hand-written.
QUAD's Arduino GPIO code generator (tracked as gap **G6** in this
project's hackathon ticket) has no UNO Q sample and known TODO bodies in
its template, so generating this sketch via `quad-codegen` isn't
possible today. The sketch is small and well-scoped enough that this is
a minor, one-line risk, not a blocker -- see the file's own header
comment for wiring assumptions.
