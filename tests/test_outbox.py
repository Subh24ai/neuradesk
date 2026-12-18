"""The outbox: work is queued in the same transaction as the change that caused it [P2, C8]."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from core.db.models import InboundEventModel, OutboxModel, TicketModel, UserModel
from core.redis_client import client, key
from events import outbox
from events.schemas import INTAKE_STREAM, RUNS_STREAM, RunCommand
from tests.test_audit_routes import World, world  # noqa: F401 — fixture


def _messages(stream: str) -> list[dict[str, Any]]:
    """Everything in a stream, oldest first."""
    return [{**fields, "payload": json.loads(fields["payload"])} for _, fields in client().xrange(key(stream))]


def _command(ticket_id: str = "t1") -> RunCommand:
    return RunCommand(command="start", ticket_id=ticket_id, org_id=None, reason="new_ticket")


@pytest.fixture()
def session(make_engine: Callable[..., Engine]) -> sessionmaker[Session]:
    """Sessions on a fresh database."""
    return sessionmaker(bind=make_engine())


def test_a_row_is_published_once_with_its_trace(session: sessionmaker[Session]) -> None:
    """Publishing marks the row, and a second sweep finds nothing."""
    with session() as db:
        outbox.add(db, RUNS_STREAM, _command())
        db.commit()
        assert outbox.publish(db) == 1
        assert outbox.publish(db) == 0
        row = db.query(OutboxModel).one()
        assert row.published_at is not None
    (message,) = _messages(RUNS_STREAM)
    assert message["key"] == str(row.id)
    assert message["payload"]["schema"] == "neuradesk.run/1"
    assert message["payload"]["ticket_id"] == "t1"


def test_nothing_is_published_if_the_change_rolls_back(session: sessionmaker[Session]) -> None:
    """The queue never hears about a change that didn't happen."""
    with session() as db:
        outbox.add(db, RUNS_STREAM, _command())
        db.rollback()
        assert outbox.publish(db) == 0
    assert _messages(RUNS_STREAM) == []


def test_two_relays_do_not_publish_the_same_row(session: sessionmaker[Session]) -> None:
    """A relay skips rows another one is publishing."""
    with session() as one, session() as two:
        outbox.add(one, RUNS_STREAM, _command())
        one.commit()
        assert len(outbox._locked(one, 10)) == 1
        assert outbox.publish(two) == 0


def test_publish_survives_redis_down(world: World, redis_switch: Callable[[bool], None]) -> None:  # noqa: F811
    """With Redis down a ticket is still accepted; its message goes out when Redis is back."""
    redis_switch(False)
    ticket_id = world.call("POST", "/tickets", world.member, json={"text": "I forgot my password"})["ticket_id"]
    with world.session() as db:
        assert db.get(TicketModel, ticket_id).status == "pending"
        assert db.query(OutboxModel).one().published_at is None

    redis_switch(True)
    assert _messages(INTAKE_STREAM) == []
    with world.session() as db:
        assert outbox.publish(db) == 1
    assert [m["payload"]["ticket_id"] for m in _messages(INTAKE_STREAM)] == [ticket_id]


def test_create_publishes_a_normalised_masked_event(world: World) -> None:  # noqa: F811
    """The intake event names who asked from the token, and holds no email addresses from the text."""
    ticket_id = world.call("POST", "/tickets", world.member, json={"text": "mail bob@corp.com about VPN"})["ticket_id"]
    (message,) = _messages(INTAKE_STREAM)
    event, ada = message["payload"], world.user("ada@corp.com")
    assert event["schema"] == "neuradesk.intake/1"
    assert event["requester"] == {"type": "user", "id": ada.id}
    assert event["source"] == {"type": "portal", "id": None}
    assert (event["org_id"], event["ticket_id"], event["external_id"]) == (ada.org_id, ticket_id, ticket_id)
    assert "bob@corp.com" not in json.dumps(event) and "VPN" in event["text"]
    with world.session() as db:
        stored = db.query(InboundEventModel).one()
        assert (stored.outcome, stored.ticket_id, stored.payload["text"]) == ("created", ticket_id, event["text"])
        assert db.get(TicketModel, ticket_id).source == "portal"


