"""Regression tests for vulnerabilities found in the pre-launch security probe."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from core.config import get_settings
from core.db.models import TicketModel, UserModel
from events import heartbeat
from tests.test_api import _register_and_verify, _register_member


def _signup(client: TestClient, email: str, org: str = "Acme", password: str = "Password123!") -> str:
    """Register + verify, returning an access token."""
    with patch("api.auth.send_otp_email") as m:
        r = client.post("/auth/register", json={"email": email, "password": password,
                                                "first_name": "T", "last_name": "U", "org_name": org})
        assert r.status_code == 201, r.text
        otp = m.call_args[0][1]
    return client.post("/auth/verify-otp", json={"email": email.lower(), "otp": otp}).json()["access_token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_email_is_case_insensitive(test_client) -> None:
    """'Ada@Corp.dev' and 'ada@corp.dev' are one account: no duplicate sign-up, login in any case."""
    _signup(test_client, "Ada@Corp.dev")
    dup = test_client.post("/auth/register", json={"email": "ADA@corp.dev", "password": "Password123!",
                                                   "first_name": "x", "last_name": "y", "org_name": "Dup"})
    assert dup.status_code == 409
    assert test_client.post("/auth/login", json={"email": "aDa@CORP.dev", "password": "Password123!"}).status_code == 200


def test_password_reset_signs_out_every_session(test_client) -> None:
    """Account recovery must cut off anyone else holding a session (e.g. a stolen token)."""
    _signup(test_client, "victim@corp.dev")
    stolen = test_client.post("/auth/login", json={"email": "victim@corp.dev", "password": "Password123!"}).json()["access_token"]
    with patch("api.auth.send_otp_email") as m:
        test_client.post("/auth/forgot-password", json={"email": "victim@corp.dev"})
        code = m.call_args[0][1]
    r = test_client.post("/auth/reset-password", json={"email": "victim@corp.dev", "otp": code, "new_password": "Recovered456!"})
    assert r.status_code == 200
    assert test_client.get("/auth/me", headers=_h(stolen)).status_code == 401
    assert test_client.get("/auth/me", headers=_h(r.json()["access_token"])).status_code == 200


def test_websocket_rejects_signed_out_token(test_client, db_engine, monkeypatch) -> None:
    """A logged-out token cannot open (or run) a ticket over the WebSocket."""
    from sqlalchemy.orm import sessionmaker


    monkeypatch.setattr("core.db.session.SessionLocal", sessionmaker(bind=db_engine))  # WS uses the module session
    tok = _signup(test_client, "ws@corp.dev")
    tid = test_client.post("/tickets", json={"text": "hello"}, headers=_h(tok)).json()["ticket_id"]
    test_client.post("/auth/logout", headers=_h(tok))
    with test_client.websocket_connect(f"/ws/{tid}") as ws:
        ws.send_json({"token": tok})
        assert ws.receive_json()["code"] == "WS_UNAUTHORIZED"


def test_notification_email_escapes_html() -> None:
    """Ticket/AI text is escaped in email HTML so it can't inject links or scripts."""
    from notifications.email import send_escalation_alert, send_ticket_notification

    evil = "<script>alert(1)</script><a href='http://evil'>click</a>"
    with patch("notifications.email.send") as s:
        send_ticket_notification("u@x.dev", "t1", "resolved", evil, None)
        send_ticket_notification("u@x.dev", "t1", "escalated", None, evil)
        send_escalation_alert("t1", evil, "tier-1-support", "HIGH", evil, "support@x.dev")
    for call in s.call_args_list:
        html = call[0][3]
        assert "<script>" not in html and "href='http://evil'" not in html


