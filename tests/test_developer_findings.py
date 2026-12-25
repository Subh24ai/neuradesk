"""Bugs found by testing like an attacker and like several companies at once."""

from __future__ import annotations

import asyncio
import os
import threading
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import sessionmaker

import api.main as main_mod
from api.auth import create_access_token
from api.models import Base, OrganizationModel, TicketModel, UserModel
from api.row_security import one_at_a_time
from tests.test_api import _register_and_verify
from tests.test_ticket_processing import processing_db  # noqa: F401  (fixture)

_PG_URL = os.environ.get("TEST_POSTGRES_URL", "")


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def db_session(db_engine):
    """A session on the same database as ``test_client``."""
    with sessionmaker(bind=db_engine)() as db:
        yield db


def _ticket(db, email: str, status: str = "escalated", **fields) -> str:
    owner = db.query(UserModel).filter(UserModel.email == email).one()
    ticket = TicketModel(id=str(uuid.uuid4()), user_id=owner.id, org_id=owner.org_id, raw_text="Help",
                         channel="text", status=status, created_at=datetime.now(UTC), **fields)
    db.add(ticket)
    db.commit()
    return ticket.id


# ── Guessing emailed codes ───────────────────────────────────────────────────

def _reset(client, email: str, otp: str):
    return client.post("/auth/reset-password", json={"email": email, "otp": otp, "new_password": "brand-new-99"})


def test_new_codes_do_not_buy_more_guesses(test_client) -> None:
    """Five guesses per code, and ten per address however many codes are requested."""
    _register_and_verify(test_client, "guess@qa.ai", "password123", "Guess Org")
    tried = 0
    with patch("api.auth.generate_otp", return_value="999999"), patch("api.auth.send_otp_email"):
        for _ in range(5):
            assert test_client.post("/auth/forgot-password", json={"email": "guess@qa.ai"}).status_code == 200
            tried += sum(_reset(test_client, "guess@qa.ai", f"{n:06d}").status_code == 400 for n in range(8))
        assert 5 < tried <= 10  # five codes used to buy 25
        assert _reset(test_client, "guess@qa.ai", "999999").status_code == 429


def test_code_emails_are_limited_per_address(test_client) -> None:
    """Nobody can flood an inbox, and the limit doesn't reveal who has an account."""
    _register_and_verify(test_client, "inbox@qa.ai", "password123", "Inbox Org")
    for email in ("inbox@qa.ai", "nobody@qa.ai"):
        with patch("api.auth.send_otp_email") as mail:
            codes = [test_client.post("/auth/forgot-password", json={"email": email}).status_code for _ in range(13)]
        assert codes == [200] * 10 + [429] * 3
        assert mail.call_count == (10 if email == "inbox@qa.ai" else 0)


