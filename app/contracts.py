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

from pydantic import BaseModel, Field, ConfigDict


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
