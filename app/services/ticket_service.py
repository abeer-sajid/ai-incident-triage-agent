"""Ticket creation service.

In a real deployment this would call Jira / Linear / ServiceNow. Here we
generate a deterministic ticket id and persist the title and body alongside
the triage decision. The id format is `TRIAGE-<incident_id>-<short_uuid>`.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


def generate_ticket_id(incident_id: int) -> str:
    """Generate a unique, human-readable ticket id."""
    short = uuid.uuid4().hex[:6].upper()
    return f"TRIAGE-{incident_id}-{short}"


def create_ticket(
    *,
    incident_id: int,
    title: str,
    body: str,
    severity: str,
) -> dict:
    """Create a ticket record. Returns a dict describing the created ticket.

    The actual database persistence happens in the calling agent tool — this
    function exists so the side effect is isolated and easy to swap for a real
    ticketing API call later.
    """
    ticket_id = generate_ticket_id(incident_id)
    created_at = datetime.now(timezone.utc).isoformat()

    logger.info(
        "Created ticket %s for incident %s (severity=%s)",
        ticket_id,
        incident_id,
        severity,
    )

    return {
        "ticket_id": ticket_id,
        "incident_id": incident_id,
        "title": title,
        "body": body,
        "severity": severity,
        "created_at": created_at,
    }
