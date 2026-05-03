# AI Incident Triage Agent

An AI-powered agent that ingests production alerts, uses an LLM to determine
severity and root cause, automatically files tickets, notifies the right team
on Slack, and surfaces everything on a real-time Streamlit dashboard. Built
end-to-end in Python with FastAPI, LangChain, SQLite, and Groq's hosted
Llama 3.3 70B as the AI brain.

---
## Screenshots

### Submit & Triage
![Triage Result](docs/images/triage-result.png)
![Triage Result](docs/images/triage-result2.png)

### Live Incidents Dashboard
![Live Incidents](docs/images/dashboard-incidents.png)

### Analytics
![Analytics](docs/images/dashboard-analytics.png)
![Analytics](docs/images/dashboard-analytics2.png)

### Auto-generated REST API Docs (Swagger)
![API Docs](docs/images/api-docs.png)


## Architecture

```
┌──────────────────┐        ┌────────────────────────────┐
│  Streamlit       │  HTTP  │  FastAPI backend           │
│  dashboard       │ ─────▶ │  (app/main.py)             │
│  (Submit /       │ ◀───── │   • POST /incidents        │
│   Live / Charts) │        │   • GET  /incidents        │
└──────────────────┘        │   • GET  /stats            │
                            │   • PATCH /…/status        │
                            └────────────┬───────────────┘
                                         │
                              ┌──────────▼──────────┐
                              │  TriageAgent        │
                              │  (LangChain + Groq) │
                              └──┬──────────┬───────┘
                                 │          │
                  ┌──────────────┘          └─────────────┐
                  ▼                                       ▼
         ┌────────────────┐                      ┌──────────────────┐
         │  Tools         │                      │  SQLAlchemy DB   │
         │  • slack       │                      │  • incidents     │
         │  • ticket      │ ───── persists ────▶ │  • decisions     │
         │  • log         │                      │  • audit_logs    │
         │  • status      │                      └──────────────────┘
         └───────┬────────┘
                 │
                 ▼
        ┌──────────────────┐
        │  Slack webhook   │  (or console fallback)
        └──────────────────┘
```

---

## Prerequisites

- Python 3.11 or newer
- A free Groq API key — sign up at <https://console.groq.com/keys>
- (Optional) A Slack incoming webhook URL — without it, notifications are
  printed to the console instead.

---

## Setup

```bash
# 1. Clone or unzip the project, then enter the directory
cd incident-triage-agent

# 2. (Recommended) create a virtual environment
python -m venv .venv
source .venv/bin/activate          # on Windows: .venv\Scripts\activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Configure your environment
cp .env.example .env
# then edit .env and set GROQ_API_KEY (and SLACK_WEBHOOK_URL if you have one)
```

---

## Running

The system has two processes — the FastAPI backend and the Streamlit
dashboard. Start them in two terminals.

### Terminal 1 — FastAPI backend

```bash
uvicorn app.main:app --reload --port 8000
```

You should see `Uvicorn running on http://127.0.0.1:8000`. The database is
created automatically on first start — no migrations required. Interactive
API docs are at <http://127.0.0.1:8000/docs>.

### Terminal 2 — Streamlit dashboard

```bash
streamlit run dashboard/streamlit_app.py
```

The dashboard opens in your browser at <http://localhost:8501>.

### (Optional) Terminal 3 — submit the test incidents

```bash
python test_incidents.py
```

This submits five realistic incidents — a payments DB outage, an auth 401
spike, a slow-burn disk warning, an SSL renewal, and a memory leak — and
prints the triage decision for each one.

---

## Example API request

```bash
curl -X POST http://localhost:8000/incidents \
  -H "Content-Type: application/json" \
  -d '{
    "title": "Payments DB CPU at 98%",
    "description": "Database CPU at 98% for 15 minutes. 4200 users cannot check out. ~$12k/min revenue loss.",
    "service": "database",
    "environment": "production"
  }'
```

### Example response

