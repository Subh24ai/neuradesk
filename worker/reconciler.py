"""Background upkeep: the relay, tickets that fell out of the queue, the audit chains, old rows [P2, S10]."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import structlog
from redis.exceptions import RedisError
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

import audit
from core.config import get_settings
from core.db.models import OutboxModel, ProcessedMessageModel, TicketModel
from core.db.session import new_session
from events import outbox
from events.schemas import DLQ_STREAM, RUNS_STREAM, RunCommand
from worker.runs import FAILED_MESSAGE, set_status

log = structlog.get_logger(__name__)

RECONCILER = audit.Actor("system", "system:reconciler")

_RELAY_SECONDS: float = 2.0
_RECONCILE_SECONDS: float = 30.0
_HOUR_SECONDS: float = 3600.0

# The queue redelivers a dead worker's message after 60 s. Only if that didn't help does the reconciler step in.
_LOST_RUN_SECONDS: float = 120.0
# A published message should have been taken by now; if not, Redis may have lost it. A second one does no harm.
_LOST_MESSAGE_SECONDS: float = 600.0
_MAX_ATTEMPTS: int = 5
_BATCH: int = 100
_KEEP_ROWS: timedelta = timedelta(days=7)

# Statuses that v1 stored in the middle of a run. Nothing works on such a ticket any more.
_V1_RUNNING: tuple[str, ...] = ("triaging", "retrieving", "acting")


def relay_once() -> int:
    """Publish stored messages until none are left. Raises ``RedisError`` if Redis is unavailable."""
    total = 0
    with new_session() as db:
        while sent := outbox.publish(db):
            total += sent
    return total


async def relay_outbox() -> None:
    """Every 2 seconds, publish messages that weren't published right after their commit."""
    while True:
        try:
            if sent := await asyncio.to_thread(relay_once):
                log.info("outbox.relayed", count=sent)
        except RedisError as exc:
            log.warning("outbox.relay_waiting", error_class="transient", exc_type=type(exc).__name__)
        except Exception:
            log.exception("outbox.relay_error", error_class="unknown")
        await asyncio.sleep(_RELAY_SECONDS)


def _fail(db: Session, ticket: TicketModel, why: str) -> None:
    """Give a ticket to a person."""
    ticket.escalation_reason = FAILED_MESSAGE
    set_status(db, ticket, "failed", RECONCILER, why=why)
    log.warning("reconciler.ticket_failed", ticket_id=ticket.id, why=why)


def _queue_again(db: Session, ticket: TicketModel, attempt: int) -> None:
    """Send a new start command for a ticket."""
    outbox.add(db, RUNS_STREAM, RunCommand(command="start", ticket_id=ticket.id, org_id=ticket.org_id,
                                           reason="lease_expired", attempt=attempt))
    log.warning("reconciler.ticket_requeued", ticket_id=ticket.id, attempt=attempt)


def _messages(db: Session, ticket_id: str) -> list[OutboxModel]:
    """A ticket's queue messages, oldest first."""
    rows = select(OutboxModel).where(OutboxModel.payload["ticket_id"].astext == ticket_id,
                                     OutboxModel.stream != DLQ_STREAM).order_by(OutboxModel.id)
    return list(db.scalars(rows))


def reconcile_once() -> None:
    """Queue tickets again whose run or message was lost; fail those that can't be helped.

    Each ticket is its own transaction, so one that can't be handled doesn't hold up the others.
    """
    now = datetime.now(UTC)
    running_since, queued_since = now - timedelta(seconds=_LOST_RUN_SECONDS), now - timedelta(seconds=60)
    with new_session() as db:
        ids = db.scalars(
            select(TicketModel.id).where(or_(
                TicketModel.status.in_(("processing", *_V1_RUNNING)) & (TicketModel.updated_at < running_since),
                (TicketModel.status == "pending") & (TicketModel.updated_at < queued_since),
            )).order_by(TicketModel.updated_at).limit(_BATCH)
        ).all()
    for ticket_id in ids:
        try:
            with new_session() as db:
                ticket = db.get(TicketModel, ticket_id, with_for_update={"skip_locked": True})
                if ticket is not None:
                    _reconcile(db, ticket, now)
                db.commit()
        except Exception:
            log.exception("reconciler.ticket_error", ticket_id=ticket_id, error_class="unknown")
    if ids:
        with new_session() as db:
            outbox.publish_soon(db)


def _reconcile(db: Session, ticket: TicketModel, now: datetime) -> None:
    """Decide what to do with one ticket. Its row is locked, and may have changed since it was picked."""
    if ticket.status in _V1_RUNNING:
        _fail(db, ticket, "no_result_in_time")
    elif ticket.status == "processing" and ticket.updated_at < now - timedelta(seconds=_LOST_RUN_SECONDS):
        sent = _messages(db, ticket.id)
        attempt = int(sent[-1].payload.get("attempt", 1)) + 1 if sent else 2
        if attempt > _MAX_ATTEMPTS:
            _fail(db, ticket, "too_many_attempts")
        else:
            set_status(db, ticket, "pending", RECONCILER, why="lease_expired")
            _queue_again(db, ticket, attempt)
    elif ticket.status == "pending":
        sent = _messages(db, ticket.id)
        if any(m.published_at is None for m in sent):
            return  # Redis is down; the relay will send it
        published = [m.published_at for m in sent if m.published_at and m.published_at >= ticket.updated_at]
        max_age = timedelta(seconds=get_settings().pending_ticket_max_age_seconds)
        if published and min(published) < now - max_age:
            _fail(db, ticket, "no_worker_in_time")
        elif not published or max(published) < now - timedelta(seconds=_LOST_MESSAGE_SECONDS):
            _queue_again(db, ticket, 1)


def check_chains() -> None:
    """Recompute every audit chain. A broken one is an error for the alert to catch [O5]."""
    with new_session() as db:
        results = audit.verify_all(db)
    for broken in (r for r in results if not r.ok):
        log.error("audit.chain_broken", chain_id=broken.chain_id, first_broken_seq=broken.first_broken_seq)
    log.info("audit.chains_checked", audit_chain_verify_ok=all(r.ok for r in results), chains=len(results))


def delete_old_rows() -> None:
    """Delete published messages and processed-message marks after a week."""
    with new_session() as db:
        db.execute(delete(OutboxModel).where(OutboxModel.published_at < func.now() - _KEEP_ROWS))
        db.execute(delete(ProcessedMessageModel).where(ProcessedMessageModel.processed_at < func.now() - _KEEP_ROWS))
        db.commit()


async def _every(seconds: float, *jobs: Callable[[], None]) -> None:
    """Run the jobs now and then at this interval. One that fails doesn't stop the others."""
    while True:
        for job in jobs:
            try:
                await asyncio.to_thread(job)
            except Exception:
                log.exception("reconciler.job_error", job=job.__name__, error_class="unknown")
        await asyncio.sleep(seconds)


async def reconcile() -> None:
    """Run the 30-second and the hourly jobs."""
    await asyncio.gather(_every(_RECONCILE_SECONDS, reconcile_once), _every(_HOUR_SECONDS, check_chains, delete_old_rows))
