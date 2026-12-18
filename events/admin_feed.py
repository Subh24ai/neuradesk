"""Ticket events for the admin dashboard, stored so that every API process can show them."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog

from core.db.models import AdminEventModel
from core.db.session import new_session

log = structlog.get_logger(__name__)

# Delivered events older than this are deleted on publish, so the table stays small.
_TTL_SECONDS: int = 3600


def publish(org_id: str, event_data: dict[str, Any]) -> None:
    """Store a ticket event for an org. Never raises: a run must not fail because the feed is unavailable."""
    with new_session() as db:
        try:
            db.add(AdminEventModel(org_id=org_id, payload=json.dumps(event_data)))
            cutoff = datetime.now(UTC) - timedelta(seconds=_TTL_SECONDS)
            db.query(AdminEventModel).filter(AdminEventModel.created_at < cutoff).delete()
            db.commit()
        except Exception:
            db.rollback()
            log.warning("admin.feed.publish_failed", org_id=org_id)
