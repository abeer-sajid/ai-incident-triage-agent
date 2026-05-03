"""FastAPI application entry point.

Run with:
    uvicorn app.main:app --reload --port 8000
"""

from __future__ import annotations

import logging
import os

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router
from app.database import init_db

load_dotenv()

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

_LOG_LEVEL = "DEBUG" if os.getenv("APP_ENV", "development") == "development" else "INFO"

logging.basicConfig(
    level=_LOG_LEVEL,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

app = FastAPI(
    title="AI Incident Triage Agent",
    description=(
        "Receives production alerts, runs them through a Groq-hosted LLM, "
        "produces a structured triage decision, and notifies the right team."
    ),
    version="1.0.0",
)

# CORS — permissive in dev so the Streamlit dashboard (any port) can call us.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router)


@app.on_event("startup")
def _startup() -> None:
    """Create database tables on startup."""
    logger.info("Starting AI Incident Triage Agent (env=%s)", os.getenv("APP_ENV", "development"))
    init_db()


@app.get("/", tags=["meta"])
def root() -> dict:
    """Root endpoint — lists the most useful URLs."""
    return {
        "name": "AI Incident Triage Agent",
        "version": "1.0.0",
        "docs": "/docs",
        "health": "/health",
        "stats": "/stats",
        "incidents": "/incidents",
    }
