"""Pydantic request and response schemas.

The ORM models live in ``core/db/models.py``; they are re-exported here for v1 imports.
"""

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, EmailStr, Field, field_validator

from core.db.models import (
    ActionExecutionModel,
    AdminEventModel,
    Base,
    InviteModel,
    OrganizationModel,
    OrgConfigModel,
    OrgKnowledgeDocModel,
    TicketCommentModel,
    TicketModel,
    TokenBlocklistModel,
    UserModel,
    UserSessionModel,
)
from core.db.session import engine, get_db

__all__ = [
    "Base", "engine", "get_db",
    "ActionExecutionModel", "AdminEventModel", "InviteModel", "OrgConfigModel", "OrgKnowledgeDocModel", "OrganizationModel", "TicketCommentModel", "TicketModel", "TokenBlocklistModel", "UserModel", "UserSessionModel",
]

# ── Auth schemas ──────────────────────────────────────────────────────────────

class UTCResponse(BaseModel):
    """Base for response schemas: every datetime is sent as explicit UTC.

    A timezone-naive datetime would be serialised as e.g. ``2026-11-24T12:00:00`` with no offset.
    Browsers read that as *local* time, so tickets appeared hours old outside UTC.
    """

    @field_validator("*", mode="after")
    @classmethod
    def _assume_utc(cls, value: Any) -> Any:
        """Mark naive datetimes as UTC (the app only ever stores UTC)."""
        if isinstance(value, datetime) and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value


class EmailRequest(BaseModel):
    """Base for auth requests: emails are case-insensitive, so store/compare lowercase."""

    @field_validator("email", mode="after", check_fields=False)
    @classmethod
    def _normalise_email(cls, value: str) -> str:
        """Lower-case and trim so 'Ada@Corp.com' and 'ada@corp.com' are one account."""
        return value.strip().lower()


class RegisterRequest(EmailRequest):
    """POST /auth/register body."""

    email: EmailStr
    password: str = Field(..., min_length=8, description="Minimum 8 characters")
    first_name: str = Field(..., min_length=1, max_length=100, description="Given name")
    last_name: str = Field(..., min_length=1, max_length=100, description="Family name")
    org_name: str | None = Field(None, min_length=2, max_length=100, description="Create a new org (caller becomes admin)")
    invite_code: str | None = Field(None, description="Join an existing org by invite code")
    org_creation_token: str | None = Field(None, description="Platform token required when ORG_CREATION_SECRET is set")


class LoginRequest(EmailRequest):
    """POST /auth/login body."""

    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    """Returned on successful login or OTP verification."""

    access_token: str
    token_type: str = "bearer"


class PasswordChangedResponse(TokenResponse):
    """Returned by POST /auth/change-password."""

    other_sessions_signed_out: int = 0


class ProfileUpdateRequest(BaseModel):
    """PATCH /auth/me body."""

    first_name: str = Field(..., min_length=1, max_length=100)
    last_name: str = Field(..., min_length=1, max_length=100)


class UserResponse(UTCResponse):
    """Public user representation (no password hash)."""

    id: str
    email: str
    role: str
    created_at: datetime

    model_config = {"from_attributes": True}


class OtpVerifyRequest(EmailRequest):
    """POST /auth/verify-otp body."""

    email: EmailStr
    otp: str = Field(..., min_length=6, max_length=6, pattern=r"^\d{6}$")


class OtpResendRequest(EmailRequest):
    """POST /auth/resend-otp body."""

    email: EmailStr


class ForgotPasswordRequest(EmailRequest):
    """POST /auth/forgot-password body."""

    email: EmailStr


class ResetPasswordRequest(EmailRequest):
    """POST /auth/reset-password body."""

    email: EmailStr
    otp: str = Field(..., min_length=6, max_length=6, pattern=r"^\d{6}$")
    new_password: str = Field(..., min_length=8)


class OtpSentResponse(BaseModel):
    """Returned when an OTP email is dispatched successfully."""

    message: str
    email: str
    dev_otp: str | None = None  # populated only in development when SMTP is not configured


# ── Org schemas ───────────────────────────────────────────────────────────────

class OrgResponse(UTCResponse):
    """Public org representation returned by /orgs/me."""

    id: str
    name: str
    slug: str
    invite_code: str
    created_at: datetime

    model_config = {"from_attributes": True}


