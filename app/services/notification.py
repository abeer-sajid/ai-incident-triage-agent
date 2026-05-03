"""Slack notification service.

Sends a formatted message to a Slack incoming webhook if `SLACK_WEBHOOK_URL`
is set to a real value. Otherwise, falls back to a clearly-formatted console
log so the rest of the system remains fully testable without Slack.
"""

from __future__ import annotations

import logging
import os
from typing import List

import httpx
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

_PLACEHOLDER_VALUES = {"", "your_slack_webhook_here", "none", "null"}

_SEVERITY_EMOJI = {
    "CRITICAL": ":rotating_light:",
    "HIGH": ":warning:",
    "MEDIUM": ":large_yellow_circle:",
    "LOW": ":information_source:",
}


def _is_real_webhook(url: str | None) -> bool:
    """Return True if `url` looks like a usable Slack webhook URL."""
    if not url:
        return False
    return url.strip().lower() not in _PLACEHOLDER_VALUES and url.startswith("http")


def format_message(
    *,
    incident_id: int,
    title: str,
    severity: str,
    service: str,
    environment: str,
    root_cause: str,
    recommended_actions: List[str],
    notify_team: List[str],
) -> str:
    """Build a human-readable Slack message body."""
    emoji = _SEVERITY_EMOJI.get(severity.upper(), ":grey_question:")
    teams = ", ".join(notify_team) if notify_team else "—"
    actions = "\n".join(f"  • {a}" for a in recommended_actions) or "  • (none provided)"
    return (
        f"{emoji} *[{severity}]* Incident #{incident_id}: *{title}*\n"
        f"*Service:* `{service}`  |  *Env:* `{environment}`\n"
        f"*Root cause:* {root_cause}\n"
        f"*Notify:* {teams}\n"
        f"*Recommended actions:*\n{actions}"
    )


def send_slack_notification(
    *,
    incident_id: int,
    title: str,
    severity: str,
    service: str,
    environment: str,
    root_cause: str,
    recommended_actions: List[str],
    notify_team: List[str],
) -> dict:
    """Send a Slack notification (or simulate one) for a triaged incident.

    Returns a dict describing what was done so the caller can persist it in
    the audit log. Never raises — notification failures should not block
    incident triage.
    """
    message = format_message(
        incident_id=incident_id,
        title=title,
        severity=severity,
        service=service,
        environment=environment,
        root_cause=root_cause,
        recommended_actions=recommended_actions,
        notify_team=notify_team,
    )

    webhook = os.getenv("SLACK_WEBHOOK_URL")
    if not _is_real_webhook(webhook):
        logger.info("[SLACK SIMULATION] No real webhook configured — printing message")
        # Plain print so it's visible in the dev console even if logging is muted.
        print("\n" + "=" * 72)
        print("SLACK NOTIFICATION (simulated)")
        print("=" * 72)
        print(message)
        print("=" * 72 + "\n")
        return {"delivered": False, "simulated": True, "message": message}

    try:
        with httpx.Client(timeout=10.0) as client:
            response = client.post(webhook, json={"text": message})
            response.raise_for_status()
        logger.info("Slack notification delivered for incident %s", incident_id)
        return {"delivered": True, "simulated": False, "message": message}
    except httpx.HTTPError as exc:
        logger.error("Slack delivery failed for incident %s: %s", incident_id, exc)
        return {
            "delivered": False,
            "simulated": False,
            "error": str(exc),
            "message": message,
        }
