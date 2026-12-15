"""``/v2/audit``: an org's admins read, verify and export their own chain [S10] (API.md §7).

Every call is a sensitive read, so it is audited, and committed, before any data is returned.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import Select, select
from sqlalchemy.orm import Session

import audit
from api.auditing import record
from api.auth import get_current_user
from core.db.models import AuditEventModel, UserModel
from core.db.session import get_db

router = APIRouter(prefix="/v2/audit", tags=["audit"])

# The export and API shape (API.md §6.4): everything the hash covers, then the two hashes.
_COLUMNS: tuple[str, ...] = (*audit.HASHED_FIELDS, "prev_hash", "row_hash")


def _admin(user: UserModel = Depends(get_current_user)) -> UserModel:
    """Return the caller if they administer an org; 403 otherwise."""
    if user.role != "admin" or not user.org_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error": "Admin access required", "code": "FORBIDDEN"},
        )
    return user


def _record_read(db: Session, user: UserModel, what: str, **details: Any) -> None:
    """Save the event that says who read the log."""
    record(db, user, "data.read_sensitive", object_type="audit_log", object_id=user.org_id,
           data={"read": what, **details})
    db.commit()


def _utc(value: datetime | None) -> datetime | None:
    """Treat a time without an offset as UTC."""
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


def _filtered(
    user: UserModel = Depends(_admin),
    from_: datetime | None = Query(None, alias="from"),
    to: datetime | None = Query(None),
    actor_id: str | None = Query(None, max_length=100),
    action: str | None = Query(None, max_length=60),
    ticket_id: str | None = Query(None, max_length=36),
    object_type: str | None = Query(None, max_length=30),
) -> Select[tuple[AuditEventModel]]:
    """Build the query for the caller's chain with the filters every listing accepts."""
    events = AuditEventModel
    query = select(events).where(events.chain_id == audit.chain_for(user.org_id))
    if from_ is not None:
        query = query.where(events.occurred_at >= _utc(from_))
    if to is not None:
        query = query.where(events.occurred_at <= _utc(to))
    for column, value in ((events.actor_id, actor_id), (events.action, action),
                          (events.ticket_id, ticket_id), (events.object_type, object_type)):
        if value is not None:
            query = query.where(column == value)
    return query


def _shape(event: AuditEventModel) -> dict[str, Any]:
    """Return one event in the export shape, hashes as hex."""
    out: dict[str, Any] = {}
    for name in _COLUMNS:
        value = getattr(event, name)
        if isinstance(value, datetime):
            value = value.astimezone(UTC).isoformat(timespec="microseconds")
        out[name] = value.hex() if isinstance(value, bytes) else value
    return out


@router.get("/events", summary="List the organisation's audit events, newest first")
def list_events(
    limit: int = Query(50, ge=1, le=100),
    cursor: int | None = Query(None, ge=1, description="`next_cursor` of the previous page"),
    query: Select[tuple[AuditEventModel]] = Depends(_filtered),
    user: UserModel = Depends(_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return one page of events."""
    _record_read(db, user, "events")
    if cursor is not None:
        query = query.where(AuditEventModel.seq < cursor)
    rows = db.scalars(query.order_by(AuditEventModel.seq.desc()).limit(limit + 1)).all()
    page = rows[:limit]
    return {"events": [_shape(e) for e in page], "next_cursor": page[-1].seq if len(rows) > limit else None}


@router.get("/verify", summary="Recompute the organisation's hash chain")
def verify_chain(user: UserModel = Depends(_admin), db: Session = Depends(get_db)) -> dict[str, Any]:
    """Say whether the chain is complete and unchanged, and where it first breaks."""
    # Before this read is recorded: that would start a new chain if the old one had been wiped.
    result = audit.verify(db, audit.chain_for(user.org_id))
    _record_read(db, user, "verify", ok=result.ok)
    return {
        "ok": result.ok, "checked_rows": result.checked_rows, "head_seq": result.head_seq,
        "first_broken_seq": result.first_broken_seq, "verified_at": result.verified_at,
    }


def _cell(value: Any) -> str:
    """Return a CSV cell. A leading ``'`` stops text from running as a spreadsheet formula."""
    if value is None:
        return ""
    text = json.dumps(value, sort_keys=True, ensure_ascii=False) if isinstance(value, dict) else str(value)
    return f"'{text}" if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


@router.get("/export.csv", summary="Download the organisation's audit events as CSV")
def export_csv(
    query: Select[tuple[AuditEventModel]] = Depends(_filtered),
    user: UserModel = Depends(_admin),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """Stream the events, oldest first, with every field the hash covers."""
    _record_read(db, user, "export")
    bind = db.get_bind()

    def _lines() -> Iterator[str]:
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(_COLUMNS)
        # Its own session: the request's one is closed before the body is sent.
        with Session(bind) as session:
            for event in session.scalars(query.order_by(AuditEventModel.seq).execution_options(yield_per=500)):
                writer.writerow([_cell(v) for v in _shape(event).values()])
                yield buffer.getvalue()
                buffer.seek(0)
                buffer.truncate()
        yield buffer.getvalue()

    return StreamingResponse(
        _lines(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="audit.csv"'}
    )
