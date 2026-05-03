"""Decision logging service.

Persists `AuditLog` rows for every state-changing action taken on an
incident. Centralising this keeps logging consistent across the agent
tools and the API routes.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models import AuditLog

logger = logging.getLogger(__name__)


def record_audit(
    db: Session,
    *,
    incident_id: int,
    action: str,
    performed_by: str = "triage-agent",
    details: Optional[Any] = None,
    commit: bool = True,
) -> AuditLog:
    """Insert an `AuditLog` row.

    `details` may be a string or any JSON-serialisable object. Non-string
    values are JSON-encoded so they can be stored in the TEXT column.

    By default this commits the surrounding transaction. Pass `commit=False`
    if you're inside a larger unit of work and want to commit yourself.
    """
    if details is None:
        details_str = ""
    elif isinstance(details, str):
        details_str = details
    else:
        try:
            details_str = json.dumps(details, default=str, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            logger.warning("Failed to serialise audit details for incident %s: %s",
                           incident_id, exc)
            details_str = str(details)

    entry = AuditLog(
        incident_id=incident_id,
        action=action,
        performed_by=performed_by,
        details=details_str,
    )
    db.add(entry)
    db.flush()  # populate `entry.id` and `entry.timestamp`
    if commit:
        db.commit()
        db.refresh(entry)
    logger.info(
        "Audit logged: incident=%s action=%s by=%s",
        incident_id, action, performed_by,
    )
    return entry
