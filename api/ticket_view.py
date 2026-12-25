"""How a ticket is shown to its employee and to the admins."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from api.desks import HR_SUPPORT, deciders
from api.models import ApprovalModel, TicketApproval, TicketModel, TicketResponse, UserModel
from core.config import get_settings

# In any other status ``resolution`` may hold a draft the system chose not to send.
_EMPLOYEE_VISIBLE_REPLY: frozenset[str] = frozenset({"resolved", "cancelled", "rejected"})
_REOPENABLE: frozenset[str] = frozenset({"resolved", "failed"})


def as_utc(value: datetime) -> datetime:
    """SQLite returns times without a zone; everything stored is UTC."""
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def name_of(user: UserModel | None) -> str:
    """A person's name, or their email address when they gave none."""
    if user is None:
        return "someone who has left"
    return " ".join(filter(None, (user.first_name, user.last_name))) or user.email


def pool_name(db: Session, approval: ApprovalModel) -> str:
    """Who may decide when no manager was asked, in words."""
    first = deciders(db, approval.org_id, approval.intent, approval.requester_id).first()
    return "the HR team" if first and first.role == HR_SUPPORT else "an admin"


def employee_reply(status: str | None, resolution: str | None) -> str | None:
    """Return the reply an employee may see for a ticket in this status."""
    return resolution if status in _EMPLOYEE_VISIBLE_REPLY else None


def reply_is_visible(status: str | None) -> bool:
    """True when the employee sees ``resolution``, not ``escalation_reason``."""
    return status in _EMPLOYEE_VISIBLE_REPLY


def can_reopen(ticket: TicketModel) -> bool:
    """A finished ticket may be reopened for some weeks; after that a new one is clearer."""
    return ticket.status in _REOPENABLE and (
        datetime.now(UTC) - as_utc(ticket.updated_at) < timedelta(days=get_settings().reopen_days)
    )


RETRY = "retry"  # why a ticket has something to go on from (api/resume.py)


def can_retry(ticket: TicketModel) -> bool:
    """An action of this ticket failed, and nobody has dealt with it in another way."""
    return ticket.status == "escalated" and bool(ticket.resume) and json.loads(ticket.resume)["why"] == RETRY


def _approvals(db: Session, tickets: Sequence[TicketModel]) -> dict[str, ApprovalModel]:
    """The latest approval of each ticket, in one query."""
    rows = db.query(ApprovalModel).filter(
        ApprovalModel.ticket_id.in_([t.id for t in tickets])
    ).order_by(ApprovalModel.created_at)
    return {a.ticket_id: a for a in rows}


def to_responses(db: Session, tickets: Sequence[TicketModel], *, for_admin: bool = False) -> list[TicketResponse]:
    """Describe tickets. Only admins see drafts, the owner's address and the team."""
    approvals = _approvals(db, tickets) if tickets else {}
    people_ids = {i for t in tickets for i in (t.user_id, t.assigned_to) if i}
    people_ids |= {i for a in approvals.values() for i in (a.approver_id, a.decided_by) if i}
    people = {u.id: u for u in db.query(UserModel).filter(UserModel.id.in_(people_ids))} if people_ids else {}
    now = datetime.now(UTC)

    def _one(ticket: TicketModel) -> TicketResponse:
        approval = approvals.get(ticket.id)
        who = (approval.decided_by or approval.approver_id) if approval else None
        return TicketResponse(
            ticket_id=ticket.id,
            status=ticket.status,
            raw_text=ticket.raw_text,
            category=ticket.category,
            confidence=ticket.confidence,
            resolution=ticket.resolution if for_admin else employee_reply(ticket.status, ticket.resolution),
            escalation_reason=ticket.escalation_reason,
            admin_note=ticket.admin_note if for_admin else None,
            assignee_group=ticket.assignee_group if for_admin else None,
            priority=ticket.priority if for_admin else None,
            user_email=(people[ticket.user_id].email if ticket.user_id in people else None) if for_admin else None,
            image_url=None if for_admin else ticket.image_url,
            trace_url=ticket.trace_url,
            created_at=ticket.created_at,
            assigned_to=ticket.assigned_to if for_admin else None,
            assigned_to_name=name_of(people.get(ticket.assigned_to)) if ticket.assigned_to else None,
            due_at=ticket.due_at if ticket.status == "escalated" and not ticket.first_response_at else None,
            overdue=bool(ticket.status == "escalated" and ticket.due_at and not ticket.first_response_at
                         and as_utc(ticket.due_at) < now),
            helpful=ticket.helpful,
            can_reopen=can_reopen(ticket),
            desk=ticket.desk if for_admin else None,
            can_retry=for_admin and can_retry(ticket),
            approval=TicketApproval(
                status=approval.status, summary=approval.summary, comment=approval.comment,
                who=name_of(people.get(who)) if who else pool_name(db, approval),
                expires_at=approval.expires_at, decided_at=approval.decided_at,
            ) if approval else None,
        )

    return [_one(t) for t in tickets]


def to_response(db: Session, ticket: TicketModel, *, for_admin: bool = False) -> TicketResponse:
    """Describe one ticket."""
    return to_responses(db, [ticket], for_admin=for_admin)[0]
