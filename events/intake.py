"""Storing what came in, once per sender and key [C8]."""

from __future__ import annotations

from sqlalchemy.orm import Session

from core.db.models import InboundEventModel, TicketModel
from core.redaction import mask_pii, redact
from events import outbox
from events.schemas import INTAKE_STREAM, IntakeEvent, Requester, Source


def find_by_key(session: Session, org_id: str | None, source_type: str, external_id: str) -> InboundEventModel | None:
    """Return the event already stored under this key, if any."""
    return (
        session.query(InboundEventModel)
        .filter(InboundEventModel.org_id.is_(None) if org_id is None else InboundEventModel.org_id == org_id,
                InboundEventModel.source_type == source_type, InboundEventModel.external_id == external_id)
        .one_or_none()
    )


def accept_portal_ticket(session: Session, ticket: TicketModel, external_id: str) -> None:
    """Store the event behind a new portal ticket and queue it, in the open transaction.

    The unique key makes a second event with the same ``external_id`` raise ``IntegrityError``.
    """
    event = IntakeEvent(
        org_id=ticket.org_id, source=Source(type="portal"), external_id=external_id,
        requester=Requester(type="user", id=ticket.user_id), text=mask_pii(str(redact(ticket.raw_text))),
        ticket_id=ticket.id,
    )
    session.add(InboundEventModel(
        id=event.event_id, org_id=event.org_id, source_type="portal", external_id=external_id,
        received_at=event.received_at, signature_ok=True, payload=event.payload(), ticket_id=ticket.id,
        outcome="created",
    ))
    outbox.add(session, INTAKE_STREAM, event)
