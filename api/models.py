"""SQLAlchemy 2.0 ORM models and Pydantic request/response schemas."""

import asyncio
import base64
import binascii
import json
import os
import re
import uuid
from collections.abc import AsyncGenerator, Callable
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal
from weakref import WeakKeyDictionary

import anyio
from dotenv import load_dotenv
from fastapi import HTTPException
from pydantic import (
    AliasChoices,
    BaseModel,
    EmailStr,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)
from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    create_engine,
    event,
    text,
)
from sqlalchemy import true as sa_true
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.pool import QueuePool
from sqlalchemy.types import UserDefinedType

from core.config import get_settings
from core.desks import desk_of

load_dotenv()

_DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite:///./neuradesk.db")
_is_sqlite = _DATABASE_URL.startswith("sqlite")
_connect_args: dict[str, Any] = {"check_same_thread": False} if _is_sqlite else {}

# Connection pool tuning: SQLite doesn't pool; PostgreSQL benefits from explicit limits.
_pool_kwargs: dict[str, Any] = (
    {}
    if _is_sqlite
    else {
        "pool_size": int(os.getenv("DB_POOL_SIZE", "10")),
        "max_overflow": int(os.getenv("DB_MAX_OVERFLOW", "20")),
        "pool_recycle": 3600,   # avoid stale connections after 1h
        "pool_pre_ping": True,  # test connections before handing them out
    }
)
engine = create_engine(_DATABASE_URL, connect_args=_connect_args, echo=False, **_pool_kwargs)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    """Shared SQLAlchemy declarative base."""


# ── Vectors ───────────────────────────────────────────────────────────────────

class Vector(UserDefinedType[list[float]]):
    """A pgvector column on PostgreSQL. SQLite stores the same text, e.g. [0.1,-0.2]."""

    cache_ok = True

    def get_col_spec(self, **_: Any) -> str:
        """Without a fixed length: it depends on EMBED_MODEL."""
        return "VECTOR"

    def bind_processor(self, dialect: Any) -> Callable[[list[float] | None], str | None]:
        """List → text."""
        return lambda value: None if value is None else "[" + ",".join(f"{x:.7g}" for x in value) + "]"

    def result_processor(self, dialect: Any, coltype: object) -> Callable[[str | None], list[float] | None]:
        """Text → list."""
        return lambda value: None if value is None else json.loads(value)


def require_pgvector(target: Engine) -> None:
    """Stop with a clear message when this PostgreSQL doesn't come with pgvector."""
    if target.dialect.name != "postgresql":
        return
    with target.connect() as conn:
        if not conn.scalar(text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")):
            raise RuntimeError(
                "This PostgreSQL has no pgvector, which the document search needs. With Docker, run "
                "`docker compose up -d --build db` (your data stays; see DEVELOPMENT.md)."
            )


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
    # Secrets are stored encrypted (core.secretbox) and never returned by the API.
    slack_webhook_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    itsm_secret_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    support_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Tokens per day; null → ORG_DAILY_TOKEN_LIMIT, 0 → no limit. Set by the host, not by admins.
    daily_token_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Leave up to this many working days, and access to these systems (JSON list), need nobody's
    # approval. Null: everything does.
    auto_approve_leave_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    auto_approve_access: Mapped[str | None] = mapped_column(Text, nullable=True)
    approval_timeout_hours: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # {"HIGH": 4, ...}: hours until a person should have answered; see api/targets.py.
    response_hours: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Days after a ticket is closed. Null: kept.
    keep_screenshots_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    keep_tickets_days: Mapped[int | None] = mapped_column(Integer, nullable=True)


class OrgUsageModel(Base):
    """AI tokens one organisation used on one day (UTC)."""

    __tablename__ = "org_usage"

    org_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id"), primary_key=True
    )
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    ai_calls: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")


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
    # Set by an admin, e.g. "HR". Decides which restricted documents answer this person.
    team: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # Set by an admin. Approves this person's leave and access requests.
    manager_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id"), nullable=True)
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


def _desk_by_words(context: Any) -> str:
    """A new ticket is not sorted yet, but only the right team may see it."""
    row = context.get_current_parameters()
    return desk_of(row.get("category"), row.get("raw_text"))


