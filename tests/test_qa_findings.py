"""Regression tests for the December 2026 QA round (leave dates, invites, uploads, account removal)."""

from __future__ import annotations

import codecs
import os
import threading
from datetime import date
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from agents.action_node import action_node
from agents.intake_node import parse_leave_dates
from tests.test_api import _add_second_admin, _register_and_verify, _register_member

TODAY = date(2026, 12, 19)  # a Saturday


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# ── Leave dates ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("text", "start", "end"), [
    ("leave from 22 December 2026 to 24 December 2026", "2026-12-22", "2026-12-24"),
    ("leave from December 22, 2026 to December 24, 2026", "2026-12-22", "2026-12-24"),
    ("30 December 2026 to 4 January 2027", "2026-12-30", "2027-01-04"),
    ("1 March 2027 to 5 March 2027", "2027-03-01", "2027-03-05"),
    ("1 March 2028 to 5 March 2028", "2028-03-01", "2028-03-05"),
    ("22 December 2026 to 24 December", "2026-12-22", "2026-12-24"),
    ("22 December to 24 December 2026", "2026-12-22", "2026-12-24"),
    ("1 March to 5 March 2028", "2028-03-01", "2028-03-05"),
    ("30 December to 4 January 2027", "2026-12-30", "2027-01-04"),
    ("22-24 December 2026", "2026-12-22", "2026-12-24"),
    ("10-14 June 2028", "2028-06-10", "2028-06-14"),
    ("June 10-14, 2028", "2028-06-10", "2028-06-14"),
    ("Tuesday 22 December to Thursday 24 December", "2026-12-22", "2026-12-24"),
    ("Tue, 22 Dec 2026 until Thu, 24 Dec 2026", "2026-12-22", "2026-12-24"),
    # Past and reversed dates are reported as written, so the gate can refuse them.
    ("1 December 2026 to 3 December 2026", "2026-12-01", "2026-12-03"),
    ("1 December to 3 December 2026", "2026-12-01", "2026-12-03"),
    ("24 December 2026 to 22 December 2026", "2026-12-24", "2026-12-22"),
])
def test_leave_ranges_with_years_keep_both_dates(text: str, start: str, end: str) -> None:
    """A written year never hides the end of the range and is never replaced."""
    assert parse_leave_dates(text, today=TODAY) == (start, end)


@pytest.mark.parametrize(("start", "end", "why"), [
    ("2025-01-06", "2025-01-07", "in the past"),
    ("2026-12-01", "2026-12-03", "in the past"),
    ("2026-12-24", "2026-12-22", "before it starts"),
])
@pytest.mark.asyncio
async def test_impossible_leave_dates_are_not_recorded(start: str, end: str, why: str) -> None:
    """Past or reversed leave: the employee is asked for the right dates; HR is never called."""
    state = {"ticket_id": "t", "user_id": "ada@corp.com", "intent": "leave_approval", "confidence": 0.95,
             "category": "leave_approval", "raw_text": "leave please",
             "entities": {"start_date": start, "end_date": end, "leave_type": "annual"}}
    with patch("agents.action_node._post_enterprise", new_callable=AsyncMock) as post:
        out = await action_node(state)  # type: ignore[arg-type]
    post.assert_not_called()
    assert out["status"] == "awaiting_details" and why in out["escalation_reason"]


# ── Sign-up ──────────────────────────────────────────────────────────────────


def _signup(client, email: str, **extra) -> object:
    with patch("api.auth.send_otp_email"):
        return client.post("/auth/register", json={
            "email": email, "password": "password123", "first_name": "A", "last_name": "B", **extra})


