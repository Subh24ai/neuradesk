"""Admin-only endpoints — org-wide ticket views, resolution, comments, knowledge base, and invites."""

import asyncio
import codecs
import io
import json
import secrets
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
    status,
)
from fastapi.responses import StreamingResponse
from pydantic import ValidationError
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from api import audit
from api.auth import (
    STREAM_SCOPE,
    STREAM_TOKEN_TTL_SECONDS,
    _decode_token,
    create_stream_token,
    get_current_user,
)
from api.email import send_admin_reply, send_notice
from api.kb_search import index_after_upload
from api.models import (
    MAX_OFFSET,
    AuditEventModel,
    AuditEventResponse,
    AuditListResponse,
    CommentCreate,
    CommentListResponse,
    CommentResponse,
    InviteCreateRequest,
    InviteListResponse,
    InviteModel,
    InviteResponse,
    KnowledgeAudience,
    KnowledgeDocCreate,
    KnowledgeDocListResponse,
    KnowledgeDocResponse,
    KnowledgeDocUpdate,
    KnowledgePassageModel,
    OrgKnowledgeDocModel,
    TicketAssignRequest,
    TicketCommentModel,
    TicketListResponse,
    TicketModel,
    TicketResolveRequest,
    TicketResponse,
    UserModel,
    get_db,
)
from api.org_contacts import active_admins
from api.row_security import limit_to_org
from api.targets import person_answered, start_clock
from api.ticket_view import name_of, to_response, to_responses
from api.usage import usage_summary
from core.security import scan_document

log = structlog.get_logger(__name__)

admin_router = APIRouter(prefix="/admin", tags=["admin"])

# ── SSE state ─────────────────────────────────────────────────────────────────
# Events are persisted to the admin_events table and polled by each SSE
# connection, so the dashboard feed is correct across multiple web workers
# (in-process queues would only reach admins on the same worker).

_SSE_POLL_SECONDS: float = 1.5
# Delete delivered events older than this on publish so the table stays small.
_SSE_EVENT_TTL_SECONDS: int = 3600


def _publish_sse(org_id: str, event_data: dict) -> None:
    """Persist a ticket event for org_id so every admin SSE connection sees it.

    Opens a short-lived session and never raises — ticket processing must not
    fail because the dashboard feed is unavailable.
    """
    from api.models import AdminEventModel, SessionLocal

    db = SessionLocal()
    limit_to_org(db, org_id)
    try:
        db.add(AdminEventModel(org_id=org_id, payload=json.dumps(event_data)))
        # Opportunistic prune of old, already-delivered events.
        cutoff = datetime.now(UTC) - timedelta(seconds=_SSE_EVENT_TTL_SECONDS)
        db.query(AdminEventModel).filter(AdminEventModel.created_at < cutoff).delete()
        db.commit()
    except Exception:
        db.rollback()
        log.warning("admin.sse.publish_failed", org_id=org_id)
    finally:
        db.close()


def _require_admin(user: UserModel) -> None:
    """Raise 403 if the user is not an org admin."""
    if user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error": "Admin access required", "code": "FORBIDDEN"},
        )


# ── Ticket list & stats ───────────────────────────────────────────────────────

def _overdue() -> tuple[Any, ...]:
    """Tickets that wait for a person longer than their response target."""
    return (TicketModel.status == "escalated", TicketModel.first_response_at.is_(None),
            TicketModel.due_at < datetime.now(UTC))


