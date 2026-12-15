"""SQLAlchemy ORM models, shared by the API, the worker and the migrations."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Connection,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    Text,
    event,
    text,
)
from sqlalchemy import false as sa_false
from sqlalchemy import true as sa_true
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from core.db.audit_ddl import PROTECT


class Base(DeclarativeBase):
    """Shared SQLAlchemy declarative base."""


# ── ORM models ────────────────────────────────────────────────────────────────

class OrganizationModel(Base):
    """A tenant organisation — every user and ticket belongs to one."""

    __tablename__ = "organizations"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, index=True)
    invite_code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class OrgConfigModel(Base):
    """Per-org configuration — enterprise API endpoints, SMTP overrides, etc."""

    __tablename__ = "org_configs"

    org_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id"), primary_key=True
    )
    itsm_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    hr_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    iam_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    smtp_host: Mapped[str | None] = mapped_column(String(255), nullable=True)
    smtp_user: Mapped[str | None] = mapped_column(String(255), nullable=True)
    smtp_pass: Mapped[str | None] = mapped_column(String(255), nullable=True)
    smtp_port: Mapped[int | None] = mapped_column(Integer, nullable=True)
    custom_categories: Mapped[str | None] = mapped_column(Text, nullable=True)
    slack_webhook_url: Mapped[str | None] = mapped_column(String(500), nullable=True)


class UserModel(Base):
    """Registered user who submits tickets."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    first_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    org_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("organizations.id"), nullable=True, index=True
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="member")
    is_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # False once an admin deactivates the account (offboarding). Kept instead of
    # deleting so the user's ticket history and audit trail stay intact.
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=sa_true())
    otp: Mapped[str | None] = mapped_column(String(6), nullable=True)
    otp_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Failed OTP verification attempts for the current code — locks after a cap
    # to stop brute-forcing the 6-digit code. Reset whenever a new OTP is issued.
    otp_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class TicketModel(Base):
    """Persisted ticket record — created as 'pending' on POST, updated after the WS graph run."""

    __tablename__ = "tickets"
    __table_args__ = (
        CheckConstraint("kind IN ('request','question','incident')", name="ck_tickets_kind"),
        CheckConstraint("source IN ('portal','api','alert','a2a','servicenow','slack','email')", name="ck_tickets_source"),
        CheckConstraint("requester_type IN ('user','integration')", name="ck_tickets_requester_type"),
        # One open ticket per alert [C8].
        Index("ux_tickets_dedup", "org_id", "dedup_key", unique=True,
              postgresql_where=text("dedup_key IS NOT NULL AND status NOT IN ('resolved','cancelled')")),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id"), nullable=False, index=True
    )
    org_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("organizations.id"), nullable=True, index=True
    )
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    raw_image_b64: Mapped[str | None] = mapped_column(Text, nullable=True)
    channel: Mapped[str] = mapped_column(String(20), nullable=False, default="text")
    kind: Mapped[str] = mapped_column(String(12), nullable=False, default="request", server_default="request")
    source: Mapped[str] = mapped_column(String(20), nullable=False, default="portal", server_default="portal")
    requester_type: Mapped[str] = mapped_column(String(12), nullable=False, default="user", server_default="user")
    inbound_source_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("inbound_sources.id"), nullable=True
    )
    dedup_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="pending")
    category: Mapped[str | None] = mapped_column(String(50), nullable=True)
    intent: Mapped[str | None] = mapped_column(String(100), nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    resolution: Mapped[str | None] = mapped_column(Text, nullable=True)
    escalation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    admin_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    assignee_group: Mapped[str | None] = mapped_column(String(50), nullable=True)
    priority: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # The exact enterprise calls awaiting confirmation or approval (agents.state.PendingAction).
    pending_action: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    # Who gave the go-ahead for it, and when: the owner, or an admin for access requests.
    authorized_by: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id"), nullable=True)
    authorized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id"), nullable=True)
    image_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    trace_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class ActionExecutionModel(Base):
    """One enterprise action per idempotency key. See agents/executions.py."""

    __tablename__ = "action_executions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    idempotency_key: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    # Not a foreign key: the record must outlive the ticket.
    ticket_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    endpoint: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="started")  # succeeded | failed
    response: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)  # secrets removed
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        default=lambda: datetime.now(UTC), onupdate=lambda: datetime.now(UTC),
    )


class OrgKnowledgeDocModel(Base):
    """Per-org knowledge base document uploaded by the admin."""

    __tablename__ = "org_knowledge_docs"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    org_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    source_type: Mapped[str | None] = mapped_column(String(20), nullable=True, default="manual")
    file_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class InviteModel(Base):
    """Single-use invite token for joining an organisation."""

    __tablename__ = "invites"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    org_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    created_by: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False)
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    used_by_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class TokenBlocklistModel(Base):
    """Revoked JWT IDs — checked on every authenticated request to enforce logout."""

    __tablename__ = "token_blocklist"

    jti: Mapped[str] = mapped_column(String(36), primary_key=True)
    revoked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        default=lambda: datetime.now(UTC),
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class UserSessionModel(Base):
    """Active user session — one row per issued JWT, used for session listing and remote revocation."""

    __tablename__ = "user_sessions"

    jti: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        default=lambda: datetime.now(UTC),
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Where the session was signed in from — shown so users can recognise and
    # revoke devices. Display-only; never used for authorization.
    user_agent: Mapped[str | None] = mapped_column(String(300), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)


