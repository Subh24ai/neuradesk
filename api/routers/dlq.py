"""``/v2/dlq``: an org's admins see work that was given up on, and can retry it [P2] (API.md §4)."""

from __future__ import annotations

import json
import re
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, status
from redis.exceptions import RedisError
from sqlalchemy.orm import Session

from api.auditing import record
from api.auth import get_current_user
from core.db.models import ProcessedMessageModel, TicketModel, UserModel
from core.db.session import get_db
from core.redis_client import client, key
from events import outbox
from events.schemas import DLQ_STREAM, RUNS_STREAM, DeadLetter, RunCommand
from events.streams import PROCESSED_BY

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/v2/dlq", tags=["queue"])

_ENTRY_ID = re.compile(r"\d{1,20}-\d{1,20}")
_SCAN: int = 1000


def _admin(user: UserModel = Depends(get_current_user)) -> UserModel:
    """Return the caller if they administer an org; 403 otherwise."""
    if user.role != "admin" or not user.org_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail={"error": "Admin access required", "code": "FORBIDDEN"},
        )
    return user


def _unavailable(exc: RedisError) -> HTTPException:
    """The dead letters are in Redis, so without it they can't be shown."""
    log.warning("dlq.unavailable", error_class="transient", exc_type=type(exc).__name__)
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail={"error": "The queue is unavailable. Try again shortly.", "code": "QUEUE_UNAVAILABLE"},
    )


def _refuse(code: int, error: str, name: str) -> HTTPException:
    """An error in the API's usual shape."""
    return HTTPException(status_code=code, detail={"error": error, "code": name})


@router.get("", summary="Work that was given up on (admin only)")
def list_dead_letters(
    limit: int = Query(50, ge=1, le=100), user: UserModel = Depends(_admin),
) -> dict[str, list[dict[str, Any]]]:
    """Return the caller's org's dead letters, newest first. The original payload isn't shown."""
    try:
        entries: Any = client().xrevrange(key(DLQ_STREAM), count=_SCAN)
    except RedisError as exc:
        raise _unavailable(exc) from exc
    items = []
    for entry_id, fields in entries:
        letter = DeadLetter.parse(json.loads(fields["payload"]))
        if letter.org_id == user.org_id:
            items.append({"id": entry_id, **letter.model_dump(
                mode="json", include={"ticket_id", "original_stream", "error_code", "error", "deliveries", "failed_at"})})
    return {"items": items[:limit]}


@router.post("/{entry_id}/retry", status_code=status.HTTP_202_ACCEPTED, summary="Queue it again (admin only)")
def retry_dead_letter(
    entry_id: str, user: UserModel = Depends(_admin), db: Session = Depends(get_db),
) -> dict[str, str]:
    """Queue a dead letter's ticket again.

    The ticket and the message keep their idempotency keys: an action that already went through isn't
    sent again, and a message whose work was saved is dropped. Only a ticket that is still 'failed'
    can be retried, so two clicks queue it once.
    """
    not_found = _refuse(status.HTTP_404_NOT_FOUND, "Not found", "NOT_FOUND")
    if not _ENTRY_ID.fullmatch(entry_id):
        raise not_found
    try:
        entries: Any = client().xrange(key(DLQ_STREAM), min=entry_id, max=entry_id)
    except RedisError as exc:
        raise _unavailable(exc) from exc
    letter = DeadLetter.parse(json.loads(entries[0][1]["payload"])) if entries else None
    if letter is None or letter.org_id != user.org_id or letter.ticket_id is None:
        raise not_found

    ticket = db.get(TicketModel, letter.ticket_id, with_for_update=True)
    if ticket is None or ticket.org_id != user.org_id:
        raise not_found
    if ticket.status != "failed" or db.get(ProcessedMessageModel, (PROCESSED_BY, letter.key)) is not None:
        raise _refuse(status.HTTP_409_CONFLICT, "This ticket has been dealt with since", "ALREADY_HANDLED")
    ticket.status, ticket.escalation_reason = "pending", None
    outbox.add(db, RUNS_STREAM, RunCommand(command="start", ticket_id=ticket.id, org_id=ticket.org_id,
                                           reason="dlq_retry", idempotency_key=letter.key))
    record(db, user, "queue.message_retried", object_type="ticket", object_id=ticket.id, ticket_id=ticket.id,
           data={"before": "failed", "after": "pending", "message_key": letter.key, "error_code": letter.error_code})
    db.commit()
    outbox.publish_soon(db)
    try:
        client().xdel(key(DLQ_STREAM), entry_id)
    except RedisError as exc:
        # It stays listed, but a second retry is refused because the ticket isn't 'failed' any more.
        log.warning("dlq.not_removed", entry_id=entry_id, error_class="transient", exc_type=type(exc).__name__)
    return {"ticket_id": ticket.id, "status": "pending"}
