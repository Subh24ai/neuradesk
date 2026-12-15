"""The test databases are Postgres, isolated from each other, and can't be a real one [P7, Q4]."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from sqlalchemy import text

from tests import pg

_REPO_ROOT: Path = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("url", [
    "postgresql://neuradesk:neuradesk@localhost:5432/neuradesk",  # the developer's database
    "sqlite:///./neuradesk_test",
    "postgresql://localhost",
])
def test_harness_refuses_a_database_not_named_test(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only a Postgres database whose name ends in _test is ever used."""
    monkeypatch.setenv("TEST_POSTGRES_URL", url)
    with pytest.raises(RuntimeError, match="_test"):
        pg.server_url()


def test_harness_refuses_to_drop_a_database_it_did_not_create() -> None:
    """The server's own database can't be dropped by a test."""
    with pytest.raises(RuntimeError, match="refusing"):
        pg.drop_database(pg.server_url().render_as_string(hide_password=False))


def test_each_database_is_separate(make_engine) -> None:
    """Rows written through one engine are invisible to another."""
    one, two = make_engine(), make_engine()
    insert = text("INSERT INTO token_blocklist (jti, revoked_at, expires_at) VALUES ('a', now(), now())")
    with one.begin() as conn:
        conn.execute(insert)
    with two.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM token_blocklist")).scalar_one() == 0


def test_no_test_uses_sqlite() -> None:
    """Every engine in tests/ comes from the Postgres harness."""
    offenders = [
        p.name for p in sorted((_REPO_ROOT / "tests").glob("*.py"))
        if re.search(r"create_engine\(\s*f?[\"']sqlite", p.read_text())
    ]
    assert offenders == []
