"""PostgreSQL row-level security: the database itself keeps organisations apart.

Every query already filters by ``org_id``. This is the second wall: if a query ever
forgets the filter, the database still returns only the caller's organisation.

How it works: once we know who is calling, ``limit_to_org`` makes the session switch,
at the start of every transaction, to the role ``neuradesk_tenant`` with the
organisation's ID. That role may only touch rows of that organisation. The switch is
needed because the login role owns the tables (and is a superuser in Docker), and
owners and superusers are exempt from row-level security.

Work that spans organisations (sign-in, sign-up, the queue of waiting tickets) keeps
the login role. SQLite has no row-level security, so there this file does nothing.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import structlog
from sqlalchemy import Connection, Engine, event, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from core.config import get_settings

log = structlog.get_logger(__name__)

ROLE = "neuradesk_tenant"
_STARTUP_LOCK = 7_235_841_190  # any fixed number; names the lock in one_at_a_time
_POLICY = "same_organisation"
_ORG = "current_setting('app.org_id', true)"

# Table → (rows the role may touch, what it may do). Tables not listed are out of reach.
_RULES: dict[str, tuple[str | None, str]] = {
    "organizations": (f"id = {_ORG}", "SELECT, UPDATE"),
    "org_configs": (f"org_id = {_ORG}", "SELECT, INSERT, UPDATE"),
    "org_usage": (f"org_id = {_ORG}", "SELECT, INSERT, UPDATE"),
    "users": (f"org_id = {_ORG}", "SELECT, UPDATE"),
    "tickets": (f"org_id = {_ORG}", "SELECT, INSERT, UPDATE, DELETE"),
    "org_knowledge_docs": (f"org_id = {_ORG}", "SELECT, INSERT, UPDATE, DELETE"),
    "kb_passages": (f"org_id = {_ORG}", "SELECT, INSERT, UPDATE, DELETE"),
    "approvals": (f"org_id = {_ORG}", "SELECT, INSERT, UPDATE"),
    "invites": (f"org_id = {_ORG}", "SELECT, INSERT, UPDATE, DELETE"),
    "admin_events": (f"org_id = {_ORG}", "SELECT, INSERT, DELETE"),
    "audit_events": (f"org_id = {_ORG}", "SELECT, INSERT"),  # entries can't be changed or removed
    # No org_id of their own: they follow the ticket or user they belong to.
    "ticket_comments": ("ticket_id IN (SELECT id FROM tickets)", "SELECT, INSERT, UPDATE, DELETE"),
    "user_sessions": ("user_id IN (SELECT id FROM users)", "SELECT, INSERT, UPDATE, DELETE"),
    # Random IDs of signed-out sessions: nothing that belongs to an organisation.
    "token_blocklist": (None, "SELECT, INSERT"),
}

# Databases where the rules are in place.
_protected: set[URL] = set()


def _install(conn: Connection) -> None:
    """Create whatever is missing: the role, its permissions and the policies."""
    conn.execute(text("SET LOCAL lock_timeout = '10s'"))
    conn.execute(text("SELECT pg_advisory_xact_lock(727274001)"))  # one server process at a time
    if not conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": ROLE}).scalar():
        conn.execute(text(f"CREATE ROLE {ROLE} NOLOGIN NOSUPERUSER NOBYPASSRLS"))
    # Since PostgreSQL 16, creating a role doesn't include the right to switch to it, unless
    # the login is a superuser (it isn't on Amazon RDS and similar services).
    version = conn.execute(text("SELECT current_setting('server_version_num')::int")).scalar() or 0
    may_switch = "SET" if version >= 160000 else "MEMBER"
    if not conn.execute(text("SELECT pg_has_role(current_user, :r, :p)"), {"r": ROLE, "p": may_switch}).scalar():
        conn.execute(text(f"GRANT {ROLE} TO CURRENT_USER"))
    schema = conn.execute(text("SELECT quote_ident(current_schema())")).scalar()
    if not conn.execute(text("SELECT has_schema_privilege(:r, current_schema(), 'USAGE')"), {"r": ROLE}).scalar():
        conn.execute(text(f"GRANT USAGE ON SCHEMA {schema} TO {ROLE}"))

    for table, (condition, rights) in _RULES.items():
        row = conn.execute(
            text("SELECT relrowsecurity, EXISTS (SELECT 1 FROM pg_policy WHERE polrelid = c.oid AND polname = :p) "
                 "FROM pg_class c WHERE c.oid = to_regclass(:t)"),
            {"t": table, "p": _POLICY},
        ).first()
        if row is None:
            raise RuntimeError(f"table {table} does not exist yet")
        enabled, has_policy = row
        allowed = all(
            conn.execute(text("SELECT has_table_privilege(:r, :t, :p)"), {"r": ROLE, "t": table, "p": p}).scalar()
            for p in rights.split(", ")
        )
        if not allowed:
            conn.execute(text(f"GRANT {rights} ON {table} TO {ROLE}"))
            sequence = conn.execute(
                text("SELECT pg_get_serial_sequence(:t, 'id') WHERE EXISTS (SELECT 1 FROM pg_attribute "
                     "WHERE attrelid = to_regclass(:t) AND attname = 'id')"), {"t": table}
            ).scalar()
            if sequence:
                conn.execute(text(f"GRANT USAGE ON SEQUENCE {sequence} TO {ROLE}"))
        if condition and not has_policy:
            conn.execute(text(f"CREATE POLICY {_POLICY} ON {table} USING ({condition}) WITH CHECK ({condition})"))
        if condition and not enabled:
            conn.execute(text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))


@contextmanager
def one_at_a_time(engine: Engine) -> Iterator[None]:
    """Let one process at a time prepare the database; the others wait for it.

    Every server process creates missing tables when it starts. Started together on an
    empty database, two of them tried to create the same table and one crashed.
    """
    if engine.dialect.name != "postgresql":
        yield
        return
    with engine.connect() as conn:  # the lock ends with this connection, even after a crash
        # Ask again and again instead of waiting inside Postgres: a waiting query would
        # block CREATE INDEX CONCURRENTLY, which the checkpointer runs under this lock.
        while not conn.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": _STARTUP_LOCK}):
            conn.commit()
            time.sleep(0.2)
        conn.commit()
        try:
            yield
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": _STARTUP_LOCK})
            conn.commit()


def enable_row_security(engine: Engine) -> bool:
    """Put the rules in place and start using them. Returns True when they are active.

    Safe to call at every start. ``DB_ROW_SECURITY`` decides what happens when it can't
    be done, e.g. because the login role may not create roles: "auto" logs an error and
    continues with the filters in the queries, "required" stops the app, "off" skips it.
    """
    _protected.discard(engine.url)
    mode = get_settings().db_row_security
    if engine.dialect.name != "postgresql" or mode == "off":
        return False
    try:
        with engine.begin() as conn:
            _install(conn)
        with engine.begin() as conn:  # prove that this login may use the role
            _switch(conn, "-")
            conn.execute(text("SELECT 1 FROM tickets LIMIT 1"))
    except Exception as exc:
        if mode == "required":
            raise
        log.error("row_security.unavailable", exc_type=type(exc).__name__, error=str(exc).split("\n")[0],
                  hint="Give the database login the CREATEROLE right, or set DB_ROW_SECURITY=off")
        return False
    _protected.add(engine.url)
    log.info("row_security.active")
    return True


def is_active(engine: Engine) -> bool:
    """True when sessions on this database are limited to one organisation."""
    return engine.url in _protected


def _switch(conn: Connection, org_id: str) -> None:
    """Act as the limited role until this transaction ends (one round trip)."""
    conn.execute(
        text("SELECT set_config('app.org_id', :org, true), set_config('role', :role, true)"),
        {"org": org_id, "role": ROLE},
    )


def limit_to_org(db: Session, org_id: str | None) -> None:
    """From now on this session sees and changes only one organisation's rows."""
    if not org_id:
        return
    db.info["org_id"] = org_id
    if db.in_transaction():
        connection = db.connection()
        if connection.engine.url in _protected:
            _switch(connection, org_id)


@event.listens_for(Session, "after_begin")
def _limit_new_transaction(session: Session, _transaction: Any, connection: Connection) -> None:
    """The role is reset when a transaction ends, so set it again for each new one."""
    org_id = session.info.get("org_id")
    if org_id and connection.engine.url in _protected:
        _switch(connection, org_id)
