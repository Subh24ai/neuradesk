"""What an employee can do with their own ticket after it was answered or handed over."""

from __future__ import annotations

import structlog
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from api import audit, resume, targets
from api.admin import _publish_sse
from api.approvals import send_quietly
from api.auth import caller, get_current_user
from api.desks import alert_email, handles
from api.email import send_notice
from api.models import (
    CommentCreate,
    CommentListResponse,
    CommentResponse,
    TicketCommentModel,
    TicketFeedbackRequest,
    TicketModel,
    TicketResponse,
    UserModel,
    get_db,
)
from api.ticket_view import can_reopen, name_of, to_response
from core.desks import CLOSED, group_for
from core.ratelimit import make_limiter

log = structlog.get_logger(__name__)

limiter = make_limiter()
conversation_router = APIRouter(prefix="/tickets", tags=["tickets"])


def _own_ticket(db: Session, ticket_id: str, user: UserModel, *, lock: bool = False) -> TicketModel:
    """The caller's ticket, or 404 so that other people's IDs can't be probed."""
    ticket = db.get(TicketModel, ticket_id, with_for_update=lock)
    if ticket is None or ticket.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail={"error": "Ticket not found", "code": "TICKET_NOT_FOUND"})
    return ticket


def _tell_team(tasks: BackgroundTasks, db: Session, ticket: TicketModel, sender: UserModel, title: str) -> None:
    """Email whoever looks after the ticket: the assigned admin, else the support address."""
    if not ticket.org_id:
        return
    assignee = db.get(UserModel, ticket.assigned_to) if ticket.assigned_to else None
    ours = handles(db, assignee, ticket.org_id, ticket.desk)
    to = assignee.email if assignee and ours else alert_email(db, ticket.org_id, ticket.desk)
    if to and to != sender.email:
        tasks.add_task(send_quietly, send_notice, to, f"{title} #{ticket.id[:8]}", title,
                       f"{name_of(sender)} wrote on ticket #{ticket.id[:8]}.\n\nOpen the admin dashboard in NeuraDesk to read it.")


@conversation_router.get("/{ticket_id}/comments", response_model=CommentListResponse,
                         summary="The messages on a ticket, oldest first (its owner)")
def get_ticket_comments(
    ticket_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CommentListResponse:
    """Return the messages on a ticket, never the team's private notes. Only for the ticket's owner."""
    _own_ticket(db, ticket_id, current_user)
    rows = db.query(TicketCommentModel).filter(TicketCommentModel.ticket_id == ticket_id, TicketCommentModel.kind.in_(("message", "question"))).order_by(
        TicketCommentModel.created_at).all()
    return CommentListResponse(comments=[CommentResponse.model_validate(c) for c in rows], total=len(rows))


@conversation_router.post("/{ticket_id}/comments", response_model=CommentResponse,
                          status_code=status.HTTP_201_CREATED, summary="Write to the support team on an open ticket")
@limiter.limit("20/minute", key_func=caller)
def reply(
    request: Request,
    ticket_id: str,
    req: CommentCreate,
    tasks: BackgroundTasks,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CommentResponse:
    """Add a message. An answer to NeuraDesk's question puts the request back to work.

    409 on a closed ticket: nobody would look there, so it must be reopened.
    """
    ticket = _own_ticket(db, ticket_id, current_user, lock=True)
    if ticket.status in CLOSED:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail={"error": "This ticket is closed. Reopen it or send a new request.", "code": "TICKET_CLOSED"})
    comment = TicketCommentModel(ticket_id=ticket_id, user_id=current_user.id, content=req.content, is_admin_note=False)
    db.add(comment)
    answered = resume.answer(ticket, req.content)
    if not answered:
        _tell_team(tasks, db, ticket, current_user, "New reply on ticket")
    org_id = ticket.org_id
    db.commit()
    db.refresh(comment)
    if org_id:
        _publish_sse(org_id, {"ticket_id": ticket_id, "status": ticket.status,
                              **({} if answered else {"news": "New reply from an employee"})}, ticket.desk)
    return CommentResponse.model_validate(comment)


@conversation_router.post("/{ticket_id}/reopen", response_model=TicketResponse,
                          summary="Reopen a finished ticket and say what is still wrong")
@limiter.limit("20/minute", key_func=caller)
def reopen(
    request: Request,
    ticket_id: str,
    req: CommentCreate,
    tasks: BackgroundTasks,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TicketResponse:
    """A person takes over, not the AI: its first answer didn't help."""
    ticket = _own_ticket(db, ticket_id, current_user, lock=True)
    if not can_reopen(ticket):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail={"error": "This ticket can't be reopened. Please send a new request.", "code": "CANNOT_REOPEN"})
    db.add(TicketCommentModel(ticket_id=ticket_id, user_id=current_user.id, content=req.content, is_admin_note=False))
    if ticket.status == "resolved":
        ticket.helpful = False
        if ticket.category in (None, "unknown") and ticket.resolved_by is None and ticket.kb_gap is None:
            ticket.kb_gap = True
    ticket.status = "escalated"
    ticket.resolved_by = None
    ticket.escalation_reason = "This ticket was reopened. A support agent will look at it again."
    ticket.assignee_group = ticket.assignee_group or group_for(ticket.desk, ticket.priority)
    targets.start_clock(db, ticket)
    audit.record(db, "ticket.reopened", org_id=ticket.org_id, actor=current_user, ticket_id=ticket_id)
    _tell_team(tasks, db, ticket, current_user, "Reopened ticket")
    db.commit()
    if ticket.org_id:
        _publish_sse(ticket.org_id, {"ticket_id": ticket_id, "status": "escalated", "news": "An employee reopened a ticket"},
                     ticket.desk)
    log.info("ticket.reopened", ticket_id=ticket_id)
    return to_response(db, ticket)


@conversation_router.put("/{ticket_id}/feedback", response_model=TicketResponse, summary="Did this solve it?")
def feedback(
    ticket_id: str,
    req: TicketFeedbackRequest,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TicketResponse:
    """Store the employee's answer; it can be changed while the ticket is resolved."""
    ticket = _own_ticket(db, ticket_id, current_user, lock=True)
    if ticket.status != "resolved":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail={"error": "Only an answered ticket can be rated", "code": "NOT_RESOLVED"})
    # An unhelpful answer to a question is something the documents should say better.
    is_question = ticket.category in (None, "unknown") and ticket.resolved_by is None
    gap = {"kb_gap": None if req.helpful else True} if is_question and ticket.kb_gap is not False else {}
    db.query(TicketModel).filter(TicketModel.id == ticket_id).update(
        {**gap, "helpful": req.helpful, "updated_at": ticket.updated_at}, synchronize_session=False)  # not a new closing date
    db.commit()
    db.refresh(ticket)
    return to_response(db, ticket)
