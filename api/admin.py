"""Admin-only endpoints — org-wide ticket views, resolution, comments, knowledge base, and invites."""

import asyncio
import io
import json
import secrets
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import structlog
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from api.auditing import record, record_refusal
from api.auth import (
    STREAM_SCOPE,
    STREAM_TOKEN_TTL_SECONDS,
    _decode_token,
    create_stream_token,
    get_current_user,
)
from api.models import (
    AdminEventModel,
    CommentCreate,
    CommentListResponse,
    CommentResponse,
    InviteCreateRequest,
    InviteListResponse,
    InviteModel,
    InviteResponse,
    KnowledgeDocCreate,
    KnowledgeDocListResponse,
    KnowledgeDocResponse,
    OrgKnowledgeDocModel,
    TicketCommentModel,
    TicketListResponse,
    TicketModel,
    TicketResolveRequest,
    TicketResponse,
    UserModel,
    get_db,
)
from core.db.session import new_session
from events import outbox
from events.schemas import RUNS_STREAM, RunCommand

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
    db = new_session()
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


def _orm_to_response(ticket: TicketModel, db: Session | None = None) -> TicketResponse:
    user_email: str | None = None
    if db is not None:
        user = db.get(UserModel, ticket.user_id)
        user_email = user.email if user else None
    return TicketResponse(
        ticket_id=ticket.id,
        status=ticket.status,
        category=ticket.category,
        confidence=ticket.confidence,
        resolution=ticket.resolution,
        escalation_reason=ticket.escalation_reason,
        admin_note=ticket.admin_note,
        assignee_group=ticket.assignee_group,
        priority=ticket.priority,
        user_email=user_email,
        trace_url=ticket.trace_url,
        created_at=ticket.created_at,
        raw_text=ticket.raw_text,
    )


# ── Ticket list & stats ───────────────────────────────────────────────────────

@admin_router.get(
    "/tickets",
    response_model=TicketListResponse,
    summary="List all tickets in the organisation (admin only)",
)
def list_org_tickets(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    status_filter: str | None = Query(
        None, alias="status", max_length=120,
        description="Comma-separated statuses to include",
    ),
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
        tickets=[_orm_to_response(r, db) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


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
        "awaiting_approval": _count("awaiting_approval"),
        "cancelled": _count("cancelled"),
    }


# ── Ticket resolution ─────────────────────────────────────────────────────────

@admin_router.patch(
    "/tickets/{ticket_id}",
    response_model=TicketResponse,
    summary="Manually resolve or update a ticket (admin only)",
)
def resolve_ticket(
    ticket_id: str,
    req: TicketResolveRequest,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TicketResponse:
    """Allow an admin to manually set ticket status and add a resolution note."""
    _require_admin(current_user)

    ticket = db.get(TicketModel, ticket_id)
    if not ticket or ticket.org_id != current_user.org_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "Ticket not found", "code": "TICKET_NOT_FOUND"},
        )

    before, ticket.status = ticket.status, req.status
    if req.admin_note:
        ticket.admin_note = req.admin_note
        if req.status == "resolved":
            # The admin's reply is the final word. An escalated ticket may carry
            # the agents' draft answer (which the system chose not to trust) —
            # it must never outrank what a human decided.
            ticket.resolution = req.admin_note
    ticket.resolved_by = current_user.id
    ticket.updated_at = datetime.now(UTC)
    record(db, current_user, "ticket.status_changed", object_type="ticket", object_id=ticket_id, ticket_id=ticket_id,
           data={"before": before, "after": req.status, "note_added": bool(req.admin_note)})
    if req.status == "pending":
        _queue_run(db, ticket, "analyst_resume")
    db.commit()
    outbox.publish_soon(db)
    db.refresh(ticket)

    log.info("admin.ticket_resolved", ticket_id=ticket_id, status=req.status, admin=current_user.id)
    return _orm_to_response(ticket, db)


def _queue_run(db: Session, ticket: TicketModel, reason: Literal["approved", "analyst_resume"]) -> None:
    """Queue the ticket in the open transaction."""
    outbox.add(db, RUNS_STREAM, RunCommand(command="resume", ticket_id=ticket.id, org_id=ticket.org_id, reason=reason))


