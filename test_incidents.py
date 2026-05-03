"""Submit five realistic test incidents against a running FastAPI backend.

Usage:
    # Terminal 1
    uvicorn app.main:app --reload --port 8000
    # Terminal 2
    python test_incidents.py

The script prints the triage decision returned for each incident.
"""

from __future__ import annotations

import json
import os
import sys
import time
from typing import List

import httpx
from dotenv import load_dotenv

load_dotenv()

API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8000").rstrip("/")
TIMEOUT = 90.0


SAMPLE_INCIDENTS: List[dict] = [
    {
        "title": "Payments DB CPU at 98% — checkout failing",
        "service": "database",
        "environment": "production",
        "description": (
            "Database CPU at 98% for last 15 minutes on payments-api production. "
            "4,200 users unable to complete checkout. Revenue impact estimated at "
            "$12,000 per minute."
        ),
    },
    {
        "title": "Mobile login 401 rate spike",
        "service": "auth-service",
        "environment": "production",
        "description": (
            "Authentication service returning 401 errors for 23% of login attempts. "
            "Started 8 minutes ago. Affects mobile app users only. Desktop login "
            "working normally."
        ),
    },
    {
        "title": "Logging server disk usage trending up",
        "service": "other",
        "environment": "production",
        "description": (
            "Disk usage on logging server at 87%. Not critical yet but trending "
            "upward at 2% per hour. No user impact currently."
        ),
    },
    {
        "title": "SSL cert for api.company.com expires in 6 days",
        "service": "api-gateway",
        "environment": "production",
        "description": (
            "SSL certificate for api.company.com expires in 6 days. No current "
            "impact but will cause full outage if not renewed."
        ),
    },
    {
        "title": "Notification service memory leak — repeated restarts",
        "service": "notification-service",
        "environment": "production",
        "description": (
            "Memory leak detected in notification-service. Service restarted "
            "automatically 3 times in last hour. Currently running but unstable."
        ),
    },
]


def wait_for_backend(max_wait_seconds: int = 30) -> bool:
    """Poll /health until the backend responds or we time out."""
    deadline = time.monotonic() + max_wait_seconds
    while time.monotonic() < deadline:
        try:
            with httpx.Client(timeout=3.0) as client:
                if client.get(f"{API_BASE_URL}/health").status_code == 200:
                    return True
        except httpx.HTTPError:
            pass
        time.sleep(1)
    return False


def submit_incident(payload: dict) -> dict | None:
    """POST one incident and return the parsed response, or None on failure."""
    try:
        with httpx.Client(timeout=TIMEOUT) as client:
            r = client.post(f"{API_BASE_URL}/incidents", json=payload)
            r.raise_for_status()
            return r.json()
    except httpx.HTTPStatusError as exc:
        print(f"  ✖ HTTP {exc.response.status_code}: {exc.response.text}")
    except httpx.HTTPError as exc:
        print(f"  ✖ Request error: {exc}")
    return None


def main() -> int:
    print(f"Targeting backend at {API_BASE_URL}")
    if not wait_for_backend():
        print("Backend is not responding. Start it with `uvicorn app.main:app`.")
        return 1

    for idx, payload in enumerate(SAMPLE_INCIDENTS, start=1):
        print(f"\n[{idx}/{len(SAMPLE_INCIDENTS)}] Submitting: {payload['title']!r}")
        result = submit_incident(payload)
        if not result:
            continue
        incident = result["incident"]
        decision = result["decision"]
        print(f"  ✓ Incident #{incident['id']} severity={incident['severity']}")
        print(f"    Root cause: {decision['root_cause']}")
        print(f"    Confidence: {decision['confidence_level']}%")
        print(f"    Ticket:     {decision.get('ticket_id') or '(none)'}")
        # Compact JSON for easy log capture.
        print("    Full decision:")
        print("   ", json.dumps(decision, indent=2, default=str).replace("\n", "\n    "))

    print("\nDone. Open the Streamlit dashboard to review the incidents.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