@admin_router.get(
    "/tickets",
    response_model=TicketListResponse,
    summary="List all tickets in the organisation (admin only)",
)
def list_org_tickets(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0, le=MAX_OFFSET),
    status_filter: str | None = Query(
        None, alias="status", max_length=120,
        description="Comma-separated statuses to include",
    ),
    assigned: str | None = Query(None, pattern="^(me|nobody)$", description="Tickets assigned to the caller, or to nobody"),
    overdue: bool = Query(False, description="Only tickets nobody answered in time"),
    search: str | None = Query(
        None, alias="q", max_length=200,
        description="Search request text, resolution, category, or the employee's email",
    ),
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TicketListResponse:
    """Return org-wide tickets ordered by newest first. Admin only."""
    _require_admin(current_user)
    if not current_user.org_id:
        raise HTTPException(status_code=404, detail={"code": "NO_ORG"})

    q = db.query(TicketModel).filter(TicketModel.org_id == current_user.org_id)
    statuses = [x.strip() for x in (status_filter or "").split(",") if x.strip()]
    if statuses:
        q = q.filter(TicketModel.status.in_(statuses))
    if assigned:
        q = q.filter(TicketModel.assigned_to == (current_user.id if assigned == "me" else None))
    if overdue:
        q = q.filter(*_overdue())
    term = (search or "").strip()
    if term:
        like = "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        matching_users = db.query(UserModel.id).filter(
            UserModel.org_id == current_user.org_id, UserModel.email.ilike(like, escape="\\")
        )
        q = q.filter(or_(
            TicketModel.raw_text.ilike(like, escape="\\"),
            TicketModel.resolution.ilike(like, escape="\\"),
            TicketModel.category.ilike(like, escape="\\"),
            TicketModel.user_id.in_(matching_users),
        ))

    total = q.count()
    rows = q.order_by(TicketModel.created_at.desc()).offset(offset).limit(limit).all()
    return TicketListResponse(
        tickets=to_responses(db, rows, for_admin=True),
        total=total,
        limit=limit,
        offset=offset,
    )


def _feedback(db: Session, org_id: str) -> dict[str, Any]:
    """Employees' answers to "Did this solve it?": in total, and per kind of request, worst first."""
    rows = db.query(TicketModel.category, TicketModel.helpful, func.count()).filter(
        TicketModel.org_id == org_id, TicketModel.helpful.isnot(None),
    ).group_by(TicketModel.category, TicketModel.helpful)
    kinds: dict[str, dict[str, Any]] = {}
    for category, helpful, n in rows:
        kind = kinds.setdefault(category or "unknown", {"category": category or "unknown", "yes": 0, "no": 0})
        kind["yes" if helpful else "no"] += n
    return {"yes": sum(k["yes"] for k in kinds.values()), "no": sum(k["no"] for k in kinds.values()),
            "by_category": sorted(kinds.values(), key=lambda k: (-k["no"], k["category"]))}


