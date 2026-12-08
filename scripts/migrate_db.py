"""Bring the database schema to the latest revision — safe for any starting state.

Usage (from the repo root)::

    python -m scripts.migrate_db

The Alembic chain builds the full schema from an empty database (the baseline
revision ``0a0b0c0d0e0f`` creates the core tables). This script picks the
correct path for each state:

* **Empty database** → ``alembic upgrade head`` (the migrations build it).
* **Alembic-versioned database** → ``alembic upgrade head`` (recent revisions
  are idempotent, so drift from the app's startup ``create_all`` is tolerated).
* **Unversioned database with tables** (the app ran but migrations never did)
  → create any missing tables; if every model column already exists, run the
  data migrations in ``_DATA_MIGRATIONS`` (P0-S1 secret encryption) and stamp
  ``head``, so existing data is kept, never re-created; otherwise stop and list
  the missing columns instead of guessing.

Exit code is non-zero if the schema cannot be brought to head safely.

The app itself never creates or alters tables (P0-M2) and refuses to start
unless the database is at head, so run this before every app start
(docker-compose ``migrate`` service, the image entrypoint, or by hand). On
Postgres the run holds an advisory lock, so parallel runs are safe.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, inspect, text

from alembic import command
from alembic.config import Config
from api.models import Base, engine
from core.db_url import mask_db_url

_ALEMBIC_INI: Path = Path(__file__).resolve().parent.parent / "alembic.ini"

# Fixed key for pg_advisory_lock: one NeuraDesk migration at a time per database.
# ASCII "ND_MIGRT" as a signed 64-bit integer; any app sharing the database must not reuse it.
MIGRATION_LOCK_KEY: int = 0x4E445F4D49475254

# Data migrations an unversioned (``create_all``) database must still run, as
# (revision before it, revision). ``create_all`` builds the schema but cannot
# transform rows the app wrote earlier, so each one runs on its own before the
# final stamp at head. Each must be safe on a create_all database:
# o5i6j7k8l9m0 (P0-S1) skips values that are already encrypted.
_DATA_MIGRATIONS: tuple[tuple[str, str], ...] = (("n4h5i6j7k8l9", "o5i6j7k8l9m0"),)


def _missing_columns(db_engine: Engine) -> list[str]:
    """Return ``table.column`` for every ORM column absent from the live DB."""
    insp = inspect(db_engine)
    missing: list[str] = []
    for table in Base.metadata.sorted_tables:
        if not insp.has_table(table.name):
            continue
        live = {c["name"] for c in insp.get_columns(table.name)}
        missing.extend(f"{table.name}.{col.name}" for col in table.columns if col.name not in live)
    return missing


def _alembic(db_engine: Engine, action: str, target: str) -> None:
    """Run ``alembic <action> <target>`` on ``db_engine`` in one transaction."""
    cfg = Config(str(_ALEMBIC_INI))
    cfg.set_main_option("script_location", str(_ALEMBIC_INI.parent / "alembic"))
    with db_engine.begin() as conn:
        cfg.attributes["connection"] = conn
        getattr(command, action)(cfg, target)


@contextmanager
def _migration_lock(db_engine: Engine) -> Iterator[None]:
    """Hold a Postgres session-level advisory lock for the whole migration; no-op elsewhere.

    Parallel containers (several replicas starting at once, or an entrypoint plus a
    Helm pre-upgrade Job) then run one after the other: the second waits, sees a
    versioned database at head and does nothing. SQLite has no concurrent
    deployments here, so it skips the lock.
    """
    if db_engine.dialect.name != "postgresql":
        yield
        return
    with db_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as lock_conn:
        print(f"migrate_db: waiting for migration lock on {mask_db_url(db_engine.url)}")
        lock_conn.execute(text("SELECT pg_advisory_lock(:key)"), {"key": MIGRATION_LOCK_KEY})
        print("migrate_db: migration lock acquired")
        try:
            yield
        finally:
            lock_conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": MIGRATION_LOCK_KEY})


def migrate(db_engine: Engine = engine) -> int:
    """Bring ``db_engine`` (default: the app's database) to Alembic head. Returns an exit code.

    On Postgres the whole run holds an advisory lock (``MIGRATION_LOCK_KEY``), so
    concurrent runs can't race.
    """
    with _migration_lock(db_engine):
        return _migrate_locked(db_engine)


def _migrate_locked(db_engine: Engine) -> int:
    """Detect the database state and migrate it; the caller holds the migration lock."""
    tables = set(inspect(db_engine).get_table_names())
    app_tables = tables - {"alembic_version"}

    if not app_tables:
        _alembic(db_engine, "upgrade", "head")
        print("migrate_db: empty database — built schema with alembic upgrade head")
        return 0

    if "alembic_version" in tables:
        _alembic(db_engine, "upgrade", "head")
        print("migrate_db: versioned database — upgraded to head")
        return 0

    Base.metadata.create_all(bind=db_engine)  # adds missing tables only
    missing = _missing_columns(db_engine)
    if missing:
        print(
            "migrate_db: unversioned database is missing columns, refusing to stamp:\n  "
            + "\n  ".join(missing)
            + "\nStamp the revision that matches this schema "
            "(`alembic stamp <rev>`), then re-run this script.",
            file=sys.stderr,
        )
        return 1
    for before, data_revision in _DATA_MIGRATIONS:
        _alembic(db_engine, "stamp", before)
        _alembic(db_engine, "upgrade", data_revision)
    _alembic(db_engine, "stamp", "head")
    print("migrate_db: unversioned database matches models — ran data migrations, stamped head")
    return 0


if __name__ == "__main__":
    sys.exit(migrate())
