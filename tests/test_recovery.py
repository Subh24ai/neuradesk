"""A worker that dies mid-ticket loses nothing, and the ticket is finished once [P2, S10]."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import structlog
from sqlalchemy import text

import audit
from core.db.models import AuditEventModel, OutboxModel, ProcessedMessageModel, TicketModel
from core.redis_client import client, key
from events.schemas import DLQ_STREAM, RUNS_STREAM, DeadLetter
from tests.desk import Desk
from tests.test_queue import agents, drain, pending_in_group, queue_ticket  # noqa: F401 — fixture
from worker import consumers, reconciler, runs

_ROOT = Path(__file__).resolve().parent.parent


def _age(desk: Desk, ticket_id: str, seconds: float) -> None:
    """Pretend the ticket's last change was longer ago."""
    with desk.session() as db:
        db.query(TicketModel).filter_by(id=ticket_id).update(
            {"updated_at": datetime.now(UTC) - timedelta(seconds=seconds)}, synchronize_session=False)
        db.commit()


async def _redeliver(monkeypatch: pytest.MonkeyPatch) -> int:
    """Take over every unfinished message as if a minute had passed; returns how many."""
    monkeypatch.setattr(consumers, "RECLAIM_IDLE_SECONDS", 0.0)
    found = consumers._abandoned(10)
    for delivery in found:
        await consumers.handle(delivery)
    return len(found)


def _dead() -> list[tuple[str, DeadLetter]]:
    return [(i, DeadLetter.parse(json.loads(f["payload"]))) for i, f in client().xrange(key(DLQ_STREAM))]


# ── Redelivery ────────────────────────────────────────────────────────────────