```json
{
  "incident": {
    "id": 1,
    "title": "Payments DB CPU at 98%",
    "description": "Database CPU at 98% for 15 minutes...",
    "service": "database",
    "environment": "production",
    "severity": "CRITICAL",
    "status": "open",
    "created_at": "2026-05-02T18:14:02.123456+00:00",
    "updated_at": "2026-05-02T18:14:04.876543+00:00"
  },
  "decision": {
    "id": 1,
    "incident_id": 1,
    "ai_reasoning": "Severity=CRITICAL (confidence 92). Impact: ...",
    "recommended_action": "- Page the on-call DBA immediately\n- ...",
    "confidence_level": 92,
    "root_cause": "Sustained DB CPU saturation likely due to a runaway query or missing index on the payments table.",
    "notify_team": "sre,payments,on-call",
    "ticket_id": "TRIAGE-1-A1B2C3",
    "created_at": "2026-05-02T18:14:04.876543+00:00"
  }
}
```

---

## How the AI makes triage decisions

The agent uses Groq's hosted Llama 3.3 70B (set via the `GROQ_MODEL`
environment variable; defaults to `llama-3.3-70b-versatile`). The flow is:

1. **System prompt** sets the persona ("Senior SRE, 10 years of experience")
   and locks in exact severity definitions for `CRITICAL` / `HIGH` /
   `MEDIUM` / `LOW`. See `app/agent/prompt_templates.py`.
2. **User prompt** is a structured wrapper around the incident's title,
   service, environment, and description.
3. **Strict JSON contract.** The system prompt instructs the model to return
   a single JSON object — no prose, no markdown fences. The agent then
   parses the response (with a fallback that strips fences and extracts the
   first balanced `{...}` block in case the model adds them anyway).
4. **Pydantic validation.** The parsed JSON is validated against
   `TriageDecisionOutput`, which enforces severity-enum membership,
   confidence in `[0, 100]`, non-empty actions, and a minimum-length root
   cause.
5. **Retries.** The whole LLM round trip is wrapped in a `tenacity` retry
   with three attempts and exponential backoff for transient failures
   (network blips, rate limits, occasional malformed JSON).
6. **Tool execution.** Once a valid decision is in hand, the agent calls
   four LangChain `StructuredTool`s in turn:
   - `log_decision` — persists the structured decision to
     `triage_decisions` and writes an audit log entry.
   - `create_ticket` — generates a unique ticket id and links it to the
     decision.
   - `send_slack_notification` — posts to your webhook, or prints the
     formatted message to the console if no webhook is configured.
   - `update_incident_status` — used by the API for manual lifecycle
     changes.

Every state-changing action lands in the `audit_logs` table, so the full
chain of what the agent decided and what side effects it caused is queryable
after the fact.

---

## Project layout

```
incident-triage-agent/
├── .env.example
├── README.md
├── requirements.txt
├── test_incidents.py
├── app/
│   ├── __init__.py
│   ├── main.py                 # FastAPI entry point
│   ├── database.py             # Engine, session, Base, init_db
│   ├── models.py               # Incident, TriageDecision, AuditLog
│   ├── schemas.py              # Pydantic schemas + TriageDecisionOutput
│   ├── agent/
│   │   ├── __init__.py
│   │   ├── triage_agent.py     # LLM call, retry, tool orchestration
│   │   ├── prompt_templates.py # System + user prompts
│   │   └── tools.py            # StructuredTool wrappers
│   ├── api/
│   │   ├── __init__.py
│   │   └── routes.py           # All HTTP endpoints
│   └── services/
│       ├── __init__.py
│       ├── notification.py     # Slack send (with console fallback)
│       ├── ticket_service.py   # Ticket id generation
│       └── logger.py           # Audit log writes
└── dashboard/
    └── streamlit_app.py        # 3-tab dashboard (Submit / Live / Analytics)
```

---

## Future improvements

- **Alert source integrations.** Receive PagerDuty, Datadog, and Prometheus
  alerts directly via signed webhooks instead of via the form.
- **Vector-store similarity search.** Embed each incident description and
  retrieve the top-k similar past incidents (with their resolutions) before
  the LLM call. This grounds severity calls in real history.
- **Tool-use agent loop.** Right now tools are called deterministically
  after the structured decision is parsed. Switching to a true tool-calling
  LangGraph agent would let the LLM decide when to escalate or open
  multiple tickets for compound incidents.
- **Real ticketing backend.** Swap `ticket_service.py` for a Jira /
  Linear / ServiceNow integration with proper assignee logic.
- **Authentication and multi-tenant scoping.** Add API keys and per-team
  scoping so multiple services can use the same agent in production.
- **Postgres + Alembic migrations** for non-toy deployments.
- **Eval harness.** Replay a labelled corpus of past incidents through the
  agent and score severity/root-cause agreement to track regressions when
  prompts or models change.
