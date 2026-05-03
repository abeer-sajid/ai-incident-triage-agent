"""The triage agent.

Orchestrates the full triage flow for a single incident:

1. Send the incident to the Groq-hosted LLM with a strict JSON system prompt.
2. Parse and validate the LLM output against `TriageDecisionOutput`.
3. Update the incident's severity in the database.
4. Persist the structured decision via the `log_decision` tool.
5. Create a ticket via the `create_ticket` tool.
6. Send a Slack notification via the `send_slack_notification` tool.

The LLM call is wrapped in a tenacity retry with exponential backoff for
transient errors (HTTP failures, rate limits, malformed JSON).
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Optional

from dotenv import load_dotenv
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_groq import ChatGroq
from pydantic import ValidationError
from sqlalchemy.orm import Session
from tenacity import (
    RetryError,
    before_sleep_log,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from app.agent.prompt_templates import SYSTEM_PROMPT, build_user_prompt
from app.agent.tools import (
    create_ticket_tool,
    log_decision_tool,
    slack_notification_tool,
)
from app.models import Incident
from app.schemas import TriageDecisionOutput

load_dotenv()

logger = logging.getLogger(__name__)

# Default to a current, supported Groq model. The original spec referenced
# `llama3-70b-8192`, which is being deprecated; `llama-3.3-70b-versatile` is
# the recommended replacement and uses the same OpenAI-compatible API.
DEFAULT_MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")


class TriageAgentError(RuntimeError):
    """Raised when the triage agent cannot produce a valid decision."""


# ---------------------------------------------------------------------------
# LLM wiring
# ---------------------------------------------------------------------------


def _build_llm() -> ChatGroq:
    """Construct the Groq chat model. Raises if the API key is not configured."""
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key or api_key == "your_groq_api_key_here":
        raise TriageAgentError(
            "GROQ_API_KEY is not set. Add it to your .env file before running the agent."
        )
    return ChatGroq(
        model=DEFAULT_MODEL,
        api_key=api_key,
        temperature=0.1,
        max_retries=0,  # we drive retries ourselves with tenacity
        timeout=60,
    )


# ---------------------------------------------------------------------------
# JSON extraction
# ---------------------------------------------------------------------------


_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)


def _extract_json(raw: str) -> dict:
    """Pull a JSON object out of the model's response.

    The system prompt requests pure JSON, but real models occasionally wrap
    output in markdown fences or add a stray sentence. We strip fences and
    fall back to extracting the first balanced `{...}` block.
    """
    text = raw.strip()

    # Strip a code fence if the model added one despite instructions.
    fence_match = _FENCE_RE.search(text)
    if fence_match:
        text = fence_match.group(1).strip()

    # Try to parse straight away.
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Fall back to the first {...} block.
    obj_match = _JSON_OBJECT_RE.search(text)
    if obj_match:
        try:
            return json.loads(obj_match.group(0))
        except json.JSONDecodeError as exc:
            raise TriageAgentError(
                f"Model output could not be parsed as JSON: {exc}\n---\n{raw}"
            ) from exc

    raise TriageAgentError(f"No JSON object found in model output:\n---\n{raw}")


# ---------------------------------------------------------------------------
# The agent
# ---------------------------------------------------------------------------


class TriageAgent:
    """High-level orchestrator wrapping the LLM and tool calls."""

    def __init__(self, llm: Optional[ChatGroq] = None) -> None:
        self.llm = llm or _build_llm()

    @retry(
        reraise=True,
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=10),
        retry=retry_if_exception_type((TriageAgentError, ValidationError, Exception)),
        before_sleep=before_sleep_log(logger, logging.WARNING),
    )
    def _call_llm(self, user_prompt: str) -> TriageDecisionOutput:
        """Invoke the LLM and validate the structured output. Retried on failure."""
        logger.info("Calling Groq model %s", DEFAULT_MODEL)
        response = self.llm.invoke(
            [
                SystemMessage(content=SYSTEM_PROMPT),
                HumanMessage(content=user_prompt),
            ]
        )
        raw = response.content if isinstance(response.content, str) else str(response.content)
        logger.debug("Raw LLM output: %s", raw)
        payload = _extract_json(raw)
        return TriageDecisionOutput.model_validate(payload)

    def triage(self, db: Session, incident: Incident) -> TriageDecisionOutput:
        """Triage an incident end-to-end.

        Steps:
          1. Build the prompt and call the LLM (with retries).
          2. Update the incident severity.
          3. Log the decision in `triage_decisions`.
          4. Create a ticket and link its id back to the decision.
          5. Send a Slack notification (or simulate one).

        Returns the validated `TriageDecisionOutput` for the API to surface.
        """
        started = time.monotonic()
        user_prompt = build_user_prompt(
            title=incident.title,
            service=incident.service,
            environment=incident.environment,
            description=incident.description,
        )

        try:
            decision = self._call_llm(user_prompt)
        except RetryError as exc:
            raise TriageAgentError(
                f"Triage LLM call failed after retries: {exc}"
            ) from exc

        elapsed = time.monotonic() - started
        logger.info(
            "Triage produced severity=%s confidence=%s in %.2fs",
            decision.severity.value, decision.confidence, elapsed,
        )

        # 2. Update incident severity (commit so subsequent tool DB sessions see it).
        incident.severity = decision.severity.value
        db.add(incident)
        db.commit()
        db.refresh(incident)

        # 3. Log the decision.
        ai_reasoning = (
            f"Severity={decision.severity.value} (confidence {decision.confidence}). "
            f"Impact: {decision.impact_assessment}"
        )
        recommended_action = "\n".join(f"- {a}" for a in decision.recommended_actions)
        log_decision_tool(
            incident_id=incident.id,
            ai_reasoning=ai_reasoning,
            recommended_action=recommended_action,
            confidence_level=decision.confidence,
            root_cause=decision.root_cause,
            notify_team=decision.notify_team,
            ticket_id=None,
        )

        # 4. Create a ticket and link it to the decision.
        try:
            create_ticket_tool(
                incident_id=incident.id,
                title=decision.ticket_title,
                body=decision.ticket_body,
                severity=decision.severity.value,
            )
        except Exception:
            logger.exception("Ticket creation failed for incident %s", incident.id)

        # 5. Send (or simulate) Slack notification.
        try:
            slack_notification_tool(
                incident_id=incident.id,
                title=incident.title,
                severity=decision.severity.value,
                service=incident.service,
                environment=incident.environment,
                root_cause=decision.root_cause,
                recommended_actions=decision.recommended_actions,
                notify_team=decision.notify_team,
            )
        except Exception:
            logger.exception("Slack notification failed for incident %s", incident.id)

        return decision


# Module-level singleton, lazy-initialised on first use.
_agent_instance: Optional[TriageAgent] = None


def get_agent() -> TriageAgent:
    """Return a process-wide `TriageAgent` instance, creating it on first call."""
    global _agent_instance
    if _agent_instance is None:
        _agent_instance = TriageAgent()
    return _agent_instance