def test_invite_claimed_by_someone_else_mid_signup_is_refused(test_client, db_engine) -> None:
    """The invite is read as unused, then another sign-up takes it: this one must fail."""
    from api.models import InviteModel, UserModel

    admin = _register_and_verify(test_client, "inv@qa.ai", "password123", "Invite Race")
    code = test_client.post("/admin/invites", json={}, headers=_auth(admin)).json()["code"]

    import api.auth as auth_mod

    real_get = auth_mod.Session.get
    S = sessionmaker(bind=db_engine)

    def get_after_rival(self, entity, ident, **kw):
        if entity is auth_mod.OrganizationModel:
            rival = S()
            rival.query(InviteModel).filter(InviteModel.code == code).update({"used_at": auth_mod.datetime.now()})
            rival.commit()
            rival.close()
        return real_get(self, entity, ident, **kw)

    with patch.object(auth_mod.Session, "get", get_after_rival):
        r = _signup(test_client, "late@qa.ai", invite_code=code)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "INVITE_USED"
    db = S()
    assert db.query(UserModel).filter(UserModel.email == "late@qa.ai").count() == 0
    db.close()


def test_org_slug_clash_is_retried(test_client) -> None:
    """Losing the race for a slug gives the second org another one, not a server error."""
    assert _signup(test_client, "one@qa.ai", org_name="Same Name").status_code == 201
    with patch("api.auth._unique_slug", return_value="same-name"):
        assert _signup(test_client, "two@qa.ai", org_name="Same Name").status_code == 201


def test_registered_email_is_told_to_sign_in(test_client) -> None:
    """Someone who abandoned the code step learns how to continue."""
    assert _signup(test_client, "again@qa.ai", org_name="Again Org").status_code == 201
    r = _signup(test_client, "again@qa.ai", org_name="Again Org")
    assert r.status_code == 409 and "Sign in" in r.json()["detail"]["error"]


def test_password_longer_than_bcrypt_reads_is_refused(test_client) -> None:
    """72 bytes is accepted; 73 is refused everywhere a password is set."""
    ok = {"first_name": "A", "last_name": "B", "org_name": "Long Pw"}
    with patch("api.auth.send_otp_email"):
        for password, code in [("a" * 73, 422), ("é" * 37, 422), ("a" * 72, 201)]:
            r = test_client.post("/auth/register", json={"email": "long@qa.ai", "password": password, **ok})
            assert r.status_code == code
    r = test_client.post("/auth/reset-password", json={"email": "long@qa.ai", "otp": "123456", "new_password": "a" * 73})
    assert r.status_code == 422
    token = _register_and_verify(test_client, "chg@qa.ai", "password123", "Change Org")
    r = test_client.post("/auth/change-password", headers=_auth(token),
                         json={"current_password": "password123", "new_password": "a" * 73})
    assert r.status_code == 422


# ── Input that used to crash or slip through ─────────────────────────────────


@pytest.mark.parametrize("body", [
    {"text": "   \n "}, {"text": "bad\x00text"},
    {"text": "hi", "image_b64": "not base64!"}, {"text": "hi", "image_b64": "aGVsbG8="},
])
def test_unusable_ticket_input_is_refused(auth_client, body: dict) -> None:
    """Blank text, NUL characters and attachments that aren't images get a 422."""
    assert auth_client.post("/tickets", json=body).status_code == 422


@pytest.mark.parametrize("path", ["/tickets/", "/admin/tickets"])
def test_bad_list_parameters_are_client_errors(auth_client, path: str) -> None:
    """A huge offset or a NUL search is the caller's mistake, not a server fault."""
    assert auth_client.get(f"{path}?offset=99999999999999999999").status_code == 422
    assert auth_client.get(f"{path}?q=a%00b").status_code == 400


def test_nul_in_a_ticket_id_is_a_client_error(auth_client) -> None:
    """The NUL check covers the path as well as the query."""
    assert auth_client.get("/tickets/a%00b").status_code == 400


_POLICY = "Leave policy — café budget is €20.\nAsk HR."


