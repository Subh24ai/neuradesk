"""Startup guard: the database schema must be exactly at Alembic head (P0-M2).

The app never creates or alters tables. Schemas come only from the migration
chain (``python -m scripts.migrate_db``, or ``alembic upgrade head``). At
startup, the app calls :func:`assert_schema_at_head` and refuses to run against
an empty, unversioned, outdated or unknown schema. The message names the fix
and shows the database only as a masked URL (``core/db_url.py``).

Generic: it knows nothing about which tables exist or who calls it.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import Engine, inspect
from sqlalchemy.exc import SQLAlchemyError

from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from alembic.util import CommandError
from core.db_url import mask_db_url

MIGRATE_COMMAND: str = "python -m scripts.migrate_db"


class SchemaNotAtHeadError(RuntimeError):
    """The database is not at the Alembic head this code expects."""


def _script_directory(alembic_dir: Path) -> ScriptDirectory:
    """Load the migration scripts from ``alembic_dir``."""
    cfg = Config()
    cfg.set_main_option("script_location", str(alembic_dir))
    return ScriptDirectory.from_config(cfg)


def assert_schema_at_head(engine: Engine, alembic_dir: Path) -> None:
    """Raise SchemaNotAtHeadError unless ``engine``'s database is at the single Alembic head.

    Refuses, each with its own message: an unreachable database, an empty
    database, tables without ``alembic_version`` (built by an old ``create_all``),
    a revision behind head, and a revision this code doesn't know (the database
    is newer than the code, or from another branch).
    """
    where = mask_db_url(engine.url)
    script = _script_directory(alembic_dir)
    heads = script.get_heads()
    if len(heads) != 1:
        raise SchemaNotAtHeadError(
            f"the migration chain in {alembic_dir.name}/ has {len(heads)} heads; merge them first"
        )
    head = heads[0]

    try:
        with engine.connect() as conn:
            current = MigrationContext.configure(conn).get_current_revision()
            tables = set(inspect(conn).get_table_names()) - {"alembic_version"}
    except SQLAlchemyError as exc:
        raise SchemaNotAtHeadError(
            f"cannot read the schema version of {where} ({type(exc).__name__}); "
            f"check DATABASE_URL and that the database is up, then run: {MIGRATE_COMMAND}"
        ) from None

    if current == head:
        return
    if current is None and not tables:
        raise SchemaNotAtHeadError(
            f"database {where} has no schema. The app never creates tables; "
            f"build it with the migrations, run: {MIGRATE_COMMAND}"
        )
    if current is None:
        raise SchemaNotAtHeadError(
            f"database {where} has tables but is not under Alembic version control "
            f"(built by an older app's create_all). Run: {MIGRATE_COMMAND} "
            "(it checks the tables and stamps them)"
        )
    try:
        known = script.get_revision(current) is not None
    except CommandError:
        known = False
    if not known:
        raise SchemaNotAtHeadError(
            f"database {where} is at revision {current}, which this code does not know "
            f"(head is {head}): the database is newer than the code, or from another branch. "
            "Deploy the matching code, or downgrade the database with alembic"
        )
    raise SchemaNotAtHeadError(
        f"database {where} is at revision {current}, but this code needs head {head}. "
        f"Run: {MIGRATE_COMMAND}"
    )