async def test_redelivery_after_worker_crash(
    desk: Desk, agents: MagicMock, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """The worker takes a ticket, calls the enterprise API and dies before saving: the next one finishes it."""
    ticket_id = queue_ticket(desk)
    assert len(consumers._next(1)) == 1
    dead = runs.claim(ticket_id)
    assert dead is not None
    with patch("worker.runs._save", side_effect=SystemError("killed")), pytest.raises(SystemError):
        await runs.process(ticket_id, dead, "1")
    agents.assert_awaited_once()

    _age(desk, ticket_id, 61)
    assert await _redeliver(monkeypatch) == 1
    assert desk.ticket(ticket_id).status == "resolved" and pending_in_group() == 0
    agents.assert_awaited_once()  # the stored success was used; nothing was sent twice


async def test_a_live_run_is_not_taken_over(desk: Desk, agents: MagicMock) -> None:  # noqa: F811
    """While the lease is fresh nobody else gets the ticket."""
    ticket_id = queue_ticket(desk)
    lease = runs.claim(ticket_id)
    assert lease is not None and runs.claim(ticket_id) is None
    _age(desk, ticket_id, runs.LEASE_SECONDS + 1)
    assert runs.claim(ticket_id) is not None
    assert lease.renew() is False


async def test_a_long_run_renews_its_lease_and_message(
    desk: Desk, agents: MagicMock, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """A run longer than the lease isn't mistaken for a dead one."""
    monkeypatch.setattr(runs, "RENEW_SECONDS", 0.05)
    monkeypatch.setattr(consumers, "RECLAIM_IDLE_SECONDS", 0.3)
    ticket_id = queue_ticket(desk)
    stamps: list[datetime] = []

    async def slow(*_: Any, **__: Any) -> dict[str, Any]:
        for _ in range(5):
            stamps.append(desk.ticket(ticket_id).updated_at)
            await asyncio.sleep(0.15)
            assert consumers._abandoned(1) == []
        return {"success": True}

    with patch("agents.action_node._post_enterprise", new=slow):
        await drain()
    assert len(set(stamps)) > 2
    assert desk.ticket(ticket_id).status == "resolved"


async def test_a_run_stops_when_its_ticket_is_taken(
    desk: Desk, agents: MagicMock, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """An admin resolves the ticket during the run: the run ends and changes nothing."""
    monkeypatch.setattr(runs, "RENEW_SECONDS", 0.05)
    ticket_id = queue_ticket(desk)

    async def slow(*_: Any, **__: Any) -> dict[str, Any]:
        with desk.session() as db:
            db.get(TicketModel, ticket_id).status = "resolved"
            db.commit()
        await asyncio.sleep(30)
        return {"success": True}

    with patch("agents.action_node._post_enterprise", new=slow):
        await asyncio.wait_for(drain(), timeout=10)
    assert desk.ticket(ticket_id).category is None  # nothing from the run was saved


# ── Dead letters ──────────────────────────────────────────────────────────────


async def _kill_until_dead(desk: Desk, monkeypatch: pytest.MonkeyPatch, ticket_id: str) -> None:
    """Every worker that takes the ticket dies."""
    with patch("worker.runs.process", side_effect=RuntimeError("out of memory")) as process:
        await drain()
        for _ in range(consumers.MAX_DELIVERIES - 1):
            _age(desk, ticket_id, 61)
            assert await _redeliver(monkeypatch) == 1
        assert process.call_count == consumers.MAX_DELIVERIES
        assert _dead() == [] and desk.ticket(ticket_id).status == "processing"
        _age(desk, ticket_id, 61)
        await _redeliver(monkeypatch)
        assert process.call_count == consumers.MAX_DELIVERIES


async def test_dlq_after_five_deliveries_marks_ticket_failed(
    desk: Desk, agents: MagicMock, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """After 5 tries a person gets the ticket, and the message waits in the dead-letter stream."""
    ticket_id = queue_ticket(desk)
    await _kill_until_dead(desk, monkeypatch, ticket_id)
    ticket = desk.ticket(ticket_id)
    assert ticket.status == "failed" and "support team" in ticket.escalation_reason
    ((_, letter),) = _dead()
    assert (letter.ticket_id, letter.org_id, letter.error_code) == (ticket_id, ticket.org_id, "too_many_deliveries")
    assert letter.payload["ticket_id"] == ticket_id and pending_in_group() == 0
    with desk.session() as db:
        last = db.query(AuditEventModel).order_by(AuditEventModel.id.desc()).first()
        assert last.data == {"before": "processing", "after": "failed", "why": "too_many_deliveries"}


async def test_a_malformed_message_is_not_retried(desk: Desk) -> None:
    """A message nobody can read goes to the dead letters at once."""
    for fields in ({"key": "9", "payload": "not json"}, {"key": "9", "payload": '{"schema": "other/1"}'}, {"x": "y"}):
        client().xadd(key(RUNS_STREAM), fields)
    await drain()
    assert [x.error_code for _, x in _dead()] == ["malformed_message"] * 3 and pending_in_group() == 0


async def test_a_dead_letter_without_its_audit_event_changes_nothing(
    desk: Desk, agents: MagicMock, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """Fail closed: the message stays in the queue until giving up can be recorded."""
    ticket_id = queue_ticket(desk)
    consumers._next(1)
    monkeypatch.setattr(consumers, "MAX_DELIVERIES", 0)
    with patch.object(audit, "append", side_effect=RuntimeError("audit down")):
        assert await _redeliver(monkeypatch) == 1
    assert desk.ticket(ticket_id).status == "pending" and _dead() == [] and pending_in_group() == 1


# ── Reconciler ────────────────────────────────────────────────────────────────


async def test_tickets_survive_redis_losing_everything(desk: Desk, agents: MagicMock) -> None:  # noqa: F811
    """Messages were published, then Redis came back empty: Postgres knows which tickets are waiting."""
    waiting, running = queue_ticket(desk, "t-waiting"), queue_ticket(desk, "t-running")
    assert runs.claim(running)
    client().delete(key(RUNS_STREAM))
    for ticket_id in (waiting, running):
        _age(desk, ticket_id, 700)
    with desk.session() as db:
        db.query(OutboxModel).update({"published_at": datetime.now(UTC) - timedelta(seconds=650)})
        db.commit()
    reconciler.reconcile_once()
    assert await drain() == 2
    assert {desk.ticket(t).status for t in (waiting, running)} == {"resolved"}


def test_a_ticket_queued_by_v1_gets_a_message(desk: Desk) -> None:
    """Tickets that were waiting before the upgrade have no message at all."""
    ticket_id = queue_ticket(desk)
    client().delete(key(RUNS_STREAM))
    with desk.session() as db:
        db.query(OutboxModel).delete()
        db.commit()
    _age(desk, ticket_id, 61)
    reconciler.reconcile_once()
    assert client().xlen(key(RUNS_STREAM)) == 1
    reconciler.reconcile_once()
    assert client().xlen(key(RUNS_STREAM)) == 1


def test_a_run_lost_again_and_again_goes_to_a_person(desk: Desk) -> None:
    """Attempts are counted across messages, so nothing is retried forever."""
    ticket_id = queue_ticket(desk)
    for _ in range(4):
        assert runs.claim(ticket_id)
        _age(desk, ticket_id, 200)
        reconciler.reconcile_once()
        assert desk.ticket(ticket_id).status == "pending"
    assert runs.claim(ticket_id)
    _age(desk, ticket_id, 200)
    reconciler.reconcile_once()
    assert desk.ticket(ticket_id).status == "failed"


def test_a_long_redis_outage_does_not_fail_tickets(desk: Desk, redis_switch: Callable[[bool], None]) -> None:
    """Waiting for Redis is not the same as waiting for a worker."""
    redis_switch(False)
    with pytest.raises(Exception, match="onnect"):
        queue_ticket(desk)
    _age(desk, "t-1", 5 * 3600)
    reconciler.reconcile_once()
    assert desk.ticket("t-1").status == "pending"
    redis_switch(True)
    assert reconciler.relay_once() == 1
    reconciler.reconcile_once()
    assert desk.ticket("t-1").status == "pending" and client().xlen(key(RUNS_STREAM)) == 1


def test_no_worker_for_an_hour_gives_the_ticket_to_a_person(desk: Desk) -> None:
    """Published long ago and never taken."""
    ticket_id = queue_ticket(desk)
    _age(desk, ticket_id, 2 * 3600)
    with desk.session() as db:
        db.query(OutboxModel).update({"published_at": datetime.now(UTC) - timedelta(seconds=3700)})
        db.commit()
    reconciler.reconcile_once()
    assert desk.ticket(ticket_id).status == "failed"


def test_the_hourly_check_names_a_broken_chain(desk: Desk) -> None:
    """Tampering shows up in the log with the chain and the event's number."""
    queue_ticket(desk)
    runs.claim("t-1")
    with structlog.testing.capture_logs() as logs:
        reconciler.check_chains()
    assert not [e for e in logs if e["event"] == "audit.chain_broken"]
    with desk.session() as db:
        db.execute(text("ALTER TABLE audit_events DISABLE TRIGGER ALL"))
        db.execute(text("UPDATE audit_events SET reason = 'edited' WHERE seq = 2 AND org_id IS NOT NULL"))
        db.commit()
    with structlog.testing.capture_logs() as logs:
        reconciler.check_chains()
    (broken,) = [e for e in logs if e["event"] == "audit.chain_broken"]
    assert broken["first_broken_seq"] == 2 and broken["log_level"] == "error"


def test_old_queue_rows_are_deleted(desk: Desk) -> None:
    """A week after they were used; unpublished messages are never deleted."""
    queue_ticket(desk)
    with desk.session() as db:
        db.query(OutboxModel).update({"published_at": datetime.now(UTC) - timedelta(days=8)})
        db.add(ProcessedMessageModel(consumer="worker", message_id="1", processed_at=datetime.now(UTC) - timedelta(days=8)))
        db.add(OutboxModel(stream=RUNS_STREAM, payload={"ticket_id": "t-1"}))
        db.commit()
    reconciler.delete_old_rows()
    with desk.session() as db:
        assert db.query(OutboxModel).one().published_at is None
        assert db.query(ProcessedMessageModel).count() == 0


# ── A real process, really killed ─────────────────────────────────────────────


def test_kill_the_worker_process_mid_ticket(make_database: Callable[..., str], redis_prefix: str, tmp_path: Path) -> None:
    """SIGKILL during the enterprise call; a second worker process finishes the ticket, once."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from core.db.models import OrganizationModel, UserModel

    url, log = make_database(), tmp_path / "calls"
    session = sessionmaker(bind=create_engine(url))
    with session() as db:
        db.add(OrganizationModel(id="o", name="Corp", slug="corp", invite_code="i"))
        db.flush()
        db.add(UserModel(id="u", email="ada@corp.com", hashed_password="x", is_verified=True, org_id="o"))
        db.commit()
    with patch("core.db.session.SessionLocal", session):
        queue_ticket(_Session(session))  # type: ignore[arg-type]

    # The real worker; only the models and the HTTP call are replaced, and waiting times are shortened.
    program = f"""
import asyncio, os, sys
from unittest.mock import MagicMock
import agents.action_node, agents.intake_node, agents.knowledge_node
from worker import consumers, runs
import worker.app
worker.app.get_checkpointer = lambda: None
runs.RENEW_SECONDS, runs.LEASE_SECONDS, consumers.RECLAIM_IDLE_SECONDS, consumers._RECLAIM_EVERY_SECONDS = 0.3, 1.0, 1.5, 0.3
agents.intake_node.classify = lambda text: ("password_reset", 0.95)
retriever = MagicMock(); retriever.search.return_value = []
agents.knowledge_node.get_retriever = lambda: retriever
async def post(endpoint, payload, base_url, key):
    open({str(log)!r}, "a").write(key + "\\n")
    await asyncio.sleep(float(os.environ["CALL_SECONDS"]))
    return {{"success": True}}
agents.action_node._post_enterprise = post
import worker.__main__
asyncio.run(worker.__main__._main())
"""
    env = {**os.environ, "DATABASE_URL": url, "REDIS_KEY_PREFIX": redis_prefix, "WORKER_PORT": "0"}

    def start(call_seconds: str) -> subprocess.Popen[bytes]:
        return subprocess.Popen([sys.executable, "-c", program], cwd=_ROOT, env={**env, "CALL_SECONDS": call_seconds},
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def wait_for(condition: Callable[[], bool]) -> None:
        deadline = time.monotonic() + 60
        while not condition():
            assert time.monotonic() < deadline, "timed out"
            time.sleep(0.1)

    def status() -> str:
        with session() as db:
            return str(db.get(TicketModel, "t-1").status)

    first = start("60")
    wait_for(log.exists)
    first.send_signal(signal.SIGKILL)
    first.wait()
    assert status() == "processing"

    second = start("0")
    try:
        wait_for(lambda: status() == "resolved")
    finally:
        second.send_signal(signal.SIGTERM)
        assert second.wait(timeout=20) == 0
    # The dead worker's call had no answer, so it was sent again with the same key.
    assert log.read_text().split() == ["t-1:password_reset"] * 2
    with session() as db:
        finished = [e for e in db.query(AuditEventModel).filter_by(action="ticket.status_changed")
                    if e.data["after"] == "resolved"]
        assert len(finished) == 1 and db.query(ProcessedMessageModel).count() == 1
        assert all(r.ok for r in audit.verify_all(db))
    session.kw["bind"].dispose()


class _Session:
    """The part of ``Desk`` that ``queue_ticket`` needs."""

    def __init__(self, session: Any) -> None:
        self.session = session


def test_settings_keep_leases_shorter_than_redelivery() -> None:
    """When a message is handed on, the dead worker's lease must have run out already."""
    assert runs.RENEW_SECONDS * 2 < runs.LEASE_SECONDS < 60.0 == consumers.RECLAIM_IDLE_SECONDS
    assert reconciler._LOST_RUN_SECONDS > consumers.RECLAIM_IDLE_SECONDS + consumers._RECLAIM_EVERY_SECONDS