class MemberResponse(UTCResponse):
    """Single member entry returned by GET /orgs/members."""

    id: str
    email: str
    first_name: str | None = None
    last_name: str | None = None
    role: str
    is_active: bool = True
    created_at: datetime

    model_config = {"from_attributes": True}


class MemberUpdateRequest(BaseModel):
    """PATCH /orgs/members/{user_id} body — change role and/or access."""

    role: str | None = Field(None, pattern="^(admin|member)$")
    is_active: bool | None = None


class MembersListResponse(BaseModel):
    """List of org members."""

    members: list[MemberResponse]
    total: int


# ── Ticket schemas ────────────────────────────────────────────────────────────

_MAX_TEXT_CHARS = 4_000
_MAX_IMAGE_B64_CHARS = 1_400_000  # ~1 MB decoded (~1.4 MB base64)


class TicketCreateRequest(BaseModel):
    """POST /tickets body."""

    text: str = Field(..., min_length=1, max_length=_MAX_TEXT_CHARS, description="Free-text ticket description")
    image_b64: str | None = Field(
        None, max_length=_MAX_IMAGE_B64_CHARS, description="Base-64 encoded screenshot (max ~1 MB decoded)"
    )
    user_id: str | None = Field(None, description="Resolved from JWT — ignored if provided")


class TicketResponse(UTCResponse):
    """Single ticket returned by POST /tickets and GET /tickets/{id}."""

    ticket_id: str
    status: str
    raw_text: str | None = None
    category: str | None = None
    confidence: float | None = None
    resolution: str | None = None
    escalation_reason: str | None = None
    admin_note: str | None = None
    assignee_group: str | None = None
    priority: str | None = None
    user_email: str | None = None
    image_url: str | None = None
    trace_url: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class TicketListResponse(BaseModel):
    """Paginated list returned by GET /tickets/ and GET /admin/tickets."""

    tickets: list[TicketResponse]
    total: int
    limit: int = 20
    offset: int = 0


class TicketResolveRequest(BaseModel):
    """PATCH /admin/tickets/{ticket_id} body."""

    status: str = Field("resolved", pattern="^(resolved|escalated|pending)$")
    admin_note: str | None = Field(None, max_length=2000)


# ── Knowledge base schemas ────────────────────────────────────────────────────

class KnowledgeDocCreate(BaseModel):
    """POST /admin/kb body."""

    title: str = Field(..., min_length=1, max_length=255)
    content: str = Field(..., min_length=10)


class KnowledgeDocResponse(UTCResponse):
    """Single org KB document."""

    id: str
    title: str
    content: str
    source_type: str | None = "manual"
    file_name: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class KnowledgeDocListResponse(BaseModel):
    """List of org KB documents."""

    docs: list[KnowledgeDocResponse]
    total: int


# ── Comment schemas ───────────────────────────────────────────────────────────

class CommentCreate(BaseModel):
    """POST /admin/tickets/{id}/comments body."""

    content: str = Field(..., min_length=1, max_length=2000)


class CommentResponse(UTCResponse):
    """Single ticket comment."""

    id: str
    ticket_id: str
    content: str
    is_admin_note: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class CommentListResponse(BaseModel):
    """List of ticket comments."""

    comments: list[CommentResponse]
    total: int


# ── Invite schemas ────────────────────────────────────────────────────────────

class SessionResponse(UTCResponse):
    """Single active session returned by GET /auth/sessions."""

    jti: str
    created_at: datetime
    expires_at: datetime
    is_current: bool
    user_agent: str | None = None
    ip_address: str | None = None

    model_config = {"from_attributes": True}


class SessionListResponse(BaseModel):
    """List of active sessions returned by GET /auth/sessions."""

    sessions: list[SessionResponse]
    total: int


class InviteCreateRequest(BaseModel):
    """POST /admin/invites body."""

    note: str | None = Field(None, max_length=200, description="Optional label for this invite (e.g. 'For Alice from Marketing')")
    expires_days: int = Field(7, ge=1, le=365, description="Days until the invite expires")


class InviteResponse(UTCResponse):
    """Single invite returned by the admin invite endpoints."""

    id: str
    code: str
    note: str | None = None
    used_at: datetime | None = None
    used_by_email: str | None = None
    expires_at: datetime | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class InviteListResponse(BaseModel):
    """List of invites for an organisation."""

    invites: list[InviteResponse]
    total: int
