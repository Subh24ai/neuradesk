"""Response targets: how soon a person should answer a ticket that was handed to them.

The clock runs all day, every day, from the moment the ticket goes to a person until an
admin first writes to the employee. An overdue ticket is reported once.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy.orm import Session

from api import audit
from api.desks import alert_email, handles
from api.email import send_notice
from api.models import OrgConfigModel, TicketModel, UserModel
from core.secretbox import decrypt
from notifications.slack import send_slack_message

log = structlog.get_logger(__name__)

DEFAULT_APPROVAL_HOURS = 48
DEFAULT_HOURS: dict[str, int] = {"CRITICAL": 1, "HIGH": 4, "MEDIUM": 24, "LOW": 72}
_BATCH = 100


def response_hours(cfg: OrgConfigModel | None) -> dict[str, int]:
    """Hours per priority: the organisation's own numbers over the defaults."""
    return {**DEFAULT_HOURS, **(json.loads(cfg.response_hours) if cfg and cfg.response_hours else {})}


def start_clock(db: Session, ticket: TicketModel) -> None:
    """The ticket now waits for a person (the caller commits)."""
    if not ticket.org_id:
        return
    hours = response_hours(db.get(OrgConfigModel, ticket.org_id))
    ticket.due_at = datetime.now(UTC) + timedelta(hours=hours.get(ticket.priority or "MEDIUM", hours["MEDIUM"]))
    ticket.first_response_at = None
    ticket.overdue_alerted_at = None


def move_target(db: Session, ticket: TicketModel, before: str | None) -> None:
    """The priority changed: the clock keeps running from when it started, with the new target."""
    if ticket.due_at is None or ticket.first_response_at is not None:
        return
    hours = response_hours(db.get(OrgConfigModel, ticket.org_id))
    ticket.due_at += timedelta(hours=hours[ticket.priority or "MEDIUM"] - hours[before or "MEDIUM"])
    ticket.overdue_alerted_at = None  # late by the new target is worth a new reminder


def person_answered(ticket: TicketModel) -> None:
    """An admin wrote to the employee: the target counts as met from here."""
    if ticket.first_response_at is None:
        ticket.first_response_at = datetime.now(UTC)


def alert_overdue(db: Session) -> int:
    """Tell each organisation about tickets nobody answered in time. Returns how many."""
    now = datetime.now(UTC)
    late = (
        TicketModel.status == "escalated", TicketModel.due_at < now,
        TicketModel.first_response_at.is_(None), TicketModel.overdue_alerted_at.is_(None),
    )
    alerted = 0
    for ticket in db.query(TicketModel).filter(*late).limit(_BATCH).all():
        # Several servers may run this: only the one that changes the row sends the message.
        won = db.query(TicketModel).filter(TicketModel.id == ticket.id, *late).update(
            {"overdue_alerted_at": now, "updated_at": ticket.updated_at}, synchronize_session=False)
        if won != 1:
            db.commit()
            continue
        audit.record(db, "ticket.overdue", org_id=ticket.org_id, ticket_id=ticket.id, priority=ticket.priority)
        assignee = db.get(UserModel, ticket.assigned_to) if ticket.assigned_to else None
        to = {alert_email(db, ticket.org_id, ticket.desk)} if ticket.org_id else set()
        if assignee and handles(db, assignee, ticket.org_id, ticket.desk):
            to.add(assignee.email)
        cfg = db.get(OrgConfigModel, ticket.org_id)
        webhook = cfg.slack_webhook_url if cfg else None
        ticket_id, priority = ticket.id, ticket.priority or "MEDIUM"
        db.commit()
        alerted += 1
        message = f"Ticket #{ticket_id[:8]} ({priority}) has not been answered in time."
        for address in filter(None, to):
            _quietly(send_notice, address, f"[{priority}] A ticket is overdue", "Overdue ticket",
                     f"{message}\n\nOpen the admin dashboard in NeuraDesk to answer it.")
        if webhook:
            _quietly(lambda w, t: send_slack_message(decrypt(w), t), webhook, f":alarm_clock: {message}")
    return alerted


def _quietly(send, *args) -> None:  # type: ignore[no-untyped-def]
    """A mail or Slack problem must not stop the other alerts."""
    try:
        send(*args)
    except Exception as exc:
        log.warning("targets.alert_failed", error=type(exc).__name__)
