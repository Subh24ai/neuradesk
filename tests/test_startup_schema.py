"""The schema comes only from migrations (P0-M2).

The app never creates or alters tables. At startup it refuses to run unless the
database is exactly at Alembic head, and says how to fix it. ``scripts/migrate_db``
takes a Postgres advisory lock, so parallel containers can't race on migrations.

SQLite always; Postgres too when ``TEST_POSTGRES_URL`` points at a throwaway
database (these tests drop every table in it).
"""

from __future__ import annotations

import os
import re
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

import api.main as main_mod
from api.models import Base
from core.db_schema import SchemaNotAtHeadError, assert_schema_at_head
from tests._db import ALEMBIC_DIR, REPO_ROOT, alembic_config, run_alembic

_FIX_HINT: str = "python -m scripts.migrate_db"
_ONE_BEHIND_HEAD: str = "n4h5i6j7k8l9"

_BACKENDS: list[Any] = [
    "sqlite",
    pytest.param(
        "postgres",
        marks=pytest.mark.skipif(
            not os.getenv("TEST_POSTGRES_URL"), reason="TEST_POSTGRES_URL not set"
        ),
    ),
]


def _head() -> str:
    """Return the single head revision."""
    from alembic.script import ScriptDirectory

    head = ScriptDirectory.from_config(alembic_config()).get_current_head()
    assert head is not None
    return head


def _reset_postgres(url: str) -> None:
    """Drop every table in the throwaway Postgres database."""
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    engine.dispose()


@pytest.fixture(params=_BACKENDS)
def empty_engine(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Engine]:
    """Yield an engine for an empty database (SQLite file, or Postgres if configured)."""
    if request.param == "sqlite":
        engine = create_engine(f"sqlite:///{tmp_path / 'startup.db'}",
                               connect_args={"check_same_thread": False})
    else:
        _reset_postgres(os.environ["TEST_POSTGRES_URL"])
        engine = create_engine(os.environ["TEST_POSTGRES_URL"])
    yield engine
    engine.dispose()


def _assert_refuses(engine: Engine, *fragments: str) -> str:
    """Assert the schema check refuses ``engine``; return the message."""
    with pytest.raises(SchemaNotAtHeadError) as exc_info:
        assert_schema_at_head(engine, ALEMBIC_DIR)
    message = str(exc_info.value)
    assert _FIX_HINT in message or "downgrade" in message
    for fragment in fragments:
        assert fragment in message, f"{fragment!r} not in {message!r}"
    password = make_url(engine.url).password
    if password:
        assert password not in message
    return message


# ── core.db_schema ────────────────────────────────────────────────────────────

def test_refuses_empty_db(empty_engine: Engine) -> None:
    """An empty database is refused: the app never builds a schema itself."""
    _assert_refuses(empty_engine, _FIX_HINT, "no schema")


def test_refuses_unversioned_create_all_db(empty_engine: Engine) -> None:
    """Tables without alembic_version (an old create_all database) are refused."""
    Base.metadata.create_all(bind=empty_engine)
    _assert_refuses(empty_engine, _FIX_HINT, "not under Alembic version control")


def test_refuses_one_revision_behind_head(empty_engine: Engine) -> None:
    """A database one revision behind head is refused, naming both revisions."""
    run_alembic(empty_engine, "upgrade", _ONE_BEHIND_HEAD)
    _assert_refuses(empty_engine, _FIX_HINT, _ONE_BEHIND_HEAD, _head())


def test_refuses_unknown_revision(empty_engine: Engine) -> None:
    """A revision the code doesn't know (DB newer than the code) is refused."""
    run_alembic(empty_engine, "upgrade", "head")
    with empty_engine.begin() as conn:
        conn.execute(text("UPDATE alembic_version SET version_num = 'zzzz_from_the_future'"))
    _assert_refuses(empty_engine, "zzzz_from_the_future", "does not know")


def test_accepts_db_at_head(empty_engine: Engine) -> None:
    """A database at head passes."""
    run_alembic(empty_engine, "upgrade", "head")
    assert_schema_at_head(empty_engine, ALEMBIC_DIR)


def test_message_masks_credentials() -> None:
    """The message shows a masked URL even when the database can't be reached."""
    engine = create_engine("postgresql://nduser:hunter2-secret@127.0.0.1:1/nd")
    try:
        with pytest.raises(SchemaNotAtHeadError) as exc_info:
            assert_schema_at_head(engine, ALEMBIC_DIR)
    finally:
        engine.dispose()
    message = str(exc_info.value)
    assert "hunter2-secret" not in message
    assert "nduser" not in message
    assert "postgresql://***@127.0.0.1:1/nd" in message


# ── App startup (real lifespan) ───────────────────────────────────────────────

