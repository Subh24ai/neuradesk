"""Expired sign-ins are deleted, and the ticket queries use their indexes."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

import api.main as main_mod
from api.auth import hash_password
from api.models import Base, TokenBlocklistModel, UserModel, UserSessionModel

_PG_URL = os.environ.get("TEST_POSTGRES_URL", "")


def test_expired_sign_ins_are_deleted_and_others_kept(db_engine, monkeypatch) -> None:
    S = sessionmaker(bind=db_engine)
    monkeypatch.setattr(main_mod, "SessionLocal", S)
    now = datetime.now(UTC)
    with S() as db:
        db.add(UserModel(id="u", email="a@example.com", hashed_password=hash_password("x" * 10)))
        db.flush()
        for name, end in (("old", now - timedelta(minutes=5)), ("new", now + timedelta(hours=1))):
            db.add_all([UserSessionModel(jti=name, user_id="u", expires_at=end), TokenBlocklistModel(jti=name, expires_at=end)])
        db.commit()
    main_mod._delete_expired_sign_ins()
    with S() as db:
        assert [r.jti for r in db.query(UserSessionModel)] == ["new"]
        assert [r.jti for r in db.query(TokenBlocklistModel)] == ["new"]
        assert db.query(UserModel).count() == 1


def test_the_ticket_lists_have_indexes(db_engine) -> None:
    columns = [i["column_names"] for i in inspect(db_engine).get_indexes("tickets")]
    for first in ("status", "org_id", "user_id"):
        assert [first, "created_at"] in columns


@pytest.mark.skipif(not _PG_URL, reason="set TEST_POSTGRES_URL")
def test_postgres_uses_them() -> None:
    engine = create_engine(_PG_URL)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    try:
        with engine.begin() as conn:
            for sql in (
                "INSERT INTO organizations (id, name, slug, invite_code, created_at) SELECT 'o'||g, 'n', 's'||g, 'i'||g, now() FROM generate_series(0, 49) g",
                "INSERT INTO users (id, email, hashed_password, org_id, role, is_verified, created_at) SELECT 'u'||g, g||'@example.com', 'x', 'o'||g, 'member', true, now() FROM generate_series(0, 49) g",
                "INSERT INTO tickets (id, user_id, org_id, raw_text, channel, status, created_at, updated_at) "
                "SELECT 't'||g, 'u'||(g % 50), 'o'||(g % 50), 'text', 'text', 'resolved', now() - g * interval '1 minute', now() FROM generate_series(1, 20000) g",
                "ANALYZE tickets",
            ):
                conn.execute(text(sql))
            for where, index in (
                ("status = 'pending' AND created_at < now() ORDER BY created_at", "ix_tickets_status_created_at"),
                ("org_id = 'o5' ORDER BY created_at DESC", "ix_tickets_org_id_created_at"),
                ("user_id = 'u5' ORDER BY created_at DESC", "ix_tickets_user_id_created_at"),
            ):
                plan = "\n".join(conn.execute(text(f"EXPLAIN SELECT * FROM tickets WHERE {where} LIMIT 20")).scalars())
                assert index in plan and "Seq Scan" not in plan and "Sort" not in plan, plan
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()