# ── Access approval ───────────────────────────────────────────────────────────

def _decide_access(ticket_id: str, admin: UserModel, db: Session, values: dict[str, Any]) -> TicketModel:
    """Atomically move an org ticket out of 'awaiting_approval'. 404 / 409 when that isn't possible."""
    ticket = db.get(TicketModel, ticket_id)
    in_org = ticket is not None and ticket.org_id == admin.org_id
    if in_org and admin.role != "admin":
        record_refusal(db, admin, ticket_id, "not_an_approver")
    _require_admin(admin)
    if ticket is None or not in_org:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "Ticket not found", "code": "TICKET_NOT_FOUND"},
        )
    approving = values["status"] == "pending"
    if approving and ticket.user_id == admin.id:
        record_refusal(db, admin, ticket_id, "own_request")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error": "Another administrator must approve your own request.", "code": "SELF_APPROVAL"},
        )
    changed = (
        db.query(TicketModel)
        .filter(TicketModel.id == ticket_id, TicketModel.status == "awaiting_approval")
        .update({**values, "updated_at": datetime.now(UTC)}, synchronize_session=False)
    )
    if changed:
        record(db, admin, "approval.approved" if approving else "approval.declined", object_type="ticket",
               object_id=ticket_id, ticket_id=ticket_id,
               data={"kind": "approval", "before": "awaiting_approval", "after": values["status"]})
        if approving:
            _queue_run(db, ticket, "approved")
    db.commit()
    outbox.publish_soon(db)
    if not changed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error": "This request is no longer waiting for approval", "code": "INVALID_TICKET_STATUS"},
        )
    db.refresh(ticket)
    return ticket


@admin_router.post(
    "/tickets/{ticket_id}/approve",
    response_model=TicketResponse,
    summary="Approve an access request (admin only, not your own)",
)
def approve_access(
    ticket_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TicketResponse:
    """Queue the stored access request; the background worker grants exactly that."""
    ticket = _decide_access(ticket_id, current_user, db, {
        "status": "pending", "authorized_by": current_user.id, "authorized_at": datetime.now(UTC),
        "escalation_reason": None,
    })
    log.info("admin.access_approved", ticket_id=ticket_id, admin=current_user.id)
    return _orm_to_response(ticket, db)


@admin_router.post(
    "/tickets/{ticket_id}/reject",
    response_model=TicketResponse,
    summary="Decline an access request (admin only)",
)
def reject_access(
    ticket_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TicketResponse:
    """Close the request without granting anything."""
    ticket = _decide_access(ticket_id, current_user, db, {
        "status": "cancelled", "pending_action": None, "resolved_by": current_user.id,
        "escalation_reason": None,
        "resolution": "An administrator declined this access request. Nothing was changed.",
    })
    log.info("admin.access_rejected", ticket_id=ticket_id, admin=current_user.id)
    return _orm_to_response(ticket, db)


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
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CommentResponse:
    """Attach a visible comment/note to a ticket. Visible to the ticket owner."""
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
    db.flush()
    record(db, current_user, "ticket.comment_added", object_type="comment", object_id=comment.id, ticket_id=ticket_id)
    db.commit()
    db.refresh(comment)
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


# ── Per-org knowledge base ────────────────────────────────────────────────────

@admin_router.post(
    "/kb",
    response_model=KnowledgeDocResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a knowledge base document for this organisation",
)
def create_kb_doc(
    req: KnowledgeDocCreate,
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
    )
    db.add(doc)
    db.flush()
    record(db, current_user, "kb.document.created", object_type="kb_document", object_id=doc.id,
           data={"source": doc.source_type})
    db.commit()
    db.refresh(doc)
    log.info("admin.kb_doc_created", doc_id=doc.id, org_id=current_user.org_id)

    return KnowledgeDocResponse.model_validate(doc)


_MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB
_ALLOWED_EXTENSIONS = {".pdf", ".txt", ".md", ".docx"}


def _extract_text(filename: str, raw: bytes) -> str:
    """Extract plain text from an uploaded file based on its extension."""
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext == ".pdf":
        try:
            import pypdf  # noqa: PLC0415
            reader = pypdf.PdfReader(io.BytesIO(raw))
            pages = [page.extract_text() or "" for page in reader.pages]
            text = "\n\n".join(p.strip() for p in pages if p.strip())
            if not text:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={"error": "PDF contains no extractable text (scanned image PDF?)", "code": "PDF_NO_TEXT"},
                )
            return text
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"error": "This PDF couldn't be read. It may be damaged or password-protected.", "code": "PDF_PARSE_ERROR"},
            ) from exc
    if ext == ".docx":
        try:
            import docx  # noqa: PLC0415
            document = docx.Document(io.BytesIO(raw))
            paragraphs = [p.text.strip() for p in document.paragraphs if p.text.strip()]
            if not paragraphs:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={"error": "DOCX file contains no readable text", "code": "DOCX_NO_TEXT"},
                )
            return "\n\n".join(paragraphs)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"error": "This Word file couldn't be read. Save it again as .docx and retry.", "code": "DOCX_PARSE_ERROR"},
            ) from exc
    # .txt and .md
    try:
        return raw.decode("utf-8").strip()
    except UnicodeDecodeError:
        return raw.decode("latin-1").strip()