@admin_router.get("/stats", summary="Aggregate ticket statistics for the organisation (admin only)")
def org_stats(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Return resolved/escalated/pending counts for the org."""
    _require_admin(current_user)
    if not current_user.org_id:
        raise HTTPException(status_code=404, detail={"code": "NO_ORG"})

    def _count(s: str) -> int:
        return (
            db.query(TicketModel)
            .filter(TicketModel.org_id == current_user.org_id, TicketModel.status == s)
            .count()
        )

    total = db.query(TicketModel).filter(TicketModel.org_id == current_user.org_id).count()
    resolved_q = db.query(TicketModel).filter(
        TicketModel.org_id == current_user.org_id, TicketModel.status == "resolved"
    )
    human_resolved = resolved_q.filter(TicketModel.resolved_by.isnot(None)).count()
    resolved = resolved_q.count()
    return {
        "total": total,
        "resolved": resolved,
        # Resolved by the agents with no admin involvement vs. by an admin.
        "auto_resolved": resolved - human_resolved,
        "human_resolved": human_resolved,
        "processing": _count("processing"),
        "escalated": _count("escalated"),
        "pending": _count("pending"),
        "failed": _count("failed"),
        "awaiting_confirmation": _count("awaiting_confirmation"),
        "cancelled": _count("cancelled"),
        "awaiting_approval": _count("awaiting_approval"),
        "rejected": _count("rejected"),
        "overdue": db.query(TicketModel).filter(TicketModel.org_id == current_user.org_id, *_overdue()).count(),
        "mine": db.query(TicketModel).filter(
            TicketModel.org_id == current_user.org_id, TicketModel.status == "escalated",
            TicketModel.assigned_to == current_user.id).count(),
        "feedback": _feedback(db, current_user.org_id),
    }


@admin_router.get("/usage", summary="AI usage of the organisation and its daily limit (admin only)")
def org_ai_usage(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Tokens used today and this month, and the daily limit (0 = no limit)."""
    _require_admin(current_user)
    if not current_user.org_id:
        raise HTTPException(status_code=404, detail={"code": "NO_ORG"})
    return usage_summary(db, current_user.org_id)


# ── Telling the employee ──────────────────────────────────────────────────────


def _send_admin_reply_safely(email: str, ticket_id: str, message: str | None, resolved: bool) -> None:
    """Send the email; a delivery problem is logged and never fails the admin's request."""
    try:
        send_admin_reply(email, ticket_id, message, resolved=resolved)
    except Exception as exc:
        log.warning("admin.reply_email_failed", ticket_id=ticket_id, error=str(exc))


def _email_owner(
    tasks: BackgroundTasks, db: Session, ticket: TicketModel, admin: UserModel,
    message: str | None, *, resolved: bool,
) -> None:
    """Email the ticket's owner after the response is sent (not for an admin's own ticket)."""
    owner = db.get(UserModel, ticket.user_id)
    if owner is None or not owner.is_active or owner.id == admin.id:
        return
    tasks.add_task(_send_admin_reply_safely, owner.email, ticket.id, message, resolved)


# ── Ticket resolution ─────────────────────────────────────────────────────────

def _already_closed(db: Session, ticket: TicketModel, admin: UserModel) -> str:
    """Say who closed the ticket while ``admin`` was writing, and what the employee was told."""
    if ticket.status == "cancelled":
        return "The employee cancelled this request while you were writing. Your reply was not sent."
    closer = db.get(UserModel, ticket.resolved_by) if ticket.resolved_by else None
    if closer is None:
        who = "NeuraDesk"
    elif closer.id == admin.id:
        who = "You"
    else:
        who = name_of(closer)
    said = f" The employee was told: “{ticket.resolution}”" if ticket.resolution else ""
    return f"{who} already resolved this ticket. Your reply was not sent.{said}"


@admin_router.patch(
    "/tickets/{ticket_id}",
    response_model=TicketResponse,
    summary="Manually resolve or update a ticket (admin only)",
)
def resolve_ticket(
    ticket_id: str,
    req: TicketResolveRequest,
    tasks: BackgroundTasks,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TicketResponse:
    """Set a ticket's status and reply. The employee is emailed when it is resolved or the reply is new.

    Returns 409 when ``expected_status`` is given and someone else closed the ticket first.
    """
    _require_admin(current_user)

    # Locked until the commit, so two admins answering at once are handled one after the other.
    ticket = db.get(TicketModel, ticket_id, with_for_update=True)
    if not ticket or ticket.org_id != current_user.org_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "Ticket not found", "code": "TICKET_NOT_FOUND"},
        )
    if ticket.status == "awaiting_approval":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error": "This request waits for approval. Decide on it under Approvals.", "code": "APPROVAL_PENDING"},
        )
    if (
        req.expected_status is not None
        and ticket.status != req.expected_status
        and ticket.status in ("resolved", "cancelled")
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error": _already_closed(db, ticket, current_user), "code": "TICKET_CHANGED"},
        )

    newly_resolved = req.status == "resolved" and ticket.status != "resolved"
    new_reply = bool(req.admin_note) and req.admin_note != ticket.admin_note
    if req.status == "escalated" and ticket.status != "escalated":
        start_clock(db, ticket)
    ticket.status = req.status
    if newly_resolved or new_reply:
        person_answered(ticket)
        ticket.helpful = None  # their opinion was about the previous answer
    if req.admin_note:
        ticket.admin_note = req.admin_note
        if req.status == "resolved":
            # The admin's reply is the final word. An escalated ticket may carry
            # the agents' draft answer (which the system chose not to trust) —
            # it must never outrank what a human decided.
            ticket.resolution = req.admin_note
    ticket.resolved_by = current_user.id
    ticket.updated_at = datetime.now(UTC)
    owner = db.get(UserModel, ticket.user_id)
    audit.record(db, "ticket.updated", org_id=ticket.org_id, actor=current_user,
                 target=owner.email if owner else None, ticket_id=ticket.id, status=req.status,
                 replied=new_reply or None)
    db.commit()
    db.refresh(ticket)

    if newly_resolved or new_reply:
        _email_owner(tasks, db, ticket, current_user, req.admin_note, resolved=req.status == "resolved")
    # The other admins' lists update by themselves, so nobody starts on a ticket that is done.
    _publish_sse(ticket.org_id, {"ticket_id": ticket.id, "status": ticket.status, "by_admin": True})
    log.info("admin.ticket_resolved", ticket_id=ticket_id, status=req.status, admin=current_user.id)
    return to_response(db, ticket, for_admin=True)


