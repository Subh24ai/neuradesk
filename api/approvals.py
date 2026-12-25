"""Approvals: leave and access wait until someone else has said yes.

The agents stop at the approval gate (agents/action_node.py). ``ask`` then stores what
exactly would be done and tells the approver: the employee's manager, or any admin when
there is none. After a yes the ticket goes back into the queue and the stored request is
carried out, without asking the AI again. Nobody can approve their own request.

The ticket's status decides who comes first. Every change here starts with a conditional
UPDATE from "awaiting_approval", so a decision, a cancellation and a timeout can't all win.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from agents.action_node import approval_summary
from api import audit, targets
from api.admin import _publish_sse
from api.auth import get_current_user
from api.email import send_escalation_alert, send_notice
from api.models import (
    ApprovalDecision,
    ApprovalListResponse,
    ApprovalModel,
    ApprovalResponse,
    OrganizationModel,
    OrgConfigModel,
    TicketModel,
    UserModel,
    get_db,
)
from api.org_contacts import active_admins, escalation_email
from api.ticket_view import name_of

log = structlog.get_logger(__name__)

approvals_router = APIRouter(prefix="/approvals", tags=["approvals"])

_DECIDED_SHOWN = 20
_BATCH = 100
# What an approved request is carried out from.
_SNAPSHOT = ("entities", "extracted_text", "resolution_template", "kb_grounded", "confidence", "priority")


# ── Who may approve ───────────────────────────────────────────────────────────

def _manager_of(db: Session, user: UserModel) -> UserModel | None:
    """The employee's manager, if that person can decide right now."""
    manager = db.get(UserModel, user.manager_id) if user.manager_id else None
    ok = manager and manager.id != user.id and manager.org_id == user.org_id and manager.is_active and manager.is_verified
    return manager if ok else None


def _other_admin(db: Session, org_id: str, *not_these: str | None) -> bool:
    return active_admins(db, org_id).filter(UserModel.id.notin_([i for i in not_these if i])).first() is not None


def context(db: Session, ticket: TicketModel, owner: UserModel | None) -> dict[str, Any] | None:
    """What the approval gate needs to know, or the granted approval to carry out."""
    if owner is None or not ticket.org_id:
        return None
    latest = (
        db.query(ApprovalModel).filter(ApprovalModel.ticket_id == ticket.id)
        .order_by(ApprovalModel.created_at.desc()).first()
    )
    if latest and latest.status == "approved":
        return {"granted_by": name_of(db.get(UserModel, latest.decided_by)),
                "request": {**json.loads(latest.snapshot), "category": latest.intent, "intent": latest.intent}}
    cfg = db.get(OrgConfigModel, ticket.org_id)
    return {
        "possible": bool(_manager_of(db, owner)) or _other_admin(db, ticket.org_id, owner.id),
        "leave_days": cfg.auto_approve_leave_days if cfg else None,
        "access": json.loads(cfg.auto_approve_access) if cfg and cfg.auto_approve_access else [],
    }


def _timeout(db: Session, org_id: str) -> timedelta:
    cfg = db.get(OrgConfigModel, org_id)
    return timedelta(hours=(cfg.approval_timeout_hours if cfg else None) or targets.DEFAULT_APPROVAL_HOURS)


def _waiting_text(who: str) -> str:
    return f"Waiting for approval from {who}. Nothing has been changed yet."


# ── Asking ────────────────────────────────────────────────────────────────────

def ask(db: Session, ticket: TicketModel, owner: UserModel, state: dict[str, Any]) -> tuple[Any, ...] | None:
    """Store the request for approval (the caller commits). Returns the email to send."""
    manager = _manager_of(db, owner)
    approval = ApprovalModel(
        org_id=ticket.org_id, ticket_id=ticket.id, requester_id=owner.id,
        approver_id=manager.id if manager else None, intent=state["intent"],
        summary=approval_summary(state["intent"], state.get("entities") or {}),
        snapshot=json.dumps({k: state.get(k) for k in _SNAPSHOT}),
        expires_at=datetime.now(UTC) + _timeout(db, ticket.org_id),
    )
    db.add(approval)
    ticket.resolution = None
    ticket.escalation_reason = _waiting_text(name_of(manager) if manager else "an admin")
    audit.record(db, "approval.asked", org_id=ticket.org_id, actor=owner, ticket_id=ticket.id,
                 target=manager.email if manager else None, intent=approval.intent)
    return _asking_email(db, approval, owner, manager)


