"""Pydantic schemas for API request/response validation and agent output.

Conventions:
- `*Create` schemas are inputs to POST/PATCH endpoints.
- `*Response` schemas are outputs returned to clients.
- `TriageDecisionOutput` is the strict structured shape the LLM must return.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class Severity(str, Enum):
    """Incident severity levels. Mirrored exactly in the agent's system prompt."""

    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class IncidentStatus(str, Enum):
    """Lifecycle status for an incident."""

    OPEN = "open"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    CLOSED = "closed"


class Environment(str, Enum):
    """Deployment environment labels accepted by the API."""

    PRODUCTION = "production"
    STAGING = "staging"
    DEVELOPMENT = "development"


# ---------------------------------------------------------------------------
# Incident I/O
# ---------------------------------------------------------------------------


class IncidentCreate(BaseModel):
    """Inbound payload to create a new incident."""

    title: str = Field(..., min_length=3, max_length=255)
    description: str = Field(..., min_length=10)
    service: str = Field(..., min_length=1, max_length=100)
    environment: Environment = Environment.PRODUCTION


class IncidentStatusUpdate(BaseModel):
    """Inbound payload for PATCH /incidents/{id}/status."""

    status: IncidentStatus


class TriageDecisionResponse(BaseModel):
    """The triage decision as returned to API clients."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    incident_id: int
    ai_reasoning: str
    recommended_action: str
    confidence_level: int
    root_cause: str
    notify_team: str
    ticket_id: Optional[str] = None
    created_at: datetime


class AuditLogResponse(BaseModel):
    """A single audit log entry as returned to API clients."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    incident_id: int
    action: str
    performed_by: str
    details: str
    timestamp: datetime


class IncidentResponse(BaseModel):
    """An incident summary (no nested decision/audit log)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    description: str
    service: str
    environment: str
    severity: Optional[str] = None
    status: str
    created_at: datetime
    updated_at: datetime


class IncidentDetailResponse(IncidentResponse):
    """An incident with its full triage decision and audit log."""

    decision: Optional[TriageDecisionResponse] = None
    audit_logs: List[AuditLogResponse] = Field(default_factory=list)


class IncidentTriageResponse(BaseModel):
    """Full response for POST /incidents — the incident plus its decision."""

    incident: IncidentResponse
    decision: TriageDecisionResponse


class StatsResponse(BaseModel):
    """Aggregate stats for GET /stats."""

    total_today: int
    total_all_time: int
    by_severity: dict
    by_status: dict
    average_triage_time_seconds: Optional[float] = None
    critical_count_today: int


# ---------------------------------------------------------------------------
# Strict structured shape the LLM must return
# ---------------------------------------------------------------------------


class TriageDecisionOutput(BaseModel):
    """The exact structured output the triage agent must produce.

    The LLM is instructed to return JSON conforming to this schema. We then
    validate it via Pydantic before persisting or acting on the decision.
    """

    severity: Severity
    confidence: int = Field(..., ge=0, le=100)
    root_cause: str = Field(..., min_length=1)
    impact_assessment: str = Field(..., min_length=1)
    recommended_actions: List[str] = Field(..., min_length=1)
    notify_team: List[str] = Field(default_factory=list)
    escalate_immediately: bool = False
    ticket_title: str = Field(..., min_length=1, max_length=200)
    ticket_body: str = Field(..., min_length=1)

    @field_validator("recommended_actions")
    @classmethod
    def _strip_empty_actions(cls, v: List[str]) -> List[str]:
        cleaned = [a.strip() for a in v if a and a.strip()]
        if not cleaned:
            raise ValueError("recommended_actions must contain at least one non-empty entry")
        return cleaned
