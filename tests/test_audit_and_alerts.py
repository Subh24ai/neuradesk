"""Audit log entries for what people and the agents do, and alerts for errors."""

import json
import os
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest
import structlog
from sqlalchemy.orm import sessionmaker

from api import audit
from api.models import AuditEventModel, TicketModel, UserModel
from core import alerts
from tests.test_api import _register_and_verify, _register_member

PW = "password123"


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def org(test_client, db_engine):
    admin = _register_and_verify(test_client, "boss@acme.ai", PW, "Acme")
    member = _register_member(test_client, admin, "dev@acme.ai", PW)
    S = sessionmaker(bind=db_engine)
    with S() as db:
        ids = {u.email: (u.id, u.org_id) for u in db.query(UserModel).all()}
    return {"c": test_client, "h": _auth(admin), "member": _auth(member), "ids": ids, "S": S}


def _events(org, **params) -> list[dict]:
    r = org["c"].get("/admin/audit", headers=org["h"], params=params)
    assert r.status_code == 200, r.text
    return r.json()["events"]


def test_admin_changes_are_recorded(org):
    c, h = org["c"], org["h"]
    uid = org["ids"]["dev@acme.ai"][0]
    c.patch("/orgs/settings", json={"support_email": "help@acme.ai", "slack_webhook_url":
                                    "https://hooks.slack.com/services/T1/B1/SECRETPART"}, headers=h)
    c.patch(f"/orgs/members/{uid}", json={"team": "HR", "role": "admin"}, headers=h)
    c.patch(f"/orgs/members/{uid}", json={"team": "HR"}, headers=h)  # no change: no entry
    c.patch(f"/orgs/members/{uid}", json={"is_active": False}, headers=h)
    doc = c.post("/admin/kb", json={"title": "Pay", "content": "salary bands 1234", "audience": "admins"}, headers=h).json()
    c.patch(f"/admin/kb/{doc['id']}", json={"audience": "everyone"}, headers=h)
    c.delete(f"/admin/kb/{doc['id']}", headers=h)
    inv = c.post("/admin/invites", json={"note": "Zoe"}, headers=h).json()
    c.delete(f"/admin/invites/{inv['id']}", headers=h)
    c.post("/orgs/invite/regenerate", headers=h)

    events = _events(org)
    assert [e["action"] for e in events][:11] == [
        "invite_code.regenerated", "invite.revoked", "invite.created", "kb.deleted", "kb.audience", "kb.added",
        "member.access", "member.team", "member.role", "settings.changed", "account.created"]
    by = {e["action"]: e for e in events}
    assert all(e["actor_email"] == "boss@acme.ai" for e in events[:10])
    assert by["member.role"]["target"] == "dev@acme.ai"
    assert by["member.role"]["detail"] == {"before": "member", "after": "admin"}
    assert by["kb.added"]["detail"]["audience"] == "admins"
    assert by["settings.changed"]["detail"]["fields"] == ["slack_webhook_url", "support_email"]
    everything = json.dumps(events)
    assert "SECRETPART" not in everything and "1234" not in everything and inv["code"] not in everything


def test_sign_in_password_and_lock(org):
    c = org["c"]
    assert c.post("/auth/login", json={"email": "dev@acme.ai", "password": PW}).status_code == 200
    for _ in range(13):
        c.post("/auth/login", json={"email": "dev@acme.ai", "password": "wrong-one"})
        c.post("/auth/login", json={"email": "nobody@acme.ai", "password": "wrong-one"})
    c.post("/auth/change-password", headers=org["h"], json={"current_password": PW, "new_password": "another-pass-1"})
    org["h"] = _auth(c.post("/auth/login", json={"email": "boss@acme.ai", "password": "another-pass-1"}).json()["access_token"])
    actions = [(e["action"], e["actor_email"]) for e in _events(org)]
    assert actions.count(("sign_in.locked", "dev@acme.ai")) == 1  # once, not once per attempt
    assert ("password.changed", "boss@acme.ai") in actions and ("sign_in", "dev@acme.ai") in actions
    assert not any("nobody" in who for _, who in actions)


