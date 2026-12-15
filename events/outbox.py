"""The transactional outbox [P2].

``add`` stores a message in the transaction that makes the change, so neither exists without the
other. ``publish`` copies stored messages to Redis afterwards: at once by whoever committed, and by
the worker's relay for anything left over. A message may be published twice (a crash between the
two steps); consumers drop the second one by its key.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime

import structlog
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.orm import Session

from core import trace
from core.db.models import OutboxModel
from core.redis_client import client, key
from events.schemas import DeadLetter, IntakeEvent, RunCommand

log = structlog.get_logger(__name__)

# After a failed publish, requests leave the work to the relay for this long instead of each waiting for a timeout.
_QUIET_SECONDS: float = 5.0
_quiet_until: float = 0.0


def add(session: Session, stream: str, message: IntakeEvent | RunCommand | DeadLetter) -> None:
    """Store a message for ``stream`` in the open transaction."""
    message.traceparent = message.traceparent or trace.traceparent()
    session.add(OutboxModel(stream=stream, payload=message.to_json(), traceparent=message.traceparent))


def _locked(session: Session, limit: int) -> list[OutboxModel]:
    """Return the oldest unpublished rows that no other relay holds, and lock them."""
    return list(session.scalars(
        select(OutboxModel).where(OutboxModel.published_at.is_(None))
        .order_by(OutboxModel.id).limit(limit).with_for_update(skip_locked=True)
    ))


def publish(session: Session, limit: int = 100) -> int:
    """Publish stored messages in order and return how many. Raises ``RedisError`` if Redis is unavailable."""
    rows = _locked(session, limit)
    try:
        if rows:
            pipe = client().pipeline(transaction=True)
            for row in rows:
                pipe.xadd(key(row.stream), {
                    "key": str(row.payload.get("idempotency_key") or row.id),
                    "payload": json.dumps(row.payload),
                    "traceparent": row.traceparent or "",
                })
            pipe.execute()
        now = datetime.now(UTC)
        for row in rows:
            row.published_at = now
        session.commit()
    except Exception:
        session.rollback()
        raise
    return len(rows)


def publish_soon(session: Session) -> None:
    """Publish right after a commit, if Redis is there. Never raises: the relay sends what is left."""
    global _quiet_until
    if time.monotonic() < _quiet_until:
        return
    try:
        publish(session)
    except RedisError as exc:
        _quiet_until = time.monotonic() + _QUIET_SECONDS
        log.warning("outbox.publish_delayed", error_class="transient", exc_type=type(exc).__name__)
    except Exception:
        session.rollback()
        log.exception("outbox.publish_failed", error_class="unknown")
