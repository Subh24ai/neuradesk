"""Safe display of database URLs: never expose credentials in logs or console output."""

from __future__ import annotations

from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError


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
