"""Test databases built by the Alembic migrations, not by ``create_all`` (P0-M2).

The app refuses to start unless its database is at Alembic head, so tests use
the same schema production gets. Running the chain costs about 0.4 s on SQLite,
too slow to repeat for every test, so it runs once per test session into a
template file. Each test database is a copy of that file, which costs about as
much as ``create_all`` did.
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from sqlalchemy import Engine, create_engine

from alembic import command
from alembic.config import Config

REPO_ROOT: Path = Path(__file__).resolve().parent.parent
ALEMBIC_DIR: Path = REPO_ROOT / "alembic"

_template: Path | None = None


def alembic_config() -> Config:
    """Return an Alembic config for the repo's migration scripts (no ini logging)."""
    cfg = Config()
    cfg.set_main_option("script_location", str(ALEMBIC_DIR))
    return cfg


def run_alembic(engine: Engine, action: str, target: str) -> None:
    """Run ``alembic <action> <target>`` against ``engine`` in one transaction."""
    cfg = alembic_config()
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        getattr(command, action)(cfg, target)


def migrated_template() -> Path:
    """Return a SQLite file at Alembic head, built once per test session."""
    global _template
    if _template is None:
        path = Path(tempfile.mkdtemp(prefix="neuradesk-schema-")) / "template.db"
        engine = create_engine(f"sqlite:///{path}")
        try:
            run_alembic(engine, "upgrade", "head")
        finally:
            engine.dispose()
        _template = path
    return _template


def migrated_sqlite_engine(db_file: Path) -> Engine:
    """Copy the migrated template to ``db_file`` and return an engine for it."""
    shutil.copyfile(migrated_template(), db_file)
    return create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
