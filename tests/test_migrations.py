"""Alembic migration chain tests.

The chain must build the full schema on an empty database, tear it down again,
and rebuild it, and the result must equal the ORM models in ``core/db/models.py``.
``scripts/migrate_db.py`` must build empty databases through the migrations and
stamp (not re-create) databases that the app's ``create_all`` already built.

Every test uses its own empty Postgres database (tests/pg.py).
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine, UniqueConstraint, inspect, text
from sqlalchemy.orm import Session

import audit
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from core.db.models import AuditEventModel, Base, OrganizationModel
from scripts.migrate_db import migrate

_REPO_ROOT: Path = Path(__file__).resolve().parent.parent
_BASELINE_REVISION: str = "0a0b0c0d0e0f"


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


def _columns(engine: Engine) -> dict[str, dict[str, str]]:
    """Return every live column and its type, per table."""
    insp = inspect(engine)
    return {t: {c["name"]: str(c["type"]) for c in insp.get_columns(t)} for t in sorted(_app_tables(engine))}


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


@pytest.fixture()
def empty_engine(make_engine: Callable[..., Engine]) -> Engine:
    """Return an engine for an empty database."""
    return make_engine(empty=True)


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


def test_every_revision_downgrades_and_upgrades(empty_engine: Engine) -> None:
    """Each revision can be undone and redone on its own [P9]."""
    script = ScriptDirectory.from_config(_alembic_config())
    for rev in reversed(list(script.walk_revisions())):
        _run(empty_engine, "upgrade", rev.revision)
        before = _columns(empty_engine)
        _run(empty_engine, "downgrade", "-1")
        assert _current_revision(empty_engine) == rev.down_revision
        _run(empty_engine, "upgrade", rev.revision)
        assert _columns(empty_engine) == before, f"{rev.revision} is not reversible"
    _assert_schema_matches_models(empty_engine)


def test_downgrade_keeps_a_ticket_that_waits_for_confirmation(empty_engine: Engine) -> None:
    """Narrowing tickets.status can't fail or lose the row: the ticket goes to a person instead [P9]."""
    _run(empty_engine, "upgrade", "f6a7b8c9d0e1")
    with empty_engine.begin() as conn:
        conn.execute(text("INSERT INTO organizations (id, name, slug, invite_code, created_at) "
                          "VALUES ('o', 'O', 'o', 'i', now())"))
        conn.execute(text("INSERT INTO users (id, email, hashed_password, is_verified, org_id, role, created_at) "
                          "VALUES ('u', 'u@corp.com', 'x', true, 'o', 'member', now())"))
        conn.execute(text("INSERT INTO tickets (id, user_id, org_id, raw_text, channel, status, priority, created_at, updated_at) "
                          "VALUES ('t', 'u', 'o', 'x', 'text', 'awaiting_confirmation', 'MEDIUM', now(), now())"))
    _run(empty_engine, "downgrade", "-1")
    with empty_engine.connect() as conn:
        assert conn.execute(text("SELECT status FROM tickets")).scalar_one() == "escalated"


def test_migrate_db_empty_uses_migrations(empty_engine: Engine) -> None:
    """``migrate_db`` builds an empty database through the migration chain."""
    assert migrate(empty_engine) == 0
    assert _current_revision(empty_engine) == _head_revision()
    _assert_schema_matches_models(empty_engine)


def test_migrate_db_stamps_existing_create_all_db(empty_engine: Engine) -> None:
    """A database built by ``create_all`` is stamped at head and keeps its data."""
    Base.metadata.create_all(bind=empty_engine)
    with empty_engine.begin() as conn:
        conn.execute(
            OrganizationModel.__table__.insert().values(
                id="org-1", name="Acme", slug="acme", invite_code="INV1",
                created_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        )

    assert migrate(empty_engine) == 0

    assert _current_revision(empty_engine) == _head_revision()
    with empty_engine.connect() as conn:
        names = conn.execute(text("SELECT name FROM organizations")).scalars().all()
    assert names == ["Acme"]


# ── Audit problem 8 ───────────────────────────────────────────────────────────


def _alembic_cli(url: str, *args: str) -> subprocess.CompletedProcess[str]:
    """Run the real ``alembic`` command the way a deploy does."""
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=_REPO_ROOT, env={**os.environ, "DATABASE_URL": url},
        capture_output=True, text=True, timeout=120,
    )


def _url(engine: Engine) -> str:
    """Return the engine's full URL, password included, for a child process."""
    return engine.url.render_as_string(hide_password=False)


def test_cli_upgrade_head_builds_empty_db(empty_engine: Engine) -> None:
    """``alembic upgrade head`` from the shell builds an empty database."""
    result = _alembic_cli(_url(empty_engine), "upgrade", "head")
    assert result.returncode == 0, result.stderr
    _assert_schema_matches_models(empty_engine)