class TestMemberManagement:
    """Offboarding: deactivate/reactivate, role changes, and their guardrails."""

    def _org(self, client):
        admin = _signup(client, "boss@team.dev", org="Team")
        inv = client.post("/admin/invites", json={"expires_days": 7}, headers=_h(admin)).json()["code"]
        with patch("api.auth.send_otp_email") as m:
            client.post("/auth/register", json={"email": "emp@team.dev", "password": "Password123!",
                                                "first_name": "E", "last_name": "P", "invite_code": inv})
            otp = m.call_args[0][1]
        emp = client.post("/auth/verify-otp", json={"email": "emp@team.dev", "otp": otp}).json()["access_token"]
        emp_id = next(m["id"] for m in client.get("/orgs/members", headers=_h(admin)).json()["members"] if m["email"] == "emp@team.dev")
        return admin, emp, emp_id

    def test_deactivate_cuts_access_immediately_and_reactivate_restores(self, test_client) -> None:
        admin, emp, emp_id = self._org(test_client)
        r = test_client.patch(f"/orgs/members/{emp_id}", json={"is_active": False}, headers=_h(admin))
        assert r.status_code == 200 and r.json()["is_active"] is False
        me = test_client.get("/auth/me", headers=_h(emp))
        assert me.status_code == 403 and me.json()["detail"]["code"] == "ACCOUNT_DEACTIVATED"
        login = test_client.post("/auth/login", json={"email": "emp@team.dev", "password": "Password123!"})
        assert login.status_code == 403 and login.json()["detail"]["code"] == "ACCOUNT_DEACTIVATED"
        test_client.patch(f"/orgs/members/{emp_id}", json={"is_active": True}, headers=_h(admin))
        assert test_client.post("/auth/login", json={"email": "emp@team.dev", "password": "Password123!"}).status_code == 200

    def test_deactivated_user_cannot_reset_password_back_in(self, test_client) -> None:
        admin, _, emp_id = self._org(test_client)
        test_client.patch(f"/orgs/members/{emp_id}", json={"is_active": False}, headers=_h(admin))
        with patch("api.auth.send_otp_email") as m:
            test_client.post("/auth/forgot-password", json={"email": "emp@team.dev"})
            code = m.call_args[0][1]
        r = test_client.post("/auth/reset-password", json={"email": "emp@team.dev", "otp": code, "new_password": "Another789!"})
        assert r.status_code == 403

    def test_promote_and_guardrails(self, test_client) -> None:
        admin, emp, emp_id = self._org(test_client)
        boss_id = next(m["id"] for m in test_client.get("/orgs/members", headers=_h(admin)).json()["members"] if m["email"] == "boss@team.dev")
        # Cannot modify yourself.
        assert test_client.patch(f"/orgs/members/{boss_id}", json={"role": "member"}, headers=_h(admin)).json()["detail"]["code"] == "CANNOT_MODIFY_SELF"
        # Promote employee → admin; employee can now use admin APIs.
        assert test_client.patch(f"/orgs/members/{emp_id}", json={"role": "admin"}, headers=_h(admin)).status_code == 200
        assert test_client.get("/admin/stats", headers=_h(emp)).status_code == 200
        # Members cannot manage people.
        test_client.patch(f"/orgs/members/{emp_id}", json={"role": "member"}, headers=_h(admin))
        assert test_client.patch(f"/orgs/members/{boss_id}", json={"is_active": False}, headers=_h(emp)).status_code == 403

    def test_last_admin_cannot_be_removed(self, test_client) -> None:
        admin, emp, emp_id = self._org(test_client)
        test_client.patch(f"/orgs/members/{emp_id}", json={"role": "admin"}, headers=_h(admin))
        boss_id = next(m["id"] for m in test_client.get("/orgs/members", headers=_h(admin)).json()["members"] if m["email"] == "boss@team.dev")
        # emp (now admin) deactivates boss — allowed, emp remains an admin.
        assert test_client.patch(f"/orgs/members/{boss_id}", json={"is_active": False}, headers=_h(emp)).status_code == 200
        # emp is now the only active admin; nobody else can demote them, and they can't demote themselves.
        r = test_client.patch(f"/orgs/members/{emp_id}", json={"role": "member"}, headers=_h(emp))
        assert r.status_code == 400

    def test_cannot_manage_other_orgs_members(self, test_client) -> None:
        admin, _, emp_id = self._org(test_client)
        other = _signup(test_client, "boss@other.dev", org="Other")
        assert test_client.patch(f"/orgs/members/{emp_id}", json={"is_active": False}, headers=_h(other)).status_code == 404


def test_resend_otp_does_not_reveal_which_emails_exist(test_client) -> None:
    """Unknown, verified and pending accounts all get the same answer (no enumeration)."""
    _signup(test_client, "known@corp.dev")  # verified
    with patch("api.auth.send_otp_email"):
        test_client.post("/auth/register", json={"email": "pending@corp.dev", "password": "Password123!",
                                                 "first_name": "P", "last_name": "D", "org_name": "Pend"})
    with patch("api.auth.send_otp_email") as sent:
        unknown = test_client.post("/auth/resend-otp", json={"email": "nobody@corp.dev"})
        verified = test_client.post("/auth/resend-otp", json={"email": "known@corp.dev"})
        assert sent.call_count == 0  # nothing is emailed for those two
        pending = test_client.post("/auth/resend-otp", json={"email": "pending@corp.dev"})
        assert sent.call_count == 1
    assert unknown.status_code == verified.status_code == pending.status_code == 200
    assert unknown.json()["message"] == verified.json()["message"] == pending.json()["message"]