@pytest.mark.parametrize("raw", [
    _POLICY.encode("utf-8"), codecs.BOM_UTF8 + _POLICY.encode("utf-8"),
    _POLICY.encode("utf-16"), codecs.BOM_UTF16_BE + _POLICY.encode("utf-16-be"),
    _POLICY.encode("utf-16-le"), _POLICY.encode("utf-16-be"),
    _POLICY.encode("utf-32"), _POLICY.encode("cp1252"),
])
def test_text_uploads_are_decoded(auth_client, raw: bytes) -> None:
    """Every encoding Notepad and friends save ends up as the same readable text."""
    r = auth_client.post("/admin/kb/upload", files={"file": ("policy.txt", raw)})
    assert r.status_code == 201, r.text
    assert r.json()["content"] == _POLICY


@pytest.mark.parametrize("raw", [b"  \n\t ", codecs.BOM_UTF16_LE, b"abc\x00def\x01\x02", bytes(range(256)) * 4])
def test_uploads_without_text_are_refused(auth_client, raw: bytes) -> None:
    """Blank and binary files are refused with an explanation."""
    r = auth_client.post("/admin/kb/upload", files={"file": ("policy.txt", raw)})
    assert r.status_code == 422 and r.json()["detail"]["error"]


# ── Confirmed account deletion / lock ────────────────────────────────────────


def _confirm(client, db_engine, monkeypatch, token: str, intent: str, **post) -> object:
    """Create a ticket awaiting confirmation for ``intent`` and confirm it."""
    import api.main as main_mod
    from api.models import TicketModel

    S = sessionmaker(bind=db_engine)
    monkeypatch.setattr(main_mod, "SessionLocal", S)
    tid = client.post("/tickets", json={"text": "delete my account"}, headers=_auth(token)).json()["ticket_id"]
    db = S()
    t = db.get(TicketModel, tid)
    t.status, t.category, t.intent, t.confidence = "awaiting_confirmation", intent, intent, 0.95
    db.commit()
    db.close()

    with patch("agents.knowledge_node.get_retriever") as retr, \
         patch("agents.action_node._post_enterprise", new_callable=AsyncMock, **post) as api:
        retr.return_value.search.return_value = []
        r = client.post(f"/tickets/{tid}/confirm-action", headers=_auth(token))
    return r, api


@pytest.mark.parametrize("intent", ["account_delete", "account_lock"])
def test_confirmed_account_removal_ends_sign_in(test_client, db_engine, monkeypatch, intent: str) -> None:
    """After 'your account was deleted/locked', neither the session nor the password works."""
    admin = _register_and_verify(test_client, "boss@qa.ai", "password123", "Removal Org")
    member = _register_member(test_client, admin, "leaver@qa.ai", "password123")
    r, api = _confirm(test_client, db_engine, monkeypatch, member, intent, return_value={"success": True})
    assert r.status_code == 200 and r.json()["status"] == "resolved", r.text
    assert "sign-in has been turned off" in r.json()["resolution"]
    api.assert_awaited_once()
    assert test_client.get("/auth/me", headers=_auth(member)).json()["detail"]["code"] == "ACCOUNT_DEACTIVATED"
    login = test_client.post("/auth/login", json={"email": "leaver@qa.ai", "password": "password123"})
    assert login.status_code == 403
    assert test_client.get("/auth/me", headers=_auth(admin)).status_code == 200


def test_failed_account_deletion_keeps_sign_in(test_client, db_engine, monkeypatch) -> None:
    """If the enterprise API refuses, nothing was deleted and the employee stays signed in."""
    admin = _register_and_verify(test_client, "boss2@qa.ai", "password123", "Removal Org 2")
    member = _register_member(test_client, admin, "stays@qa.ai", "password123")
    r, _ = _confirm(test_client, db_engine, monkeypatch, member, "account_delete", side_effect=RuntimeError("down"))
    assert r.json()["status"] == "escalated"
    assert test_client.get("/auth/me", headers=_auth(member)).status_code == 200