def test_percent_in_database_url_works(empty_engine: Engine) -> None:
    """A ``%`` in DATABASE_URL (a URL-encoded password character) does not break migrations."""
    url = _url(empty_engine) + "?application_name=p%40ss"
    result = _alembic_cli(url, "upgrade", "head")
    assert result.returncode == 0, result.stderr


def test_parallel_migrate_db(empty_engine: Engine) -> None:
    """Several containers starting together migrate one after the other, not into each other."""
    procs = [
        subprocess.Popen([sys.executable, "-m", "scripts.migrate_db"], cwd=_REPO_ROOT,
                         env={**os.environ, "DATABASE_URL": _url(empty_engine)},
                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        for _ in range(3)
    ]
    for proc in procs:
        _, err = proc.communicate(timeout=180)
        assert proc.returncode == 0, err
    _assert_schema_matches_models(empty_engine)


def test_app_refuses_to_serve_an_unmigrated_database(empty_engine: Engine) -> None:
    """Startup never builds tables itself: an empty database stops the app with the fix named."""
    result = subprocess.run(
        [sys.executable, "-c",
         "from fastapi.testclient import TestClient\n"
         "from api.main import app\n"
         "with TestClient(app): print('SERVING')"],
        cwd=_REPO_ROOT, env={**os.environ, "DATABASE_URL": _url(empty_engine)},
        capture_output=True, text=True, timeout=120,
    )
    assert "SERVING" not in result.stdout
    assert "python -m scripts.migrate_db" in result.stderr


def test_image_migrates_before_serving() -> None:
    """The image entrypoint runs the migrations, stops on failure, then execs the server."""
    assert 'ENTRYPOINT ["sh", "/app/infra/docker-entrypoint.sh"]' in (_REPO_ROOT / "infra" / "docker" / "api.Dockerfile").read_text()
    script = (_REPO_ROOT / "infra" / "docker-entrypoint.sh").read_text()
    assert "set -e" in script
    assert script.index("python -m scripts.migrate_db") < script.index('exec "$@"')


# ── Audit chain backfill [S10] ────────────────────────────────────────────────


def test_audit_backfill_verifies(empty_engine: Engine) -> None:
    """Every org and the platform get a chain, v1 history becomes legacy events in time order, and all verify."""
    _run(empty_engine, "upgrade", "q7k8l9m0n1o2")
    with empty_engine.begin() as conn:
        for statement in (
            "INSERT INTO organizations (id, name, slug, invite_code, created_at) VALUES "
            "('o1', 'One', 'one', 'i1', now()), ('o2', 'Two', 'two', 'i2', now())",
            "INSERT INTO users (id, email, hashed_password, is_verified, org_id, role, created_at) VALUES "
            "('u', 'ada@corp.com', 'x', true, 'o1', 'member', now()), ('a', 'bob@corp.com', 'x', true, 'o1', 'admin', now())",
            "INSERT INTO tickets (id, user_id, org_id, raw_text, channel, status, authorized_by, authorized_at, "
            "resolved_by, created_at, updated_at) VALUES "
            "('t1', 'u', 'o1', 'secret text', 'text', 'resolved', 'a', '2026-01-02', NULL, '2026-01-01', '2026-01-05'), "
            "('t2', 'u', 'o1', 'x', 'text', 'resolved', NULL, NULL, 'a', '2026-01-01', '2026-01-03')",
            "INSERT INTO action_executions (id, idempotency_key, ticket_id, endpoint, status, created_at, updated_at) VALUES "
            "('e1', 't1:access_request', 't1', '/itsm/provision-access', 'succeeded', '2026-01-04', '2026-01-04'), "
            "('e2', 'gone:x', 'gone', '/itsm/reset-password', 'failed', '2026-01-04', '2026-01-04')",
        ):
            conn.execute(text(statement))
    _run(empty_engine, "upgrade", "head")
    with Session(empty_engine) as db:
        results = {r.chain_id: r for r in audit.verify_all(db)}
        assert {c: (r.ok, r.checked_rows) for c, r in results.items()} == {
            "org:o1": (True, 4), "org:o2": (True, 1), "platform": (True, 2)}
        rows = db.query(AuditEventModel).filter_by(chain_id="org:o1").order_by(AuditEventModel.seq).all()
        assert [(r.action, r.actor_id) for r in rows[1:]] == [
            ("legacy.approval.approved", "a"), ("legacy.ticket.resolved", "a"), ("legacy.tool.call.succeeded", "agent:v1")]
        assert all(r.data["source"] == "backfill" for r in rows[1:])
        assert "corp.com" not in str([r.data for r in rows])
        # The live writer continues the chain the migration started.
        audit.append(db, org_id="o1", actor=audit.Actor("user", "u"), action="ticket.created")
        assert audit.verify(db, "org:o1").ok