class TicketModel(Base):
    """Persisted ticket record — created as 'pending' on POST, updated after the WS graph run."""

    __tablename__ = "tickets"
    # The queue of waiting tickets, a company's list and a person's own list.
    __table_args__ = (
        Index("ix_tickets_status_created_at", "status", "created_at"),
        Index("ix_tickets_org_id_created_at", "org_id", "created_at"),
        Index("ix_tickets_user_id_created_at", "user_id", "created_at"),
        Index("ix_tickets_due_at", "due_at"),
        Index("ix_tickets_org_id_kb_gap", "org_id", "kb_gap"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False)
    org_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("organizations.id"), nullable=True)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    # "it" or "hr": the team that may see and answer it (core/desks.py).
    desk: Mapped[str] = mapped_column(String(10), nullable=False, default=_desk_by_words, server_default="it")
    raw_image_b64: Mapped[str | None] = mapped_column(Text, nullable=True)
    channel: Mapped[str] = mapped_column(String(20), nullable=False, default="text")
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="pending")
    category: Mapped[str | None] = mapped_column(String(50), nullable=True)
    intent: Mapped[str | None] = mapped_column(String(100), nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    resolution: Mapped[str | None] = mapped_column(Text, nullable=True)
    escalation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    admin_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    assignee_group: Mapped[str | None] = mapped_column(String(50), nullable=True)
    priority: Mapped[str | None] = mapped_column(String(20), nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id"), nullable=True)
    # The admin looking after it.
    assigned_to: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id"), nullable=True)
    # When a person should have answered, when one did, and when the team was reminded.
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_response_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    overdue_alerted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The employee's answer to "Did this solve it?".
    helpful: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    image_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    trace_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # A question the documents didn't answer: True until someone deals with it, then False.
    kb_gap: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # What the next run starts from, when the ticket waits for details or an action failed
    # (JSON, see api/resume.py).
    resume: Mapped[str | None] = mapped_column(Text, nullable=True)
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


class ApprovalModel(Base):
    """One question to an approver: may NeuraDesk carry this out? (see api/approvals.py)"""

    __tablename__ = "approvals"
    __table_args__ = (
        Index("ix_approvals_org_id_status", "org_id", "status"),
        Index("ix_approvals_status_expires_at", "status", "expires_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    org_id: Mapped[str] = mapped_column(String(36), ForeignKey("organizations.id"), nullable=False)
    ticket_id: Mapped[str] = mapped_column(String(36), ForeignKey("tickets.id"), nullable=False, index=True)
    requester_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False)
    # The manager it was sent to. Null: any admin may decide.
    approver_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id"), nullable=True, index=True)
    intent: Mapped[str] = mapped_column(String(100), nullable=False)
    # What the approver reads, and exactly what is carried out after a yes (JSON).
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    snapshot: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    decided_by: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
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
    # Shown to the admin when the text seems to give instructions to the AI.
    security_warning: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Who may get answers from it: everyone, admins, or the teams in audience_teams (JSON list).
    audience: Mapped[str] = mapped_column(String(20), nullable=False, default="everyone", server_default="everyone")
    audience_teams: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class KnowledgePassageModel(Base):
    """One passage of an organisation's document with its embedding (see api/kb_search.py)."""

    __tablename__ = "kb_passages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[str] = mapped_column(String(36), ForeignKey("organizations.id"), nullable=False, index=True)
    doc_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("org_knowledge_docs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # Vectors of different models can't be compared; a document is embedded again after a change.
    model: Mapped[str] = mapped_column(String(200), nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector, nullable=False)


# No index on the vectors: a search reads only one organisation's passages, which is fast
# and exact, while an approximate index would miss results after that filter.
Index("ix_kb_passages_words", text("to_tsvector('english', content)"), postgresql_using="gin",
      _table=KnowledgePassageModel.__table__).ddl_if(dialect="postgresql")


@event.listens_for(KnowledgePassageModel.__table__, "before_create")
def _install_pgvector(_table: Any, connection: Any, **_: Any) -> None:
    """The VECTOR type comes with an extension that each database must switch on."""
    if connection.dialect.name == "postgresql":
        connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))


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


class LoginAttemptModel(Base):
    """Sign-in attempts since the last success, per email address (known or not)."""

    __tablename__ = "login_attempts"

    email: Mapped[str] = mapped_column(String(255), primary_key=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)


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
    # message, question (NeuraDesk asks the employee) or internal (never shown to the employee).
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="message", server_default="message")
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


class AuditEventModel(Base):
    """One entry of an organisation's audit log (see api/audit.py)."""

    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    # The email is copied so the entry still names the person if the account changes.
    actor_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    actor_email: Mapped[str] = mapped_column(String(255), nullable=False)
    action: Mapped[str] = mapped_column(String(50), nullable=False)
    target: Mapped[str | None] = mapped_column(String(255), nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True,
        default=lambda: datetime.now(UTC),
    )


# ── DB session dependency ─────────────────────────────────────────────────────

# A request keeps its connection from signing in to answering, and in between needs a
# worker thread. If more requests than connections arrive at once, every thread can end
# up waiting for a connection whose holder is waiting for a thread, and the server
# freezes. So requests queue here, without using a thread, and a few connections always
# stay free for the background loops.
_SPARE_CONNECTIONS = 5
_SLOT_WAIT_SECONDS = 30.0


def _slots_for(target: Engine) -> int | None:
    """How many requests may use the database at once; None when the pool has no limit."""
    pool = target.pool
    if _is_sqlite or not isinstance(pool, QueuePool) or pool._max_overflow < 0:
        return None
    capacity = pool.size() + pool._max_overflow
    return max(1, capacity - _SPARE_CONNECTIONS)


_request_slots: int | None = _slots_for(engine)
# One per event loop: a semaphore must not be shared between loops.
_gates: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = WeakKeyDictionary()


class _Slot:
    """One request's turn to use the database; giving it back twice is harmless."""

    def __init__(self, gate: asyncio.Semaphore | None) -> None:
        self._gate = gate

    def release(self) -> None:
        """Let the next request in."""
        if self._gate is not None:
            self._gate.release()
            self._gate = None


async def _take_slot() -> _Slot:
    """Wait for a turn; 503 when the server stays too busy."""
    if _request_slots is None:
        return _Slot(None)
    gate = _gates.setdefault(asyncio.get_running_loop(), asyncio.Semaphore(_request_slots))
    try:
        await asyncio.wait_for(gate.acquire(), _SLOT_WAIT_SECONDS)
    except TimeoutError as exc:
        raise HTTPException(
            status_code=503,
            detail={"error": "NeuraDesk is very busy right now. Try again in a minute.", "code": "BUSY"},
            headers={"Retry-After": "30"},
        ) from exc
    return _Slot(gate)


def release_db(db: Session) -> None:
    """Give up a request's connection and its turn before long work without the database.

    Call it on the event loop. The session may be used again for a moment afterwards.
    """
    db.close()
    slot = db.info.get("slot")
    if slot is not None:
        slot.release()


async def get_db() -> AsyncGenerator[Session, None]:
    """FastAPI dependency: yield a SQLAlchemy session, closing it on exit."""
    slot = await _take_slot()
    db = SessionLocal()
    db.info["slot"] = slot
    try:
        yield db
    finally:
        try:
            # Finish even when the client has gone, or the connection would leak.
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(db.close)
        finally:
            slot.release()


# ── Auth schemas ──────────────────────────────────────────────────────────────

class UTCResponse(BaseModel):
    """Base for response schemas: every datetime is sent as explicit UTC.

    SQLite returns timezone-naive datetimes even for ``DateTime(timezone=True)``
    columns, which serialised as e.g. ``2026-11-24T12:00:00`` with no offset.
    Browsers read that as *local* time, so tickets appeared hours old outside UTC.
    """

    @field_validator("*", mode="after")
    @classmethod
    def _assume_utc(cls, value: Any) -> Any:
        """Mark naive datetimes as UTC (the app only ever stores UTC)."""
        if isinstance(value, datetime) and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value


# Text people type: surrounding whitespace is dropped before length checks, so a
# field of only spaces counts as empty.
TrimmedStr = Annotated[str, StringConstraints(strip_whitespace=True)]

# A comma separates teams in the upload form, so a name can't contain one.
TeamName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50, pattern=r"^[^,\n]+$")]