def test_access_removal_keeps_sign_in(test_client, db_engine, monkeypatch) -> None:
    """Removing access to one system doesn't close the NeuraDesk account."""
    admin = _register_and_verify(test_client, "boss3@qa.ai", "password123", "Removal Org 3")
    r, _ = _confirm(test_client, db_engine, monkeypatch, admin, "access_revoke", return_value={"success": True})
    assert r.json()["status"] == "resolved"
    assert test_client.get("/auth/me", headers=_auth(admin)).status_code == 200


def test_only_admin_cannot_delete_themselves(test_client, db_engine, monkeypatch) -> None:
    """An organisation is never left without an admin; with a second one it goes through."""
    token = _register_and_verify(test_client, "solo@qa.ai", "password123", "Solo Org")
    r, api = _confirm(test_client, db_engine, monkeypatch, token, "account_delete", return_value={"success": True})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "LAST_ADMIN"
    api.assert_not_called()
    _add_second_admin(db_engine, "solo@qa.ai")
    r, _ = _confirm(test_client, db_engine, monkeypatch, token, "account_delete", return_value={"success": True})
    assert r.status_code == 200


@pytest.mark.asyncio
async def test_confirmed_deletion_reply_does_not_ask_to_confirm_again() -> None:
    """Policy guidance ('confirm your request…') is left out once the action has run."""
    state = {"ticket_id": "t", "user_id": "ada@corp.com", "intent": "account_delete", "confidence": 0.95,
             "raw_text": "delete my account", "action_confirmed": True, "entities": {},
             "kb_grounded": True, "resolution_template": "Please confirm the deletion request."}
    with patch("agents.action_node._post_enterprise", new_callable=AsyncMock, return_value={"success": True}):
        out = await action_node(state)  # type: ignore[arg-type]
    assert out["status"] == "resolved" and "confirm" not in out["resolution"].lower()


# ── Real races (need Postgres: SQLite serialises writers) ────────────────────

_PG_URL = os.environ.get("TEST_POSTGRES_URL", "")


@pytest.mark.skipif(not _PG_URL, reason="set TEST_POSTGRES_URL to an empty Postgres database")
def test_simultaneous_signups_on_postgres() -> None:
    """One invite admits one person; one org name and one email never cause a 500."""
    from fastapi.testclient import TestClient

    from api.main import app
    from api.models import Base, UserModel, get_db

    engine = create_engine(_PG_URL, pool_size=20)
    Base.metadata.create_all(bind=engine)
    S = sessionmaker(bind=engine, autoflush=False)

    def _db():
        db = S()
        try:
            yield db
        finally:
            db.close()

    def together(jobs: list[dict]) -> list[int]:
        codes: list[int] = []
        gate = threading.Barrier(len(jobs))

        def run(body: dict) -> None:
            client = TestClient(app)
            gate.wait()
            codes.append(client.post("/auth/register", json={
                "password": "password123", "first_name": "A", "last_name": "B", **body}).status_code)

        threads = [threading.Thread(target=run, args=(j,)) for j in jobs]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        return sorted(codes)

    app.dependency_overrides[get_db] = _db
    try:
        admin = _register_and_verify(TestClient(app), "pg@qa.ai", "password123", "PG Org")
        code = TestClient(app).post("/admin/invites", json={}, headers=_auth(admin)).json()["code"]
        with patch("api.auth.send_otp_email"):
            # A late sign-up may take over from one that isn't verified yet; only one account may remain.
            assert set(together([{"email": f"i{n}@qa.ai", "invite_code": code} for n in range(6)])) <= {201, 400}
            with S() as db:
                assert db.query(UserModel).filter(UserModel.email.like("i%@qa.ai")).count() == 1
            assert together([{"email": f"o{n}@qa.ai", "org_name": "Twin"} for n in range(6)]) == [201] * 6
            assert together([{"email": "same@qa.ai", "org_name": "Solo Twin"}] * 5) == [201] + [409] * 4
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(bind=engine)
        engine.dispose()
