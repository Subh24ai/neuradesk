"""Alembic migration chain tests (P0-M1).

The chain must build the full schema on an empty database, tear it down again,
and rebuild it, and the result must equal the ORM models in ``api/models.py``.
``scripts/migrate_db.py`` must build empty databases through the migrations and
stamp (not re-create) databases that the app's ``create_all`` already built.

Every test uses its own temporary SQLite file. Set ``TEST_POSTGRES_URL`` to a
throwaway Postgres database to run the round-trip tests there too; those tests
drop every table in that database.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, UniqueConstraint, create_engine, inspect, text

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from api.models import Base, OrganizationModel
from scripts.migrate_db import migrate

_REPO_ROOT: Path = Path(__file__).resolve().parent.parent
_BASELINE_REVISION: str = "0a0b0c0d0e0f"

_BACKENDS: list[Any] = [
    "sqlite",
    pytest.param(
        "postgres",
        marks=pytest.mark.skipif(
            not os.getenv("TEST_POSTGRES_URL"), reason="TEST_POSTGRES_URL not set"
        ),
    ),
]


def _alembic_config() -> Config:
    """Return an Alembic config for the repo's migration scripts (no ini logging)."""
    cfg = Config()
    cfg.set_main_option("script_location", str(_REPO_ROOT / "alembic"))
    return cfg


def _run(engine: Engine, action: str, target: str) -> None:
    """Run ``alembic <action> <target>`` against ``engine`` in one transaction."""
    cfg = _alembic_config()
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        getattr(command, action)(cfg, target)


def _app_tables(engine: Engine) -> set[str]:
    """Return the live table names, ignoring Alembic's own version table."""
    return set(inspect(engine).get_table_names()) - {"alembic_version"}


def _current_revision(engine: Engine) -> str | None:
    """Return the revision the database is stamped at."""
    with engine.connect() as conn:
        return MigrationContext.configure(conn).get_current_revision()


def _head_revision() -> str:
    """Return the single head revision of the chain."""
    head = ScriptDirectory.from_config(_alembic_config()).get_current_head()
    assert head is not None
    return head


def _assert_schema_matches_models(engine: Engine) -> None:
    """Assert the live schema equals ``Base.metadata``: tables, columns, indexes, types."""
    insp = inspect(engine)
    assert _app_tables(engine) == set(Base.metadata.tables)

    for name, table in Base.metadata.tables.items():
        live_cols = {c["name"] for c in insp.get_columns(name)}
        assert live_cols == {c.name for c in table.columns}, f"columns differ in {name}"

        live_idx = {(i["name"], bool(i["unique"])) for i in insp.get_indexes(name)}
        model_idx = {(i.name, bool(i.unique)) for i in table.indexes}
        assert live_idx == model_idx, f"indexes differ in {name}"

        live_uq = {tuple(u["column_names"]) for u in insp.get_unique_constraints(name)}
        model_uq = {
            tuple(c.name for c in uc.columns)
            for uc in table.constraints
            if isinstance(uc, UniqueConstraint)
        }
        assert live_uq == model_uq, f"unique constraints differ in {name}"

    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"compare_type": True})
        diff = compare_metadata(ctx, Base.metadata)
    assert diff == [], f"schema differs from models: {diff}"


@pytest.fixture(params=_BACKENDS)
def empty_engine(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Engine]:
    """Yield an engine for an empty database (SQLite file, or Postgres if configured)."""
    if request.param == "sqlite":
        engine = create_engine(f"sqlite:///{tmp_path / 'migrations.db'}")
    else:
        engine = create_engine(os.environ["TEST_POSTGRES_URL"])
        with engine.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    yield engine
    engine.dispose()


def test_single_root_and_head() -> None:
    """The chain has exactly one base (the baseline) and exactly one head."""
    script = ScriptDirectory.from_config(_alembic_config())
    assert script.get_bases() == [_BASELINE_REVISION]
    assert len(script.get_heads()) == 1


def test_upgrade_head_on_empty_db_matches_models(empty_engine: Engine) -> None:
    """``upgrade head`` on an empty database builds exactly the ORM schema."""
    _run(empty_engine, "upgrade", "head")
    assert _current_revision(empty_engine) == _head_revision()
    _assert_schema_matches_models(empty_engine)


def test_downgrade_base_leaves_empty_db(empty_engine: Engine) -> None:
    """``downgrade base`` removes every application table."""
    _run(empty_engine, "upgrade", "head")
    _run(empty_engine, "downgrade", "base")
    assert _app_tables(empty_engine) == set()
    assert _current_revision(empty_engine) is None


def test_upgrade_downgrade_upgrade_round_trip(empty_engine: Engine) -> None:
    """Upgrade, downgrade and upgrade again leaves the schema equal to the models."""
    _run(empty_engine, "upgrade", "head")
    _run(empty_engine, "downgrade", "base")
    _run(empty_engine, "upgrade", "head")
    _assert_schema_matches_models(empty_engine)


def test_migrate_db_empty_uses_migrations(tmp_path: Path) -> None:
    """``migrate_db`` builds an empty database through the migration chain."""
    engine = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    try:
        assert migrate(engine) == 0
        assert _current_revision(engine) == _head_revision()
        _assert_schema_matches_models(engine)
    finally:
        engine.dispose()


def test_migrate_db_stamps_existing_create_all_db(tmp_path: Path) -> None:
    """A database built by ``create_all`` is stamped at head and keeps its data."""
    engine = create_engine(f"sqlite:///{tmp_path / 'existing.db'}")
    try:
        Base.metadata.create_all(bind=engine)
        with engine.begin() as conn:
            conn.execute(
                OrganizationModel.__table__.insert().values(
                    id="org-1", name="Acme", slug="acme", invite_code="INV1",
                    created_at=datetime(2026, 1, 1, tzinfo=UTC),
                )
            )

        assert migrate(engine) == 0

        assert _current_revision(engine) == _head_revision()
        with engine.connect() as conn:
            names = conn.execute(text("SELECT name FROM organizations")).scalars().all()
        assert names == ["Acme"]
    finally:
        engine.dispose()
