"""Every v1 route that changes state writes an audit event in the same transaction [S10, Q13]."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

import audit
from api.main import app
from core.db.models import AuditEventModel, OrgKnowledgeDocModel, TicketModel, UserModel
from core.redis_client import client, key
from events.schemas import DLQ_STREAM, RUNS_STREAM, DeadLetter
from tests.test_api import _register_and_verify, _register_member

_PASSWORD = "password123"


class World:
    """One org with an admin and a member, and their tokens."""

    def __init__(self, client: TestClient, engine: Engine) -> None:
        self.client = client
        self.session: sessionmaker[Session] = sessionmaker(bind=engine, expire_on_commit=False)
        self.admin = _register_and_verify(client, "boss@corp.com", _PASSWORD, "Corp")
        self.member = _register_member(client, self.admin, "ada@corp.com", _PASSWORD)

    def call(self, method: str, path: str, token: str | None = None, **kwargs: Any) -> Any:
        """Send a request and insist that it worked."""
        reply = self.client.request(method, path, headers={"Authorization": f"Bearer {token}"} if token else {}, **kwargs)
        assert reply.status_code < 300, reply.text
        return reply.json() if reply.content else None

    def user(self, email: str) -> UserModel:
        """Read a member."""
        with self.session() as db:
            return db.query(UserModel).filter_by(email=email).one()

    def ticket(self, status: str, owner: str = "ada@corp.com") -> str:
        """Insert a ticket in the given state and return its id."""
        user = self.user(owner)
        with self.session() as db:
            row = TicketModel(id=f"t-{status}"[:36], user_id=user.id, org_id=user.org_id, raw_text="x", status=status,
                              pending_action={"calls": []})
            db.add(row)
            db.commit()
            return row.id

    def otp(self, email: str, path: str) -> str:
        """Ask for a code and return it."""
        with patch("api.auth.send_otp_email") as sent:
            self.call("POST", path, json={"email": email})
            return str(sent.call_args[0][1])

    def events(self) -> list[AuditEventModel]:
        """Every event so far, oldest first."""
        with self.session() as db:
            return db.query(AuditEventModel).order_by(AuditEventModel.id).all()


@pytest.fixture()
def world(test_client: TestClient, db_engine: Engine) -> World:
    """A registered org on a fresh database."""
    return World(test_client, db_engine)


def _register(w: World) -> None:
    with patch("api.auth.send_otp_email"):
        w.call("POST", "/auth/register", json={"email": "new@new.com", "password": _PASSWORD, "first_name": "N",
                                               "last_name": "U", "org_name": "New Org"})


def _reset(w: World) -> None:
    code = w.otp("ada@corp.com", "/auth/forgot-password")
    w.call("POST", "/auth/reset-password", json={"email": "ada@corp.com", "otp": code, "new_password": "password456"})


def _verify(w: World) -> None:
    _register(w)
    with patch("api.auth.send_otp_email") as sent:
        w.call("POST", "/auth/resend-otp", json={"email": "new@new.com"})
        code = sent.call_args[0][1]
    w.call("POST", "/auth/verify-otp", json={"email": "new@new.com", "otp": code})


def _second_session(w: World) -> str:
    return str(w.call("POST", "/auth/login", json={"email": "ada@corp.com", "password": _PASSWORD})["access_token"])


def _revoke_session(w: World) -> None:
    _second_session(w)
    sessions = w.call("GET", "/auth/sessions", w.member)["sessions"]
    other = next(s["jti"] for s in sessions if not s["is_current"])
    w.call("DELETE", f"/auth/sessions/{other}", w.member)


def _kb(w: World) -> str:
    return str(w.call("POST", "/admin/kb", w.admin, json={"title": "T", "content": "long enough text"})["id"])


def _invite(w: World) -> str:
    return str(w.call("POST", "/admin/invites", w.admin, json={"expires_days": 7})["id"])


def dead_letter(w: World, org_id: str | None = None, status: str = "failed") -> tuple[str, str]:
    """Put a failed ticket's message in the dead-letter stream; returns (entry id, ticket id)."""
    ticket_id = w.ticket(status)
    letter = DeadLetter(original_stream=RUNS_STREAM, original_id="1-1", key="77", payload={"ticket_id": ticket_id},
                        org_id=org_id or w.user("ada@corp.com").org_id, ticket_id=ticket_id,
                        error_code="too_many_deliveries", error="Every worker stopped.", deliveries=6)
    entry = client().xadd(key(DLQ_STREAM), {"key": "77", "payload": json.dumps(letter.to_json())})
    return str(entry), ticket_id


