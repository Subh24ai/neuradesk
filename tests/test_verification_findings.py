"""Regressions for the end-to-end verification: emails, invented balances, rate limits, lockout, invites."""

from __future__ import annotations

import os
import threading
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from agents.knowledge_node import _drop_invented_balances, knowledge_node
from api.models import InviteModel, LoginAttemptModel, TicketModel, UserModel
from core.llm_retry import _suggested_wait, retry_on_rate_limit

PW = "password123"


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _register(client, email: str, **org):
    with patch("api.auth.send_otp_email") as mail:
        r = client.post("/auth/register", json={
            "email": email, "password": PW, "first_name": "A", "last_name": "B", **org})
    return r, (mail.call_args[0][1] if mail.call_args else None)


def _join(client, email: str, **org) -> str:
    r, otp = _register(client, email, **org)
    assert r.status_code == 201, r.text
    return client.post("/auth/verify-otp", json={"email": email, "otp": otp}).json()["access_token"]


def _invite(client, admin: str) -> str:
    return client.post("/admin/invites", json={}, headers=_auth(admin)).json()["code"]


# ── 1. The employee is emailed when a person answers ─────────────────────────

@pytest.fixture
def helpdesk(test_client, db_engine):
    """(client, admin token, ticket id, session factory) with one escalated employee ticket."""
    S = sessionmaker(bind=db_engine)
    admin = _join(test_client, "boss@mail.ai", org_name="Mail Org")
    _join(test_client, "emp@mail.ai", invite_code=_invite(test_client, admin))
    with S() as db:
        emp = db.query(UserModel).filter(UserModel.email == "emp@mail.ai").one()
        db.add(TicketModel(id="t-mail", user_id=emp.id, org_id=emp.org_id, raw_text="help", status="escalated",
                           resolution="untrusted agent draft"))
        db.commit()
    return test_client, admin, "t-mail", S


def test_admin_replies_reach_the_employee_by_email(helpdesk) -> None:
    client, admin, tid, _ = helpdesk
    with patch("api.admin.send_admin_reply") as mail:
        client.post(f"/admin/tickets/{tid}/comments", json={"content": "Looking into it"}, headers=_auth(admin))
        mail.assert_called_once_with("emp@mail.ai", tid, "Looking into it", resolved=False)
        mail.reset_mock()
        body = {"status": "resolved", "admin_note": "Fixed"}
        client.patch(f"/admin/tickets/{tid}", json=body, headers=_auth(admin))
        mail.assert_called_once_with("emp@mail.ai", tid, "Fixed", resolved=True)
        mail.reset_mock()
        client.patch(f"/admin/tickets/{tid}", json=body, headers=_auth(admin))  # same again
        client.patch(f"/admin/tickets/{tid}", json={**body, "status": "escalated"}, headers=_auth(admin))
        mail.assert_not_called()


def test_resolving_without_a_reply_never_emails_the_agents_draft(helpdesk) -> None:
    client, admin, tid, _ = helpdesk
    with patch("api.email._send") as send:
        client.patch(f"/admin/tickets/{tid}", json={"status": "resolved"}, headers=_auth(admin))
    assert send.call_count == 1 and "draft" not in str(send.call_args)


def test_reply_email_is_escaped_and_its_failure_is_harmless(helpdesk) -> None:
    client, admin, tid, _ = helpdesk
    with patch("api.email._send", side_effect=OSError("smtp down")) as send:
        r = client.post(f"/admin/tickets/{tid}/comments", json={"content": "<b>x</b>"}, headers=_auth(admin))
    assert r.status_code == 201
    assert "<b>x</b>" not in send.call_args[0][3] and "&lt;b&gt;" in send.call_args[0][3]


def test_deactivated_employee_is_not_emailed(helpdesk) -> None:
    client, admin, tid, S = helpdesk
    with S() as db:
        db.query(UserModel).filter(UserModel.email == "emp@mail.ai").update({"is_active": False})
        db.commit()
    with patch("api.admin.send_admin_reply") as mail:
        client.patch(f"/admin/tickets/{tid}", json={"status": "resolved"}, headers=_auth(admin))
    mail.assert_not_called()


# ── 2. No invented leave balances ────────────────────────────────────────────

