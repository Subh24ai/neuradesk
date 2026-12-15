"""Organisation management endpoints."""

import secrets
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from api.auditing import record
from api.auth import _revoke_other_sessions, get_current_user
from api.models import (
    MemberResponse,
    MembersListResponse,
    MemberUpdateRequest,
    OrganizationModel,
    OrgResponse,
    UserModel,
    get_db,
)

log = structlog.get_logger(__name__)

org_router = APIRouter(prefix="/orgs", tags=["orgs"])


def _require_admin(user: UserModel) -> None:
    """Raise 403 if the user is not an org admin."""
    if user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error": "Admin access required", "code": "FORBIDDEN"},
        )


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
    record(db, current_user, "org.invite_regenerated", object_type="org", object_id=org.id)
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
                role=m.role, is_active=m.is_active, created_at=m.created_at,
            )
            for m in members
        ],
        total=len(members),
    )


@org_router.patch(
    "/members/{user_id}",
    response_model=MemberResponse,
    summary="Change a member's role or deactivate/reactivate them (admin only)",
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
    Deactivating someone revokes every session they hold, immediately.
    """
    _require_admin(current_user)
    member = db.get(UserModel, user_id)
    if member is None or member.org_id != current_user.org_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "Member not found", "code": "MEMBER_NOT_FOUND"},
        )
    if member.id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "You can't change your own role or access", "code": "CANNOT_MODIFY_SELF"},
        )

    new_role = req.role if req.role is not None else member.role
    new_active = req.is_active if req.is_active is not None else member.is_active
    loses_admin = member.role == "admin" and member.is_active and (new_role != "admin" or not new_active)
    if loses_admin:
        other_admins = (
            db.query(UserModel)
            .filter(UserModel.org_id == current_user.org_id, UserModel.role == "admin",
                    UserModel.is_active == True, UserModel.id != member.id)  # noqa: E712
            .count()
        )
        if other_admins == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"error": "Your organisation needs at least one active admin", "code": "LAST_ADMIN"},
            )

    old_role, member.role = member.role, new_role
    was_active = member.is_active
    deactivating = was_active and not new_active
    member.is_active = new_active
    revoked = _revoke_other_sessions(db, member.id, keep_jti=None) if deactivating else 0
    changes: list[tuple[str, dict[str, Any]]] = []
    if new_role != old_role:
        changes.append(("role.granted" if new_role == "admin" else "role.revoked", {"role": "admin"}))
    if new_active != was_active:
        changes.append(("user.reactivated" if new_active else "user.deactivated", {"sessions_ended": revoked}))
    for action, data in changes:
        record(db, current_user, action, object_type="user", object_id=member.id, data=data)
    db.commit()
    log.info("org.member_updated", org_id=current_user.org_id, member_id=member.id,
             role=member.role, is_active=member.is_active, sessions_revoked=revoked, by=current_user.id)
    return MemberResponse(
        id=member.id, email=member.email, first_name=member.first_name, last_name=member.last_name,
        role=member.role, is_active=member.is_active, created_at=member.created_at,
    )
