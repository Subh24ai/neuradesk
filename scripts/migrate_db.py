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
"""

from __future__ import annotations

import sys
from pathlib import Path

from sqlalchemy import Engine, inspect

from alembic import command
from alembic.config import Config
from api.models import Base, engine

_ALEMBIC_INI: Path = Path(__file__).resolve().parent.parent / "alembic.ini"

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


def migrate(db_engine: Engine = engine) -> int:
    """Bring ``db_engine`` (default: the app's database) to Alembic head. Returns an exit code."""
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