# Route → (what to do, the actions it must leave behind).
_ROUTES: dict[tuple[str, str], tuple[Callable[[World], Any], set[str]]] = {
    ("POST", "/auth/register"): (_register, {"org.created", "user.registered"}),
    ("POST", "/auth/verify-otp"): (_verify, {"auth.code_tried", "user.verified", "auth.session_started"}),
    ("POST", "/auth/resend-otp"): (_verify, {"auth.code_issued"}),
    ("POST", "/auth/forgot-password"): (lambda w: w.otp("ada@corp.com", "/auth/forgot-password"), {"auth.code_issued"}),
    ("POST", "/auth/reset-password"): (_reset, {"auth.password_changed", "auth.session_started"}),
    ("POST", "/auth/refresh"): (lambda w: w.call("POST", "/auth/refresh", w.member), {"auth.session_started"}),
    ("POST", "/auth/change-password"): (
        lambda w: w.call("POST", "/auth/change-password", w.member,
                         json={"current_password": _PASSWORD, "new_password": "password456"}),
        {"auth.password_changed", "auth.session_started"}),
    ("POST", "/auth/logout"): (lambda w: w.call("POST", "/auth/logout", w.member), {"auth.session_ended"}),
    ("DELETE", "/auth/sessions/{jti}"): (_revoke_session, {"auth.session_ended"}),
    ("DELETE", "/auth/sessions"): (
        lambda w: (_second_session(w), w.call("DELETE", "/auth/sessions", w.member)), {"auth.session_ended"}),
    ("PATCH", "/auth/me"): (
        lambda w: w.call("PATCH", "/auth/me", w.member, json={"first_name": "Grace", "last_name": "Hopper"}),
        {"user.profile_updated"}),
    ("POST", "/auth/login"): (_second_session, {"auth.session_started"}),
    ("POST", "/orgs/invite/regenerate"): (
        lambda w: w.call("POST", "/orgs/invite/regenerate", w.admin), {"org.invite_regenerated"}),
    ("PATCH", "/orgs/members/{user_id}"): (
        lambda w: (w.call("PATCH", f"/orgs/members/{w.user('ada@corp.com').id}", w.admin, json={"role": "admin"}),
                   w.call("PATCH", f"/orgs/members/{w.user('ada@corp.com').id}", w.admin,
                          json={"role": "member", "is_active": False}),
                   w.call("PATCH", f"/orgs/members/{w.user('ada@corp.com').id}", w.admin, json={"is_active": True})),
        {"role.granted", "role.revoked", "user.deactivated", "user.reactivated"}),
    ("POST", "/tickets"): (
        lambda w: w.call("POST", "/tickets", w.member, json={"text": "I forgot my password"}), {"ticket.created"}),
    ("POST", "/tickets/{ticket_id}/confirm-action"): (
        lambda w: w.call("POST", f"/tickets/{w.ticket('awaiting_confirmation')}/confirm-action", w.member),
        {"approval.approved"}),
    ("POST", "/tickets/{ticket_id}/cancel"): (
        lambda w: w.call("POST", f"/tickets/{w.ticket('awaiting_confirmation')}/cancel", w.member),
        {"approval.declined"}),
    ("PATCH", "/admin/tickets/{ticket_id}"): (
        lambda w: w.call("PATCH", f"/admin/tickets/{w.ticket('escalated')}", w.admin,
                         json={"status": "resolved", "admin_note": "done"}), {"ticket.status_changed"}),
    ("POST", "/admin/tickets/{ticket_id}/approve"): (
        lambda w: w.call("POST", f"/admin/tickets/{w.ticket('awaiting_approval')}/approve", w.admin),
        {"approval.approved"}),
    ("POST", "/admin/tickets/{ticket_id}/reject"): (
        lambda w: w.call("POST", f"/admin/tickets/{w.ticket('awaiting_approval')}/reject", w.admin),
        {"approval.declined"}),
    ("POST", "/admin/tickets/{ticket_id}/comments"): (
        lambda w: w.call("POST", f"/admin/tickets/{w.ticket('escalated')}/comments", w.admin, json={"content": "hi"}),
        {"ticket.comment_added"}),
    ("POST", "/v2/dlq/{entry_id}/retry"): (
        lambda w: w.call("POST", f"/v2/dlq/{dead_letter(w)[0]}/retry", w.admin), {"queue.message_retried"}),
    ("POST", "/admin/kb"): (_kb, {"kb.document.created"}),
    ("POST", "/admin/kb/upload"): (
        lambda w: w.call("POST", "/admin/kb/upload", w.admin, files={"file": ("a.txt", b"some long text")}),
        {"kb.document.created"}),
    ("DELETE", "/admin/kb/{doc_id}"): (
        lambda w: w.call("DELETE", f"/admin/kb/{_kb(w)}", w.admin), {"kb.document.deleted"}),
    ("POST", "/admin/invites"): (_invite, {"invite.created"}),
    ("DELETE", "/admin/invites/{invite_id}"): (
        lambda w: w.call("DELETE", f"/admin/invites/{_invite(w)}", w.admin), {"invite.revoked"}),
}

# Routes with a writing method that change nothing.
_CHANGES_NOTHING: dict[tuple[str, str], str] = {
    ("POST", "/admin/stream-token"): "signs a 60-second read token; nothing is stored",
    ("POST", "/tasks/send"): "answers a question from the shared sample knowledge base",
    ("POST", "/tasks/sendSubscribe"): "the same, streamed",
}


