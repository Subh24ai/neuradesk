"""Organisation management endpoints."""

import json
import secrets

import structlog
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agents.systems import available_actions
from api import audit
from api.auth import _revoke_other_sessions, get_current_user
from api.desks import HR_SUPPORT, alert_email, handlers, release
from api.models import (
    MemberResponse,
    MembersListResponse,
    MemberUpdateRequest,
    OrganizationModel,
    OrgConfigModel,
    OrgResponse,
    OrgSettingsResponse,
    OrgSettingsUpdateRequest,
    UserModel,
    get_db,
)
from api.targets import DEFAULT_APPROVAL_HOURS, response_hours
from core.desks import HR
from core.outbound import UnsafeUrlError, check_outbound_url
from core.secretbox import encrypt

log = structlog.get_logger(__name__)

org_router = APIRouter(prefix="/orgs", tags=["orgs"])


def _require_admin(user: UserModel) -> None:
    """Raise 403 if the user is not an org admin."""
    if user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error": "Admin access required", "code": "FORBIDDEN"},
        )


def has_other_active_admin(db: Session, user: UserModel) -> bool:
    """True when the user's organisation keeps an active admin without them."""
    return (
        db.query(UserModel)
        .filter(UserModel.org_id == user.org_id, UserModel.role == "admin",
                UserModel.is_active == True, UserModel.id != user.id)  # noqa: E712
        .count()
    ) > 0


_PLAIN_FIELDS = {"auto_approve_leave_days", "approval_timeout_hours", "keep_screenshots_days", "keep_tickets_days"}
_JSON_FIELDS = {"auto_approve_access", "response_hours"}


def _settings_response(db: Session, org_id: str) -> OrgSettingsResponse:
    """Describe the saved settings without revealing any secret."""
    cfg = db.get(OrgConfigModel, org_id)
    return OrgSettingsResponse(
        api_url=cfg.itsm_url if cfg else None,
        api_secret_set=bool(cfg and cfg.itsm_secret_enc),
        actions=available_actions(cfg.itsm_url if cfg else None),
        slack_connected=bool(cfg and cfg.slack_webhook_url),
        support_email=cfg.support_email if cfg else None,
        escalations_go_to=alert_email(db, org_id),
        hr_escalations_go_to=alert_email(db, org_id, HR),
        hr_private=handlers(db, org_id, HR).filter(UserModel.role == HR_SUPPORT).first() is not None,
        auto_approve_leave_days=cfg.auto_approve_leave_days if cfg else None,
        auto_approve_access=json.loads(cfg.auto_approve_access) if cfg and cfg.auto_approve_access else [],
        approval_timeout_hours=(cfg.approval_timeout_hours if cfg else None) or DEFAULT_APPROVAL_HOURS,
        response_hours=response_hours(cfg),
        keep_screenshots_days=cfg.keep_screenshots_days if cfg else None,
        keep_tickets_days=cfg.keep_tickets_days if cfg else None,
    )


def _settings_org(user: UserModel) -> str:
    """The organisation whose settings this user may manage (403/404 otherwise)."""
    _require_admin(user)
    if not user.org_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "User has no organisation", "code": "NO_ORG"},
        )
    return user.org_id


@org_router.get("/settings", response_model=OrgSettingsResponse,
                summary="Get the organisation's IT/HR system, Slack and support email (admin only)")
def get_org_settings(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrgSettingsResponse:
    """Return the caller's organisation settings. Passwords are never included."""
    return _settings_response(db, _settings_org(current_user))


@org_router.patch("/settings", response_model=OrgSettingsResponse,
                  summary="Change the organisation's IT/HR system, Slack or support email (admin only)")
def update_org_settings(
    req: OrgSettingsUpdateRequest,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrgSettingsResponse:
    """Save the given fields. Omitted fields are unchanged; null clears one."""
    org_id = _settings_org(current_user)
    sent = req.model_fields_set

    cfg = db.get(OrgConfigModel, org_id)
    if cfg is None:
        try:
            with db.begin_nested():
                db.add(OrgConfigModel(org_id=org_id))
        except IntegrityError:
            pass  # another admin created the row a moment ago
        cfg = db.get(OrgConfigModel, org_id)

    if "api_url" in sent and req.api_url is None:
        cfg.itsm_url = cfg.itsm_secret_enc = None
    elif sent & {"api_url", "api_secret"}:
        url = cfg.itsm_url
        if req.api_url is not None:
            try:
                url = check_outbound_url(req.api_url)
            except UnsafeUrlError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail={"error": str(exc), "code": "API_URL_INVALID"},
                ) from exc
        if not url:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"error": "Enter the address of your IT/HR system too", "code": "API_URL_REQUIRED"},
            )
        # A stored password belongs to the address it was entered for. Sending it
        # to a new one would let any admin read it by changing the address.
        if req.api_secret is None and (url != cfg.itsm_url or not cfg.itsm_secret_enc or "api_secret" in sent):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"error": "Enter the password for this IT/HR system", "code": "API_SECRET_REQUIRED"},
            )
        cfg.itsm_url = url
        if req.api_secret is not None:
            cfg.itsm_secret_enc = encrypt(req.api_secret)
    if "slack_webhook_url" in sent:
        cfg.slack_webhook_url = encrypt(req.slack_webhook_url) if req.slack_webhook_url else None
    if "support_email" in sent:
        cfg.support_email = req.support_email
    for field in sent & _PLAIN_FIELDS:
        setattr(cfg, field, getattr(req, field))
    for field in sent & _JSON_FIELDS:
        value = getattr(req, field)
        setattr(cfg, field, json.dumps(value) if value else None)
    # Who changed an approval or deletion rule matters later, and so does what it became.
    rules = {f: getattr(req, f) for f in sorted(sent & (_PLAIN_FIELDS | _JSON_FIELDS))}
    audit.record(db, "settings.changed", org_id=org_id, actor=current_user, fields=sorted(sent), rules=rules or None)
    db.commit()
    log.info("org.settings_updated", org_id=org_id, fields=sorted(sent), by=current_user.id)
    return _settings_response(db, org_id)