def test_app_refuses_to_start_on_empty_db(
    empty_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The app does not start, and creates nothing, when the DB isn't migrated."""
    monkeypatch.setattr(main_mod, "engine", empty_engine)
    with pytest.raises(SchemaNotAtHeadError, match=re.escape(_FIX_HINT)), TestClient(main_mod.app):
        pass
    with empty_engine.connect() as conn:
        tables = conn.dialect.get_table_names(conn)
    assert tables == [], "startup must never create tables"


def test_app_refuses_to_start_one_revision_behind(
    empty_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The app does not start one revision behind head."""
    run_alembic(empty_engine, "upgrade", _ONE_BEHIND_HEAD)
    monkeypatch.setattr(main_mod, "engine", empty_engine)
    with pytest.raises(SchemaNotAtHeadError, match=_ONE_BEHIND_HEAD), TestClient(main_mod.app):
        pass


def test_app_starts_on_migrated_db(empty_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    """The app starts against a database built by migrate_db and serves requests."""
    from scripts.migrate_db import migrate

    assert migrate(empty_engine) == 0
    monkeypatch.setattr(main_mod, "engine", empty_engine)
    with TestClient(main_mod.app) as client:
        assert client.get("/health").status_code == 200


def test_test_suite_app_db_is_migrated() -> None:
    """The suite's own app database comes from the migrations (conftest), not create_all."""
    from api.models import engine as app_engine

    assert_schema_at_head(app_engine, ALEMBIC_DIR)


# ── No create_all in app code ─────────────────────────────────────────────────

_APP_CODE: tuple[str, ...] = (
    "api", "core", "agents", "services", "notifications", "rag", "storage",
    "tracing", "dspy_modules", "mcp_server.py",
)


def test_no_create_all_in_app_code() -> None:
    """Only migrations build the schema: no create_all anywhere the app runs."""
    offenders: list[str] = []
    for entry in _APP_CODE:
        path = REPO_ROOT / entry
        files = [path] if path.is_file() else sorted(path.rglob("*.py")) if path.exists() else []
        for file in files:
            for lineno, line in enumerate(file.read_text().splitlines(), start=1):
                if "create_all(" in line:
                    offenders.append(f"{file.relative_to(REPO_ROOT)}:{lineno}")
    assert offenders == []


def test_root_dockerfile_and_legacy_scripts_removed() -> None:
    """Images build only from infra/Dockerfile; root migrate_* scripts are gone."""
    for name in ("Dockerfile", "migrate_multi_tenant.py", "migrate_otp_columns.py"):
        assert not (REPO_ROOT / name).exists(), f"{name} should be removed (P0-M2)"


def test_image_entrypoint_migrates_before_the_app() -> None:
    """infra/Dockerfile runs the entrypoint, which migrates unless MIGRATE_ON_START=false."""
    dockerfile = (REPO_ROOT / "infra" / "Dockerfile").read_text()
    entrypoint = (REPO_ROOT / "infra" / "docker-entrypoint.sh").read_text()
    assert "docker-entrypoint.sh" in dockerfile and "ENTRYPOINT" in dockerfile
    assert "python -m scripts.migrate_db" in entrypoint
    assert "MIGRATE_ON_START" in entrypoint
    assert 'exec "$@"' in entrypoint


def test_compose_backend_waits_for_migrate_service() -> None:
    """docker-compose: a one-shot migrate service completes before the backend starts."""
    import yaml

    compose = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text())
    services = compose["services"]
    assert "scripts.migrate_db" in str(services["migrate"]["command"])
    assert services["backend"]["depends_on"]["migrate"]["condition"] == (
        "service_completed_successfully"
    )
    assert "migrate_db" not in str(services["backend"].get("command", ""))


# ── migrate_db advisory lock ──────────────────────────────────────────────────

def test_migrate_db_lock_is_noop_on_sqlite(tmp_path: Path) -> None:
    """On SQLite the lock is skipped and migrate_db still reaches head."""
    from scripts.migrate_db import migrate

    engine = create_engine(f"sqlite:///{tmp_path / 'lock.db'}")
    try:
        assert migrate(engine) == 0
        assert_schema_at_head(engine, ALEMBIC_DIR)
    finally:
        engine.dispose()


@pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="TEST_POSTGRES_URL not set")
def test_concurrent_migrate_db_runs_on_postgres() -> None:
    """Two migrate_db runs started together on an empty Postgres DB both succeed; DB ends at head."""
    from scripts.migrate_db import migrate

    url = os.environ["TEST_POSTGRES_URL"]
    _reset_postgres(url)
    engines = [create_engine(url), create_engine(url)]
    start = threading.Barrier(2)
    results: list[int | BaseException] = [0, 0]

    def _run(i: int) -> None:
        start.wait()
        try:
            results[i] = migrate(engines[i])
        except BaseException as exc:  # recorded and asserted below
            results[i] = exc

    threads = [threading.Thread(target=_run, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    try:
        assert results == [0, 0], f"concurrent migrate_db runs failed: {results}"
        assert_schema_at_head(engines[0], ALEMBIC_DIR)
    finally:
        for e in engines:
            e.dispose()