@pytest.mark.skipif(not _PG_URL, reason="set TEST_POSTGRES_URL to an empty Postgres database")
def test_parallel_guesses_on_postgres() -> None:
    """Guesses sent at the same moment are counted one by one (294 of 300 used to get through)."""
    from fastapi import HTTPException

    from api.auth import _count_code_guess

    engine = create_engine(_PG_URL, pool_size=25)
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False)
    try:
        with session() as db:
            db.add(UserModel(email="p@qa.ai", hashed_password="x", is_verified=True, role="member", otp="999999",
                             otp_expires_at=datetime.now(UTC) + timedelta(minutes=5)))
            db.commit()
        gate, allowed = threading.Barrier(25), []

        def guess() -> None:
            with session() as db:
                user = db.query(UserModel).filter_by(email="p@qa.ai").one()
                gate.wait()
                try:
                    _count_code_guess(db, user, "p@qa.ai")
                    allowed.append(1)
                except HTTPException as exc:
                    assert exc.status_code == 429

        threads = [threading.Thread(target=guess) for _ in range(25)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(allowed) == 5
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


# ── Two people on one ticket ─────────────────────────────────────────────────

def test_second_admin_is_told_the_ticket_was_answered(test_client, db_session) -> None:
    """The first answer stands; the second admin sees it, and can still replace it on purpose."""
    admin = _auth(_register_and_verify(test_client, "first@qa.ai", "password123", "Two Admins"))
    tid = _ticket(db_session, "first@qa.ai")
    url = f"/admin/tickets/{tid}"
    body = {"status": "resolved", "expected_status": "escalated"}
    assert test_client.patch(url, headers=admin, json={**body, "admin_note": "One"}).status_code == 200
    late = test_client.patch(url, headers=admin, json={**body, "admin_note": "Two"})
    assert late.status_code == 409 and late.json()["detail"]["code"] == "TICKET_CHANGED"
    assert "One" in late.json()["detail"]["error"]
    assert test_client.get(f"/tickets/{tid}", headers=admin).json()["resolution"] == "One"
    again = test_client.patch(url, headers=admin, json={"status": "resolved", "admin_note": "Two"})
    assert again.status_code == 200 and again.json()["resolution"] == "Two"


async def test_admin_answer_survives_a_running_ticket(processing_db) -> None:  # noqa: F811
    """An admin who answers while the agents work is not overwritten when they finish."""
    tid = "tkt-proc-001"
    assert main_mod._claim_ticket(tid)

    class Graph:
        async def astream(self, *_args, **_kwargs):
            with processing_db() as db:
                ticket = db.get(TicketModel, tid)
                ticket.status, ticket.resolution, ticket.resolved_by = "resolved", "Done by hand", ticket.user_id
                db.commit()
            yield {"action_node": {"status": "resolved", "resolution": "AI answer"}}

    with patch.object(main_mod, "langgraph_graph", Graph()), patch.object(main_mod, "send_ticket_notification") as mail:
        result = await main_mod._process_ticket(tid)
    assert result["resolution"] == "Done by hand"
    mail.assert_not_called()
    with processing_db() as db:
        assert db.get(TicketModel, tid).resolution == "Done by hand"


def test_cancel_loses_to_a_confirmation_already_running(test_client, db_session) -> None:
    """The ticket never says "Nothing was changed" once the action has been started."""
    user = _auth(_register_and_verify(test_client, "duel@qa.ai", "password123", "Duel Org"))
    tid = _ticket(db_session, "duel@qa.ai", status="awaiting_confirmation")

    def go_ahead_first(conn, _cursor, statement, *_rest) -> None:
        if statement.startswith("UPDATE tickets") and not seen:
            seen.append(1)
            conn.exec_driver_sql(f"UPDATE tickets SET status='processing' WHERE id='{tid}'")

    seen: list[int] = []
    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", go_ahead_first)
    try:
        assert test_client.post(f"/tickets/{tid}/cancel", headers=user).status_code == 409
    finally:
        event.remove(engine, "before_cursor_execute", go_ahead_first)
    assert seen


# ── One office, one address ──────────────────────────────────────────────────

def test_ticket_limit_counts_people_not_addresses() -> None:
    """Colleagues behind one office address don't use up each other's limit."""
    from starlette.requests import Request

    import api.auth

    def caller(token: str) -> str:
        return api.auth.caller(Request({"type": "http", "client": ("1.2.3.4", 1), "headers": [
            (b"authorization", f"Bearer {token}".encode())]}))

    one, two = (create_access_token(u, f"{u}@qa.ai", "o", "Org", "member") for u in ("u1", "u2"))
    assert caller(one) != caller(two)
    assert caller("forged") == "1.2.3.4"


# ── Tickets nobody is watching ───────────────────────────────────────────────

async def test_background_tickets_run_side_by_side_and_finish_on_shutdown(monkeypatch) -> None:
    """A slow ticket doesn't hold up the others, no more than the limit run, and shutdown waits."""
    waiting, running, most, done = [f"t{n}" for n in range(8)], 0, 0, []

    async def process(tid: str) -> dict:
        nonlocal running, most
        running += 1
        most = max(most, running)
        await asyncio.sleep(0.2)
        running -= 1
        done.append(tid)
        return {}

    monkeypatch.setattr(main_mod, "_PENDING_TICKET_POLL_SECONDS", 0.01)
    monkeypatch.setattr(main_mod, "_unclaimed_ticket_ids", lambda: list(waiting))
    monkeypatch.setattr(main_mod, "_claim_ticket", lambda tid: waiting.remove(tid) is None)
    monkeypatch.setattr(main_mod, "_process_ticket", process)
    worker = asyncio.create_task(main_mod._pending_ticket_worker())
    while len(done) < 5 or not running:
        await asyncio.sleep(0.01)
    worker.cancel()
    with pytest.raises(asyncio.CancelledError):
        await worker
    await main_mod._finish_tickets_in_work()
    assert most == 5 and len(done) == 8


# ── Several servers starting together ────────────────────────────────────────

@pytest.mark.skipif(not _PG_URL, reason="set TEST_POSTGRES_URL to an empty Postgres database")
def test_servers_starting_together_on_an_empty_postgres() -> None:
    """Each one creates missing tables; without taking turns all but one crashed."""
    errors: list[Exception] = []
    gate = threading.Barrier(6)

    def start() -> None:
        engine = create_engine(_PG_URL)
        try:
            gate.wait()
            with one_at_a_time(engine):
                Base.metadata.create_all(bind=engine)
        except Exception as exc:
            errors.append(exc)
        finally:
            engine.dispose()

    threads = [threading.Thread(target=start) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    engine = create_engine(_PG_URL)
    try:
        assert not errors
        assert inspect(engine).has_table(OrganizationModel.__tablename__)
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory'")) == 0
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()
