"""Database URLs are never printed with credentials."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy.engine import make_url

from core.db_url import mask_db_url, require_database_url

_REPO_ROOT: Path = Path(__file__).resolve().parent.parent
_SECRET: str = "s3cr3t-Pa55word"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (f"postgresql://postgres:{_SECRET}@localhost:5432/db", "postgresql://***@localhost:5432/db"),
        (f"postgresql+psycopg://app:{_SECRET}@db.internal/neuradesk", "postgresql://***@db.internal/neuradesk"),
        (f"postgresql://app@db:5432/x?password={_SECRET}", "postgresql://***@db:5432/x"),
        ("postgresql:///neuradesk", "postgresql:///neuradesk"),
        ("not a url", "<unparseable database URL>"),
    ],
)
def test_mask_db_url(url: str, expected: str) -> None:
    """Credentials and query parameters are removed; dialect, host, port and database stay."""
    masked = mask_db_url(url)
    assert masked == expected
    assert _SECRET not in masked


def test_mask_db_url_accepts_url_object() -> None:
    """A SQLAlchemy ``URL`` (as on ``engine.url``) is masked the same way as a string."""
    url = make_url(f"postgresql://app:{_SECRET}@db:5432/x?password={_SECRET}")
    assert mask_db_url(url) == "postgresql://***@db:5432/x"


def test_alembic_never_prints_database_password() -> None:
    """Running Alembic online prints a masked URL; the password appears nowhere in its output."""
    env = {**os.environ, "DATABASE_URL": f"postgresql://postgres:{_SECRET}@127.0.0.1:1/db"}
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "current"],
        cwd=_REPO_ROOT, env=env, capture_output=True, text=True, timeout=60,
    )
    output = result.stdout + result.stderr
    assert result.returncode != 0  # nothing listens on port 1; the connection fails
    assert "postgresql://***@127.0.0.1:1/db" in output
    assert _SECRET not in output


@pytest.mark.parametrize("url", [None, "", "sqlite:///./neuradesk.db", "mysql://u:p@h/db", "not a url"])
def test_database_url_must_be_postgres(url: str | None, monkeypatch: pytest.MonkeyPatch) -> None:
    """No default and no other database: a missing or non-Postgres URL is refused, naming the fix [P7, Q4]."""
    if url is None:
        monkeypatch.delenv("DATABASE_URL", raising=False)
    else:
        monkeypatch.setenv("DATABASE_URL", url)
    with pytest.raises(RuntimeError, match="DATABASE_URL must be a Postgres URL"):
        require_database_url()


def test_database_url_error_never_shows_the_password(monkeypatch: pytest.MonkeyPatch) -> None:
    """The refusal doesn't echo the URL it refused."""
    monkeypatch.setenv("DATABASE_URL", f"mysql://u:{_SECRET}@h/db")
    with pytest.raises(RuntimeError) as err:
        require_database_url()
    assert _SECRET not in str(err.value)


@pytest.mark.parametrize("command", [["-c", "import api.models"], ["-m", "alembic", "current"]])
def test_app_and_migrations_refuse_to_start_without_postgres(command: list[str]) -> None:
    """Importing the app's models and running Alembic both stop, instead of creating a local file."""
    result = subprocess.run(
        [sys.executable, *command], cwd=_REPO_ROOT, env={**os.environ, "DATABASE_URL": "sqlite:///./neuradesk.db"},
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode != 0
    assert "DATABASE_URL must be a Postgres URL" in result.stderr


def test_no_sqlite_left_in_the_app() -> None:
    """No module, migration, config or image mentions SQLite."""
    tracked = subprocess.run(["git", "ls-files"], cwd=_REPO_ROOT, capture_output=True, text=True, check=True)
    offenders = [
        name for name in tracked.stdout.split()
        if (name.endswith((".py", ".yml", ".toml", ".ini", ".sh")) or Path(name).name in ("Dockerfile", ".env.example", "Makefile"))
        and not name.startswith("tests/test_db_") and (_REPO_ROOT / name).exists()
        and "sqlite" in (_REPO_ROOT / name).read_text().lower()
    ]
    assert offenders == []
