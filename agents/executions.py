"""Record of every enterprise action, so a re-run never repeats one that worked.

One row per idempotency key (ticket id + action). The same key goes to the enterprise
API, which returns its first answer when it sees a key again. Together they cover both
gaps: a ticket processed twice, and a reply that was lost on the way back.
"""

from __future__ import annotations

import hashlib
from typing import Any

import structlog
from sqlalchemy.orm import Session

import audit
from core.db.models import ActionExecutionModel
from core.db.session import new_session
from core.redaction import redact

log = structlog.get_logger(__name__)

ACTOR = audit.Actor("agent", "agent:v1")


class OutcomeNotRecordedError(RuntimeError):
    """The action worked, but neither its result nor its audit event could be stored."""


def action_key(ticket_id: str, intent: str, resource: str = "") -> str:
    """Idempotency key of one action: "<ticket id>:<intent>", plus a hash of the resource if any."""
    key = f"{ticket_id}:{intent}"
    return f"{key}:{hashlib.sha256(resource.lower().encode()).hexdigest()[:16]}" if resource else key


def begin(key: str, ticket_id: str, endpoint: str, org_id: str | None) -> dict[str, Any] | None:
    """Record that an action is about to run, with its audit event.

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
        _audit(db, "tool.call.started", key, ticket_id, endpoint, org_id)
        db.commit()
    return None


def _audit(db: Session, action: str, key: str, ticket_id: str, endpoint: str, org_id: str | None) -> None:
    """Add a tool-call event in the open transaction. The payload and the answer are never copied into it."""
    audit.append(db, org_id=org_id, actor=ACTOR, action=action, object_type="tool_call", object_id=endpoint,
                 ticket_id=ticket_id, data={"idempotency_key": key})


def refuse(call_endpoint: str, ticket_id: str, org_id: str | None, reason: str) -> None:
    """Record a refused call in its own transaction. Never raises: the caller refuses either way."""
    try:
        with new_session() as db:
            audit.append(db, org_id=org_id, actor=ACTOR, action="executor.refused", object_type="tool_call",
                         object_id=call_endpoint, ticket_id=ticket_id, reason=reason)
            db.commit()
    except Exception:
        log.exception("executions.refusal_not_recorded", ticket_id=ticket_id, endpoint=call_endpoint)


def finish(key: str, response: dict[str, Any] | None, org_id: str | None) -> None:
    """Store an action's outcome and its audit event: the response without secrets, or None when it failed.

    Raises:
        OutcomeNotRecordedError: A success couldn't be stored. The caller must not report it as done; a
            re-run still sends the same key, and the enterprise API replays its answer.
    """
    try:
        with new_session() as db:
            row = db.query(ActionExecutionModel).filter_by(idempotency_key=key).one()
            row.status = "succeeded" if response is not None else "failed"
            row.response = redact(response) if response is not None else None
            _audit(db, f"tool.call.{row.status}", key, row.ticket_id, row.endpoint, org_id)
            db.commit()
    except Exception as exc:
        log.exception("executions.finish_failed", key=key, error=str(exc))
        if response is not None:
            raise OutcomeNotRecordedError(key) from exc