class TicketCommentModel(Base):
    """Comment or admin note attached to a ticket."""

    __tablename__ = "ticket_comments"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    ticket_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("tickets.id"), nullable=False, index=True
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id"), nullable=False
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    is_admin_note: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class AdminEventModel(Base):
    """Durable admin-dashboard event enabling cross-worker SSE fan-out.

    In-process queues only reach admins connected to the same web worker.
    Persisting each ticket event and having every /admin/stream connection poll
    this table makes the live feed correct under any number of workers.
    """

    __tablename__ = "admin_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True,
        default=lambda: datetime.now(UTC),
    )


# ── Queue and intake [P2, C8, S11] ────────────────────────────────────────────


class OutboxModel(Base):
    """A queue message, stored with the change that caused it. Written only by events/outbox.py."""

    __tablename__ = "outbox"
    __table_args__ = (
        Index("ix_outbox_unpublished", "id", postgresql_where=text("published_at IS NULL")),
        Index("ix_outbox_ticket", text("(payload ->> 'ticket_id')")),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    stream: Mapped[str] = mapped_column(String(30), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    traceparent: Mapped[str | None] = mapped_column(String(55), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ProcessedMessageModel(Base):
    """A message whose work is done, saved in the same transaction as that work."""

    __tablename__ = "processed_messages"

    consumer: Mapped[str] = mapped_column(String(30), primary_key=True)
    message_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class InboundSourceModel(Base):
    """A monitoring system allowed to send alerts. ``secret_ref`` names the secret; it never holds it."""

    __tablename__ = "inbound_sources"
    __table_args__ = (CheckConstraint("type IN ('alertmanager','grafana')", name="ck_inbound_sources_type"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    org_id: Mapped[str] = mapped_column(String(36), nullable=False)
    type: Mapped[str] = mapped_column(String(20), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    secret_ref: Mapped[str] = mapped_column(String(255), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=sa_true())


class InboundEventModel(Base):
    """One thing that came in. The unique key is the de-duplication guarantee [C8]."""

    __tablename__ = "inbound_events"
    __table_args__ = (
        CheckConstraint("outcome IN ('created','attached','duplicate','rejected')", name="ck_inbound_events_outcome"),
        # People without an organisation share the null org, so nulls must count as equal.
        Index("ux_inbound_events_key", "org_id", "source_type", "external_id", unique=True,
              postgresql_nulls_not_distinct=True),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    org_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    source_type: Mapped[str] = mapped_column(String(20), nullable=False)
    source_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    external_id: Mapped[str] = mapped_column(String(255), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    signature_ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    ticket_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    outcome: Mapped[str] = mapped_column(String(20), nullable=False)


class OrgControlsModel(Base):
    """An org's kill switch. Nothing reads it before the policy engine (B5)."""

    __tablename__ = "org_controls"

    org_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    autonomy_paused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    paused_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)


# ── Audit chain [S10]. Written only by audit/chain.py ─────────────────────────


class AuditChainHeadModel(Base):
    """The newest link of one chain: ``org:<org id>`` or ``platform``."""

    __tablename__ = "audit_chain_heads"

    chain_id: Mapped[str] = mapped_column(String(50), primary_key=True)
    seq: Mapped[int] = mapped_column(BigInteger, nullable=False)
    head_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class AuditEventModel(Base):
    """One audit event. Rows are append-only (core/db/audit_ddl.py) and hold IDs, never names or emails."""

    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ux_audit_events_chain_seq", "chain_id", "seq", unique=True),
        CheckConstraint("actor_type IN ('user','agent','integration','system')", name="ck_audit_events_actor_type"),
        Index("ix_audit_events_org_time", "org_id", "occurred_at"),
        Index("ix_audit_events_ticket", "ticket_id"),
        Index("ix_audit_events_action_time", "action", "occurred_at"),
        Index("ix_audit_events_actor_time", "actor_id", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    chain_id: Mapped[str] = mapped_column(String(50), nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # No foreign keys: deleting rows elsewhere must never touch the chain.
    org_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    actor_type: Mapped[str] = mapped_column(String(12), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(100), nullable=False)
    action: Mapped[str] = mapped_column(String(60), nullable=False)
    object_type: Mapped[str | None] = mapped_column(String(30), nullable=True)
    object_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    ticket_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    run_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    plan_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    approval_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    policy_decision_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    trace_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    hash_version: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("1"))
    prev_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    row_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)


@event.listens_for(AuditEventModel.__table__, "after_create")
def _protect_audit_tables(target: Any, connection: Connection, **_: Any) -> None:
    """``create_all`` protects the audit tables exactly as the migration does."""
    for statement in PROTECT:
        connection.execute(text(statement))
