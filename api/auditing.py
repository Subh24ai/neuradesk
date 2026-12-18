"""Audit events for what people do through the API [S10].

Call ``record`` last, just before the commit that makes the change: both land together, and if
the event can't be written the exception stops the change.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

import audit
from core.db.models import UserModel


def record(db: Session, user: UserModel, action: str, **event: Any) -> None:
    """Add an event done by ``user`` to their org's chain, in the open transaction."""
    audit.append(db, org_id=user.org_id, actor=audit.Actor("user", user.id), action=action, **event)


def record_refusal(db: Session, user: UserModel, ticket_id: str, reason: str) -> None:
    """Record a refused approval or confirmation in its own transaction; the caller then raises."""
    db.rollback()
    record(db, user, "auth.forbidden", object_type="ticket", object_id=ticket_id, ticket_id=ticket_id, reason=reason)
    db.commit()
