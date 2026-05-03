"""LangChain tools used by the triage agent.

Four tools are exposed:
- `send_slack_notification` — Slack notification (or console fallback)
- `create_ticket`           — generates a ticket id and stores its details
- `log_decision`            — records the AI decision in the audit log
- `update_incident_status`  — mutates the incident lifecycle status

Each tool takes a Pydantic args schema so the LLM can produce structured
calls, and each one is safe to invoke directly from Python (the orchestrator
in `triage_agent.py` calls them programmatically rather than via tool-calling
LLM round-trips, since the structured-output flow is deterministic and
faster).
"""

from __future__ import annotations

import logging
from typing import List, Optional

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from app.database import session_scope
from app.models import Incident, TriageDecision
from app.services import logger as audit_logger
from app.services.notification import send_slack_notification as _send_slack
from app.services.ticket_service import create_ticket as _create_ticket

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Args schemas
# ---------------------------------------------------------------------------


class SlackNotificationArgs(BaseModel):
    incident_id: int
    title: str
    severity: str
    service: str
    environment: str
    root_cause: str
    recommended_actions: List[str]
    notify_team: List[str] = Field(default_factory=list)


class CreateTicketArgs(BaseModel):
    incident_id: int
    title: str
    body: str
    severity: str


class LogDecisionArgs(BaseModel):
    incident_id: int
    ai_reasoning: str
    recommended_action: str
    confidence_level: int
    root_cause: str
    notify_team: List[str] = Field(default_factory=list)
    ticket_id: Optional[str] = None


class UpdateStatusArgs(BaseModel):
    incident_id: int
    status: str
    performed_by: str = "triage-agent"


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------


def slack_notification_tool(
    incident_id: int,
    title: str,
    severity: str,
    service: str,
    environment: str,
    root_cause: str,
    recommended_actions: List[str],
    notify_team: List[str],
) -> dict:
    """Send a Slack notification (or simulate one) for the triaged incident."""
    result = _send_slack(
        incident_id=incident_id,
        title=title,
        severity=severity,
        service=service,
        environment=environment,
        root_cause=root_cause,
        recommended_actions=recommended_actions,
        notify_team=notify_team,
    )
    with session_scope() as db:
        audit_logger.record_audit(
            db,
            incident_id=incident_id,
            action="slack_notification",
            details={
                "delivered": result.get("delivered"),
                "simulated": result.get("simulated"),
                "teams": notify_team,
            },
            commit=False,
        )
    return result


def create_ticket_tool(
    incident_id: int,
    title: str,
    body: str,
    severity: str,
) -> dict:
    """Create a ticket and persist its id on the incident's triage decision."""
    ticket = _create_ticket(
        incident_id=incident_id, title=title, body=body, severity=severity
    )
    with session_scope() as db:
        decision = (
            db.query(TriageDecision)
            .filter(TriageDecision.incident_id == incident_id)
            .one_or_none()
        )
        if decision is not None:
            decision.ticket_id = ticket["ticket_id"]
            db.add(decision)
        audit_logger.record_audit(
            db,
            incident_id=incident_id,
            action="ticket_created",
            details=ticket,
            commit=False,
        )
    return ticket


def log_decision_tool(
    incident_id: int,
    ai_reasoning: str,
    recommended_action: str,
    confidence_level: int,
    root_cause: str,
    notify_team: List[str],
    ticket_id: Optional[str] = None,
) -> dict:
    """Persist (or update) the triage decision and write an audit log entry."""
    teams_csv = ",".join(notify_team)
    with session_scope() as db:
        decision = (
            db.query(TriageDecision)
            .filter(TriageDecision.incident_id == incident_id)
            .one_or_none()
        )
        if decision is None:
            decision = TriageDecision(
                incident_id=incident_id,
                ai_reasoning=ai_reasoning,
                recommended_action=recommended_action,
                confidence_level=confidence_level,
                root_cause=root_cause,
                notify_team=teams_csv,
                ticket_id=ticket_id,
            )
            db.add(decision)
        else:
            decision.ai_reasoning = ai_reasoning
            decision.recommended_action = recommended_action
            decision.confidence_level = confidence_level
            decision.root_cause = root_cause
            decision.notify_team = teams_csv
            if ticket_id is not None:
                decision.ticket_id = ticket_id
            db.add(decision)
        db.flush()
        audit_logger.record_audit(
            db,
            incident_id=incident_id,
            action="decision_logged",
            details={
                "confidence_level": confidence_level,
                "notify_team": notify_team,
                "ticket_id": decision.ticket_id,
            },
            commit=False,
        )
        decision_id = decision.id
    return {"decision_id": decision_id, "incident_id": incident_id}


def update_incident_status_tool(
    incident_id: int,
    status: str,
    performed_by: str = "triage-agent",
) -> dict:
    """Update the lifecycle status of an incident."""
    allowed = {"open", "in_progress", "resolved", "closed"}
    if status not in allowed:
        raise ValueError(f"status must be one of {sorted(allowed)}, got {status!r}")
    with session_scope() as db:
        incident = db.query(Incident).filter(Incident.id == incident_id).one_or_none()
        if incident is None:
            raise ValueError(f"Incident {incident_id} not found")
        previous = incident.status
        incident.status = status
        db.add(incident)
        audit_logger.record_audit(
            db,
            incident_id=incident_id,
            action="status_updated",
            performed_by=performed_by,
            details={"from": previous, "to": status},
            commit=False,
        )
    return {"incident_id": incident_id, "status": status, "previous": previous}


# ---------------------------------------------------------------------------
# LangChain StructuredTool wrappers
# ---------------------------------------------------------------------------


SEND_SLACK_TOOL = StructuredTool.from_function(
    func=slack_notification_tool,
    name="send_slack_notification",
    description=(
        "Send a Slack notification to the appropriate teams about an incident. "
        "Falls back to console output if no webhook is configured."
    ),
    args_schema=SlackNotificationArgs,
)

CREATE_TICKET_TOOL = StructuredTool.from_function(
    func=create_ticket_tool,
    name="create_ticket",
    description=(
        "Create a support ticket with a title, body, and severity for the "
        "given incident. Returns a unique ticket id."
    ),
    args_schema=CreateTicketArgs,
)

LOG_DECISION_TOOL = StructuredTool.from_function(
    func=log_decision_tool,
    name="log_decision",
    description=(
        "Record the AI's structured triage decision (severity, root cause, "
        "recommended action, confidence) for the given incident."
    ),
    args_schema=LogDecisionArgs,
)

UPDATE_STATUS_TOOL = StructuredTool.from_function(
    func=update_incident_status_tool,
    name="update_incident_status",
    description=(
        "Update the lifecycle status of an incident "
        "(open | in_progress | resolved | closed)."
    ),
    args_schema=UpdateStatusArgs,
)


ALL_TOOLS = [
    SEND_SLACK_TOOL,
    CREATE_TICKET_TOOL,
    LOG_DECISION_TOOL,
    UPDATE_STATUS_TOOL,
]