def _asking_email(db: Session, approval: ApprovalModel, owner: UserModel, manager: UserModel | None) -> tuple[Any, ...] | None:
    to = manager.email if manager else escalation_email(db, approval.org_id)
    if to is None or to == owner.email:
        return None
    # A shared support address gets no details: leave can be a private matter.
    what = approval.summary if manager else "A request"
    return (send_notice, to, f"Approval needed: request from {name_of(owner)}", "Approval needed",
            f"{name_of(owner)} is waiting for your decision.\n\n{what}\n\nOpen Approvals in NeuraDesk to approve or reject it.")


def cancelled(db: Session, ticket_id: str) -> None:
    """The employee cancelled the ticket (the caller has already changed its status)."""
    db.query(ApprovalModel).filter(ApprovalModel.ticket_id == ticket_id, ApprovalModel.status == "pending").update(
        {"status": "cancelled", "decided_at": datetime.now(UTC)}, synchronize_session=False)


# ── Deciding ──────────────────────────────────────────────────────────────────

def _to_responses(db: Session, rows: list[ApprovalModel]) -> list[ApprovalResponse]:
    ids = {i for a in rows for i in (a.requester_id, a.approver_id, a.decided_by) if i}
    people = {u.id: u for u in db.query(UserModel).filter(UserModel.id.in_(ids))} if ids else {}
    tickets = {t.id: t for t in db.query(TicketModel).filter(TicketModel.id.in_([a.ticket_id for a in rows]))}
    return [
        ApprovalResponse(
            id=a.id, ticket_id=a.ticket_id, intent=a.intent, summary=a.summary, status=a.status,
            requester_name=name_of(people.get(a.requester_id)),
            requester_email=people[a.requester_id].email if a.requester_id in people else "",
            request_text=tickets[a.ticket_id].raw_text,
            sent_to=name_of(people.get(a.approver_id)) if a.approver_id else "Any admin",
            decided_by_name=name_of(people.get(a.decided_by)) if a.decided_by else None,
            decided_at=a.decided_at, comment=a.comment, expires_at=a.expires_at, created_at=a.created_at,
        )
        for a in rows
    ]


@approvals_router.get("", response_model=ApprovalListResponse,
                      summary="Requests waiting for the caller's approval, and the latest decisions")
