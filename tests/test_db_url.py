"""Database URLs are never printed with credentials (B19)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy.engine import make_url

from core.db_url import mask_db_url

_REPO_ROOT: Path = Path(__file__).resolve().parent.parent
_SECRET: str = "s3cr3t-Pa55word"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (f"postgresql://postgres:{_SECRET}@localhost:5432/db", "postgresql://***@localhost:5432/db"),
        (f"postgresql+psycopg://app:{_SECRET}@db.internal/neuradesk", "postgresql://***@db.internal/neuradesk"),
        (f"postgresql://app@db:5432/x?password={_SECRET}", "postgresql://***@db:5432/x"),
        ("sqlite:///./neuradesk.db", "sqlite:///./neuradesk.db"),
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
