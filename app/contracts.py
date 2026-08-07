"""Data contracts for LabMate.

Every boundary in the system (sensors, logs, agents, integrations) speaks
these models and nothing else. Agent code never imports a source or
integration's internal types directly -- it imports from here.

See PLAN.md ("Data Contracts") for the frozen field list each model must
satisfy.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field, ConfigDict, field_validator, model_validator


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


class _Model(BaseModel):
    """Base model: immutable-by-convention, extra fields rejected."""

    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------------
# Original PRD contracts
# ---------------------------------------------------------------------------


class SensorReading(_Model):
    bench_id: str
    timestamp: datetime = Field(default_factory=utcnow)
    temperature_c: float
    humidity_pct: float
    motion: bool = False


class LogEvent(_Model):
    bench_id: str
    timestamp: datetime = Field(default_factory=utcnow)
    pipeline_id: str
    event_type: str
    raw_log_line: str


class Severity(str, Enum):
    CRITICAL = "critical"
    WARNING = "warning"
    FAILURE = "failure"
    INFO = "info"


class IncidentEvent(_Model):
    incident_id: str = Field(default_factory=lambda: new_id("INC"))
    bench_id: str
    timestamp: datetime = Field(default_factory=utcnow)
    severity: Severity
    signals: dict[str, Any] = Field(default_factory=dict)
    correlation_confidence: float = 0.0


class SimilarIncident(_Model):
    source: str  # "ticket" | "runbook" | "maintenance_log" | "seed_incident"
    ref_id: str
    title: str
    resolution: str
    similarity: float


class RootCauseReport(_Model):
    incident_id: str
    root_cause: str
    confidence: float
    similar_incidents: list[SimilarIncident] = Field(default_factory=list)
    recommended_fix: str
    generated_by: str = "mock"  # provider name that produced this report


class ResponseAction(_Model):
    type: str  # "dashboard_alert" | "jira_ticket" | "slack_alert" | "arduino_led" | "recovery_request"
    status: str  # "sent" | "drafted" | "triggered" | "skipped" | "requested"
    detail: dict[str, Any] = Field(default_factory=dict)


class ResponsePlan(_Model):
    incident_id: str
    actions: list[ResponseAction] = Field(default_factory=list)
    timeline: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# New contracts
# ---------------------------------------------------------------------------


class DeviceStatus(_Model):
    device_id: str
    display_name: str
    type: str  # "sensor_node" | "compute" | "llm_provider" | "cloud_accelerator" | "dashboard" | "actuator"
    status: str  # "online" | "offline" | "degraded" | "simulated"
    role: str
    mode: str  # "simulated" | "real"
    last_seen: datetime = Field(default_factory=utcnow)
    metrics: dict[str, Any] = Field(default_factory=dict)
    notes: str = ""


class RiskLevel(str, Enum):
    HEALTHY = "healthy"
    WATCH = "watch"
    HIGH_RISK = "high_risk"
    CRITICAL = "critical"


class BenchHealth(_Model):
    bench_id: str
    health_score: float
    risk_level: RiskLevel
    risk_reasons: list[str] = Field(default_factory=list)
    recommended_prevention: list[str] = Field(default_factory=list)
    updated_at: datetime = Field(default_factory=utcnow)


class IncidentExplanation(_Model):
    incident_id: str
    summary: str
    physical_reason: Optional[str] = None
    digital_reason: Optional[str] = None
    time_gap_seconds: Optional[float] = None
    bench_match: bool = False
    correlation_confidence: float = 0.0
    severity_reason: str = ""
    rag_evidence: list[str] = Field(default_factory=list)
    confidence_factors: dict[str, float] = Field(default_factory=dict)


class RecoveryStepStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"


class RecoveryStep(_Model):
    step: int
    action: str
    label: str
    status: RecoveryStepStatus = RecoveryStepStatus.PENDING
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    detail: str = ""


class RecoveryPlanStatus(str, Enum):
    AWAITING_AUTHORIZATION = "awaiting_authorization"
    IN_PROGRESS = "in_progress"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class RecoveryPlan(_Model):
    incident_id: str
    requires_human_approval: bool = True
    status: RecoveryPlanStatus = RecoveryPlanStatus.AWAITING_AUTHORIZATION
    steps: list[RecoveryStep] = Field(default_factory=list)
    final_result: Optional[str] = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class LearningFeedback(_Model):
    incident_id: str
    recommendation_correct: bool
    final_resolution: str
    should_store_in_rag: bool = True
    submitted_at: datetime = Field(default_factory=utcnow)


class ChatTurn(_Model):
    turn_id: str = Field(default_factory=lambda: new_id("CHAT"))
    incident_id: str
    question: str
    grounded_answer: str
    capability_answer: str
    citations: list[SimilarIncident] = Field(default_factory=list)
    generated_by: str = "mock"
    created_at: datetime = Field(default_factory=utcnow)
    # "text" (default, every existing turn) | "vision" | "document" |
    # "smalltalk" -- lets the chat-with-vision feature persist through the
    # same store/poll cycle as ordinary chat instead of only living in
    # browser memory, and lets the frontend render a plain, ungrounded
    # answer for a question that was never about an incident at all.
    kind: str = "text"
    attachment_name: Optional[str] = None
    # Set only for a "general" question (asking about incidents without
    # naming one) -- tells the user which incident the answer below
    # actually covers, since they didn't say. None for "specific"
    # (question clearly named/implied this incident) and "smalltalk".
    note: Optional[str] = None


# ---------------------------------------------------------------------------
# Live test-success prediction contracts
# ---------------------------------------------------------------------------


class TestRunStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    ABORTED = "aborted"


class TestOutcome(str, Enum):
    PASSED = "passed"
    FAILED = "failed"
    UNKNOWN = "unknown"


class PredictionDirection(str, Enum):
    POSITIVE = "positive"
    NEGATIVE = "negative"
    NEUTRAL = "neutral"


class PredictionModelStatus(str, Enum):
    UNAVAILABLE = "unavailable"
    SYNTHETIC_ONLY = "synthetic_only"
    UNCALIBRATED = "uncalibrated"
    CALIBRATED = "calibrated"


class PredictionEventType(str, Enum):
    TEST_STARTED = "test_started"
    SENSOR_READING = "sensor_reading"
    SENSOR_THRESHOLD = "sensor_threshold"
    PIPELINE_WARNING = "pipeline_warning"
    PIPELINE_FAILURE = "pipeline_failure"
    INCIDENT_OPENED = "incident_opened"
    INCIDENT_CLOSED = "incident_closed"
    RECOVERY_STARTED = "recovery_started"
    RECOVERY_UPDATED = "recovery_updated"
    RECOVERY_COMPLETED = "recovery_completed"
    TEST_PASSED = "test_passed"
    TEST_FAILED = "test_failed"
    TEST_ABORTED = "test_aborted"


class TestRun(_Model):
    test_run_id: str = Field(default_factory=lambda: new_id("RUN"))
    pipeline_id: str
    bench_id: str
    test_type: str
    started_at: datetime = Field(default_factory=utcnow)
    completed_at: Optional[datetime] = None
    status: TestRunStatus = TestRunStatus.RUNNING
    outcome: TestOutcome = TestOutcome.UNKNOWN
    duration_seconds: Optional[float] = Field(default=None, ge=0.0)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("started_at", "completed_at")
    @classmethod
    def normalize_test_run_timestamps(cls, value: Optional[datetime]) -> Optional[datetime]:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def validate_lifecycle(self) -> "TestRun":
        if self.status in (TestRunStatus.QUEUED, TestRunStatus.RUNNING):
            if self.outcome != TestOutcome.UNKNOWN:
                raise ValueError("queued or running test runs cannot have a final outcome")
            if self.completed_at is not None:
                raise ValueError("queued or running test runs cannot have completed_at")
        elif self.status == TestRunStatus.COMPLETED:
            if self.outcome not in (TestOutcome.PASSED, TestOutcome.FAILED):
                raise ValueError("completed test runs require a passed or failed outcome")
            if self.completed_at is None:
                raise ValueError("completed test runs require completed_at")
        elif self.status == TestRunStatus.ABORTED:
            if self.outcome != TestOutcome.UNKNOWN:
                raise ValueError("aborted test runs must have an unknown outcome")
            if self.completed_at is None:
                raise ValueError("aborted test runs require completed_at")
        if self.completed_at is not None and self.completed_at < self.started_at:
            raise ValueError("completed_at cannot be earlier than started_at")
        return self


class PredictionFactor(_Model):
    name: str
    display_name: str
    observed_value: float | int | str | bool | None = None
    impact_percentage_points: float
    direction: PredictionDirection
    reason: str


class PredictionTimelineEvent(_Model):
    event_id: str = Field(default_factory=lambda: new_id("PEVT"))
    test_run_id: str
    pipeline_id: str
    bench_id: str
    event_type: PredictionEventType
    label: str
    detail: str = ""
    timestamp: datetime = Field(default_factory=utcnow)

    @field_validator("timestamp")
    @classmethod
    def normalize_event_timestamp(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


class Prediction(_Model):
    prediction_id: str = Field(default_factory=lambda: new_id("PRED"))
    test_run_id: str
    pipeline_id: str
    bench_id: str
    success_probability: float = Field(ge=0.0, le=1.0)
    # Deprecated compatibility fields from the heuristic baseline. New ML
    # predictions leave them null until a statistically defined interval or
    # confidence method is implemented and validated.
    confidence_lower: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    confidence_upper: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    model_confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    model_status: PredictionModelStatus = PredictionModelStatus.UNCALIBRATED
    model_name: str = "logistic-regression"
    data_quality_status: str = "unknown"
    feature_snapshot: dict[str, float] = Field(default_factory=dict)
    contributing_factors: list[PredictionFactor] = Field(default_factory=list)
    sample_count: int = Field(default=0, ge=0)
    prediction_horizon: str = "run_completion"
    generated_at: datetime = Field(default_factory=utcnow)
    input_data_age_seconds: Optional[float] = Field(default=None, ge=0.0)
    model_version: str = "baseline-v1"
    trigger_event_id: Optional[str] = None

    @field_validator("generated_at")
    @classmethod
    def normalize_prediction_timestamp(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def validate_confidence_interval(self) -> "Prediction":
        if self.confidence_lower is None and self.confidence_upper is None:
            return self
        if self.confidence_lower is None or self.confidence_upper is None:
            raise ValueError("confidence interval bounds must both be provided")
        if not self.confidence_lower <= self.success_probability <= self.confidence_upper:
            raise ValueError("confidence interval must contain success_probability")
        return self


class PredictionOutcomeRecord(_Model):
    """Immutable pre-outcome features paired with a later real result."""

    test_run_id: str
    prediction_id: str
    pipeline_id: str
    bench_id: str
    test_type: str
    started_at: datetime
    completed_at: datetime
    prediction_at: datetime
    outcome: TestOutcome
    feature_schema_version: str
    feature_snapshot: dict[str, float]
    source: str = "real"

    @field_validator("started_at", "completed_at", "prediction_at")
    @classmethod
    def normalize_outcome_timestamps(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def validate_outcome_record(self) -> "PredictionOutcomeRecord":
        if self.outcome not in (TestOutcome.PASSED, TestOutcome.FAILED):
            raise ValueError("prediction outcome records require passed or failed")
        if self.source not in ("synthetic", "real"):
            raise ValueError("prediction outcome source must be synthetic or real")
        if self.prediction_at > self.completed_at:
            raise ValueError("prediction features must be captured before completion")
        return self
