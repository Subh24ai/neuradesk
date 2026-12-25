"""Delete screenshots and closed tickets after the period an organisation chose.

Nothing is deleted unless an admin set a period. Open tickets are always kept.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy import bindparam, inspect, or_, text
from sqlalchemy.orm import Session

from api import audit
from api.models import ApprovalModel, OrgConfigModel, TicketCommentModel, TicketModel
from api.ticket_view import CLOSED
from storage.gcs import delete_image

log = structlog.get_logger(__name__)

# Per organisation and run; the job runs every minute, so a backlog is worked off quickly.
_BATCH = 200
# The agent graph's own copies of a ticket, screenshot included, when crash recovery is on.
_CHECKPOINTS = ("checkpoint_writes", "checkpoint_blobs", "checkpoints")


def _closed_before(db: Session, org_id: str, days: int):  # type: ignore[no-untyped-def]
    """This organisation's tickets that were closed at least ``days`` ago, oldest first."""
    cutoff = datetime.now(UTC) - timedelta(days=days)
    return db.query(TicketModel).filter(
        TicketModel.org_id == org_id, TicketModel.status.in_(CLOSED), TicketModel.updated_at < cutoff,
    ).order_by(TicketModel.updated_at)


def _forget_images(tickets: list[TicketModel]) -> list[TicketModel]:
    """Delete stored screenshots. Returns the tickets that no longer have one there.

    A failed deletion keeps its ticket, so the next run tries again.
    """
    return [t for t in tickets if t.image_url is None or delete_image(t.id)]


def _forget_runs(db: Session, ids: list[str]) -> None:
    existing = set(inspect(db.connection()).get_table_names())
    for table in _CHECKPOINTS:
        if table in existing:
            db.execute(text(f"DELETE FROM {table} WHERE thread_id IN :ids").bindparams(
                bindparam("ids", expanding=True)), {"ids": ids})


def _clean(db: Session, cfg: OrgConfigModel) -> tuple[int, int]:
    """Returns (screenshots deleted, tickets deleted)."""
    images = removed = 0
    if cfg.keep_tickets_days:
        # Locked, so that nobody reopens a ticket while it is being deleted.
        old = _forget_images(
            _closed_before(db, cfg.org_id, cfg.keep_tickets_days).limit(_BATCH).with_for_update().all())
        ids = [t.id for t in old]
        if ids:
            for model in (TicketCommentModel, ApprovalModel):
                db.query(model).filter(model.ticket_id.in_(ids)).delete(synchronize_session=False)
            _forget_runs(db, ids)
            removed = db.query(TicketModel).filter(TicketModel.id.in_(ids)).delete(synchronize_session=False)
    if cfg.keep_screenshots_days:
        with_image = _forget_images(
            _closed_before(db, cfg.org_id, cfg.keep_screenshots_days)
            .filter(or_(TicketModel.raw_image_b64.isnot(None), TicketModel.image_url.isnot(None)))
            .limit(_BATCH).with_for_update().all())
        ids = [t.id for t in with_image]
        if ids:
            _forget_runs(db, ids)
            images = db.query(TicketModel).filter(TicketModel.id.in_(ids)).update(
                # Keep the date it was closed: the ticket's own period counts from there.
                {"raw_image_b64": None, "image_url": None, "updated_at": TicketModel.updated_at},
                synchronize_session=False)
    return images, removed


def delete_expired(db: Session) -> None:
    """Apply every organisation's periods; one that fails doesn't stop the others."""
    configs = db.query(OrgConfigModel).filter(
        or_(OrgConfigModel.keep_screenshots_days.isnot(None), OrgConfigModel.keep_tickets_days.isnot(None))
    ).all()
    for org_id in [c.org_id for c in configs]:
        try:
            images, removed = _clean(db, db.get(OrgConfigModel, org_id))
            if images or removed:
                audit.record(db, "retention.deleted", org_id=org_id, screenshots=images or None,
                             tickets=removed or None)
            db.commit()
        except Exception:
            db.rollback()
            log.exception("retention.failed", org_id=org_id)