def test_every_state_changing_route_is_listed() -> None:
    """A new writing route fails here until it has an audited scenario or a reason not to."""
    writing = {(m, r.path) for r in app.routes if isinstance(r, APIRoute)
               for m in (r.methods or set()) - {"GET", "HEAD", "OPTIONS"}}
    assert writing == set(_ROUTES) | set(_CHANGES_NOTHING)


@pytest.mark.parametrize("route", _ROUTES, ids=lambda r: f"{r[0]} {r[1]}")
def test_route_writes_its_audit_events(world: World, route: tuple[str, str]) -> None:
    """The route's events are there, on a chain that verifies, and hold no names or emails."""
    before = len(world.events())
    scenario, expected = _ROUTES[route]
    scenario(world)
    new = world.events()[before:]
    assert expected <= {e.action for e in new}
    for e in new:
        text = f"{e.actor_id} {e.object_id} {e.reason} {e.data}".lower()
        assert not any(word in text for word in ("@", "corp.com", "grace", "hopper", "forgot my password"))
    with world.session() as db:
        assert all(r.ok for r in audit.verify_all(db))


@pytest.mark.parametrize("route, action", [(r, a) for r, (_, actions) in _ROUTES.items() for a in sorted(actions)],
                         ids=lambda p: p if isinstance(p, str) else f"{p[0]} {p[1]}")
def test_nothing_changes_when_the_audit_event_cannot_be_written(
    world: World, route: tuple[str, str], action: str,
) -> None:
    """Fail closed: when one event can't be written, the request fails and its change isn't saved."""
    committed: list[dict[str, set[tuple[Any, ...]]]] = []
    real_append = audit.append

    def broken(db: Session, **event: Any) -> None:
        if event["action"] != action:
            real_append(db, **event)
            return
        with world.session() as other:
            committed.append(_snapshot(other))  # what was saved before this request's change
        raise RuntimeError("audit down")

    world.client = TestClient(app, raise_server_exceptions=False)
    with patch("api.auditing.audit.append", broken), pytest.raises(AssertionError):
        _ROUTES[route][0](world)
    assert len(committed) == 1, "the event was never attempted"
    with world.session() as db:
        assert _snapshot(db) == committed[0]


def _snapshot(db: Session) -> dict[str, set[tuple[Any, ...]]]:
    """Every row of every table as text, to compare before and after."""
    from core.db.models import Base

    return {name: {tuple(map(str, row)) for row in db.execute(table.select())}
            for name, table in Base.metadata.tables.items()}


@pytest.mark.parametrize("email, status, path", [
    ("boss@corp.com", 403, "approve"),  # their own request
    ("ada@corp.com", 403, "approve"),  # not an admin
    ("ada@corp.com", 403, "reject"),
])
def test_refused_approvals_are_audited(world: World, email: str, status: int, path: str) -> None:
    """Separation-of-duties attempts leave an event, and the request keeps waiting [S4]."""
    tid = world.ticket("awaiting_approval", owner="boss@corp.com")
    token = world.admin if email.startswith("boss") else world.member
    reply = world.client.post(f"/admin/tickets/{tid}/{path}", headers={"Authorization": f"Bearer {token}"})
    assert reply.status_code == status
    last = world.events()[-1]
    assert (last.action, last.ticket_id, last.actor_id) == ("auth.forbidden", tid, world.user(email).id)
    with world.session() as db:
        assert db.get(TicketModel, tid).status == "awaiting_approval"  # type: ignore[union-attr]


def test_confirming_someone_elses_action_is_audited(world: World) -> None:
    """A colleague's attempt still answers 404, and is on record."""
    tid = world.ticket("awaiting_confirmation")
    reply = world.client.post(f"/tickets/{tid}/confirm-action", headers={"Authorization": f"Bearer {world.admin}"})
    assert reply.status_code == 404
    last = world.events()[-1]
    assert (last.action, last.ticket_id, last.reason) == ("auth.forbidden", tid, "not_the_requester")


def test_event_says_what_changed(world: World) -> None:
    """Before, after and who, without the reply's text."""
    tid = world.ticket("escalated")
    world.call("PATCH", f"/admin/tickets/{tid}", world.admin, json={"status": "resolved", "admin_note": "secret note"})
    last = world.events()[-1]
    assert last.data == {"before": "escalated", "after": "resolved", "note_added": True}
    assert last.actor_id == world.user("boss@corp.com").id


def test_deleted_document_is_gone_but_on_record(world: World) -> None:
    """The event outlives the row."""
    doc = _kb(world)
    world.call("DELETE", f"/admin/kb/{doc}", world.admin)
    with world.session() as db:
        assert db.get(OrgKnowledgeDocModel, doc) is None
    assert [e.action for e in world.events() if e.object_id == doc] == ["kb.document.created", "kb.document.deleted"]
