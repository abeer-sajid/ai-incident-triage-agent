"""Streamlit dashboard for the AI Incident Triage Agent.

Run with:
    streamlit run dashboard/streamlit_app.py

The dashboard talks to the FastAPI backend over HTTP, so the backend must be
running (`uvicorn app.main:app`) before launching this.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Optional

import httpx
import pandas as pd
import plotly.express as px
import streamlit as st
from dotenv import load_dotenv

load_dotenv()

API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8000").rstrip("/")
REQUEST_TIMEOUT = 90.0  # triage can take a few seconds


# ---------------------------------------------------------------------------
# Page config & styling
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="AI Incident Triage Agent",
    page_icon="🚨",
    layout="wide",
    initial_sidebar_state="expanded",
)

SEVERITY_COLORS = {
    "CRITICAL": "#d62728",
    "HIGH": "#ff7f0e",
    "MEDIUM": "#f1c40f",
    "LOW": "#2ca02c",
    "UNTRIAGED": "#7f7f7f",
}


def severity_badge(severity: Optional[str]) -> str:
    """Return an HTML span styled as a coloured badge for a severity value."""
    label = (severity or "UNTRIAGED").upper()
    color = SEVERITY_COLORS.get(label, SEVERITY_COLORS["UNTRIAGED"])
    return (
        f"<span style='background:{color};color:white;padding:2px 10px;"
        f"border-radius:12px;font-weight:600;font-size:0.85rem;'>"
        f"{label}</span>"
    )


# ---------------------------------------------------------------------------
# API helpers
# ---------------------------------------------------------------------------


def _get(path: str, params: Optional[dict] = None) -> Optional[dict | list]:
    """GET helper. Returns parsed JSON or None on failure (and shows an error)."""
    try:
        with httpx.Client(timeout=REQUEST_TIMEOUT) as client:
            r = client.get(f"{API_BASE_URL}{path}", params=params)
            r.raise_for_status()
            return r.json()
    except httpx.HTTPError as exc:
        st.error(f"Backend unreachable for `{path}`: {exc}")
        return None


def _post(path: str, json_body: dict) -> Optional[dict]:
    """POST helper."""
    try:
        with httpx.Client(timeout=REQUEST_TIMEOUT) as client:
            r = client.post(f"{API_BASE_URL}{path}", json=json_body)
            r.raise_for_status()
            return r.json()
    except httpx.HTTPStatusError as exc:
        try:
            detail = exc.response.json().get("detail", str(exc))
        except Exception:
            detail = str(exc)
        st.error(f"Request failed: {detail}")
        return None
    except httpx.HTTPError as exc:
        st.error(f"Request failed: {exc}")
        return None


def backend_is_up() -> bool:
    """Return True if the FastAPI backend is reachable."""
    try:
        with httpx.Client(timeout=3.0) as client:
            r = client.get(f"{API_BASE_URL}/health")
            return r.status_code == 200
    except httpx.HTTPError:
        return False


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------


def render_sidebar() -> None:
    """Render the always-visible sidebar with stats and system status."""
    st.sidebar.title("🚨 Triage Console")
    st.sidebar.caption(f"API: `{API_BASE_URL}`")

    if backend_is_up():
        st.sidebar.success("● Backend online")
    else:
        st.sidebar.error("● Backend offline")
        st.sidebar.info("Start it with:\n```\nuvicorn app.main:app --reload\n```")
        return

    stats = _get("/stats") or {}
    st.sidebar.metric("Incidents today", stats.get("total_today", 0))
    st.sidebar.metric("Critical today", stats.get("critical_count_today", 0))
    st.sidebar.metric("All-time", stats.get("total_all_time", 0))

    st.sidebar.markdown("**By severity**")
    by_sev = stats.get("by_severity", {}) or {}
    if not by_sev:
        st.sidebar.caption("No incidents yet.")
    else:
        for sev in ["CRITICAL", "HIGH", "MEDIUM", "LOW", "UNTRIAGED"]:
            if sev in by_sev:
                st.sidebar.markdown(
                    f"{severity_badge(sev)} &nbsp; **{by_sev[sev]}**",
                    unsafe_allow_html=True,
                )


# ---------------------------------------------------------------------------
# Tab 1 — Submit incident
# ---------------------------------------------------------------------------


def render_submit_tab() -> None:
    st.header("Submit a new incident")
    st.caption("The AI agent will analyse it and produce a structured triage decision.")

    with st.container():
        col1, col2 = st.columns(2)
        title = col1.text_input(
            "Incident title",
            placeholder="e.g. Payments DB CPU at 98%",
            key="submit_title",
        )
        service = col2.selectbox(
            "Service",
            [
                "payments-api",
                "auth-service",
                "database",
                "api-gateway",
                "notification-service",
                "other",
            ],
            key="submit_service",
        )
        environment = col1.selectbox(
            "Environment",
            ["production", "staging", "development"],
            key="submit_env",
        )
        col2.write("")  # spacing
        description = st.text_area(
            "Full description",
            placeholder=(
                "What is happening? Which users are affected? "
                "Any metrics, error rates, or timestamps you have?"
            ),
            height=180,
            key="submit_description",
        )

        submit = st.button("🚀 Triage incident", type="primary", use_container_width=True)

    if not submit:
        return

    if not title or len(title.strip()) < 3:
        st.warning("Please enter a title of at least 3 characters.")
        return
    if not description or len(description.strip()) < 10:
        st.warning("Please enter a description of at least 10 characters.")
        return

    with st.spinner("Calling the triage agent…"):
        result = _post(
            "/incidents",
            {
                "title": title.strip(),
                "description": description.strip(),
                "service": service,
                "environment": environment,
            },
        )

    if not result:
        return

    incident = result["incident"]
    decision = result["decision"]

    st.success(f"Incident #{incident['id']} triaged successfully.")

    # Severity badge + headline
    col_a, col_b = st.columns([1, 3])
    col_a.markdown(severity_badge(incident["severity"]), unsafe_allow_html=True)
    col_b.markdown(f"**{incident['title']}**")

    st.markdown("---")

    col1, col2 = st.columns(2)
    col1.markdown("**Root cause**")
    col1.info(decision["root_cause"])

    col2.markdown("**Confidence**")
    col2.progress(decision["confidence_level"] / 100.0, text=f"{decision['confidence_level']}%")

    st.markdown("**Recommended actions**")
    for line in decision["recommended_action"].splitlines():
        line = line.lstrip("- ").strip()
        if line:
            st.checkbox(line, value=False, key=f"action_{incident['id']}_{hash(line)}")

    teams = [t for t in decision["notify_team"].split(",") if t]
    st.markdown(
        "**Notified team(s):** "
        + (", ".join(f"`{t}`" for t in teams) if teams else "_none_")
    )

    if decision.get("ticket_id"):
        st.markdown(f"**Ticket:** `{decision['ticket_id']}`")


# ---------------------------------------------------------------------------
# Tab 2 — Live incidents
# ---------------------------------------------------------------------------


def render_incidents_tab() -> None:
    st.header("Live incidents")

    col1, col2, col3 = st.columns([1, 1, 1])
    sev_filter = col1.selectbox(
        "Severity", ["All", "CRITICAL", "HIGH", "MEDIUM", "LOW"], key="filter_sev"
    )
    status_filter = col2.selectbox(
        "Status", ["All", "open", "in_progress", "resolved", "closed"], key="filter_status"
    )
    auto_refresh = col3.checkbox("Auto-refresh (30s)", value=False, key="auto_refresh")

    params: dict = {"limit": 200}
    if sev_filter != "All":
        params["severity"] = sev_filter
    if status_filter != "All":
        params["status"] = status_filter

    incidents = _get("/incidents", params=params) or []

    if not incidents:
        st.info("No incidents match the current filters.")
    else:
        df = pd.DataFrame(incidents)
        df["created_at"] = pd.to_datetime(df["created_at"], utc=True).dt.tz_localize(None)
        # Style the severity column with colour badges (HTML).
        display = df[
            ["id", "severity", "title", "service", "environment", "status", "created_at"]
        ].copy()
        display["severity"] = display["severity"].apply(severity_badge)
        st.markdown(
            display.to_html(escape=False, index=False),
            unsafe_allow_html=True,
        )

        st.markdown("### Incident details")
        ids = [i["id"] for i in incidents]
        selected = st.selectbox("Select an incident to expand", ids, key="select_incident")
        if selected:
            detail = _get(f"/incidents/{selected}")
            if detail:
                with st.expander(f"Incident #{detail['id']} — {detail['title']}", expanded=True):
                    st.markdown(
                        f"**Severity:** {severity_badge(detail['severity'])} &nbsp; "
                        f"**Status:** `{detail['status']}` &nbsp; "
                        f"**Service:** `{detail['service']}` &nbsp; "
                        f"**Env:** `{detail['environment']}`",
                        unsafe_allow_html=True,
                    )
                    st.markdown("**Description**")
                    st.write(detail["description"])

                    decision = detail.get("decision")
                    if decision:
                        st.markdown("**AI reasoning**")
                        st.write(decision["ai_reasoning"])
                        st.markdown("**Root cause**")
                        st.info(decision["root_cause"])
                        st.markdown("**Recommended action**")
                        st.code(decision["recommended_action"])
                        st.progress(
                            decision["confidence_level"] / 100.0,
                            text=f"Confidence: {decision['confidence_level']}%",
                        )
                        if decision.get("ticket_id"):
                            st.markdown(f"**Ticket:** `{decision['ticket_id']}`")
                    else:
                        st.warning("No triage decision recorded for this incident.")

                    audit_logs = detail.get("audit_logs") or []
                    if audit_logs:
                        st.markdown("**Audit log**")
                        st.dataframe(
                            pd.DataFrame(audit_logs)[
                                ["timestamp", "action", "performed_by", "details"]
                            ],
                            use_container_width=True,
                            hide_index=True,
                        )

    if auto_refresh:
        # Streamlit-native auto-refresh: schedule a rerun in 30s.
        try:
            from streamlit.runtime.scriptrunner import add_script_run_ctx  # noqa: F401
        except ImportError:
            pass
        st.caption("Auto-refreshing every 30 seconds…")
        # `st.rerun` is the supported way; we sleep then trigger a rerun.
        import time as _time
        _time.sleep(30)
        st.rerun()


# ---------------------------------------------------------------------------
# Tab 3 — Analytics
# ---------------------------------------------------------------------------


def render_analytics_tab() -> None:
    st.header("Analytics")

    stats = _get("/stats") or {}
    incidents = _get("/incidents", params={"limit": 500}) or []

    # Metric cards.
    # Use a naive `today_start` so it can be compared against the dataframe
    # column below without timezone-mismatch errors.
    today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    avg = stats.get("average_triage_time_seconds")
    total_today = stats.get("total_today", 0)
    crit_today = stats.get("critical_count_today", 0)

    by_status = stats.get("by_status", {}) or {}
    auto_resolved = by_status.get("resolved", 0) + by_status.get("closed", 0)

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Incidents today", total_today)
    c2.metric("Avg triage time (s)", f"{avg:.2f}" if avg is not None else "—")
    c3.metric("Critical today", crit_today)
    c4.metric("Resolved/closed", auto_resolved)

    if not incidents:
        st.info("Submit some incidents to see charts here.")
        return

    df = pd.DataFrame(incidents)
    # Parse as UTC (handles ISO strings with offset) then drop the tz so
    # comparisons with the naive `today_start` above work cleanly.
    df["created_at"] = pd.to_datetime(df["created_at"], utc=True).dt.tz_localize(None)
    df["severity"] = df["severity"].fillna("UNTRIAGED")

    # Bar chart: incidents by severity today.
    today_df = df[df["created_at"] >= today_start]
    if today_df.empty:
        st.caption("No incidents today yet.")
    else:
        sev_counts = (
            today_df.groupby("severity").size().reset_index(name="count")
        )
        fig_bar = px.bar(
            sev_counts,
            x="severity",
            y="count",
            color="severity",
            color_discrete_map=SEVERITY_COLORS,
            title="Today’s incidents by severity",
        )
        st.plotly_chart(fig_bar, use_container_width=True)

    # Line chart: incident volume over time (per hour, last 7 days).
    df["hour"] = df["created_at"].dt.floor("h")
    volume = df.groupby("hour").size().reset_index(name="count")
    fig_line = px.line(
        volume.sort_values("hour"),
        x="hour",
        y="count",
        markers=True,
        title="Incident volume over time",
    )
    st.plotly_chart(fig_line, use_container_width=True)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> None:
    render_sidebar()

    st.title("🚨 AI Incident Triage Agent")
    st.caption(
        "Submit production alerts, get an LLM-driven triage decision, "
        "and route to the right team automatically."
    )

    tab_submit, tab_live, tab_analytics = st.tabs(
        ["Submit Incident", "Live Incidents", "Analytics"]
    )

    with tab_submit:
        render_submit_tab()
    with tab_live:
        render_incidents_tab()
    with tab_analytics:
        render_analytics_tab()


# Streamlit executes the script top-to-bottom on every rerun (it doesn't use
# `__main__`), so call `main()` unconditionally. This also works when the file
# is run with `python` directly.
main()