@pytest.mark.parametrize("start, path, body, who, reason", [
    ("awaiting_confirmation", "/tickets/{}/confirm-action", None, "member", "confirmed"),
    ("awaiting_approval", "/admin/tickets/{}/approve", None, "admin", "approved"),
    ("escalated", "/admin/tickets/{}", {"status": "pending"}, "admin", "analyst_resume"),
])
def test_every_route_that_queues_a_ticket_sends_a_command(
    world: World, start: str, path: str, body: dict[str, str] | None, who: str, reason: str,  # noqa: F811
) -> None:
    """A ticket set to 'pending' without a message would wait forever."""
    ticket_id = world.ticket(start)
    world.call("PATCH" if body else "POST", path.format(ticket_id), getattr(world, who), json=body)
    (message,) = _messages(RUNS_STREAM)
    assert (message["payload"]["ticket_id"], message["payload"]["reason"]) == (ticket_id, reason)


def test_other_admin_updates_queue_nothing(world: World) -> None:  # noqa: F811
    """Resolving by hand is not work for the queue."""
    ticket_id = world.ticket("escalated")
    world.call("PATCH", f"/admin/tickets/{ticket_id}", world.admin, json={"status": "resolved"})
    assert _messages(RUNS_STREAM) == []


# ── Idempotency-Key [C8] ──────────────────────────────────────────────────────


def _create(world: World, token: str, idempotency_key: str, text: str = "I forgot my password") -> Any:  # noqa: F811
    return world.client.post("/tickets", json={"text": text},
                             headers={"Authorization": f"Bearer {token}", "Idempotency-Key": idempotency_key})


def test_same_idempotency_key_one_ticket(world: World) -> None:  # noqa: F811
    """A repeated request gets the first ticket back; nothing is created or queued again."""
    first, second = (_create(world, world.member, "k-1") for _ in range(2))
    assert first.status_code == second.status_code == 201
    assert first.json()["ticket_id"] == second.json()["ticket_id"]
    assert "Idempotent-Replay" not in first.headers and second.headers["Idempotent-Replay"] == "true"
    with world.session() as db:
        assert db.query(TicketModel).count() == db.query(OutboxModel).count() == 1
    assert len(_messages(INTAKE_STREAM)) == 1


def test_keys_belong_to_one_person(world: World) -> None:  # noqa: F811
    """A colleague who happens to use the same key gets their own ticket, never someone else's."""
    mine, theirs = _create(world, world.member, "k-1"), _create(world, world.admin, "k-1")
    assert mine.json()["ticket_id"] != theirs.json()["ticket_id"]


def test_a_key_reused_for_another_request_is_refused(world: World) -> None:  # noqa: F811
    """Returning the old ticket for different text would hide the new request."""
    _create(world, world.member, "k-1")
    reply = _create(world, world.member, "k-1", text="Give me VPN access")
    assert reply.status_code == 422 and reply.json()["detail"]["code"] == "IDEMPOTENCY_KEY_REUSED"


@pytest.mark.parametrize("bad", ["", "x" * 201])
def test_unusable_keys_are_refused(world: World, bad: str) -> None:  # noqa: F811
    """A key that can't be stored is an error, not silently ignored."""
    assert _create(world, world.member, bad).status_code == 422


def test_two_requests_racing_on_one_key_make_one_ticket(world: World, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """The database decides, even when neither request saw the other's event."""
    import api.main as main_mod

    real, calls = main_mod.find_by_key, []

    def blind_once(*args: Any) -> Any:
        calls.append(args)
        return None if len(calls) == 2 else real(*args)  # the second request's first look misses

    monkeypatch.setattr(main_mod, "find_by_key", blind_once)
    first, second = (_create(world, world.member, "k-1") for _ in range(2))
    assert first.json()["ticket_id"] == second.json()["ticket_id"]
    with world.session() as db:
        assert db.query(TicketModel).count() == 1


def test_a_person_without_an_org_can_use_a_key(test_client: TestClient, db_engine: Engine) -> None:
    """Accounts without an organisation get the same guarantee."""
    from api.auth import create_access_token

    with sessionmaker(bind=db_engine)() as db:
        user = UserModel(id=str(uuid.uuid4()), email="solo@corp.com", hashed_password="x", is_verified=True)
        db.add(user)
        db.commit()
        token = create_access_token(user.id, user.email, "", "", "member")
    headers = {"Authorization": f"Bearer {token}", "Idempotency-Key": "k"}
    ids = {test_client.post("/tickets", json={"text": "help me"}, headers=headers).json()["ticket_id"] for _ in range(2)}
    assert len(ids) == 1
