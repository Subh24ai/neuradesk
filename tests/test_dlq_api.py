"""Admins see and retry what the queue gave up on, for their own org only [P2, S10]."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

import audit
from api.main import app
from core.db.models import ActionExecutionModel, OutboxModel, ProcessedMessageModel, TicketModel
from core.redis_client import client, key
from events.schemas import DLQ_STREAM, RUNS_STREAM
from tests.test_api import _register_and_verify
from tests.test_audit_routes import World, dead_letter, world  # noqa: F401 — fixture
from worker import consumers


def _retry(world: World, entry_id: str, token: str) -> Any:  # noqa: F811
    return world.client.post(f"/v2/dlq/{entry_id}/retry", headers={"Authorization": f"Bearer {token}"})


def _list(world: World, token: str) -> Any:  # noqa: F811
    return world.client.get("/v2/dlq", headers={"Authorization": f"Bearer {token}"})


def test_an_admin_sees_their_dead_letters(world: World) -> None:  # noqa: F811
    """Enough to decide what to do; not the message itself."""
    entry_id, ticket_id = dead_letter(world)
    (item,) = _list(world, world.admin).json()["items"]
    assert (item["id"], item["ticket_id"], item["error_code"], item["deliveries"]) == (
        entry_id, ticket_id, "too_many_deliveries", 6)
    assert "payload" not in item and "key" not in item


def test_members_and_strangers_are_refused(world: World) -> None:  # noqa: F811
    """Both endpoints are for admins."""
    entry_id, ticket_id = dead_letter(world)
    assert _list(world, world.member).status_code == _retry(world, entry_id, world.member).status_code == 403
    assert world.client.get("/v2/dlq").status_code in (401, 403)
    with world.session() as db:
        assert db.get(TicketModel, ticket_id).status == "failed"


def test_another_org_sees_nothing_and_gets_404(world: World) -> None:  # noqa: F811
    """IDs can't be probed: the answer is the same as for an entry that doesn't exist."""
    entry_id, ticket_id = dead_letter(world)
    other = _register_and_verify(world.client, "eve@other.com", "password123", "Other")
    assert _list(world, other).json() == {"items": []}
    refused, missing = _retry(world, entry_id, other), _retry(world, "1-1", other)
    assert refused.status_code == missing.status_code == 404 and refused.json() == missing.json()
    assert _retry(world, "not-an-id", world.admin).status_code == 404
    with world.session() as db:
        assert db.get(TicketModel, ticket_id).status == "failed"


def test_an_entry_that_names_another_orgs_ticket_is_refused(world: World) -> None:  # noqa: F811
    """The ticket's own org is checked too, not only what the entry says."""
    _register_and_verify(world.client, "eve@other.com", "password123", "Other")
    other_org = world.user("eve@other.com").org_id
    entry_id, _ = dead_letter(world, org_id=other_org)
    eve = world.client.post("/auth/login", json={"email": "eve@other.com", "password": "password123"}).json()["access_token"]
    assert _retry(world, entry_id, eve).status_code == 404


def test_a_retry_keeps_the_original_key_and_happens_once(world: World) -> None:  # noqa: F811
    """The new message carries the old key; a second click finds nothing to retry."""
    entry_id, ticket_id = dead_letter(world)
    assert _retry(world, entry_id, world.admin).json() == {"ticket_id": ticket_id, "status": "pending"}
    ((_, message),) = client().xrange(key(RUNS_STREAM))
    assert message["key"] == "77" and json.loads(message["payload"])["reason"] == "dlq_retry"
    assert client().xlen(key(DLQ_STREAM)) == 0
    assert _retry(world, entry_id, world.admin).status_code == 404
    with world.session() as db:
        (event,) = [e for e in world.events() if e.action == "queue.message_retried"]
        assert (event.actor_id, event.ticket_id, event.data["message_key"]) == (
            world.user("boss@corp.com").id, ticket_id, "77")
        assert db.query(OutboxModel).count() == 1


@pytest.mark.parametrize("state", ["resolved", "processing", "already processed"])
def test_a_ticket_that_was_handled_is_not_run_again(world: World, state: str) -> None:  # noqa: F811
    """Someone resolved it, it's running, or the message's work was saved after all."""
    entry_id, ticket_id = dead_letter(world, status="failed" if state == "already processed" else state)
    if state == "already processed":
        with world.session() as db:
            db.add(ProcessedMessageModel(consumer="worker", message_id="77"))
            db.commit()
    reply = _retry(world, entry_id, world.admin)
    assert reply.status_code == 409 and reply.json()["detail"]["code"] == "ALREADY_HANDLED"
    assert client().xlen(key(RUNS_STREAM)) == 0


def test_no_retry_without_its_audit_event(world: World) -> None:  # noqa: F811
    """Fail closed: if the retry can't be recorded, the ticket stays failed and nothing is queued."""
    entry_id, ticket_id = dead_letter(world)
    world.client = TestClient(app, raise_server_exceptions=False)
    with patch("api.auditing.audit.append", side_effect=RuntimeError("audit down")):
        assert _retry(world, entry_id, world.admin).status_code == 500
    with world.session() as db:
        assert db.get(TicketModel, ticket_id).status == "failed" and db.query(OutboxModel).count() == 0
    assert client().xlen(key(RUNS_STREAM)) == 0 and client().xlen(key(DLQ_STREAM)) == 1


def test_redis_down_is_503(world: World, redis_switch: Callable[[bool], None]) -> None:  # noqa: F811
    """Not an empty list, which would read as "nothing failed"."""
    redis_switch(False)
    assert _list(world, world.admin).status_code == _retry(world, "1-1", world.admin).status_code == 503


async def test_a_retried_ticket_does_not_repeat_its_action(
    world: World, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """The action worked before the worker died for the last time: the retry uses the stored answer."""
    monkeypatch.setattr("core.db.session.SessionLocal", world.session)
    entry_id, ticket_id = dead_letter(world)
    with world.session() as db:
        db.get(TicketModel, ticket_id).raw_text = "I forgot my password"
        db.add(ActionExecutionModel(idempotency_key=f"{ticket_id}:password_reset", ticket_id=ticket_id,
                                    endpoint="/itsm/reset-password", status="succeeded", response={"success": True}))
        db.commit()
    assert _retry(world, entry_id, world.admin).status_code == 202
    retriever = MagicMock()
    retriever.search.return_value = []
    with patch("agents.intake_node.classify", return_value=("password_reset", 0.95)), \
         patch("agents.knowledge_node.get_retriever", return_value=retriever), \
         patch("agents.action_node._post_enterprise", new=AsyncMock()) as post:
        for delivery in consumers._next(5):
            await consumers.handle(delivery)
    post.assert_not_called()
    with world.session() as db:
        assert db.get(TicketModel, ticket_id).status == "resolved"
        assert db.get(ProcessedMessageModel, ("worker", "77")) is not None
        assert all(r.ok for r in audit.verify_all(db))
