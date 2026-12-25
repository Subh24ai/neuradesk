"""Who in an organisation can be told or asked."""

from __future__ import annotations

from sqlalchemy.orm import Query, Session

from api.models import OrgConfigModel, UserModel


def active_admins(db: Session, org_id: str) -> Query[UserModel]:
    """Admins who can sign in, longest-standing first."""
    return db.query(UserModel).filter(
        UserModel.org_id == org_id, UserModel.role == "admin",
        UserModel.is_active == True, UserModel.is_verified == True,  # noqa: E712
    ).order_by(UserModel.created_at)


def escalation_email(db: Session, org_id: str) -> str | None:
    """Where an organisation's escalation alerts go.

    Its own support address, else its longest-standing active admin. Never the
    platform-wide SUPPORT_EMAIL: one company's tickets must not reach another's inbox.
    """
    cfg = db.get(OrgConfigModel, org_id)
    if cfg and cfg.support_email:
        return cfg.support_email
    admin = active_admins(db, org_id).first()
    return admin.email if admin else None