def list_approvals(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ApprovalListResponse:
    """Managers see what was sent to them; admins see everything except their own requests."""
    mine = db.query(ApprovalModel).filter(
        ApprovalModel.org_id == current_user.org_id, ApprovalModel.requester_id != current_user.id)
    is_admin = current_user.role == "admin"
    if not is_admin:
        mine = mine.filter(or_(ApprovalModel.approver_id == current_user.id, ApprovalModel.decided_by == current_user.id))
    waiting = mine.filter(ApprovalModel.status == "pending").order_by(ApprovalModel.created_at).limit(100).all()
    decided = mine.filter(ApprovalModel.status.in_(("approved", "rejected", "expired"))).order_by(
        ApprovalModel.decided_at.desc()).limit(_DECIDED_SHOWN).all()
    manages = is_admin or bool(waiting or decided) or db.query(UserModel.id).filter(
        UserModel.manager_id == current_user.id, UserModel.org_id == current_user.org_id).first() is not None
    return ApprovalListResponse(is_approver=manages, waiting=_to_responses(db, waiting), decided=_to_responses(db, decided))


def _refuse(code: int, error: str, name: str) -> HTTPException:
    return HTTPException(status_code=code, detail={"error": error, "code": name})


@approvals_router.post("/{approval_id}/decision", response_model=ApprovalResponse,
                       summary="Approve or reject a request (its approver, or an admin)")
def decide(
    approval_id: str,
    req: ApprovalDecision,
    tasks: BackgroundTasks,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ApprovalResponse:
    """After a yes the queue carries the stored request out; after a no the ticket is closed.

    404 unless the caller may see it, 403 for the caller's own request, 409 when it was
    decided, cancelled or timed out in the meantime.
    """
    approval = db.get(ApprovalModel, approval_id)
    if approval is None or approval.org_id != current_user.org_id:
        raise _refuse(status.HTTP_404_NOT_FOUND, "Request not found", "APPROVAL_NOT_FOUND")
    if approval.requester_id == current_user.id:
        raise _refuse(status.HTTP_403_FORBIDDEN, "You can't decide on your own request", "SELF_APPROVAL")
    if current_user.role != "admin" and approval.approver_id != current_user.id:
        raise _refuse(status.HTTP_404_NOT_FOUND, "Request not found", "APPROVAL_NOT_FOUND")

    owner = db.get(UserModel, approval.requester_id)
    if req.approve and not (owner and owner.is_active):
        raise _refuse(status.HTTP_409_CONFLICT, "This person's account is no longer active", "REQUESTER_INACTIVE")

    me, now = name_of(current_user), datetime.now(UTC)
    if req.approve:
        # Back to the queue: it survives a restart, and the approver needn't wait.
        change = {"status": "pending", "escalation_reason": f"Approved by {me}. Being carried out."}
    else:
        change = {"status": "rejected", "escalation_reason": None,
                  "resolution": f"{me} didn't approve this request. Nothing was changed. Reason: {req.comment}"}
    won = approval.status == "pending" and db.query(TicketModel).filter(
        TicketModel.id == approval.ticket_id, TicketModel.status == "awaiting_approval",
    ).update({**change, "updated_at": now}, synchronize_session=False) == 1
    if not won:
        db.rollback()
        raise _refuse(status.HTTP_409_CONFLICT, "This request was already decided or cancelled", "APPROVAL_CLOSED")
    approval.status = "approved" if req.approve else "rejected"
    approval.decided_by, approval.decided_at, approval.comment = current_user.id, now, req.comment
    audit.record(db, f"approval.{approval.status}", org_id=approval.org_id, actor=current_user,
                 target=owner.email if owner else None, ticket_id=approval.ticket_id, intent=approval.intent)
    db.commit()
    log.info("approval.decided", approval_id=approval.id, status=approval.status, by=current_user.id)
    if not req.approve and owner and owner.is_active:
        tasks.add_task(send_quietly, send_notice, owner.email, "Your NeuraDesk request wasn't approved",
                       "Not approved", f"{approval.summary}\n\n{change['resolution']}")
    _publish_sse(approval.org_id, {"ticket_id": approval.ticket_id,
                                   "status": "pending" if req.approve else "rejected", "by_admin": True})
    return _to_responses(db, [approval])[0]


# ── Nobody decided ────────────────────────────────────────────────────────────

def handle_timeouts(db: Session) -> int:
    """Pass what a manager left undecided to the admins; hand the rest to the support team."""
    now, handled = datetime.now(UTC), 0
    late = db.query(ApprovalModel).filter(
        ApprovalModel.status == "pending", ApprovalModel.expires_at < now).limit(_BATCH).all()
    for approval in late:
        ticket, owner = db.get(TicketModel, approval.ticket_id), db.get(UserModel, approval.requester_id)
        to_admins = approval.approver_id and _other_admin(db, approval.org_id, approval.requester_id, approval.approver_id)
        manager_id = approval.approver_id
        still_waiting = db.query(TicketModel).filter(
            TicketModel.id == approval.ticket_id, TicketModel.status == "awaiting_approval")
        emails: list[tuple[Any, ...] | None] = []
        if to_admins:
            # Only one server wins: the others no longer find this approver.
            won = db.query(ApprovalModel).filter(
                ApprovalModel.id == approval.id, ApprovalModel.status == "pending", ApprovalModel.approver_id == manager_id,
            ).update({"approver_id": None, "expires_at": now + _timeout(db, approval.org_id)}, synchronize_session=False)
            if won == 1:
                still_waiting.update({"escalation_reason": _waiting_text("an admin")}, synchronize_session=False)
                audit.record(db, "approval.passed_on", org_id=approval.org_id, ticket_id=approval.ticket_id)
                emails.append(_asking_email(db, approval, owner, None))
        else:
            reason = "Nobody approved this in time. Nothing has been changed; your support team will follow up."
            won = still_waiting.update(
                {"status": "escalated", "escalation_reason": reason, "assignee_group": "tier-1-support",
                 "updated_at": now}, synchronize_session=False)
            if won == 1:
                db.refresh(ticket)
                targets.start_clock(db, ticket)
                approval.status, approval.decided_at = "expired", now
                audit.record(db, "approval.expired", org_id=approval.org_id, ticket_id=approval.ticket_id)
                org = db.get(OrganizationModel, approval.org_id)
                support = escalation_email(db, approval.org_id)
                if support:
                    emails.append((send_escalation_alert, ticket.id, "A request for approval wasn't decided in time.",
                                   "tier-1-support", ticket.priority or "MEDIUM", org.name if org else "", support))
                if owner and owner.is_active:
                    emails.append((send_notice, owner.email, "Your NeuraDesk request is with your support team",
                                   "Not decided in time", f"{approval.summary}\n\n{reason}"))
        db.commit()
        handled += won
        for email in filter(None, emails):
            send_quietly(*email)
    return handled


def send_quietly(send: Any, *args: Any) -> None:
    """A mail problem is logged and never undoes a decision."""
    try:
        send(*args)
    except Exception as exc:
        log.warning("approval.email_failed", error=type(exc).__name__)
