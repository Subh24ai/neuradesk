"""Approvals: leave and access wait until someone else has said yes.

The agents stop at the approval gate (agents/action_node.py). ``ask`` then stores what
exactly would be done and tells the approver: the employee's manager, or when there is none
HR support for leave and any admin for the rest (``deciders`` in api/desks.py). After a yes the ticket goes back into the queue and the stored request is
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
from sqlalchemy import and_, or_, true
from sqlalchemy.orm import Session

from agents.action_node import NEEDS_APPROVAL, approval_summary
from api import audit, targets
from api.admin import _publish_sse
from api.auth import get_current_user
from api.desks import ADMIN, HR_SUPPORT, alert_email, deciders, handlers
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
from api.ticket_view import name_of, pool_name
from core.desks import HR, HR_CATEGORIES, desk_of, group_for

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


def _pool(db: Session, me: UserModel) -> Any:
    """SQL condition: the requests this person may decide besides those sent to them (see ``deciders``)."""
    leave = ApprovalModel.intent.in_(HR_CATEGORIES)
    if me.role == HR_SUPPORT:
        return leave
    if me.role != ADMIN:
        return None
    hr = [p.id for p in handlers(db, me.org_id or "", HR) if p.role == HR_SUPPORT]
    if not hr:
        return true()
    # The only HR person can't decide their own leave, so the admins do.
    return or_(~leave, and_(len(hr) == 1, ApprovalModel.requester_id == hr[0]))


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
        "possible": bool(_manager_of(db, owner)) or any(
            deciders(db, ticket.org_id, intent, owner.id).first() for intent in NEEDS_APPROVAL),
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
    ticket.escalation_reason = _waiting_text(
        name_of(manager) if manager else pool_name(db, approval))
    audit.record(db, "approval.asked", org_id=ticket.org_id, actor=owner, ticket_id=ticket.id,
                 target=manager.email if manager else None, intent=approval.intent)
    return _asking_email(db, approval, owner, manager)


def _asking_email(db: Session, approval: ApprovalModel, owner: UserModel, manager: UserModel | None) -> tuple[Any, ...] | None:
    to = manager.email if manager else _pool_email(db, approval)
    if to is None or to == owner.email:
        return None
    # A shared support address gets no details: leave can be a private matter.
    what = approval.summary if manager else "A request"
    return (send_notice, to, f"Approval needed: request from {name_of(owner)}", "Approval needed",
            f"{name_of(owner)} is waiting for your decision.\n\n{what}\n\nOpen Approvals in NeuraDesk to approve or reject it.")


def _pool_email(db: Session, approval: ApprovalModel) -> str | None:
    """Where a request without a manager is announced: a place that someone who may decide reads."""
    to = alert_email(db, approval.org_id, desk_of(approval.intent, None))
    if approval.intent not in HR_CATEGORIES:
        return to
    first = deciders(db, approval.org_id, approval.intent, approval.requester_id).first()
    # The only HR person asks for leave: their own inbox is the wrong place.
    asks = db.get(UserModel, approval.requester_id)
    return first.email if first and asks and to == asks.email else to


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
            sent_to=name_of(people.get(a.approver_id)) if a.approver_id else pool_name(db, a),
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
    """Managers see what was sent to them; HR support and admins what they may decide; nobody their own."""
    mine = db.query(ApprovalModel).filter(
        ApprovalModel.org_id == current_user.org_id, ApprovalModel.requester_id != current_user.id)
    pool = _pool(db, current_user)
    sent = or_(ApprovalModel.approver_id == current_user.id, ApprovalModel.decided_by == current_user.id)
    mine = mine.filter(sent if pool is None else or_(sent, pool))
    waiting = mine.filter(ApprovalModel.status == "pending").order_by(ApprovalModel.created_at).limit(100).all()
    decided = mine.filter(ApprovalModel.status.in_(("approved", "rejected", "expired"))).order_by(
        ApprovalModel.decided_at.desc()).limit(_DECIDED_SHOWN).all()
    manages = pool is not None or bool(waiting or decided) or db.query(UserModel.id).filter(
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
    may_decide = approval.approver_id == current_user.id or deciders(
        db, approval.org_id, approval.intent, approval.requester_id).filter(UserModel.id == current_user.id).first()
    if not may_decide:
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
                                   "status": "pending" if req.approve else "rejected", "by_admin": True},
                 desk_of(approval.intent, None))
    return _to_responses(db, [approval])[0]


# ── Nobody decided ────────────────────────────────────────────────────────────

def handle_timeouts(db: Session) -> int:
    """Pass what a manager left undecided to HR or the admins; hand the rest to the support team."""
    now, handled = datetime.now(UTC), 0
    late = db.query(ApprovalModel).filter(
        ApprovalModel.status == "pending", ApprovalModel.expires_at < now).limit(_BATCH).all()
    for approval in late:
        ticket, owner = db.get(TicketModel, approval.ticket_id), db.get(UserModel, approval.requester_id)
        to_others = approval.approver_id and deciders(
            db, approval.org_id, approval.intent, approval.requester_id).filter(
                UserModel.id != approval.approver_id).first()
        manager_id = approval.approver_id
        still_waiting = db.query(TicketModel).filter(
            TicketModel.id == approval.ticket_id, TicketModel.status == "awaiting_approval")
        emails: list[tuple[Any, ...] | None] = []
        if to_others:
            # Only one server wins: the others no longer find this approver.
            won = db.query(ApprovalModel).filter(
                ApprovalModel.id == approval.id, ApprovalModel.status == "pending", ApprovalModel.approver_id == manager_id,
            ).update({"approver_id": None, "expires_at": now + _timeout(db, approval.org_id)}, synchronize_session=False)
            if won == 1:
                still_waiting.update({"escalation_reason": _waiting_text(pool_name(db, approval))}, synchronize_session=False)
                audit.record(db, "approval.passed_on", org_id=approval.org_id, ticket_id=approval.ticket_id)
                emails.append(_asking_email(db, approval, owner, None))
        else:
            reason = "Nobody approved this in time. Nothing has been changed; your support team will follow up."
            desk = desk_of(approval.intent, None)
            group = group_for(desk, ticket.priority if ticket else None)
            won = still_waiting.update(
                {"status": "escalated", "escalation_reason": reason, "assignee_group": group,
                 "updated_at": now}, synchronize_session=False)
            if won == 1:
                db.refresh(ticket)
                targets.start_clock(db, ticket)
                approval.status, approval.decided_at = "expired", now
                audit.record(db, "approval.expired", org_id=approval.org_id, ticket_id=approval.ticket_id)
                org = db.get(OrganizationModel, approval.org_id)
                support = alert_email(db, approval.org_id, desk)
                if support:
                    emails.append((send_escalation_alert, ticket.id, "A request for approval wasn't decided in time.",
                                   group, ticket.priority or "MEDIUM", org.name if org else "", support))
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
