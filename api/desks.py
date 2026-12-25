"""Who may see and handle which tickets.

IT support staff handle IT tickets, HR support staff handle HR tickets. Admins handle both
until the organisation has someone in HR support: from then on HR tickets, and approvals
of leave, are only for HR. Without anyone in HR support nobody would see them, so they go
back to the admins.
"""

from __future__ import annotations

from sqlalchemy.orm import Query, Session

from api.models import OrgConfigModel, TicketModel, UserModel
from core.desks import CLOSED, DESKS, HR, HR_CATEGORIES, IT

ADMIN, IT_SUPPORT, HR_SUPPORT = "admin", "it_support", "hr_support"
STAFF: frozenset[str] = frozenset({ADMIN, IT_SUPPORT, HR_SUPPORT})


def _active(db: Session, org_id: str, *roles: str) -> Query[UserModel]:
    """People with one of these roles who can sign in, longest-standing first."""
    return db.query(UserModel).filter(
        UserModel.org_id == org_id, UserModel.role.in_(roles),
        UserModel.is_active == True, UserModel.is_verified == True,  # noqa: E712
    ).order_by(UserModel.created_at)


def _hr_roles(db: Session, org_id: str) -> tuple[str, ...]:
    return (HR_SUPPORT,) if _active(db, org_id, HR_SUPPORT).first() else (ADMIN,)


def handlers(db: Session, org_id: str, desk: str) -> Query[UserModel]:
    """Everyone who may see and answer the tickets of a desk."""
    return _active(db, org_id, *(_hr_roles(db, org_id) if desk == HR else (ADMIN, IT_SUPPORT)))


def desks_of(db: Session, user: UserModel) -> tuple[str, ...]:
    """The desks whose tickets this person handles; empty for everyone else."""
    if not user.org_id or not user.is_active:
        return ()
    if user.role == ADMIN:
        return DESKS if _hr_roles(db, user.org_id) == (ADMIN,) else (IT,)
    return {IT_SUPPORT: (IT,), HR_SUPPORT: (HR,)}.get(user.role, ())


def handles(db: Session, user: UserModel | None, org_id: str | None, desk: str) -> bool:
    """May this person see tickets of that desk in that organisation?"""
    return user is not None and user.org_id == org_id and desk in desks_of(db, user)


def deciders(db: Session, org_id: str, intent: str, requester_id: str) -> Query[UserModel]:
    """Who may approve a request besides the employee's manager; never the employee.

    Leave is for HR support, everything else for admins. When the only HR person asks for
    leave, the admins decide.
    """
    admins = _active(db, org_id, ADMIN).filter(UserModel.id != requester_id)
    if intent not in HR_CATEGORIES:
        return admins
    hr = _active(db, org_id, HR_SUPPORT).filter(UserModel.id != requester_id)
    return hr if hr.first() else admins


def alert_email(db: Session, org_id: str, desk: str = IT) -> str | None:
    """Where alerts about a desk's tickets go.

    HR: the longest-standing HR support person, if there is one; the shared support address
    could be read by anyone. Otherwise the organisation's support address, else its
    longest-standing active admin. Never the platform-wide SUPPORT_EMAIL: one company's
    tickets must not reach another's inbox.
    """
    if desk == HR and (hr := _active(db, org_id, HR_SUPPORT).first()):
        return hr.email
    cfg = db.get(OrgConfigModel, org_id)
    if cfg and cfg.support_email:
        return cfg.support_email
    admin = _active(db, org_id, ADMIN).first()
    return admin.email if admin else None


def release(db: Session, org_id: str) -> None:
    """Take open tickets away from people who may no longer see them (the caller commits)."""
    db.flush()
    rows = db.query(TicketModel, UserModel).join(UserModel, TicketModel.assigned_to == UserModel.id).filter(
        TicketModel.org_id == org_id, TicketModel.status.notin_(CLOSED))
    for ticket, person in rows.all():
        if not handles(db, person, org_id, ticket.desk):
            ticket.assigned_to = None
