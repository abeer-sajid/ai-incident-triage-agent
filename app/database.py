"""Database connection and session management.

Sets up the SQLAlchemy engine, session factory, declarative base, and a helper
to create all tables on application startup. SQLite is the default backing
store; swap `DATABASE_URL` for any other SQLAlchemy-supported URL without
code changes.
"""

from __future__ import annotations

import logging
import os
from contextlib import contextmanager
from typing import Iterator

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

load_dotenv()

logger = logging.getLogger(__name__)

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./incidents.db")

# `check_same_thread=False` is required for SQLite when used by multiple
# threads (FastAPI runs handlers in a thread pool by default).
_connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}

engine = create_engine(
    DATABASE_URL,
    connect_args=_connect_args,
    echo=False,
    future=True,
)

SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, future=True)


class Base(DeclarativeBase):
    """Declarative base class for all ORM models."""


def init_db() -> None:
    """Create all tables defined on `Base`. Idempotent — safe to call repeatedly."""
    # Import models so SQLAlchemy registers them on Base.metadata before create_all.
    from app import models  # noqa: F401  (import for side effects)

    logger.info("Initialising database at %s", DATABASE_URL)
    Base.metadata.create_all(bind=engine)
    logger.info("Database initialisation complete")


def get_db() -> Iterator[Session]:
    """FastAPI dependency that yields a database session and ensures it's closed."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope() -> Iterator[Session]:
    """Context manager for use outside of FastAPI request handlers.

    Commits on successful exit, rolls back on exception, always closes.
    """
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