@admin_router.put(
    "/tickets/{ticket_id}/assignee",
    response_model=TicketResponse,
    summary="Give a ticket to an admin, or to nobody (admin only)",
)
def assign_ticket(
    ticket_id: str,
    req: TicketAssignRequest,
    tasks: BackgroundTasks,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TicketResponse:
    """Only admins can answer tickets, so only an active admin can be chosen. They are emailed."""
    _require_admin(current_user)
    ticket = db.get(TicketModel, ticket_id, with_for_update=True)
    if not ticket or ticket.org_id != current_user.org_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "Ticket not found", "code": "TICKET_NOT_FOUND"},
        )
    person = active_admins(db, ticket.org_id).filter(UserModel.id == req.user_id).first() if req.user_id else None
    if req.user_id and person is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"error": "Choose an active admin of your organisation", "code": "ASSIGNEE_INVALID"},
        )
    if ticket.assigned_to != req.user_id:
        ticket.assigned_to = req.user_id
        audit.record(db, "ticket.assigned", org_id=ticket.org_id, actor=current_user,
                     target=person.email if person else None, ticket_id=ticket_id)
        if person and person.id != current_user.id:
            tasks.add_task(_send_assigned_safely, person.email, name_of(current_user), ticket_id)
        db.commit()
        _publish_sse(ticket.org_id, {"ticket_id": ticket_id, "status": ticket.status, "by_admin": True})
    return to_response(db, ticket, for_admin=True)


def _send_assigned_safely(email: str, by: str, ticket_id: str) -> None:
    """A mail problem is logged and never fails the admin's request."""
    try:
        send_notice(email, f"Ticket #{ticket_id[:8]} was assigned to you", "Assigned to you",
                    f"{by} assigned ticket #{ticket_id[:8]} to you.\n\nOpen the admin dashboard in NeuraDesk to answer it.")
    except Exception as exc:
        log.warning("admin.assigned_email_failed", ticket_id=ticket_id, error=type(exc).__name__)


# ── Ticket comments ───────────────────────────────────────────────────────────

@admin_router.post(
    "/tickets/{ticket_id}/comments",
    response_model=CommentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add an admin note/comment to a ticket",
)
def add_comment(
    ticket_id: str,
    req: CommentCreate,
    tasks: BackgroundTasks,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CommentResponse:
    """Attach a note to a ticket. The ticket owner can see it and is emailed."""
    _require_admin(current_user)

    ticket = db.get(TicketModel, ticket_id)
    if not ticket or ticket.org_id != current_user.org_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "Ticket not found", "code": "TICKET_NOT_FOUND"},
        )

    comment = TicketCommentModel(
        ticket_id=ticket_id,
        user_id=current_user.id,
        content=req.content,
        is_admin_note=True,
    )
    db.add(comment)
    person_answered(ticket)
    owner = db.get(UserModel, ticket.user_id)
    audit.record(db, "ticket.comment", org_id=ticket.org_id, actor=current_user,
                 target=owner.email if owner else None, ticket_id=ticket_id)
    db.commit()
    db.refresh(comment)
    _email_owner(tasks, db, ticket, current_user, comment.content, resolved=False)
    log.info("admin.comment_added", ticket_id=ticket_id, comment_id=comment.id)
    return CommentResponse(
        id=comment.id,
        ticket_id=comment.ticket_id,
        content=comment.content,
        is_admin_note=comment.is_admin_note,
        created_at=comment.created_at,
    )


@admin_router.get(
    "/tickets/{ticket_id}/comments",
    response_model=CommentListResponse,
    summary="List all comments on a ticket (admin only)",
)
def list_comments(
    ticket_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CommentListResponse:
    """Return all comments on a ticket, newest first."""
    _require_admin(current_user)

    ticket = db.get(TicketModel, ticket_id)
    if not ticket or ticket.org_id != current_user.org_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "Ticket not found", "code": "TICKET_NOT_FOUND"},
        )

    rows = (
        db.query(TicketCommentModel)
        .filter(TicketCommentModel.ticket_id == ticket_id)
        .order_by(TicketCommentModel.created_at.asc())
        .all()
    )
    comments = [
        CommentResponse(
            id=c.id, ticket_id=c.ticket_id, content=c.content,
            is_admin_note=c.is_admin_note, created_at=c.created_at,
        )
        for c in rows
    ]
    return CommentListResponse(comments=comments, total=len(comments))


# ── Audit log ─────────────────────────────────────────────────────────────────

