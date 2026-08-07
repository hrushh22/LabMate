"""Central configuration.

Every external boundary (sensors, logs, LLM, Jira, Slack, actuator) is
selected here by a single env-driven flag. Agent/service code depends
only on `Settings`, never on `os.environ` directly, so the simulated <->
real swap is always a config change, not a code change.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- Backend selection (simulated is always the safe default) ---
    sensor_source: str = "simulated"  # simulated | real
    log_source: str = "simulated"  # simulated | real
    llm_backend: str = "mock"  # mock | cirrascale | groq | npu
    jira_mode: str = "mock"  # mock | real
    slack_mode: str = "mock"  # mock | real
    actuator_mode: str = "simulated"  # simulated | real
    embedding_backend: str = "hashing"  # hashing | sentence_transformers

    # --- Cirrascale AI Suite (live LLM) ---
    inference_cloud_api_key: str = ""
    inference_cloud_endpoint: str = "https://aisuite.cirrascale.com/apis/v2"
    inference_cloud_model: str = "Llama-3.3-70B"
    llm_fallback_model: str = "Llama-3.1-8B"
    llm_timeout_seconds: float = 30.0

    # --- Groq (live LLM, set LLM_BACKEND=groq to use) ---
    groq_api_key: str = ""
    groq_endpoint: str = "https://api.groq.com/openai/v1"
    groq_model: str = "llama-3.3-70b-versatile"

    # --- Real Jira (only used when jira_mode=real) ---
    jira_base_url: str = ""
    jira_api_token: str = ""
    jira_project_key: str = "LAB"

    # --- Real Slack (only used when slack_mode=real) ---
    slack_webhook_url: str = ""

    # --- Local vision chat (Ollama, image attachments in the incident chat) ---
    # Not behind a mock/real mode switch like the other integrations: there's
    # no meaningful mock for "describe this image", so VisionClient always
    # attempts Ollama and returns an honest unavailable-message on failure.
    ollama_endpoint: str = "http://localhost:11434"
    ollama_vision_model: str = "llava:13b"
    # llava:13b on CPU-only hardware has been measured taking 3-4 minutes
    # for a single image; keep comfortable headroom above that rather than
    # timing out a request that was actually still working.
    vision_timeout_seconds: float = 300.0

    # --- Real Arduino UNO Q actuator/sensor (only used when *_mode=real) ---
    arduino_serial_port: str = "COM3"
    arduino_baud_rate: int = 115200

    # --- Agent 1 anomaly thresholds ---
    temperature_threshold_c: float = 38.0
    humidity_threshold_pct: float = 60.0
    # Above this, humidity alone is CRITICAL (red LED) even with no
    # correlated digital failure -- below humidity_threshold_pct is
    # healthy/green, between the two is WARNING/yellow.
    humidity_critical_threshold_pct: float = 75.0
    # Above this, the buzzer sounds regardless of overall severity --
    # kept as its own threshold (not just reusing the CRITICAL check)
    # so the audible alarm can be tuned independently of the red-LED
    # threshold above.
    humidity_buzzer_threshold_pct: float = 85.0
    correlation_window_seconds: float = 30.0
    digital_failure_event_types: tuple[str, ...] = (
        "timeout",
        "error",
        "crash",
        "failure",
        "build_failure",
    )

    # --- Storage ---
    db_path: str = "app/store/labmate.db"

    # --- RAG ---
    rag_top_k: int = 3
    faiss_index_path: str = "app/rag/faiss_index.npz"
    seed_incidents_path: str = "app/rag/seed_incidents.json"

    # --- Test success prediction ---
    prediction_model_path: str = "app/models/test_success_logistic.joblib"
    prediction_metadata_path: str = "app/models/test_success_logistic.metadata.json"
    prediction_training_data_path: str = "app/models/test_success_training.json"

    # --- Server ---
    host: str = "0.0.0.0"
    port: int = 8000
    cors_allow_origins: tuple[str, ...] = ("*",)


@lru_cache
def get_settings() -> Settings:
    return Settings()
