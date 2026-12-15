"""Throwaway Postgres databases for the test suite [P7, Q4].

``TEST_POSTGRES_URL`` names a server and a database that exist only for tests (docker-compose
``db-test`` locally, a service container in CI). The named database is used only to connect:
every test gets its own database on that server, cloned from a template that the migrations
built once per run, and dropped afterwards.
"""

from __future__ import annotations

import os
import uuid

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url

DEFAULT_URL: str = "postgresql://neuradesk:neuradesk@localhost:5433/neuradesk_test"


def server_url() -> URL:
    """Return the test server's URL, or raise unless it is Postgres and its database is named ``*_test``."""
    url = make_url(os.getenv("TEST_POSTGRES_URL") or DEFAULT_URL)
    if url.get_backend_name() != "postgresql" or not (url.database or "").endswith("_test"):
        raise RuntimeError(
            "TEST_POSTGRES_URL must be a Postgres database whose name ends in _test, "
            "so tests can never touch a real one"
        )
    return url


def _admin(statement: str) -> None:
    """Run one statement on the test server outside a transaction (CREATE/DROP DATABASE need that)."""
    engine = create_engine(server_url(), isolation_level="AUTOCOMMIT", connect_args={"connect_timeout": 5})
    try:
        with engine.connect() as conn:
            conn.execute(text(statement))
    finally:
        engine.dispose()


def create_database(template: str | None = None) -> str:
    """Create a database (empty, or a copy of ``template``) and return its full URL."""
    name = f"nd_{os.getpid()}_{uuid.uuid4().hex[:12]}_test"
    _admin(f'CREATE DATABASE "{name}" TEMPLATE "{template or "template0"}"')
    return server_url().set(database=name).render_as_string(hide_password=False)


def drop_database(url: str) -> None:
    """Drop a database made by :func:`create_database`, closing whatever is still connected."""
    name = make_url(url).database or ""
    if not (name.startswith("nd_") and name.endswith("_test")):
        raise RuntimeError("refusing to drop a database this module did not create")
    _admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