@org_router.get("/me", response_model=OrgResponse, summary="Get the caller's organisation")
def get_my_org(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrgResponse:
    """Return the organisation the caller belongs to."""
    if not current_user.org_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "User has no organisation", "code": "NO_ORG"},
        )
    org = db.get(OrganizationModel, current_user.org_id)
    if not org:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "Organisation not found", "code": "ORG_NOT_FOUND"},
        )
    return OrgResponse(
        id=org.id,
        name=org.name,
        slug=org.slug,
        invite_code=org.invite_code,
        created_at=org.created_at,
    )


@org_router.post(
    "/invite/regenerate",
    response_model=OrgResponse,
    summary="Regenerate the org invite code (admin only)",
)
def regenerate_invite(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrgResponse:
    """Issue a new invite code and invalidate the old one. Admin only."""
    _require_admin(current_user)
    if not current_user.org_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "User has no organisation", "code": "NO_ORG"},
        )
    org = db.get(OrganizationModel, current_user.org_id)
    if not org:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "Organisation not found", "code": "ORG_NOT_FOUND"},
        )
    org.invite_code = secrets.token_urlsafe(12)
    audit.record(db, "invite_code.regenerated", org_id=org.id, actor=current_user)
    db.commit()
    log.info("org.invite_regenerated", org_id=org.id)
    return OrgResponse(
        id=org.id,
        name=org.name,
        slug=org.slug,
        invite_code=org.invite_code,
        created_at=org.created_at,
    )


@org_router.get(
    "/members",
    response_model=MembersListResponse,
    summary="List all members of the caller's organisation (admin only)",
)
def list_members(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MembersListResponse:
    """Return all verified users in the same org. Admin only."""
    _require_admin(current_user)
    if not current_user.org_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "User has no organisation", "code": "NO_ORG"},
        )
    members = (
        db.query(UserModel)
        .filter(UserModel.org_id == current_user.org_id, UserModel.is_verified == True)  # noqa: E712
        .order_by(UserModel.created_at)
        .all()
    )
    return MembersListResponse(
        members=[
            MemberResponse(
                id=m.id, email=m.email, first_name=m.first_name, last_name=m.last_name,
                role=m.role, team=m.team, manager_id=m.manager_id, is_active=m.is_active, created_at=m.created_at,
            )
            for m in members
        ],
        total=len(members),
    )


@org_router.patch(
    "/members/{user_id}",
    response_model=MemberResponse,
    summary="Change a member's role or team, or deactivate/reactivate them (admin only)",
)
def update_member(
    user_id: str,
    req: MemberUpdateRequest,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MemberResponse:
    """Offboarding and role management for the caller's organisation.

    Guardrails: an admin cannot change their own role or access (avoids locking
    themselves out), and the organisation always keeps at least one active admin.
    Open tickets are taken away from people who may no longer see them.
    Deactivating someone revokes every session they hold, immediately.
    """
    _require_admin(current_user)
    member = db.get(UserModel, user_id)
    if member is None or member.org_id != current_user.org_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "Member not found", "code": "MEMBER_NOT_FOUND"},
        )
    if member.id == current_user.id and (req.role is not None or req.is_active is not None):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "You can't change your own role or access", "code": "CANNOT_MODIFY_SELF"},
        )

    new_role = req.role if req.role is not None else member.role
    new_active = req.is_active if req.is_active is not None else member.is_active
    loses_admin = member.role == "admin" and member.is_active and (new_role != "admin" or not new_active)
    if loses_admin and not has_other_active_admin(db, member):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "Your organisation needs at least one active admin", "code": "LAST_ADMIN"},
        )

    manager = db.get(UserModel, req.manager_id) if req.manager_id else None
    if req.manager_id and (manager is None or manager.org_id != member.org_id or manager.id == member.id
                           or not manager.is_active or not manager.is_verified):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"error": "Choose another active person of your organisation as manager", "code": "MANAGER_INVALID"},
        )
    old_manager = db.get(UserModel, member.manager_id) if member.manager_id else None
    if "manager_id" not in req.model_fields_set:
        manager = old_manager
    new_team = req.team if "team" in req.model_fields_set else member.team
    changes = {
        "member.role": (member.role, new_role),
        "member.team": (member.team, new_team),
        "member.manager": (old_manager.email if old_manager else None, manager.email if manager else None),
        "member.access": ("active" if member.is_active else "deactivated",
                          "active" if new_active else "deactivated"),
    }
    for action, (before, after) in changes.items():
        if before != after:
            audit.record(db, action, org_id=current_user.org_id, actor=current_user, target=member.email,
                         before=before, after=after)
    member.role, member.team, member.manager_id = new_role, new_team, manager.id if manager else None
    deactivating = member.is_active and not new_active
    member.is_active = new_active
    release(db, member.org_id)
    revoked = _revoke_other_sessions(db, member.id, keep_jti=None) if deactivating else 0
    db.commit()
    log.info("org.member_updated", org_id=current_user.org_id, member_id=member.id,
             role=member.role, is_active=member.is_active, sessions_revoked=revoked, by=current_user.id)
    return MemberResponse(
        id=member.id, email=member.email, first_name=member.first_name, last_name=member.last_name,
        role=member.role, team=member.team, manager_id=member.manager_id, is_active=member.is_active, created_at=member.created_at,
    )
