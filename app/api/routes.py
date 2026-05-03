"""FastAPI routes for the incident triage agent.

Endpoints:
  POST   /incidents              — submit a new incident, run triage
  GET    /incidents              — list incidents (paginated, filterable)
  GET    /incidents/{id}         — full incident with decision + audit logs
  GET    /incidents/{id}/decision — the AI decision only
  PATCH  /incidents/{id}/status  — manually update incident status
  GET    /health                 — health check
  GET    /stats                  — aggregate stats
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.orm import Session, selectinload

from app.agent.triage_agent import TriageAgentError, get_agent
from app.agent.tools import update_incident_status_tool
from app.database import get_db
from app.models import AuditLog, Incident, TriageDecision
from app.schemas import (
    IncidentCreate,
    IncidentDetailResponse,
    IncidentResponse,
    IncidentStatusUpdate,
    IncidentTriageResponse,
    StatsResponse,
    TriageDecisionResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter()


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


@router.get("/health", tags=["meta"])
def health() -> dict:
    """Liveness probe."""
    return {"status": "ok", "service": "incident-triage-agent"}


# ---------------------------------------------------------------------------
# Incident CRUD
# ---------------------------------------------------------------------------


@router.post(
    "/incidents",
    response_model=IncidentTriageResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["incidents"],
)
def create_incident(payload: IncidentCreate, db: Session = Depends(get_db)) -> IncidentTriageResponse:
    """Persist a new incident and run the triage agent against it."""
    incident = Incident(
        title=payload.title,
        description=payload.description,
        service=payload.service,
        environment=payload.environment.value,
        status="open",
    )
    db.add(incident)
    db.commit()
    db.refresh(incident)
    logger.info("Created incident %s — %r", incident.id, incident.title)

    agent = get_agent()
    try:
        agent.triage(db, incident)
    except TriageAgentError as exc:
        # Triage failed irrecoverably — surface the incident as 'open' with no decision.
        logger.error("Triage failed for incident %s: %s", incident.id, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Triage agent failed: {exc}",
        ) from exc

    db.refresh(incident)
    decision = (
        db.query(TriageDecision)
        .filter(TriageDecision.incident_id == incident.id)
        .one_or_none()
    )
    if decision is None:
        # Should be impossible after a successful triage, but guard anyway.
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Triage completed but no decision was persisted.",
        )

    return IncidentTriageResponse(
        incident=IncidentResponse.model_validate(incident),
        decision=TriageDecisionResponse.model_validate(decision),
    )


@router.get("/incidents", response_model=List[IncidentResponse], tags=["incidents"])
def list_incidents(
    db: Session = Depends(get_db),
    severity: Optional[str] = Query(None, description="Filter by severity"),
    status_filter: Optional[str] = Query(None, alias="status", description="Filter by status"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> List[IncidentResponse]:
    """List incidents with optional severity/status filters and pagination."""
    query = db.query(Incident)
    if severity:
        query = query.filter(Incident.severity == severity.upper())
    if status_filter:
        query = query.filter(Incident.status == status_filter.lower())
    incidents = (
        query.order_by(Incident.created_at.desc()).offset(offset).limit(limit).all()
    )
    return [IncidentResponse.model_validate(i) for i in incidents]


@router.get(
    "/incidents/{incident_id}",
    response_model=IncidentDetailResponse,
    tags=["incidents"],
)
def get_incident(incident_id: int, db: Session = Depends(get_db)) -> IncidentDetailResponse:
    """Return one incident with its decision and full audit trail."""
    incident = (
        db.query(Incident)
        .options(selectinload(Incident.decision), selectinload(Incident.audit_logs))
        .filter(Incident.id == incident_id)
        .one_or_none()
    )
    if incident is None:
        raise HTTPException(status_code=404, detail=f"Incident {incident_id} not found")
    return IncidentDetailResponse.model_validate(incident)


@router.get(
    "/incidents/{incident_id}/decision",
    response_model=TriageDecisionResponse,
    tags=["incidents"],
)
def get_decision(incident_id: int, db: Session = Depends(get_db)) -> TriageDecisionResponse:
    """Return only the AI triage decision for an incident."""
    decision = (
        db.query(TriageDecision)
        .filter(TriageDecision.incident_id == incident_id)
        .one_or_none()
    )
    if decision is None:
        raise HTTPException(
            status_code=404,
            detail=f"No triage decision found for incident {incident_id}",
        )
    return TriageDecisionResponse.model_validate(decision)


@router.patch(
    "/incidents/{incident_id}/status",
    response_model=IncidentResponse,
    tags=["incidents"],
)
def update_status(
    incident_id: int,
    payload: IncidentStatusUpdate,
    db: Session = Depends(get_db),
) -> IncidentResponse:
    """Manually update the lifecycle status of an incident."""
    if db.query(Incident).filter(Incident.id == incident_id).one_or_none() is None:
        raise HTTPException(status_code=404, detail=f"Incident {incident_id} not found")

    try:
        update_incident_status_tool(
            incident_id=incident_id,
            status=payload.status.value,
            performed_by="api-user",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    incident = db.query(Incident).filter(Incident.id == incident_id).one()
    db.refresh(incident)
    return IncidentResponse.model_validate(incident)


# ---------------------------------------------------------------------------
# Stats
# ---------------------------------------------------------------------------


@router.get("/stats", response_model=StatsResponse, tags=["meta"])
def stats(db: Session = Depends(get_db)) -> StatsResponse:
    """Return aggregate counts and timing stats for the dashboard."""
    today_start = datetime.now(timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0
    )

    total_today = (
        db.query(func.count(Incident.id))
        .filter(Incident.created_at >= today_start)
        .scalar()
        or 0
    )
    total_all_time = db.query(func.count(Incident.id)).scalar() or 0

    severity_rows = (
        db.query(Incident.severity, func.count(Incident.id))
        .group_by(Incident.severity)
        .all()
    )
    by_severity = {(s or "UNTRIAGED"): n for s, n in severity_rows}

    status_rows = (
        db.query(Incident.status, func.count(Incident.id))
        .group_by(Incident.status)
        .all()
    )
    by_status = {s: n for s, n in status_rows}

    critical_count_today = (
        db.query(func.count(Incident.id))
        .filter(Incident.created_at >= today_start, Incident.severity == "CRITICAL")
        .scalar()
        or 0
    )

    # Average time-to-triage = decision.created_at - incident.created_at
    pairs = (
        db.query(Incident.created_at, TriageDecision.created_at)
        .join(TriageDecision, TriageDecision.incident_id == Incident.id)
        .all()
    )
    avg_seconds: Optional[float] = None
    if pairs:
        deltas = [(d - i).total_seconds() for i, d in pairs if d and i]
        if deltas:
            avg_seconds = sum(deltas) / len(deltas)

    return StatsResponse(
        total_today=total_today,
        total_all_time=total_all_time,
        by_severity=by_severity,
        by_status=by_status,
        average_triage_time_seconds=avg_seconds,
        critical_count_today=critical_count_today,
    )


# Suppress unused-import warning for `timedelta`; we keep it available for
# future windowed stats endpoints without forcing a re-import.
_ = timedelta