def test_filters_paging_and_rights(org):
    c, h = org["c"], org["h"]
    for n in range(3):
        c.post("/admin/invites", json={"note": f"100%_{n}"}, headers=h)
    assert len(_events(org, action="invite.")) == 4  # with the one for the member
    assert [e["target"] for e in _events(org, q="100%_1")] == ["100%_1"]
    assert len(_events(org, limit=2, offset=1)) == 2
    assert c.get("/admin/audit", headers=org["member"]).status_code == 403
    rival = _auth(_register_and_verify(c, "boss@rival.ai", PW, "Rival"))
    assert [e["actor_email"] for e in c.get("/admin/audit", headers=rival).json()["events"]] == ["boss@rival.ai"]


def _ticket(org, status="processing", **kw) -> str:
    uid, oid = org["ids"]["dev@acme.ai"]
    with org["S"]() as db:
        db.add(TicketModel(id="t1", user_id=uid, org_id=oid, raw_text="private words", status=status, **kw))
        db.commit()
    return "t1"


def test_ticket_work_is_recorded(org):
    _ticket(org, "escalated")
    org["c"].post("/admin/tickets/t1/comments", json={"content": "secret note"}, headers=org["h"])
    org["c"].patch("/admin/tickets/t1", json={"status": "resolved", "admin_note": "done it"}, headers=org["h"])
    updated, comment = _events(org, action="ticket.")
    assert updated["detail"] == {"ticket_id": "t1", "status": "resolved", "replied": True}
    assert comment["target"] == "dev@acme.ai" and "secret note" not in json.dumps([updated, comment])


async def test_agent_actions_and_confirmation_are_recorded(org, monkeypatch):
    import api.main as main_mod

    monkeypatch.setattr(main_mod, "SessionLocal", org["S"])
    monkeypatch.setattr("api.models.SessionLocal", org["S"])

    async def astream(state, **_kw):
        yield {"action_node": {**state, "status": "resolved", "resolution": "ok", "intent": "access_revoke",
                               "action_taken": "access_revoke_executed",
                               "action_result": {"result": {"temp_password": "Tmp-hush"}}}}

    monkeypatch.setattr(main_mod, "langgraph_graph", MagicMock(astream=astream))
    _ticket(org, "awaiting_confirmation", intent="access_revoke", category="access_revoke")
    assert org["c"].post("/tickets/t1/confirm-action", headers=org["member"]).status_code == 200
    done, confirmed = _events(org, action="action.")
    assert (done["actor_email"], done["target"]) == (audit.AGENT_NAME, "dev@acme.ai")
    assert confirmed["actor_email"] == "dev@acme.ai" and confirmed["detail"]["intent"] == "access_revoke"
    assert "Tmp-hush" not in json.dumps(done)


def test_entry_and_change_are_saved_together(org, monkeypatch):
    """If the entry can't be written, the change doesn't happen either."""
    monkeypatch.setattr(audit, "record", MagicMock(side_effect=RuntimeError))
    from fastapi.testclient import TestClient

    from api.main import app

    quiet = TestClient(app, raise_server_exceptions=False)
    r = quiet.post("/admin/kb", json={"title": "Pay", "content": "salary bands"}, headers=org["h"])
    assert r.status_code == 500 and r.json()["detail"]["code"] == "INTERNAL_ERROR"
    assert org["c"].get("/admin/kb", headers=org["h"]).json()["total"] == 0


def test_old_entries_are_deleted(org):
    _, oid = org["ids"]["dev@acme.ai"]
    with org["S"]() as db:
        before = db.query(AuditEventModel).count()
        db.add(AuditEventModel(org_id=oid, actor_email="x", action="old",
                               created_at=datetime.now(UTC) - timedelta(days=400)))
        db.commit()
        assert audit.delete_old_entries(db, 0) == 0
        assert audit.delete_old_entries(db, 365) == 1
        assert db.query(AuditEventModel).count() == before


