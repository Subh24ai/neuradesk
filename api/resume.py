"""Tickets that go on later: when the employee answers a question, or an action is tried again.

``remember`` stores what the next run needs, in the ticket's ``resume`` column. The ticket
then goes back into the queue, and ``start_from`` gives the agents that state, so the AI
doesn't sort the request again and can't come to a different one.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy.orm import Session

from agents.details import complete
from api import audit
from api.approvals import send_quietly
from api.email import send_notice
from api.models import TicketCommentModel, TicketModel, UserModel
from api.ticket_view import RETRY
from core.config import get_settings
from core.security import apply_injection_guard

log = structlog.get_logger(__name__)

DETAILS = "details"
_BATCH = 100
# What a failed action is tried again from: exactly what was decided the first time.
_ACTION = ("category", "intent", "priority", "confidence", "entities", "extracted_text",
           "resolution_template", "kb_grounded", "action_confirmed")


def _stored(ticket: TicketModel) -> dict[str, Any]:
    return json.loads(ticket.resume) if ticket.resume else {}


def remember(db: Session, ticket: TicketModel, state: dict[str, Any]) -> tuple[Any, ...] | None:
    """After a run: keep what the next one needs (the caller commits).

    Returns the email that asks the employee for details, if there is one to send.
    """
    ticket.resume = None
    if ticket.status == "awaiting_details":
        ticket.resolution = None
        ticket.resume = json.dumps({
            "why": DETAILS, "asked": (state.get("details_asked") or 0) + 1,
            "text": state.get("extracted_text") or ticket.raw_text,
        })
        question = state.get("escalation_reason") or ""
        db.add(TicketCommentModel(ticket_id=ticket.id, user_id=ticket.user_id, content=question,
                                  is_admin_note=True, kind="question"))
        owner = db.get(UserModel, ticket.user_id)
        if owner and owner.is_active:
            return (send_notice, owner.email, "NeuraDesk needs one more detail", "One more detail",
                    f"{question}\n\nOpen My tickets in NeuraDesk to answer. Nothing has been changed yet.")
    elif ticket.status == "escalated" and state.get("action_failed"):
        ticket.resume = json.dumps({"why": RETRY, "state": {k: state.get(k) for k in _ACTION}})
    return None


def start_from(ticket: TicketModel) -> dict[str, Any]:
    """The state a queued ticket goes on from; empty for a new one."""
    stored = _stored(ticket)
    if stored.get("why") == RETRY:
        return {**stored["state"], "retry": True}
    if stored.get("why") != DETAILS or "answer" not in stored:
        return {}
    text, entities = complete(ticket.category or "", stored["text"], stored["answer"])
    return {
        "category": ticket.category, "intent": ticket.intent or ticket.category, "priority": ticket.priority,
        # An answer can carry an attack as well as the first message can.
        "confidence": apply_injection_guard(stored["answer"], ticket.confidence or 0.0),
        "extracted_text": text, "entities": entities, "details_asked": stored["asked"],
    }


def answer(ticket: TicketModel, text: str) -> bool:
    """The employee answered our question: back to the queue. False when none was open."""
    stored = _stored(ticket)
    if ticket.status != "awaiting_details" or stored.get("why") != DETAILS:
        return False
    ticket.resume = json.dumps({**stored, "answer": text})
    ticket.status = "pending"
    ticket.escalation_reason = None
    return True


def close_unanswered(db: Session) -> int:
    """Close tickets whose employee didn't answer our question. Returns how many."""
    days = get_settings().details_days
    now = datetime.now(UTC)
    late = (TicketModel.status == "awaiting_details", TicketModel.updated_at < now - timedelta(days=days))
    said = f"We asked you for a detail and got no answer in {days} days, so we closed this request. Nothing was changed."
    closed = 0
    for ticket in db.query(TicketModel).filter(*late).limit(_BATCH).all():
        # The employee may be answering right now, and several servers may run this.
        won = db.query(TicketModel).filter(TicketModel.id == ticket.id, *late).update(
            {"status": "cancelled", "resolution": said, "escalation_reason": None, "resume": None, "updated_at": now},
            synchronize_session=False)
        owner = db.get(UserModel, ticket.user_id)
        if won == 1:
            audit.record(db, "ticket.no_answer", org_id=ticket.org_id, ticket_id=ticket.id,
                         target=owner.email if owner else None)
        db.commit()
        closed += won
        if won == 1 and owner and owner.is_active:
            send_quietly(send_notice, owner.email, "Your NeuraDesk request was closed", "Closed",
                         f"{said}\n\nSend a new request if you still need this.")
    return closed
