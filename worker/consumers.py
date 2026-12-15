"""Taking tickets from the queue and running them [P2]."""

from __future__ import annotations

import asyncio
import json
import time
import uuid

import structlog
from redis.exceptions import RedisError
from sqlalchemy.pool import Pool, QueuePool

from core import trace
from core.config import get_settings
from core.db.session import engine
from events import streams
from events.schemas import INTAKE_STREAM, RUNS_STREAM, IntakeEvent, RunCommand
from events.streams import Delivery
from worker import health, runs

log = structlog.get_logger(__name__)

# How often to look for messages, and how long to wait after Redis failed.
_POLL_SECONDS: float = 0.2
_OUTAGE_SECONDS: float = 2.0

# Answered questions go before new tickets: a person is waiting for exactly that.
_SOURCES: tuple[tuple[str, str], ...] = ((RUNS_STREAM, "runs"), (INTAKE_STREAM, "supervisor"))

CONSUMER: str = f"worker-{uuid.uuid4().hex[:12]}"


def slots(pool: Pool) -> int:
    """How many tickets this process runs at once: the setting, kept below the DB pool size."""
    size = pool.size() if isinstance(pool, QueuePool) else 2
    return max(1, min(get_settings().worker_concurrency, size - 1))


def _next(count: int) -> list[Delivery]:
    """Return up to ``count`` messages."""
    found: list[Delivery] = []
    for stream, group in _SOURCES:
        if len(found) < count:
            found += streams.read(stream, group, CONSUMER, count - len(found))
    return found


def ticket_of(delivery: Delivery) -> str:
    """Return the ticket a message is about. Raises ``ValueError`` if the message is malformed."""
    payload = json.loads(delivery.fields["payload"])
    parsed = (IntakeEvent if delivery.stream == INTAKE_STREAM else RunCommand).parse(payload)
    return parsed.ticket_id


async def handle(delivery: Delivery) -> None:
    """Run the ticket behind one message, then acknowledge it.

    The message is acknowledged only after the result is saved. If anything fails before that, it
    stays in the queue and is delivered again.
    """
    try:
        ticket_id = ticket_of(delivery)
        message = runs.MessageRef(delivery.group, delivery.fields["key"])
        with trace.use(delivery.fields.get("traceparent"), ticket_id=ticket_id):
            if await asyncio.to_thread(runs.already_done, message):
                log.info("queue.duplicate_message", key=message.key)
            elif (lease := await asyncio.to_thread(runs.claim, ticket_id)) is None:
                log.info("queue.nothing_to_run", key=message.key)
            else:
                await runs.process(ticket_id, lease, message)
            await asyncio.to_thread(streams.ack, delivery)
    except Exception:
        log.exception("queue.message_failed", stream=delivery.stream, entry_id=delivery.entry_id, error_class="unknown")


async def consume_tickets() -> None:
    """Run queued tickets, at most ``slots`` at a time, so a burst waits in the queue."""
    limit = slots(engine.pool)
    log.info("consumer.started", slots=limit, consumer=CONSUMER)
    running: set[asyncio.Task[None]] = set()
    quiet_until = 0.0
    try:
        while True:
            health.tick()
            free = limit - len(running)
            if free and time.monotonic() >= quiet_until:
                try:
                    for delivery in await asyncio.to_thread(_next, free):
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
