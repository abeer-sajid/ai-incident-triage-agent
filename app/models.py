"""SQLAlchemy ORM models.

Three tables:
- `incidents`        — the raw incident record submitted by an operator/system
- `triage_decisions` — the AI's structured decision for each incident (1:1)
- `audit_logs`       — every state-changing action taken on an incident
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def _utcnow() -> datetime:
    """Timezone-aware UTC `now`. Used as a default for timestamp columns."""
    return datetime.now(timezone.utc)


class Incident(Base):
    """A production alert / incident submitted to the triage agent."""

    __tablename__ = "incidents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    service: Mapped[str] = mapped_column(String(100), nullable=False)
    environment: Mapped[str] = mapped_column(String(50), nullable=False)

    # Severity is set by the triage agent. NULL until triage completes.
    severity: Mapped[Optional[str]] = mapped_column(String(20), nullable=True, index=True)

    # Lifecycle status: open, in_progress, resolved, closed
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="open", index=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    decision: Mapped[Optional["TriageDecision"]] = relationship(
        "TriageDecision",
        back_populates="incident",
        uselist=False,
        cascade="all, delete-orphan",
    )
    audit_logs: Mapped[List["AuditLog"]] = relationship(
        "AuditLog",
        back_populates="incident",
        cascade="all, delete-orphan",
        order_by="AuditLog.timestamp.asc()",
    )

    def __repr__(self) -> str:  # pragma: no cover  (debug aid only)
        return f"<Incident id={self.id} title={self.title!r} severity={self.severity}>"


class TriageDecision(Base):
    """Structured AI decision for a given incident."""

    __tablename__ = "triage_decisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    incident_id: Mapped[int] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False, unique=True
    )

    ai_reasoning: Mapped[str] = mapped_column(Text, nullable=False)
    recommended_action: Mapped[str] = mapped_column(Text, nullable=False)
    confidence_level: Mapped[int] = mapped_column(Integer, nullable=False)  # 0–100
    root_cause: Mapped[str] = mapped_column(Text, nullable=False)

    # Comma-separated list of teams notified (e.g. "sre,payments")
    notify_team: Mapped[str] = mapped_column(String(255), nullable=False, default="")

    # Reference to the auto-generated ticket
    ticket_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    incident: Mapped["Incident"] = relationship("Incident", back_populates="decision")


class AuditLog(Base):
    """Append-only audit log of every state-changing action on an incident."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    incident_id: Mapped[int] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    performed_by: Mapped[str] = mapped_column(String(100), nullable=False)
    details: Mapped[str] = mapped_column(Text, nullable=False, default="")
    timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    incident: Mapped["Incident"] = relationship("Incident", back_populates="audit_logs")