def test_deep_health_does_not_leak_error_details(test_client, monkeypatch) -> None:
    """A failing dependency reports 'error', never the exception text (hosts, paths, SQL)."""

    def boom() -> None:
        raise RuntimeError("could not connect to db-host-10.0.0.5:5432 user=prod_admin")

    monkeypatch.setattr(get_settings(), "internal_health_token", "probe-token")
    monkeypatch.setattr(get_settings(), "redis_url", "redis://:hunter2@127.0.0.1:1/0")
    monkeypatch.setattr("core.db.session.SessionLocal", boom)
    r = test_client.get("/health/deep", headers={"Authorization": "Bearer probe-token"})
    assert r.status_code == 503
    for secret in ("db-host", "prod_admin", "hunter2", "127.0.0.1", "redis://"):
        assert secret not in r.text
    assert {k: v["status"] for k, v in r.json()["detail"].items()} == dict.fromkeys(
        ("database", "redis", "queue", "worker", "classifier"), "error")


def test_public_health_says_only_that_it_is_up(test_client) -> None:
    """No version, no dependencies."""
    assert test_client.get("/health").json() == {"status": "ok"}


def test_deep_health_is_for_admins_and_the_internal_token(test_client, db_engine, monkeypatch) -> None:
    """Strangers, members, wrong tokens and an unconfigured token are refused."""
    monkeypatch.setattr("core.db.session.SessionLocal", sessionmaker(bind=db_engine))
    admin = _register_and_verify(test_client, "boss@corp.dev", "password123", "Corp")
    member = _register_member(test_client, admin, "ada@corp.dev", "password123")
    heartbeat.beat(classifier_loaded=True)

    def get(token: str) -> int:
        return test_client.get("/health/deep", headers={"Authorization": f"Bearer {token}"}).status_code

    assert test_client.get("/health/deep").status_code in (401, 403)
    assert get(member) == 403 and get("probe-token") == 401
    assert get(admin) == 200
    monkeypatch.setattr(get_settings(), "internal_health_token", "probe-token")
    assert get("probe-token") == 200 and get("probe-tokem") == 401


def test_deep_health_reports_each_dependency(auth_client, db_engine, monkeypatch) -> None:
    """Database, Redis, queue age and worker heartbeat; a missing worker or a stuck queue is a 503."""
    factory = sessionmaker(bind=db_engine)
    monkeypatch.setattr("core.db.session.SessionLocal", factory)
    down = auth_client.get("/health/deep")
    assert down.status_code == 503 and down.json()["detail"]["worker"] == {"status": "missing", "last_seen_seconds": None}

    heartbeat.beat(classifier_loaded=True)
    up = auth_client.get("/health/deep")
    assert up.status_code == 200 and set(up.json()["checks"]) == {"database", "redis", "queue", "worker", "classifier"}

    with factory() as db:
        user = db.query(UserModel).first()
        db.add(TicketModel(id="t-old", user_id=user.id, org_id=user.org_id, raw_text="x", status="pending",
                           updated_at=datetime.now(UTC) - timedelta(hours=1)))
        db.commit()
    stuck = auth_client.get("/health/deep").json()["detail"]["queue"]
    assert stuck["status"] == "slow" and stuck["oldest_seconds"] >= 3600


def test_deep_health_reports_a_classifier_that_did_not_load(auth_client, db_engine, monkeypatch) -> None:
    """Both cases show: a worker running on the fallback, and one that refused to start beside a healthy one."""
    monkeypatch.setattr("core.db.session.SessionLocal", sessionmaker(bind=db_engine))

    def classifier() -> tuple[int, str]:
        r = auth_client.get("/health/deep")
        return r.status_code, (r.json()["detail"] if r.status_code == 503 else r.json()["checks"])["classifier"]["status"]

    assert classifier() == (503, "unknown")  # no worker has reported
    heartbeat.beat(classifier_loaded=False)
    assert classifier() == (503, "not_loaded")
    heartbeat.beat(classifier_loaded=True)
    assert classifier() == (200, "ok")

    heartbeat.refused_to_start()
    heartbeat.beat(classifier_loaded=True)  # an older worker is still running
    assert classifier() == (503, "not_loaded")
    heartbeat.started()
    assert classifier() == (200, "ok")


def test_login_server_fault_is_not_reported_as_bad_password(test_client) -> None:
    """If the database fails mid-login, the message must not read like a wrong password."""
    _signup(test_client, "fault@corp.dev")
    with patch("api.auth.verify_password", side_effect=RuntimeError("db gone")):
        r = test_client.post("/auth/login", json={"email": "fault@corp.dev", "password": "Password123!"})
    assert r.status_code == 500
    assert "not your password" in r.json()["detail"]["error"]