# A system on the auto-approve list. No commas or "and": requests are split at those.
SystemName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80, pattern=r"^[^,\n]+$")]

# Largest page offset accepted. Beyond 64 bits Postgres raises instead of
# returning an empty page.
MAX_OFFSET = 1_000_000

# bcrypt only reads the first 72 bytes, so anything longer would be ignored.
MAX_PASSWORD_BYTES = 72


def check_new_password(value: str) -> str:
    """Reject a new password bcrypt would silently cut short."""
    if len(value.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise ValueError(f"Password is too long (max {MAX_PASSWORD_BYTES} characters; accents and emoji count as more)")
    return value


class RequestBody(BaseModel):
    """Base for request bodies: rejects text that Postgres cannot store."""

    @field_validator("*", mode="after")
    @classmethod
    def _no_nul(cls, value: Any) -> Any:
        """NUL is valid JSON text but crashes a Postgres insert or bcrypt."""
        if isinstance(value, str) and "\x00" in value:
            raise ValueError("Text contains a character that can't be stored (NUL)")
        return value


class EmailRequest(RequestBody):
    """Base for auth requests: emails are case-insensitive, so store/compare lowercase."""

    @field_validator("email", mode="after", check_fields=False)
    @classmethod
    def _normalise_email(cls, value: str) -> str:
        """Lower-case and trim so 'Ada@Corp.com' and 'ada@corp.com' are one account."""
        return value.strip().lower()


class RegisterRequest(EmailRequest):
    """POST /auth/register body."""

    email: EmailStr
    password: str = Field(..., min_length=8, description="8 to 72 characters")
    first_name: TrimmedStr = Field(..., min_length=1, max_length=100, description="Given name")
    last_name: TrimmedStr = Field(..., min_length=1, max_length=100, description="Family name")
    org_name: TrimmedStr | None = Field(None, min_length=2, max_length=100, description="Create a new org (caller becomes admin)")
    invite_code: str | None = Field(None, description="Join an existing org by invite code")
    org_creation_token: str | None = Field(None, description="Platform token required when ORG_CREATION_SECRET is set")

    _password_length = field_validator("password")(check_new_password)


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


class ProfileUpdateRequest(RequestBody):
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

    _password_length = field_validator("new_password")(check_new_password)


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


class OrgSettingsResponse(BaseModel):
    """GET/PATCH /orgs/settings — secrets are reported only as set or not set."""

    api_url: str | None = None
    api_secret_set: bool = False
    # connected, demo (simulated, nothing real happens) or none (requests go to a person).
    actions: Literal["connected", "demo", "none"] = "none"
    slack_connected: bool = False
    support_email: str | None = None
    # Who gets escalation emails right now (the fallback when support_email is unset).
    escalations_go_to: str | None = None
    # The same for HR tickets, and whether only HR support can see those.
    hr_escalations_go_to: str | None = None
    hr_private: bool = False
    auto_approve_leave_days: int | None = None
    auto_approve_access: list[str] = Field(default_factory=list)
    approval_timeout_hours: int
    response_hours: dict[str, int]
    keep_screenshots_days: int | None = None
    keep_tickets_days: int | None = None


class OrgSettingsUpdateRequest(RequestBody):
    """PATCH /orgs/settings body. Omitted fields stay as they are; null clears one."""

    api_url: TrimmedStr | None = Field(None, min_length=1, max_length=500)
    api_secret: TrimmedStr | None = Field(None, min_length=8, max_length=1000)
    slack_webhook_url: TrimmedStr | None = Field(None, max_length=200)
    support_email: EmailStr | None = None
    auto_approve_leave_days: int | None = Field(None, ge=1, le=get_settings().max_auto_leave_days)
    auto_approve_access: list[SystemName] | None = Field(None, max_length=50)
    approval_timeout_hours: int | None = Field(None, ge=1, le=720)
    response_hours: dict[Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"], Annotated[int, Field(ge=1, le=720)]] | None = None
    keep_screenshots_days: int | None = Field(None, ge=1, le=3650)
    keep_tickets_days: int | None = Field(None, ge=30, le=3650)

    @field_validator("slack_webhook_url")
    @classmethod
    def _is_slack(cls, value: str | None) -> str | None:
        """Only Slack's own webhook host: the server posts ticket details to it."""
        if value is not None and not re.fullmatch(r"https://hooks\.slack\.com/[A-Za-z0-9/_-]+", value):
            raise ValueError("Paste the webhook address from Slack; it starts with https://hooks.slack.com/")
        return value

    @field_validator("api_secret")
    @classmethod
    def _header_safe(cls, value: str | None) -> str | None:
        """The password travels in an HTTP header, which allows only plain characters."""
        if value is not None and not (value.isascii() and value.isprintable() and " " not in value):
            raise ValueError("The password can only contain letters, digits and symbols, without spaces")
        return value


class MemberResponse(UTCResponse):
    """Single member entry returned by GET /orgs/members."""

    id: str
    email: str
    first_name: str | None = None
    last_name: str | None = None
    role: str
    team: str | None = None
    manager_id: str | None = None
    is_active: bool = True
    created_at: datetime

    model_config = {"from_attributes": True}


class MemberUpdateRequest(RequestBody):
    """PATCH /orgs/members/{user_id} body — change role, access, team or manager (null: none)."""

    team: TeamName | None = None
    manager_id: str | None = Field(None, max_length=36)
    role: str | None = Field(None, pattern="^(admin|it_support|hr_support|member)$")
    is_active: bool | None = None


class MembersListResponse(BaseModel):
    """List of org members."""

    members: list[MemberResponse]
    total: int


# ── Ticket schemas ────────────────────────────────────────────────────────────

_MAX_TEXT_CHARS = 4_000
_MAX_IMAGE_B64_CHARS = 1_400_000  # ~1 MB decoded (~1.4 MB base64)


# First bytes of the screenshot formats the vision model and browsers can read.
_IMAGE_SIGNATURES: tuple[bytes, ...] = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a")


def _is_supported_image(raw: bytes) -> bool:
    """True for PNG, JPEG, GIF and WebP data."""
    return raw.startswith(_IMAGE_SIGNATURES) or (raw[:4] == b"RIFF" and raw[8:12] == b"WEBP")


class TicketCreateRequest(RequestBody):
    """POST /tickets body."""

    text: TrimmedStr = Field(..., min_length=1, max_length=_MAX_TEXT_CHARS, description="Free-text ticket description")
    image_b64: str | None = Field(
        None, max_length=_MAX_IMAGE_B64_CHARS, description="Base-64 encoded screenshot (max ~1 MB decoded)"
    )
    user_id: str | None = Field(None, description="Resolved from JWT — ignored if provided")

    @field_validator("image_b64")
    @classmethod
    def _image_is_readable(cls, value: str | None) -> str | None:
        """Reject attachments that aren't a screenshot we can process."""
        if not value:
            return None
        try:
            raw = base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("The screenshot isn't valid base64 data") from exc
        if not _is_supported_image(raw):
            raise ValueError("The screenshot must be a PNG, JPEG, GIF or WebP image")
        return value


class TicketApproval(UTCResponse):
    """Where the approval of a ticket's request stands."""

    status: str
    summary: str
    # The manager who was asked ("an admin" when anyone of them may decide), or who decided.
    who: str
    comment: str | None = None
    expires_at: datetime
    decided_at: datetime | None = None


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
    assigned_to: str | None = None
    assigned_to_name: str | None = None
    due_at: datetime | None = None
    # Nobody answered before due_at.
    overdue: bool = False
    helpful: bool | None = None
    can_reopen: bool = False
    approval: TicketApproval | None = None
    # For support staff only.
    desk: str | None = None
    # An action failed and can be tried again.
    can_retry: bool = False

    model_config = {"from_attributes": True}


class TicketAssignRequest(RequestBody):
    """PUT /admin/tickets/{ticket_id}/assignee body (null: nobody)."""

    user_id: str | None = Field(..., max_length=36)


class TicketSortRequest(RequestBody):
    """PATCH /admin/tickets/{ticket_id}/sorting body. Omitted fields stay as they are."""

    category: Literal["password_reset", "access_request", "software_install", "leave_approval", "incident_report",
                      "access_revoke", "account_lock", "account_delete", "unknown"] | None = None
    priority: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] | None = None
    # When omitted, a new category decides.
    desk: Literal["it", "hr"] | None = None


class StaffResponse(BaseModel):
    """Someone who answers tickets, for the "Assigned to" list."""

    id: str
    name: str
    desks: list[str]


class StaffListResponse(BaseModel):
    """GET /admin/staff: colleagues who share a desk with the caller."""

    # The caller's own desks. Without "hr", HR tickets are private to HR support.
    desks: list[str]
    staff: list[StaffResponse]
    # Team names in use, to choose who may get answers from an article.
    teams: list[str]


class TicketFeedbackRequest(RequestBody):
    """PUT /tickets/{ticket_id}/feedback body."""

    helpful: bool


class ApprovalResponse(UTCResponse):
    """One request for approval, as its approver sees it."""

    id: str
    ticket_id: str
    requester_name: str
    requester_email: str
    intent: str
    summary: str
    request_text: str
    status: str
    sent_to: str
    decided_by_name: str | None = None
    decided_at: datetime | None = None
    comment: str | None = None
    expires_at: datetime
    created_at: datetime


class ApprovalListResponse(BaseModel):
    """GET /approvals: what waits for the caller, and what was decided lately."""

    # Admins, and everyone who is somebody's manager.
    is_approver: bool
    waiting: list[ApprovalResponse]
    decided: list[ApprovalResponse]


class ApprovalDecision(RequestBody):
    """POST /approvals/{id}/decision body. A no needs a reason: the employee reads it."""

    approve: bool
    comment: TrimmedStr | None = Field(None, max_length=500)

    @model_validator(mode="after")
    def _say_why_not(self) -> "ApprovalDecision":
        if not self.approve and not self.comment:
            raise ValueError("Say why you are rejecting it. The employee will see this.")
        return self


class TicketListResponse(BaseModel):
    """Paginated list returned by GET /tickets/ and GET /admin/tickets."""

    tickets: list[TicketResponse]
    total: int
    limit: int = 20
    offset: int = 0


class TicketResolveRequest(RequestBody):
    """PATCH /admin/tickets/{ticket_id} body."""

    status: str = Field("resolved", pattern="^(resolved|escalated|pending)$")
    admin_note: TrimmedStr | None = Field(None, max_length=2000)
    # The status the admin was looking at. When someone else closed the ticket in the
    # meantime the answer is refused (409) instead of replacing theirs unseen.
    expected_status: str | None = Field(None, max_length=30)


# ── Knowledge base schemas ────────────────────────────────────────────────────

class KnowledgeAudience(RequestBody):
    """Who may get answers from a document."""

    audience: Literal["everyone", "admins", "teams"] = "everyone"
    teams: list[TeamName] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def _teams_fit_audience(self) -> "KnowledgeAudience":
        """A document for teams names at least one; other documents name none."""
        if self.audience != "teams":
            self.teams = []
        elif not self.teams:
            raise ValueError("Choose at least one team")
        else:
            self.teams = list({t.casefold(): t for t in reversed(self.teams)}.values())[::-1]
        return self


class KnowledgeDocCreate(KnowledgeAudience):
    """POST /admin/kb body."""

    title: TrimmedStr = Field(..., min_length=1, max_length=255)
    content: TrimmedStr = Field(..., min_length=10)


class GapResponse(UTCResponse):
    """A question the documents didn't answer well."""

    ticket_id: str
    question: str
    desk: str
    asked_by: str
    created_at: datetime
    # True: there was an answer, but the employee said it didn't help.
    unhelpful: bool
    # What a person replied, the start of a new article.
    reply: str | None = None


class GapListResponse(BaseModel):
    """GET /admin/kb/gaps, newest first."""

    gaps: list[GapResponse]
    total: int


class KnowledgeDocUpdate(KnowledgeAudience):
    """PATCH /admin/kb/{doc_id} body — change who may get answers from it."""

    audience: Literal["everyone", "admins", "teams"]


class KnowledgeDocResponse(UTCResponse):
    """Single org KB document."""

    id: str
    title: str
    content: str
    source_type: str | None = "manual"
    file_name: str | None = None
    security_warning: str | None = None
    audience: str = "everyone"
    teams: list[str] = Field(default_factory=list, validation_alias=AliasChoices("audience_teams", "teams"))
    created_at: datetime

    @field_validator("teams", mode="before")
    @classmethod
    def _teams_from_json(cls, value: Any) -> Any:
        """The database keeps the list as JSON text."""
        return json.loads(value) if isinstance(value, str) else value or []

    model_config = {"from_attributes": True}


class KnowledgeDocListResponse(BaseModel):
    """List of org KB documents."""

    docs: list[KnowledgeDocResponse]
    total: int


# ── Audit log schemas ─────────────────────────────────────────────────────────

class AuditEventResponse(UTCResponse):
    """One audit log entry."""

    id: int
    actor_email: str
    action: str
    target: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime

    model_config = {"from_attributes": True}

    @field_validator("detail", mode="before")
    @classmethod
    def _detail_from_json(cls, value: Any) -> Any:
        """The database keeps it as JSON text."""
        return json.loads(value) if isinstance(value, str) else value or {}


class AuditListResponse(BaseModel):
    """One page of the audit log, newest first."""

    events: list[AuditEventResponse]
    total: int


# ── Comment schemas ───────────────────────────────────────────────────────────

class CommentCreate(RequestBody):
    """Body of a message on a ticket, from the employee or an admin."""

    content: TrimmedStr = Field(..., min_length=1, max_length=2000)


class StaffCommentCreate(CommentCreate):
    """POST /admin/tickets/{ticket_id}/comments body."""

    # A note for the support team. The employee never sees it and isn't emailed.
    internal: bool = False


class CommentResponse(UTCResponse):
    """Single ticket comment."""

    id: str
    ticket_id: str
    content: str
    is_admin_note: bool
    kind: str = "message"
    # Who wrote it; for support staff only.
    author: str | None = None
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


class InviteCreateRequest(RequestBody):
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