@admin_router.post(
    "/kb/upload",
    response_model=KnowledgeDocResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a file (PDF, TXT, MD, DOCX) as a knowledge base document",
)
async def upload_kb_doc(
    file: UploadFile = File(..., description="PDF, TXT, MD, or DOCX file — max 10 MB"),
    title: str | None = Form(None, max_length=255),
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> KnowledgeDocResponse:
    """Extract text from an uploaded file and add it to the org's KB."""
    _require_admin(current_user)
    if not current_user.org_id:
        raise HTTPException(status_code=404, detail={"code": "NO_ORG"})

    filename = file.filename or "upload"
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in _ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail={
                "error": f"Unsupported file type '{ext}'. Allowed: PDF, TXT, MD, DOCX",
                "code": "UNSUPPORTED_FILE_TYPE",
            },
        )

    raw = await file.read()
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

    content = await asyncio.to_thread(_extract_text, filename, raw)
    doc_title = (title.strip() if title and title.strip() else filename.rsplit(".", 1)[0])[:255]

    doc = OrgKnowledgeDocModel(
        org_id=current_user.org_id,
        title=doc_title,
        content=content,
        source_type="upload",
        file_name=filename,
    )
    db.add(doc)
    db.flush()
    record(db, current_user, "kb.document.created", object_type="kb_document", object_id=doc.id,
           data={"source": doc.source_type})
    db.commit()
    db.refresh(doc)
    log.info("admin.kb_doc_uploaded", doc_id=doc.id, filename=filename, org_id=current_user.org_id)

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
    db.delete(doc)
    record(db, current_user, "kb.document.deleted", object_type="kb_document", object_id=doc_id)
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
    db.flush()
    record(db, current_user, "invite.created", object_type="invite", object_id=invite.id,
           data={"expires_days": req.expires_days})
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
    record(db, current_user, "invite.revoked", object_type="invite", object_id=invite_id)
    db.commit()
    log.info("admin.invite_revoked", invite_id=invite_id, org_id=current_user.org_id)


# ── Admin SSE stream ──────────────────────────────────────────────────────────


async def _sse_event_stream(org_id: str, start_after_id: int) -> AsyncGenerator[str, None]:
    """Poll admin_events for org_id and yield new rows as SSE data frames.

    Starts after ``start_after_id`` so a reconnecting client doesn't replay
    events it already saw. Emits a keepalive ping during idle periods. Works
    across any number of web workers because the source of truth is the DB.
    """
    last_id = start_after_id
    idle = 0.0
    while True:
        db = new_session()
        try:
            rows = (
                db.query(AdminEventModel)
                .filter(AdminEventModel.org_id == org_id, AdminEventModel.id > last_id)
                .order_by(AdminEventModel.id.asc())
                .all()
            )
            payloads = [(r.id, r.payload) for r in rows]
        except Exception:
            payloads = []
        finally:
            db.close()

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
async def admin_stream(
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