@admin_router.get("/audit", response_model=AuditListResponse, summary="Who did what in the organisation (admin only)")
def list_audit_events(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=MAX_OFFSET),
    action: str | None = Query(None, max_length=50, description="Only actions starting with this, e.g. 'kb.'"),
    search: str | None = Query(None, alias="q", max_length=200, description="Part of a person's email or of the target"),
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AuditListResponse:
    """Return audit log entries, newest first. There is no way to change or delete them here."""
    _require_admin(current_user)
    if not current_user.org_id:
        raise HTTPException(status_code=404, detail={"code": "NO_ORG"})
    query = db.query(AuditEventModel).filter(AuditEventModel.org_id == current_user.org_id)
    if action:
        query = query.filter(AuditEventModel.action.startswith(action, autoescape=True))
    if search and search.strip():
        term = search.strip()
        query = query.filter(or_(AuditEventModel.actor_email.icontains(term, autoescape=True),
                                 AuditEventModel.target.icontains(term, autoescape=True)))
    rows = query.order_by(AuditEventModel.id.desc()).offset(offset).limit(limit).all()
    return AuditListResponse(events=[AuditEventResponse.model_validate(r) for r in rows], total=query.count())


# ── Per-org knowledge base ────────────────────────────────────────────────────

def _record_kb(db: Session, action: str, doc: OrgKnowledgeDocModel, admin: UserModel) -> None:
    """Audit entry for a new document or a change of who can use it."""
    teams = json.loads(doc.audience_teams) if doc.audience_teams else None
    audit.record(db, action, org_id=doc.org_id, actor=admin, target=doc.title,
                 audience=doc.audience, teams=teams, warning=bool(doc.security_warning) or None)


@admin_router.post(
    "/kb",
    response_model=KnowledgeDocResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a knowledge base document for this organisation",
)
def create_kb_doc(
    req: KnowledgeDocCreate,
    background: BackgroundTasks,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> KnowledgeDocResponse:
    """Add a document to the org's private KB. Used at retrieval time alongside the global KB."""
    _require_admin(current_user)
    if not current_user.org_id:
        raise HTTPException(status_code=404, detail={"code": "NO_ORG"})

    doc = OrgKnowledgeDocModel(
        org_id=current_user.org_id,
        title=req.title,
        content=req.content,
        source_type="manual",
        security_warning=scan_document(f"{req.title}\n{req.content}"),
        audience=req.audience,
        audience_teams=json.dumps(req.teams) if req.teams else None,
    )
    db.add(doc)
    _record_kb(db, "kb.added", doc, current_user)
    db.commit()
    db.refresh(doc)
    log.info("admin.kb_doc_created", doc_id=doc.id, org_id=current_user.org_id)
    background.add_task(index_after_upload, db.get_bind(), doc.org_id, doc.id)

    return KnowledgeDocResponse.model_validate(doc)


_MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB
_ALLOWED_EXTENSIONS = {".pdf", ".txt", ".md", ".docx"}


def _unreadable_text_file() -> HTTPException:
    """422 for a .txt/.md upload that isn't text."""
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail={"error": "This doesn't look like a text file. Save it as plain text (UTF-8) and retry.",
                "code": "TEXT_UNREADABLE"},
    )


def _decode_text(raw: bytes) -> str:
    """Decode a text file in the encodings people actually save (UTF-8, UTF-16, Windows)."""
    encodings: tuple[str, ...]
    if raw.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        encodings = ("utf-32",)  # checked first: its LE mark starts with UTF-16's
    elif raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        encodings = ("utf-16",)  # Windows Notepad "Unicode"
    elif b"\x00" in raw:
        # UTF-16 without a mark: Western text has its zero bytes on one side only.
        encodings = ("utf-16-le",) if raw[1::2].count(0) > raw[::2].count(0) else ("utf-16-be",)
    else:
        encodings = ("utf-8-sig", "cp1252", "latin-1")
    for encoding in encodings:
        try:
            text = raw.decode(encoding)
        except UnicodeDecodeError:
            continue
        # Binary data read as UTF-16 decodes to noise, so require real text.
        if "\x00" in text or (encoding.startswith("utf-16-") and not _mostly_latin(text)):
            break
        return text
    raise _unreadable_text_file()


def _mostly_latin(text: str) -> bool:
    """True when most characters are ordinary printable Latin text or whitespace."""
    ok = sum(1 for c in text if c < "\u0250" and (c.isprintable() or c.isspace()))
    return ok >= 0.8 * len(text)


