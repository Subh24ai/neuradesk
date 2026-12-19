"""Audit log: who did what, and when, in each organisation.

``record`` adds the entry to the caller's own transaction, so a change and its entry
are saved together or not at all. Entries can be added but not changed: the database
role used for requests has no right to update or delete them (api/row_security.py).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from api.models import AuditEventModel, UserModel

# Shown as the actor when the agents, not a person, carried out an action.
AGENT_NAME = "NeuraDesk AI"


def record(
    db: Session,
    action: str,
    *,
    org_id: str | None,
    actor: UserModel | None = None,
    target: str | None = None,
    **detail: Any,
) -> None:
    """Add one entry (the caller commits).

    ``detail`` must never hold a password, a secret or the text of a ticket: the log is
    kept longer than those and is read by every admin.
    """
    if not org_id:
        return
    db.add(AuditEventModel(
        org_id=org_id,
        actor_id=actor.id if actor else None,
        actor_email=actor.email if actor else AGENT_NAME,
        action=action,
        target=target[:255] if target else None,
        detail=json.dumps({k: v for k, v in detail.items() if v is not None}) if detail else None,
    ))


def delete_old_entries(db: Session, keep_days: int) -> int:
    """Delete entries older than ``keep_days`` (0 keeps everything) and commit."""
    if keep_days <= 0:
        return 0
    cutoff = datetime.now(UTC) - timedelta(days=keep_days)
    deleted = db.query(AuditEventModel).filter(AuditEventModel.created_at < cutoff).delete(
        synchronize_session=False
    )
    db.commit()
    return deleted
