"""Record of every enterprise action, so a re-run never repeats one that worked.

One row per idempotency key (ticket id + action). The same key goes to the enterprise
API, which returns its first answer when it sees a key again. Together they cover both
gaps: a ticket processed twice, and a reply that was lost on the way back.
"""

from __future__ import annotations

import hashlib
from typing import Any

import structlog

from core.db.models import ActionExecutionModel
from core.db.session import new_session
from core.redaction import redact

log = structlog.get_logger(__name__)


def action_key(ticket_id: str, intent: str, resource: str = "") -> str:
    """Idempotency key of one action: "<ticket id>:<intent>", plus a hash of the resource if any."""
    key = f"{ticket_id}:{intent}"
    return f"{key}:{hashlib.sha256(resource.lower().encode()).hexdigest()[:16]}" if resource else key


def begin(key: str, ticket_id: str, endpoint: str) -> dict[str, Any] | None:
    """Record that an action is about to run.

    Returns the stored response when it already succeeded (the caller must not send it
    again), otherwise None. Raises if it can't be recorded: an unrecorded action could
    be repeated later, so it must not run.
    """
    with new_session() as db:
        row = db.query(ActionExecutionModel).filter_by(idempotency_key=key).one_or_none()
        if row is None:
            db.add(ActionExecutionModel(idempotency_key=key, ticket_id=ticket_id, endpoint=endpoint))
        elif row.status == "succeeded":
            return dict(row.response or {"success": True})
        else:
            row.status = "started"
        db.commit()
    return None


def finish(key: str, response: dict[str, Any] | None) -> None:
    """Store an action's outcome: its response without secrets, or None when it failed.

    Never raises: the action itself is over. If a success can't be stored, a re-run
    still sends the same key, and the enterprise API replays its answer.
    """
    try:
        with new_session() as db:
            row = db.query(ActionExecutionModel).filter_by(idempotency_key=key).one()
            row.status = "succeeded" if response is not None else "failed"
            row.response = redact(response) if response is not None else None
            db.commit()
    except Exception as exc:
        log.exception("executions.finish_failed", key=key, error=str(exc))