def _extract_text(filename: str, raw: bytes) -> str:
    """Extract plain text from an uploaded file based on its extension."""
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext == ".pdf":
        try:
            import pypdf  # noqa: PLC0415
            reader = pypdf.PdfReader(io.BytesIO(raw))
            pages = [page.extract_text() or "" for page in reader.pages]
            text = "\n\n".join(p.strip() for p in pages if p.strip()).replace("\x00", "").strip()
            if not text:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail={"error": "PDF contains no extractable text (scanned image PDF?)", "code": "PDF_NO_TEXT"},
                )
            return text
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"error": "This PDF couldn't be read. It may be damaged or password-protected.", "code": "PDF_PARSE_ERROR"},
            ) from exc
    if ext == ".docx":
        try:
            import docx  # noqa: PLC0415
            document = docx.Document(io.BytesIO(raw))
            paragraphs = [p.text.strip() for p in document.paragraphs if p.text.strip()]
            if not paragraphs:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail={"error": "DOCX file contains no readable text", "code": "DOCX_NO_TEXT"},
                )
            return "\n\n".join(paragraphs)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"error": "This Word file couldn't be read. Save it again as .docx and retry.", "code": "DOCX_PARSE_ERROR"},
            ) from exc
    # .txt and .md
    text = _decode_text(raw).strip()
    if not text:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"error": "This file has no text in it.", "code": "TEXT_EMPTY"},
        )
    return text


@admin_router.post(
    "/kb/upload",
    response_model=KnowledgeDocResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a file (PDF, TXT, MD, DOCX) as a knowledge base document",
)
def upload_kb_doc(
    background: BackgroundTasks,
    file: UploadFile = File(..., description="PDF, TXT, MD, or DOCX file — max 10 MB"),
    title: str | None = Form(None, max_length=255),
    audience: str = Form("everyone", description="everyone, admins or teams"),
    teams: str = Form("", max_length=1100, description="Team names separated by commas, when audience is teams"),
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> KnowledgeDocResponse:
    """Extract text from an uploaded file and add it to the org's KB."""
    _require_admin(current_user)
    if not current_user.org_id:
        raise HTTPException(status_code=404, detail={"code": "NO_ORG"})

    try:
        who = KnowledgeAudience.model_validate(
            {"audience": audience, "teams": [t for t in teams.split(",") if t.strip()]}
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"error": "Choose who can use this document: everyone, admins, or at least one team.",
                    "code": "AUDIENCE_INVALID"},
        ) from exc

    filename = (file.filename or "upload").replace("\x00", "")
    title = title.replace("\x00", "") if title else title
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in _ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail={
                "error": f"Unsupported file type '{ext}'. Allowed: PDF, TXT, MD, DOCX",
                "code": "UNSUPPORTED_FILE_TYPE",
            },
        )

    raw = file.file.read()
    if len(raw) > _MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail={"error": "File exceeds 10 MB limit", "code": "FILE_TOO_LARGE"},
        )
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "Uploaded file is empty", "code": "EMPTY_FILE"},
        )

    content = _extract_text(filename, raw)
    doc_title = (title.strip() if title and title.strip() else filename.rsplit(".", 1)[0])[:255]

    doc = OrgKnowledgeDocModel(
        org_id=current_user.org_id,
        title=doc_title,
        content=content,
        source_type="upload",
        file_name=filename,
        security_warning=scan_document(f"{doc_title}\n{content}"),
        audience=who.audience,
        audience_teams=json.dumps(who.teams) if who.teams else None,
    )
    db.add(doc)
    _record_kb(db, "kb.added", doc, current_user)
    db.commit()
    db.refresh(doc)
    log.info("admin.kb_doc_uploaded", doc_id=doc.id, filename=filename, org_id=current_user.org_id)
    background.add_task(index_after_upload, db.get_bind(), doc.org_id, doc.id)

    return KnowledgeDocResponse.model_validate(doc)