@pytest.mark.parametrize("invented", [
    "You have used 3 days for 22‑24 December.",
    "You should have 23 days remaining.",
    "You've already taken 3 days.",
    "You'll have 23 days left.",
    "This leaves you with 23 days remaining.",
    "Your remaining balance is 23 days.",
    "You have $400 left.",
])
def test_invented_balance_is_removed(invented: str) -> None:
    real = "You have 26 days of paid annual leave per calendar year."
    assert _drop_invented_balances(f"{real}  \n{invented}") == real


@pytest.mark.parametrize("policy", [
    "You receive 26 days of paid annual leave per calendar year.",
    "If you have 5 days left in December, you can carry them over.",
    "You can carry over up to 5 days left at the end of the year.",
    "You can spend up to $250 per night.\n- Book in Concur\n- Keep the receipt",
    "Your password must be at least 14 characters and can't match any of your last eight.",
    "NeuraDesk will email you a reminder 14 days before the expiry date.",
])
def test_policy_statements_are_kept(policy: str) -> None:
    assert _drop_invented_balances(policy) == policy


def _ask(llm, text: str = "How many leave days do I have left?") -> dict:
    chunk = {"content": "Every employee receives 26 days.", "source": "Leave", "score": 5.0}
    retriever = MagicMock()
    retriever.search.return_value = [chunk]
    with (patch("agents.knowledge_node.get_retriever", return_value=retriever),
          patch("agents.knowledge_node.get_llm", return_value=llm)):
        return knowledge_node({"category": "unknown", "raw_text": text})  # type: ignore[typeddict-item]


def test_reply_that_is_only_a_made_up_balance_goes_to_a_person() -> None:
    llm = MagicMock()
    llm.invoke.return_value.content = "You have 23 days remaining."
    out = _ask(llm)
    assert out["kb_grounded"] is False and not out.get("resolution_template")


# ── 3. Waiting out the provider's rate limit ─────────────────────────────────

class RateLimitError(Exception):
    """Same name as the Groq, OpenAI and LiteLLM errors."""


@pytest.fixture
def naps():
    with patch("core.llm_retry.time.sleep") as sleep:
        yield sleep


@pytest.mark.parametrize(("text", "seconds"), [
    ("Please try again in 1.005s. Need more", 1.005), ("try again in 350ms.", 0.35),
    ("Please try again in 7m12.5s", 432.5), ("try again in 2h3m", 7380), ("slow down", None),
])
def test_suggested_wait(text: str, seconds: float | None) -> None:
    got = _suggested_wait(RateLimitError(text))
    assert got == (None if seconds is None else pytest.approx(seconds))


def test_rate_limited_answer_arrives_after_waiting(naps) -> None:
    llm = MagicMock()
    llm.invoke.side_effect = [RateLimitError("try again in 3s"), MagicMock(content="You get 26 days.")]
    out = _ask(llm)
    assert out["resolution_template"] == "You get 26 days." and naps.call_args[0][0] >= 3


def test_rate_limited_triage_is_retried(naps) -> None:
    from dspy_modules.triage import TriageClassifier, classify

    good = MagicMock(category="password_reset", confidence=0.9)
    with patch.object(TriageClassifier, "forward", side_effect=[RateLimitError("429"), good]):
        assert classify("I forgot my password") == ("password_reset", 0.9)


def test_daily_limit_and_other_errors_fail_at_once(naps) -> None:
    for error in (RateLimitError("try again in 20m"), ValueError("bad")):
        call = MagicMock(side_effect=error)
        with pytest.raises(type(error)):
            retry_on_rate_limit(call)
        assert call.call_count == 1
    naps.assert_not_called()


def test_endless_rate_limit_stops_within_the_budget(naps) -> None:
    with pytest.raises(RateLimitError):
        retry_on_rate_limit(MagicMock(side_effect=RateLimitError("429")))
    assert 0 < sum(c[0][0] for c in naps.call_args_list) <= 25


# ── 4. Wrong-password limit per account ──────────────────────────────────────

def _login(client, email: str, password: str = PW):
    return client.post("/auth/login", json={"email": email, "password": password})


