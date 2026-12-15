"""The worker takes tickets from the queue and finishes each one once [P1, P2]."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Iterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.db.models import OutboxModel, ProcessedMessageModel, TicketModel, UserModel
from core.redis_client import client, key
from events import outbox, timeline
from events.schemas import INTAKE_STREAM, RUNS_STREAM, RunCommand
from events.timeline import Watcher
from tests.desk import REQUESTER, Desk
from worker import consumers, runs


@pytest.fixture()
def agents() -> Iterator[MagicMock]:
    """The LLM, the knowledge base and the enterprise API, replaced. Yields the enterprise API."""
    retriever = MagicMock()
    retriever.search.return_value = []
    with patch("agents.intake_node.classify", return_value=("password_reset", 0.95)), \
         patch("agents.knowledge_node.get_retriever", return_value=retriever), \
         patch("agents.action_node._post_enterprise", new=AsyncMock(return_value={"success": True})) as post:
        yield post


def queue_ticket(desk: Desk, ticket_id: str = "t-1", text: str = "I forgot my password") -> str:
    """Store a ticket and publish its start command, as the API does."""
    with desk.session() as db:
        user = db.query(UserModel).filter_by(email=REQUESTER).one()
        db.add(TicketModel(id=ticket_id, user_id=user.id, org_id=user.org_id, raw_text=text, status="pending"))
        outbox.add(db, RUNS_STREAM, RunCommand(command="start", ticket_id=ticket_id, org_id=user.org_id,
                                               reason="new_ticket"))
        db.commit()
        outbox.publish(db)
    return ticket_id


async def drain() -> int:
    """Handle every message that is waiting; returns how many there were."""
    total = 0
    while found := consumers._next(10):
        total += len(found)
        for delivery in found:
            await consumers.handle(delivery)
    return total


def pending_in_group() -> int:
    """Messages delivered but not acknowledged."""
    return int(client().xpending(key(RUNS_STREAM), "runs")["pending"])


@pytest.mark.asyncio
async def test_a_queued_ticket_runs_and_is_acknowledged(desk: Desk, agents: MagicMock) -> None:
    """The result, and the fact that the message is done, are saved together; then the queue forgets it."""
    ticket_id = queue_ticket(desk)
    assert await drain() == 1
    assert desk.ticket(ticket_id).status == "resolved"
    with desk.session() as db:
        done = db.query(ProcessedMessageModel).one()
        assert (done.consumer, done.message_id) == ("worker", str(db.query(OutboxModel).one().id))
    assert pending_in_group() == 0 and client().xlen(key(RUNS_STREAM)) == 0


@pytest.mark.asyncio
async def test_duplicate_message_processed_once(desk: Desk, agents: MagicMock) -> None:
    """The same message published twice runs the action once, even if the ticket were queued again."""
    ticket_id = queue_ticket(desk)
    entry = client().xrange(key(RUNS_STREAM))[0][1]
    client().xadd(key(RUNS_STREAM), entry)
    assert await drain() == 2
    agents.assert_awaited_once()

    with desk.session() as db:
        db.get(TicketModel, ticket_id).status = "pending"
        db.commit()
    client().xadd(key(RUNS_STREAM), entry)
    assert await drain() == 1
    agents.assert_awaited_once()


@pytest.mark.asyncio
async def test_intake_events_are_run_too(desk: Desk, agents: MagicMock) -> None:
    """A new portal ticket arrives as an intake event."""
    from events.intake import accept_portal_ticket

    with desk.session() as db:
        user = db.query(UserModel).filter_by(email=REQUESTER).one()
        ticket = TicketModel(id="t-in", user_id=user.id, org_id=user.org_id, raw_text="Reset it", status="pending")
        db.add(ticket)
        accept_portal_ticket(db, ticket, "t-in")
        db.commit()
        outbox.publish(db)
    assert client().xlen(key(INTAKE_STREAM)) == 1
    assert await drain() == 1
    assert desk.ticket("t-in").status == "resolved"


@pytest.mark.asyncio
async def test_a_failed_save_keeps_the_message(desk: Desk, agents: MagicMock) -> None:
    """If the result can't be stored, the message isn't acknowledged."""
    queue_ticket(desk)
    with patch("worker.runs._save", side_effect=RuntimeError("database gone")):
        await drain()
    assert pending_in_group() == 1


@pytest.mark.asyncio
async def test_a_database_error_on_claim_keeps_the_message(desk: Desk, agents: MagicMock) -> None:
    """"Can't tell" is not "nothing to do"."""
    queue_ticket(desk)
    with patch("worker.runs.claim", side_effect=RuntimeError("database gone")):
        await drain()
    assert pending_in_group() == 1


@pytest.mark.asyncio
async def test_a_run_that_lost_its_lease_saves_nothing(desk: Desk, agents: MagicMock) -> None:
    """A second worker took over: the first one's late result is dropped."""
    ticket_id = queue_ticket(desk)
    old = runs.claim(ticket_id)
    assert old is not None
    with desk.session() as db:
        db.get(TicketModel, ticket_id).status = "pending"
        db.commit()
    new = runs.claim(ticket_id)
    assert new is not None and new != old
    assert (await runs.process(ticket_id, old))["status"] == "processing"
    assert desk.ticket(ticket_id).resolution is None
    assert (await runs.process(ticket_id, new))["status"] == "resolved"


