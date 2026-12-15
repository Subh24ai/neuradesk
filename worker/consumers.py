"""Taking tickets from the queue and running them [P2]."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Literal

import structlog
from redis.exceptions import RedisError
from sqlalchemy.pool import Pool, QueuePool

from core import trace
from core.config import get_settings
from core.db.models import TicketModel
from core.db.session import engine, new_session
from events import outbox, streams
from events.schemas import (
    DLQ_STREAM,
    INTAKE_STREAM,
    RUNS_STREAM,
    DeadLetter,
    IntakeEvent,
    RunCommand,
)
from events.streams import Delivery
from worker import health, runs

log = structlog.get_logger(__name__)

# How often to look for messages, and how long to wait after Redis failed.
_POLL_SECONDS: float = 0.2
_OUTAGE_SECONDS: float = 2.0

# A message not renewed for this long belongs to a dead worker. Longer than the lease, so the ticket is free by then.
RECLAIM_IDLE_SECONDS: float = 60.0
_RECLAIM_EVERY_SECONDS: float = 10.0
MAX_DELIVERIES: int = 5

# Answered questions go before new tickets: a person is waiting for exactly that.
_SOURCES: tuple[tuple[str, str], ...] = ((RUNS_STREAM, "runs"), (INTAKE_STREAM, "supervisor"))

CONSUMER: str = f"worker-{uuid.uuid4().hex[:12]}"


def slots(pool: Pool) -> int:
    """How many tickets this process runs at once: the setting, kept below the DB pool size."""
    size = pool.size() if isinstance(pool, QueuePool) else 2
    return max(1, min(get_settings().worker_concurrency, size - 1))


def _next(count: int) -> list[Delivery]:
    """Return up to ``count`` new messages."""
    found: list[Delivery] = []
    for stream, group in _SOURCES:
        if len(found) < count:
            found += streams.read(stream, group, CONSUMER, count - len(found))
    return found


def _abandoned(count: int) -> list[Delivery]:
    """Return up to ``count`` messages whose worker stopped renewing them."""
    found: list[Delivery] = []
    for stream, group in _SOURCES:
        if len(found) < count:
            found += streams.reclaim(stream, group, CONSUMER, count - len(found), RECLAIM_IDLE_SECONDS)
    return found


def ticket_of(delivery: Delivery) -> str:
    """Return the ticket a message is about. Raises ``ValueError`` if the message is malformed."""
    payload = json.loads(delivery.fields["payload"])
    schema = IntakeEvent if delivery.stream == INTAKE_STREAM else RunCommand
    parsed: IntakeEvent | RunCommand = schema.parse(payload)
    return parsed.ticket_id


async def handle(delivery: Delivery) -> None:
    """Run the ticket behind one message, then acknowledge it.

    The message is acknowledged only after the result is saved. If anything fails before that, it
    stays in the queue and is delivered again, at most ``MAX_DELIVERIES`` times.
    """
    try:
        try:
            ticket_id = ticket_of(delivery)
            message_key = delivery.fields["key"]
        except (KeyError, ValueError) as exc:
            log.error("queue.malformed_message", stream=delivery.stream, entry_id=delivery.entry_id,
                      error_class="permanent", exc_type=type(exc).__name__)
            await asyncio.to_thread(dead_letter, delivery, None, "malformed_message")
            return
        with trace.use(delivery.fields.get("traceparent"), ticket_id=ticket_id):
            if await asyncio.to_thread(runs.already_done, message_key):
                log.info("queue.duplicate_message", key=message_key)
            elif delivery.deliveries > MAX_DELIVERIES:
                await asyncio.to_thread(dead_letter, delivery, ticket_id, "too_many_deliveries")
                return
            elif (lease := await asyncio.to_thread(runs.claim, ticket_id)) is None:
                log.info("queue.nothing_to_run", key=message_key)
            else:
                await _run(delivery, lease, message_key)
            await asyncio.to_thread(streams.ack, delivery)
    except Exception:
        log.exception("queue.message_failed", stream=delivery.stream, entry_id=delivery.entry_id, error_class="unknown")


async def _run(delivery: Delivery, lease: runs.Lease, message_key: str) -> None:
    """Run a claimed ticket while renewing its lease; stop if another worker has taken it."""
    run = asyncio.create_task(runs.process(lease.ticket_id, lease, message_key))
    keeper = asyncio.create_task(_keep(delivery, lease))
    try:
        await asyncio.wait({run, keeper}, return_when=asyncio.FIRST_COMPLETED)
        if not run.done():
            log.warning("ticket.lease_lost", ticket_id=lease.ticket_id)
            return
        run.result()
    finally:
        for task in (run, keeper):
            task.cancel()
        await asyncio.gather(run, keeper, return_exceptions=True)


async def _keep(delivery: Delivery, lease: runs.Lease) -> None:
    """Renew the lease and the message until the lease is lost; a failed try is repeated next time."""
    while True:
        await asyncio.sleep(runs.RENEW_SECONDS)
        try:
            if not await asyncio.to_thread(lease.renew):
                return
            await asyncio.to_thread(streams.renew, delivery, CONSUMER)
        except Exception as exc:
            log.warning("ticket.renew_failed", ticket_id=lease.ticket_id, error_class="transient",
                        exc_type=type(exc).__name__)


def dead_letter(delivery: Delivery, ticket_id: str | None, code: Literal["too_many_deliveries", "malformed_message"]) -> None:
    """Give up on a message: the ticket goes to a person and the message to the dead-letter stream.

    Both are one transaction, through the outbox. The ticket keeps its stored action and go-ahead, so
    a retry does exactly the same thing.
    """
    reasons = {"too_many_deliveries": "Every worker that took this message stopped before finishing it.",
               "malformed_message": "The message doesn't follow its schema."}
    with new_session() as db:
        ticket = db.get(TicketModel, ticket_id, with_for_update=True) if ticket_id else None
        if ticket is not None and runs.is_running(ticket):
            log.info("queue.still_running", ticket_id=ticket_id)  # another worker has it after all
        else:
            if ticket is not None and ticket.status in ("pending", "processing"):
                ticket.escalation_reason = runs.FAILED_MESSAGE
                runs.set_status(db, ticket, "failed", runs.WORKER, why="too_many_deliveries")
            outbox.add(db, DLQ_STREAM, DeadLetter(
                original_stream=delivery.stream, original_id=delivery.entry_id, key=delivery.fields.get("key", ""),
                payload=json.loads(delivery.fields["payload"]) if ticket_id else {},
                org_id=ticket.org_id if ticket else None, ticket_id=ticket_id, error_code=code, error=reasons[code],
                deliveries=delivery.deliveries, traceparent=delivery.fields.get("traceparent") or None,
            ))
            log.error("queue.dead_lettered", ticket_id=ticket_id, error_code=code, error_class="permanent")
        db.commit()
        outbox.publish_soon(db)
    streams.ack(delivery)


async def consume_tickets() -> None:
    """Run queued tickets, at most ``slots`` at a time, so a burst waits in the queue."""
    limit = slots(engine.pool)
    log.info("consumer.started", slots=limit, consumer=CONSUMER)
    running: set[asyncio.Task[None]] = set()
    quiet_until = next_reclaim = 0.0
    try:
        while True:
            health.tick()
            free = limit - len(running)
            if free and time.monotonic() >= quiet_until:
                try:
                    found = []
                    if time.monotonic() >= next_reclaim:
                        found = await asyncio.to_thread(_abandoned, free)
                        next_reclaim = time.monotonic() + _RECLAIM_EVERY_SECONDS
                    for delivery in found or await asyncio.to_thread(_next, free):
                        running.add(asyncio.create_task(handle(delivery)))
                except RedisError as exc:
                    quiet_until = time.monotonic() + _OUTAGE_SECONDS
                    log.warning("queue.unavailable", error_class="transient", exc_type=type(exc).__name__)
                except Exception:
                    quiet_until = time.monotonic() + _OUTAGE_SECONDS
                    log.exception("queue.loop_error", error_class="unknown")
            if running:
                _, running = await asyncio.wait(
                    running, timeout=_POLL_SECONDS, return_when=asyncio.FIRST_COMPLETED
                )
            else:
                await asyncio.sleep(_POLL_SECONDS)
    finally:
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)