@pytest.mark.skipif(not os.environ.get("TEST_POSTGRES_URL"), reason="needs Postgres")
def test_database_refuses_to_change_entries():
    from sqlalchemy import create_engine
    from sqlalchemy.exc import DBAPIError

    from api.models import Base
    from api.row_security import _protected, enable_row_security, limit_to_org

    engine = create_engine(os.environ["TEST_POSTGRES_URL"])
    Base.metadata.create_all(bind=engine)
    try:
        assert enable_row_security(engine)
        with sessionmaker(bind=engine)() as db:
            limit_to_org(db, "a")
            audit.record(db, "x", org_id="a")
            db.commit()
            for change in (lambda q: q.delete(), lambda q: q.update({"action": "y"})):
                with pytest.raises(DBAPIError):
                    change(db.query(AuditEventModel))
                db.rollback()
            assert db.query(AuditEventModel).one().action == "x"
    finally:
        _protected.discard(engine.url)
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


# ── Alerts ────────────────────────────────────────────────────────────────────


@pytest.fixture
def alerting(monkeypatch):
    """Alerts switched on, sent at once and captured."""
    cfg = alerts.get_settings()
    monkeypatch.setattr(cfg, "alert_email", "ops@host.ai")
    monkeypatch.setattr(cfg, "alert_slack_webhook_url", "https://hooks.slack.com/services/T/B/HUSH")
    alerts._sent.clear()
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(alerts, "deliver", lambda s, b: sent.append((s, b)))
    monkeypatch.setattr(alerts.threading, "Thread", lambda target, args, daemon: MagicMock(start=lambda: target(*args)))
    before = structlog.get_config()["processors"]
    alerts.install_alerts()
    alerts.install_alerts()
    assert structlog.get_config()["processors"].count(alerts.alert_on_error) == 1
    yield sent
    structlog.configure(processors=before)


def test_errors_are_reported_without_private_text(alerting):
    log = structlog.get_logger("x")
    log.info("fine")
    log.warning("hmm")
    try:
        raise ValueError("password is hunter2")
    except ValueError as exc:
        log.exception("ticket.process_error", ticket_id="t9", error=str(exc), email="dev@acme.ai")
    [(subject, body)] = alerting
    assert "ticket.process_error" in subject and "t9" in body and "ValueError" in body
    assert "hunter2" not in body and "dev@acme.ai" not in body


def test_repeats_are_counted_not_sent(alerting, monkeypatch):
    log = structlog.get_logger("x")
    for _ in range(5):
        log.error("db.down")
    log.error("other")
    assert len(alerting) == 2
    when, repeats = alerts._sent["db.down"]
    assert repeats == 4
    alerts._sent["db.down"] = (when - 3600, repeats)
    log.error("db.down")
    assert "4 more" in alerting[-1][1]


def test_nothing_is_sent_when_not_set_up(alerting, monkeypatch):
    monkeypatch.setattr(alerts.get_settings(), "alert_email", "")
    monkeypatch.setattr(alerts.get_settings(), "alert_slack_webhook_url", "")
    structlog.get_logger("x").error("boom")
    assert alerting == []


def test_delivery_problem_does_not_loop_or_reveal_the_webhook(monkeypatch, capsys):
    cfg = alerts.get_settings()
    monkeypatch.setattr(cfg, "alert_email", "ops@host.ai")
    monkeypatch.setattr(cfg, "alert_slack_webhook_url", "https://hooks.slack.com/services/T/B/HUSH")
    for name in ("SMTP_HOST", "SMTP_USER", "SMTP_PASS"):
        monkeypatch.setenv(name, "x")
    with patch("api.email.smtplib.SMTP", side_effect=OSError("down")), \
         patch("core.alerts.httpx.post", side_effect=OSError("https://hooks.slack.com/services/T/B/HUSH")):
        outcome = alerts.deliver("s", "b")
    assert outcome == {"email": "failed: OSError", "slack": "failed: OSError"}
    out = capsys.readouterr()
    assert "HUSH" not in out.out + out.err