@pytest.mark.asyncio
async def test_stopping_the_worker_puts_the_ticket_back(desk: Desk, agents: MagicMock) -> None:
    """A deploy in the middle of a run queues the ticket again at once."""
    ticket_id = queue_ticket(desk)
    started = asyncio.Event()

    async def hang(*_: Any, **__: Any) -> dict[str, Any]:
        started.set()
        await asyncio.sleep(60)
        return {}

    with patch("agents.action_node._post_enterprise", new=hang):
        (delivery,) = consumers._next(1)
        task = asyncio.create_task(consumers.handle(delivery))
        await asyncio.wait_for(started.wait(), timeout=10)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert desk.ticket(ticket_id).status == "pending"
    assert await drain() == 1
    assert desk.ticket(ticket_id).status == "resolved"


@pytest.mark.asyncio
async def test_redis_loss_recreates_the_group(desk: Desk, agents: MagicMock) -> None:
    """Redis coming back empty doesn't need a restart of the worker."""
    assert consumers._next(1) == []
    client().delete(key(RUNS_STREAM), key(INTAKE_STREAM))
    ticket_id = queue_ticket(desk)
    await drain()
    assert desk.ticket(ticket_id).status == "resolved"


# ── Live timeline ─────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_watcher_sees_only_the_current_run() -> None:
    """Steps of an earlier, finished run (before a confirmation) aren't replayed."""
    timeline.start("t")
    timeline.step("t", "intake_node", {"status": "acting"})
    async with Watcher("t") as joined_midway:
        assert await joined_midway.steps(wait=False) == [("intake_node", {"status": "acting"})]
    timeline.end("t")
    async with Watcher("t") as after:
        assert await after.steps(wait=False) == []
        timeline.start("t")
        timeline.step("t", "action_node", {"status": "resolved"})
        assert await after.steps(wait=True) == [("action_node", {"status": "resolved"})]


@pytest.mark.asyncio
async def test_a_run_finishes_without_redis(desk: Desk, agents: MagicMock, redis_switch: Callable[[bool], None]) -> None:
    """Redis stops after the ticket was taken: nobody can watch, but the result is saved."""
    ticket_id = queue_ticket(desk)
    lease = runs.claim(ticket_id)
    assert lease is not None
    redis_switch(False)
    assert (await runs.process(ticket_id, lease))["status"] == "resolved"
    async with Watcher(ticket_id) as watcher:
        assert await watcher.steps(wait=False) == []


def test_messages_carry_no_secrets_or_text(desk: Desk) -> None:
    """A run command names the ticket; what was asked stays in Postgres."""
    queue_ticket(desk, text="my password is hunter2")
    assert "hunter2" not in json.dumps(client().xrange(key(RUNS_STREAM)))
