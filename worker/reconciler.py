"""Background upkeep: publishing what requests couldn't, and clearing up after dead runs [P2]."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import structlog
from redis.exceptions import RedisError
from sqlalchemy import or_

import audit
from core.config import get_settings
from core.db.models import TicketModel
from core.db.session import new_session
from events import outbox
from worker.runs import FAILED_MESSAGE, set_status

log = structlog.get_logger(__name__)

_RELAY_SECONDS: float = 2.0

RECONCILER = audit.Actor("system", "system:reconciler")

# Statuses a ticket only holds while a runner is working on it. A ticket left in
# one of these after its run should have finished belongs to a dead run.
_IN_FLIGHT_STATUSES: tuple[str, ...] = ("processing", "triaging", "retrieving", "acting")


def _relay() -> int:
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
            if sent := await asyncio.to_thread(_relay):
                log.info("outbox.relayed", count=sent)
        except RedisError as exc:
            log.warning("outbox.relay_waiting", error_class="transient", exc_type=type(exc).__name__)
        except Exception:
            log.exception("outbox.relay_error", error_class="unknown")
        await asyncio.sleep(_RELAY_SECONDS)


def fail_stale_tickets() -> None:
    """Mark tickets whose run died as failed, without touching queued tickets.

    In flight → failed once the run has exceeded the graph timeout, measured from the claim
    (``updated_at``), not from creation, so a destructive action confirmed hours later is never
    failed for its age alone. 'pending' → left for the queue; only one waiting longer than
    ``pending_ticket_max_age_seconds`` is failed.
    """
    cfg = get_settings()
    now = datetime.now(UTC)
    run_cutoff = now - timedelta(seconds=cfg.graph_execution_timeout)
    queue_cutoff = now - timedelta(seconds=cfg.pending_ticket_max_age_seconds)
    with new_session() as db:
        stale = (
            db.query(TicketModel)
            .filter(
                or_(
                    (TicketModel.status.in_(_IN_FLIGHT_STATUSES)) & (TicketModel.updated_at < run_cutoff),
                    (TicketModel.status == "pending") & (TicketModel.updated_at < queue_cutoff),
                )
            )
            .with_for_update(skip_locked=True)
            .all()
        )
        for ticket in stale:
            ticket.escalation_reason = FAILED_MESSAGE
            set_status(db, ticket, "failed", RECONCILER, why="no_result_in_time")
            log.warning("stale_ticket_recovery.recovered", ticket_id=ticket.id)
        db.commit()


async def recover_stale_tickets() -> None:
    """Run ``fail_stale_tickets`` regularly."""
    while True:
        await asyncio.sleep(get_settings().stale_ticket_poll_seconds)
        try:
            await asyncio.to_thread(fail_stale_tickets)
        except Exception:
            log.exception("stale_ticket_recovery.error", error_class="unknown")
