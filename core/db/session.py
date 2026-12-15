"""The database engine and sessions.

Open sessions with :func:`new_session`, never by importing ``SessionLocal`` by name: tests (and
nothing else) replace ``SessionLocal`` here, and one place is enough.
"""

from __future__ import annotations

import os
from collections.abc import Generator

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from core.db_url import require_database_url

load_dotenv()

engine = create_engine(
    require_database_url(),
    pool_size=int(os.getenv("DB_POOL_SIZE", "10")),
    max_overflow=int(os.getenv("DB_MAX_OVERFLOW", "20")),
    pool_recycle=3600,   # avoid stale connections after 1h
    pool_pre_ping=True,  # test connections before handing them out
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def new_session() -> Session:
    """Open a session on the app's database. Use as a context manager."""
    return SessionLocal()


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency: yield a SQLAlchemy session, closing it on exit."""
    db = new_session()
    try:
        yield db
    finally:
        db.close()