def test_account_pauses_after_ten_wrong_passwords_then_recovers(test_client, db_engine) -> None:
    _join(test_client, "lock@qa.ai", org_name="Lock Org")
    _join(test_client, "other@qa.ai", org_name="Other Org")
    assert [_login(test_client, "lock@qa.ai", "bad").status_code for _ in range(11)] == [401] * 10 + [429]
    r = _login(test_client, "LOCK@qa.ai")  # right password, other case: still paused
    assert r.status_code == 429 and r.json()["detail"]["code"] == "LOGIN_LOCKED"
    assert _login(test_client, "other@qa.ai").status_code == 200
    with sessionmaker(bind=db_engine)() as db:
        db.query(LoginAttemptModel).update({"last_attempt_at": datetime.now(UTC) - timedelta(minutes=16)})
        db.commit()
    assert _login(test_client, "lock@qa.ai").status_code == 200


def test_unknown_email_is_limited_the_same_way(test_client) -> None:
    assert [_login(test_client, "ghost@qa.ai", "bad").status_code for _ in range(11)] == [401] * 10 + [429]


def test_success_resets_the_count(test_client) -> None:
    _join(test_client, "ok@qa.ai", org_name="Ok Org")
    for _ in range(2):
        assert {_login(test_client, "ok@qa.ai", "bad").status_code for _ in range(9)} == {401}
        assert _login(test_client, "ok@qa.ai").status_code == 200


def test_password_reset_lifts_the_pause(test_client) -> None:
    _join(test_client, "reset@qa.ai", org_name="Reset Org")
    for _ in range(11):
        _login(test_client, "reset@qa.ai", "bad")
    with patch("api.auth.send_otp_email") as mail:
        test_client.post("/auth/forgot-password", json={"email": "reset@qa.ai"})
    r = test_client.post("/auth/reset-password", json={
        "email": "reset@qa.ai", "otp": mail.call_args[0][1], "new_password": "newpassword1"})
    assert r.status_code == 200 and _login(test_client, "reset@qa.ai", "newpassword1").status_code == 200


# ── 5. A mistyped email doesn't use up the invite ────────────────────────────

def test_invite_works_again_after_a_mistyped_email(test_client, db_engine) -> None:
    admin = _join(test_client, "host@qa.ai", org_name="Host Org")
    code = _invite(test_client, admin)
    r, typo_otp = _register(test_client, "typo@qa.ai", invite_code=code)
    assert r.status_code == 201
    token = _join(test_client, "right@qa.ai", invite_code=code)
    assert test_client.get("/auth/me", headers=_auth(token)).json()["org_name"] == "Host Org"
    # The mistyped address can no longer join, and the used invite is now final.
    assert test_client.post("/auth/verify-otp", json={"email": "typo@qa.ai", "otp": typo_otp}).status_code == 400
    r, _ = _register(test_client, "third@qa.ai", invite_code=code)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "INVITE_USED"
    with sessionmaker(bind=db_engine)() as db:
        assert db.query(InviteModel).one().used_by_email == "right@qa.ai"


def test_failed_email_leaves_the_first_signup_alone(test_client, db_engine) -> None:
    admin = _join(test_client, "host2@qa.ai", org_name="Host Two")
    code = _invite(test_client, admin)
    _, otp = _register(test_client, "first@qa.ai", invite_code=code)
    with patch("api.auth.send_otp_email", side_effect=OSError("smtp down")):
        r = test_client.post("/auth/register", json={
            "email": "second@qa.ai", "password": PW, "first_name": "A", "last_name": "B", "invite_code": code})
    assert r.status_code == 500
    assert test_client.post("/auth/verify-otp", json={"email": "first@qa.ai", "otp": otp}).status_code == 200


# ── Parallel guesses (need Postgres: SQLite serialises writers) ──────────────

_PG_URL = os.environ.get("TEST_POSTGRES_URL", "")


@pytest.mark.skipif(not _PG_URL, reason="set TEST_POSTGRES_URL to an empty Postgres database")
def test_parallel_guesses_cannot_pass_the_limit() -> None:
    from fastapi import HTTPException

    from api.auth import _count_login_attempt
    from api.models import Base

    engine = create_engine(_PG_URL, pool_size=30)
    Base.metadata.create_all(bind=engine)
    S = sessionmaker(bind=engine, autoflush=False)
    gate, results = threading.Barrier(30), []

    def guess() -> None:
        with S() as db:
            gate.wait()
            try:
                _count_login_attempt(db, "burst@qa.ai")
                results.append("checked")
            except HTTPException as exc:
                results.append(exc.status_code)

    try:
        threads = [threading.Thread(target=guess) for _ in range(30)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        assert results.count("checked") == 10 and results.count(429) == 20
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()