@admin_router.get(
    "/kb",
    response_model=KnowledgeDocListResponse,
    summary="List all knowledge base documents for this organisation",
)
def list_kb_docs(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> KnowledgeDocListResponse:
    """Return all org KB docs, newest first."""
    _require_admin(current_user)
    if not current_user.org_id:
        raise HTTPException(status_code=404, detail={"code": "NO_ORG"})

    rows = (
        db.query(OrgKnowledgeDocModel)
        .filter(OrgKnowledgeDocModel.org_id == current_user.org_id)
        .order_by(OrgKnowledgeDocModel.created_at.desc())
        .all()
    )
    docs = [KnowledgeDocResponse.model_validate(d) for d in rows]
    return KnowledgeDocListResponse(docs=docs, total=len(docs))


@admin_router.patch(
    "/kb/{doc_id}",
    response_model=KnowledgeDocResponse,
    summary="Change who may get answers from a knowledge base document",
)
def update_kb_doc(
    doc_id: str,
    req: KnowledgeDocUpdate,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> KnowledgeDocResponse:
    """Set the audience: everyone, admins, or certain teams. Applies to new tickets at once."""
    _require_admin(current_user)
    doc = db.get(OrgKnowledgeDocModel, doc_id)
    if not doc or doc.org_id != current_user.org_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "Document not found", "code": "KB_DOC_NOT_FOUND"},
        )
    doc.audience = req.audience
    doc.audience_teams = json.dumps(req.teams) if req.teams else None
    _record_kb(db, "kb.audience", doc, current_user)
    db.commit()
    db.refresh(doc)
    log.info("admin.kb_audience_changed", doc_id=doc_id, audience=doc.audience, org_id=current_user.org_id)
    return KnowledgeDocResponse.model_validate(doc)


@admin_router.delete(
    "/kb/{doc_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a knowledge base document",
)
def delete_kb_doc(
    doc_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    """Remove a KB document from this org's private knowledge base."""
    _require_admin(current_user)

    doc = db.get(OrgKnowledgeDocModel, doc_id)
    if not doc or doc.org_id != current_user.org_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "Document not found", "code": "KB_DOC_NOT_FOUND"},
        )
    db.query(KnowledgePassageModel).filter(KnowledgePassageModel.doc_id == doc_id).delete()
    db.delete(doc)
    audit.record(db, "kb.deleted", org_id=doc.org_id, actor=current_user, target=doc.title)
    db.commit()
    log.info("admin.kb_doc_deleted", doc_id=doc_id, org_id=current_user.org_id)


# ── Single-use invites ────────────────────────────────────────────────────────

@admin_router.post(
    "/invites",
    response_model=InviteResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Generate a single-use invite code (admin only)",
)
def create_invite(
    req: InviteCreateRequest,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InviteResponse:
    """Create a unique, one-time-use invite token for joining this org."""
    _require_admin(current_user)
    if not current_user.org_id:
        raise HTTPException(status_code=404, detail={"code": "NO_ORG"})

    invite = InviteModel(
        org_id=current_user.org_id,
        code=secrets.token_urlsafe(20),
        created_by=current_user.id,
        note=req.note or None,
        expires_at=datetime.now(UTC) + timedelta(days=req.expires_days),
    )
    db.add(invite)
    audit.record(db, "invite.created", org_id=current_user.org_id, actor=current_user, target=invite.note,
                 expires_days=req.expires_days)
    db.commit()
    db.refresh(invite)
    log.info("admin.invite_created", invite_id=invite.id, org_id=current_user.org_id)
    return InviteResponse(
        id=invite.id, code=invite.code, note=invite.note,
        used_at=invite.used_at, used_by_email=invite.used_by_email,
        expires_at=invite.expires_at, created_at=invite.created_at,
    )


@admin_router.get(
    "/invites",
    response_model=InviteListResponse,
    summary="List all invite codes for this organisation (admin only)",
)
def list_invites(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InviteListResponse:
    """Return all invites for the org, newest first."""
    _require_admin(current_user)
    if not current_user.org_id:
        raise HTTPException(status_code=404, detail={"code": "NO_ORG"})

    rows = (
        db.query(InviteModel)
        .filter(InviteModel.org_id == current_user.org_id)
        .order_by(InviteModel.created_at.desc())
        .all()
    )
    invites = [
        InviteResponse(
            id=i.id, code=i.code, note=i.note,
            used_at=i.used_at, used_by_email=i.used_by_email,
            expires_at=i.expires_at, created_at=i.created_at,
        )
        for i in rows
    ]
    return InviteListResponse(invites=invites, total=len(invites))


@admin_router.delete(
    "/invites/{invite_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke an unused invite code (admin only)",
)
def revoke_invite(
    invite_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    """Permanently delete an invite that has not been used yet."""
    _require_admin(current_user)

    invite = db.get(InviteModel, invite_id)
    if not invite or invite.org_id != current_user.org_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "Invite not found", "code": "INVITE_NOT_FOUND"},
        )
    if invite.used_at is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "Cannot revoke a used invite", "code": "INVITE_ALREADY_USED"},
        )
    db.delete(invite)
    audit.record(db, "invite.revoked", org_id=invite.org_id, actor=current_user, target=invite.note)
    db.commit()
    log.info("admin.invite_revoked", invite_id=invite_id, org_id=current_user.org_id)


