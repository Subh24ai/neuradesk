"""Database URLs: the one place DATABASE_URL is read, and a safe way to display one."""

from __future__ import annotations

import os

from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError


def require_database_url() -> str:
    """Return ``DATABASE_URL``, or raise if it is missing or isn't Postgres.

    There is no default: an app that quietly starts on an empty local database
    looks healthy while everyone's tickets are somewhere else. The message never
    repeats the URL, which may hold a password.
    """
    url = os.getenv("DATABASE_URL", "").strip()
    try:
        backend = make_url(url).get_backend_name()
    except (ArgumentError, ValueError):
        backend = ""
    if backend != "postgresql":
        raise RuntimeError(
            "DATABASE_URL must be a Postgres URL (postgresql://user:password@host:5432/name). "
            "For local development, run: make dev"
        )
    return url


def mask_db_url(url: str | URL) -> str:
    """Return ``url`` reduced to dialect, host, port and database, with credentials masked.

    ``postgresql+psycopg://user:pw@db:5432/app?sslmode=require`` becomes
    ``postgresql://***@db:5432/app``. Query parameters are dropped because they
    can carry passwords too. An unparseable URL is never echoed back.
    """
    try:
        parsed = make_url(url)
    except (ArgumentError, ValueError):
        return "<unparseable database URL>"
    creds = "***@" if (parsed.username or parsed.password) else ""
    host = parsed.host or ""
    port = f":{parsed.port}" if parsed.port else ""
    database = parsed.database or ""
    return f"{parsed.get_backend_name()}://{creds}{host}{port}/{database}"