# ── Admin SSE stream ──────────────────────────────────────────────────────────


async def _sse_event_stream(org_id: str, start_after_id: int) -> AsyncGenerator[str, None]:
    """Poll admin_events for org_id and yield new rows as SSE data frames.

    Starts after ``start_after_id`` so a reconnecting client doesn't replay
    events it already saw. Emits a keepalive ping during idle periods. Works
    across any number of web workers because the source of truth is the DB.
    """
    from api.models import AdminEventModel, SessionLocal

    last_id = start_after_id

    def _new_events() -> list[tuple[int, str]]:
        with SessionLocal() as db:
            limit_to_org(db, org_id)
            rows = (
                db.query(AdminEventModel)
                .filter(AdminEventModel.org_id == org_id, AdminEventModel.id > last_id)
                .order_by(AdminEventModel.id.asc())
                .all()
            )
            return [(r.id, r.payload) for r in rows]

    # Send something at once: proxies pass on the response only with its first bytes,
    # and until then the browser shows "Connecting".
    yield ": connected\n\n"
    idle = 0.0
    while True:
        try:
            # In a thread: waiting for a connection here would stop the whole server.
            payloads = await asyncio.to_thread(_new_events)
        except Exception:
            log.exception("admin.stream_poll_failed", org_id=org_id)
            payloads = []

        if payloads:
            idle = 0.0
            for ev_id, payload in payloads:
                last_id = ev_id
                yield f"data: {payload}\n\n"
        else:
            idle += _SSE_POLL_SECONDS
            if idle >= 25.0:  # keepalive roughly every 25s of silence
                idle = 0.0
                yield "event: ping\ndata: {}\n\n"

        await asyncio.sleep(_SSE_POLL_SECONDS)


@admin_router.post(
    "/stream-token",
    summary="Exchange an admin session for a 60-second token that opens the live feed",
)
def admin_stream_token(current_user: UserModel = Depends(get_current_user)) -> dict[str, Any]:
    """Issue a short-lived, stream-only token for GET /admin/stream.

    EventSource can't send an Authorization header, so the token goes in the URL
    and therefore into access logs. Using this token instead of the 8-hour session
    token means anything logged expires within a minute and can't call the API.
    """
    _require_admin(current_user)
    if not current_user.org_id:
        raise HTTPException(status_code=404, detail={"code": "NO_ORG"})
    return {
        "token": create_stream_token(current_user.id, current_user.org_id),
        "expires_in": STREAM_TOKEN_TTL_SECONDS,
    }


@admin_router.get(
    "/stream",
    summary="SSE stream of resolved/escalated ticket events for this organisation (admin only)",
)
def admin_stream(
    token: str = Query(..., description="Stream token from POST /admin/stream-token (EventSource cannot set headers)"),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """Server-Sent Events feed of this org's ticket events (admins only).

    Accepts only the 60-second stream token, never a session token: this value
    sits in the URL and so in access logs.
    """
    payload = _decode_token(token, scope=STREAM_SCOPE)  # 401 if invalid, expired or wrong kind

    user_id: str | None = payload.get("sub")
    user = db.get(UserModel, user_id) if user_id else None
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": "User not found", "code": "USER_NOT_FOUND"},
        )
    _require_admin(user)  # raises 403 if role != "admin"
    if not user.org_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"code": "NO_ORG"})
    org_id: str = user.org_id

    # Only stream events created from now on — skip the backlog already persisted.
    from api.models import AdminEventModel
    start_after_id: int = (
        db.query(func.max(AdminEventModel.id))
        .filter(AdminEventModel.org_id == org_id)
        .scalar()
        or 0
    )

    return StreamingResponse(
        _sse_event_stream(org_id, start_after_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
