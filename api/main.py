"""FastAPI application — ticket routes, WebSocket streaming, health endpoint."""

import asyncio
import os
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import structlog
from dotenv import load_dotenv
from fastapi import (
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from api.a2a import router as a2a_router
from api.admin import admin_router
from api.auditing import record, record_refusal
from api.auth import _decode_token, auth_router, get_current_user
from api.middleware import TraceMiddleware
from api.models import (
    CommentListResponse,
    CommentResponse,
    TicketCommentModel,
    TicketCreateRequest,
    TicketListResponse,
    TicketModel,
    TicketResponse,
    TokenBlocklistModel,
    UserModel,
    engine,
    get_db,
)
from api.org import org_router
from api.routers.audit import router as audit_router
from api.routers.dlq import router as dlq_router
from api.routers.health import router as health_router
from core.config import get_settings
from core.db.models import InboundEventModel
from core.db.session import new_session
from core.db_schema import assert_schema_at_head
from core.env import is_development
from core.logging import json_format, use_json_for_standard_logs
from core.ratelimit import make_limiter
from core.tickets import TERMINAL_STATUSES, employee_reply, public_step_output
from events import outbox
from events.intake import accept_portal_ticket, find_by_key
from events.schemas import RUNS_STREAM, RunCommand
from events.timeline import Watcher
from storage.gcs import upload_image_b64

_cfg = get_settings()

load_dotenv()
log = structlog.get_logger(__name__)

# Absolute path to the pre-built React SPA.  Present in production Docker image;
# absent in local dev (frontend runs on its own dev server with the Vite proxy).
_FRONTEND_DIST = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "frontend",
    "dist",
)

# ── Rate limiter ──────────────────────────────────────────────────────────────
# Off only in development; keyed on the real client IP behind proxies (core/ratelimit.py).
limiter = make_limiter()

# The app never creates tables; startup checks the database against these scripts.
_ALEMBIC_DIR: Path = Path(__file__).resolve().parent.parent / "alembic"

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Refuse to start unless the schema is at Alembic head. Tickets run in the worker, never here."""
    if json_format():
        use_json_for_standard_logs()
    assert_schema_at_head(engine, _ALEMBIC_DIR)
    log.info("app.startup")
    yield
    log.info("app.shutdown")


def _docs_urls(env: str, enabled: bool) -> dict[str, str | None]:
    """Interactive API docs: on in development, off in production unless enabled.

    Public docs hand an attacker a map of every endpoint; set ENABLE_API_DOCS=true
    to turn them on in production deliberately.
    """
    if env == "production" and not enabled:
        return {"docs_url": None, "redoc_url": None, "openapi_url": None}
    return {"docs_url": "/docs", "redoc_url": "/redoc", "openapi_url": "/openapi.json"}


app = FastAPI(
    **_docs_urls(  # type: ignore[arg-type]
        "development" if is_development() else "production",
        os.getenv("ENABLE_API_DOCS", "").lower() in ("1", "true", "yes"),
    ),
    title="NeuraDesk API",
    version="0.1.0",
    description="Agentic IT/HR service desk platform powered by LangGraph.",
    lifespan=lifespan,
)

# ── Middleware ─────────────────────────────────────────────────────────────────

_ALLOWED_ORIGINS: list[str] = [
    o.strip()
    for o in os.getenv("ALLOWED_ORIGINS", "http://localhost:5173,http://localhost:4173").split(",")
    if o.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Browser protections for the web app and API. The CSP allows only this origin,
# plus Google Fonts (index.html) and WebSockets back to this host.
_SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; img-src 'self' data: blob: https:; "
        "connect-src 'self' ws: wss:; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
    ),
}


@app.middleware("http")
async def _security_headers(request: Request, call_next: Callable[[Request], Awaitable[Any]]) -> Any:
    """Add browser security headers to every HTTP response (HSTS on HTTPS only)."""
    response = await call_next(request)
    # Swagger UI (/docs, /redoc) loads its assets from a CDN; it gets every header
    # except the CSP, which would blank the page.
    docs_page = request.url.path in ("/docs", "/redoc", "/docs/oauth2-redirect")
    for name, value in _SECURITY_HEADERS.items():
        if docs_page and name == "Content-Security-Policy":
            continue
        response.headers.setdefault(name, value)
    if request.headers.get("x-forwarded-proto", request.url.scheme) == "https":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


app.add_middleware(TraceMiddleware)  # added last, so it runs first
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# Serve pre-built React SPA assets when the dist folder is present.
# The /assets mount must be registered before API routes so Starlette's
# sub-application lookup does not fall through to the SPA catch-all below.
_assets_dir = os.path.join(_FRONTEND_DIST, "assets")
if os.path.isdir(_assets_dir):
    app.mount("/assets", StaticFiles(directory=_assets_dir), name="spa_assets")

app.include_router(auth_router)
app.include_router(org_router)
app.include_router(admin_router)
app.include_router(a2a_router)
app.include_router(audit_router)
app.include_router(health_router)
app.include_router(dlq_router)


# ── Health ────────────────────────────────────────────────────────────────────

# ── Helpers ───────────────────────────────────────────────────────────────────

def _orm_to_response(ticket: TicketModel) -> TicketResponse:
    """Map a TicketModel ORM row to the employee-facing response schema."""
    return TicketResponse(
        ticket_id=ticket.id,
        status=ticket.status,
        raw_text=ticket.raw_text,
        category=ticket.category,
        confidence=ticket.confidence,
        resolution=employee_reply(ticket.status, ticket.resolution),
        escalation_reason=ticket.escalation_reason,
        image_url=ticket.image_url,
        trace_url=ticket.trace_url,
        created_at=ticket.created_at,
    )



# ── Ticket routes ─────────────────────────────────────────────────────────────

# IMPORTANT: /tickets/ must be declared BEFORE /tickets/{ticket_id} so FastAPI
# does not swallow the trailing slash as a path parameter.

@app.get(
    "/tickets/",
    response_model=TicketListResponse,
    tags=["tickets"],
    summary="List the authenticated user's tickets (optionally filtered by status)",
)
def list_tickets(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    status_filter: str | None = Query(
        None, alias="status", max_length=120,
        description="Comma-separated statuses to include, e.g. 'pending,processing'",
    ),
    q: str | None = Query(
        None, max_length=200,
        description="Case-insensitive search over the request text, resolution and category",
    ),
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TicketListResponse:
    """Return the caller's tickets, newest first, with pagination.

    Filtering and search run in the database so ``total`` and pagination stay
    correct across the user's whole history, not just the current page.
    """
    try:
        query = db.query(TicketModel).filter(TicketModel.user_id == current_user.id)
        statuses = [s.strip() for s in (status_filter or "").split(",") if s.strip()]
        if statuses:
            query = query.filter(TicketModel.status.in_(statuses))
        term = (q or "").strip()
        if term:
            # Escape LIKE wildcards so a search for "100%" matches literally.
            like = "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            query = query.filter(or_(
                TicketModel.raw_text.ilike(like, escape="\\"),
                TicketModel.resolution.ilike(like, escape="\\"),
                TicketModel.category.ilike(like, escape="\\"),
            ))
        total = query.count()
        rows = query.order_by(TicketModel.created_at.desc()).offset(offset).limit(limit).all()
        return TicketListResponse(tickets=[_orm_to_response(r) for r in rows], total=total, limit=limit, offset=offset)
    except Exception as exc:
        log.exception("tickets.list.error", user_id=current_user.id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"error": "Request could not be processed.", "code": "TICKET_LIST_FAILED"},
        ) from exc


@app.get(
    "/tickets/summary",
    tags=["tickets"],
    summary="Ticket counts by status for the authenticated user",
)
def ticket_summary(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Return ``{"total": n, "by_status": {status: count}}`` over all of the caller's tickets."""
    rows = (
        db.query(TicketModel.status, func.count(TicketModel.id))
        .filter(TicketModel.user_id == current_user.id)
        .group_by(TicketModel.status)
        .all()
    )
    by_status = {st: n for st, n in rows}
    return {"total": sum(by_status.values()), "by_status": by_status}


@app.post(
    "/tickets",
    response_model=TicketResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["tickets"],
    summary="Create a ticket — processed in the background; open /ws/{ticket_id} for the live timeline",
)
@limiter.limit("30/minute")
def create_ticket(
    request: Request,
    response: Response,
    req: TicketCreateRequest,
    idempotency_key: str | None = Header(None, min_length=1, max_length=200),
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TicketResponse:
    """Persist a pending ticket, queue it and return immediately.

    Processing is decoupled from the client: the worker runs the agent graph whether or
    not a WebSocket connects. ``/ws/{ticket_id}`` streams the live per-node timeline; the
    result is always persisted and visible in ticket history.

    With an ``Idempotency-Key`` header, repeating the request returns the first ticket
    (and ``Idempotent-Replay: true``) instead of creating another.
    """
    ticket_id = str(uuid.uuid4())
    external_id = f"{current_user.id}:{idempotency_key}" if idempotency_key else ticket_id
    org_id = current_user.org_id
    try:
        first = find_by_key(db, org_id, "portal", external_id) if idempotency_key else None
        if first is None:
            try:
                return _orm_to_response(_store_ticket(db, current_user, req, ticket_id, external_id))
            except IntegrityError:
                # Another request with the same key was stored a moment ago.
                db.rollback()
                first = find_by_key(db, org_id, "portal", external_id)
                if first is None:
                    raise
        response.headers["Idempotent-Replay"] = "true"
        return _orm_to_response(_replayed(db, first, req))
    except HTTPException:
        raise
    except Exception as exc:
        db.rollback()
        log.exception("tickets.create.error", ticket_id=ticket_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"error": "Request could not be processed.", "code": "TICKET_CREATE_FAILED", "ticket_id": ticket_id},
        ) from exc


def _store_ticket(
    db: Session, user: UserModel, req: TicketCreateRequest, ticket_id: str, external_id: str
) -> TicketModel:
    """Save a ticket, its intake event, its queue message and its audit event together, then publish."""
    ticket = TicketModel(
        id=ticket_id,
        user_id=user.id,
        org_id=user.org_id,
        raw_text=req.text,
        raw_image_b64=req.image_b64,
        image_url=upload_image_b64(ticket_id, req.image_b64) if req.image_b64 else None,
        channel="image" if req.image_b64 else "text",
        status="pending",
    )
    db.add(ticket)
    accept_portal_ticket(db, ticket, external_id)
    record(db, user, "ticket.created", object_type="ticket", object_id=ticket_id, ticket_id=ticket_id,
           data={"channel": ticket.channel})
    db.commit()
    outbox.publish_soon(db)
    log.info("tickets.create.pending", ticket_id=ticket_id)
    return ticket


def _replayed(db: Session, first: InboundEventModel, req: TicketCreateRequest) -> TicketModel:
    """Return the ticket an earlier request with this key created; 422 if that request asked for something else."""
    ticket = db.get(TicketModel, first.ticket_id)
    if ticket is None or (ticket.raw_text, ticket.raw_image_b64) != (req.text, req.image_b64):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"error": "This Idempotency-Key was already used for a different request.",
                    "code": "IDEMPOTENCY_KEY_REUSED"},
        )
    return ticket


@app.get(
    "/tickets/{ticket_id}",
    response_model=TicketResponse,
    tags=["tickets"],
    summary="Fetch a single ticket by ID",
)
def get_ticket(
    ticket_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TicketResponse:
    """Return full ticket state. Returns 404 if the ticket is not found or not owned by the caller."""
    try:
        ticket = db.get(TicketModel, ticket_id)
        if ticket is None or ticket.user_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={
                    "error": "Ticket not found",
                    "code": "TICKET_NOT_FOUND",
                    "ticket_id": ticket_id,
                },
            )
        return _orm_to_response(ticket)
    except HTTPException:
        raise
    except Exception as exc:
        log.exception("tickets.get.error", ticket_id=ticket_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"error": "Request could not be processed.", "code": "TICKET_GET_FAILED", "ticket_id": ticket_id},
        ) from exc


@app.post(
    "/tickets/{ticket_id}/confirm-action",
    response_model=TicketResponse,
    tags=["tickets"],
    summary="Confirm a destructive action awaiting explicit authorization",
)
def confirm_action(
    ticket_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TicketResponse:
    """Queue a destructive action the owner has explicitly confirmed.

    Atomically moves the ticket from 'awaiting_confirmation' to 'pending' so a
    double-click (or two tabs) can never run the action twice. The background worker
    then runs exactly the stored action. The response therefore says 'pending'; poll
    ``GET /tickets/{id}`` for the outcome.

    Returns 404 if the ticket does not exist or is not owned by the caller.
    Returns 409 if the ticket is not awaiting confirmation (or is already being confirmed).
    """
    ticket = _owner_only(db, db.get(TicketModel, ticket_id), current_user)
    if not _queue_confirmed(db, ticket_id, current_user):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error": "Ticket is not awaiting confirmation", "code": "INVALID_TICKET_STATUS"},
        )
    db.refresh(ticket)
    log.info("tickets.confirm_action.queued", ticket_id=ticket_id)
    return _orm_to_response(ticket)


def _owner_only(db: Session, ticket: TicketModel | None, user: UserModel) -> TicketModel:
    """Return the ticket if ``user`` owns it, else 404. A colleague's attempt is audited."""
    if ticket is not None and ticket.user_id == user.id:
        return ticket
    if ticket is not None and user.org_id and ticket.org_id == user.org_id:
        record_refusal(db, user, ticket.id, "not_the_requester")
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={"error": "Ticket not found", "code": "TICKET_NOT_FOUND"},
    )


def _queue_confirmed(db: Session, ticket_id: str, owner: UserModel) -> bool:
    """Record the owner's go-ahead and queue the ticket. True only for the one call that did it."""
    now = datetime.now(UTC)
    changed = (
        db.query(TicketModel)
        .filter(TicketModel.id == ticket_id, TicketModel.status == "awaiting_confirmation")
        .update({
            "status": "pending", "authorized_by": owner.id, "authorized_at": now,
            "escalation_reason": None, "updated_at": now,
        }, synchronize_session=False)
    )
    if changed:
        record(db, owner, "approval.approved", object_type="ticket", object_id=ticket_id, ticket_id=ticket_id,
               data={"kind": "confirmation", "before": "awaiting_confirmation", "after": "pending"})
        outbox.add(db, RUNS_STREAM, RunCommand(command="resume", ticket_id=ticket_id, org_id=owner.org_id,
                                               reason="confirmed"))
    db.commit()
    outbox.publish_soon(db)
    return changed == 1


@app.post(
    "/tickets/{ticket_id}/cancel",
    response_model=TicketResponse,
    tags=["tickets"],
    summary="Cancel a destructive action awaiting confirmation",
)
def cancel_action(
    ticket_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TicketResponse:
    """Set an awaiting_confirmation ticket to escalated.

    Returns 404 if the ticket does not exist or is not owned by the caller.
    Returns 409 if the ticket is not in 'awaiting_confirmation' status.
    """
    ticket = _owner_only(db, db.get(TicketModel, ticket_id, with_for_update=True), current_user)
    if ticket.status != "awaiting_confirmation":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error": "Ticket is not awaiting confirmation", "code": "INVALID_TICKET_STATUS"},
        )

    # The employee changed their mind: the ticket is closed, not handed to a person.
    ticket.status = "cancelled"
    ticket.escalation_reason = None
    ticket.resolution = "You cancelled this request. Nothing was changed."
    record(db, current_user, "approval.declined", object_type="ticket", object_id=ticket_id, ticket_id=ticket_id,
           data={"kind": "confirmation", "before": "awaiting_confirmation", "after": "cancelled"})
    db.commit()
    db.refresh(ticket)

    log.info("tickets.cancel_action.done", ticket_id=ticket_id)
    return _orm_to_response(ticket)


@app.get(
    "/tickets/{ticket_id}/comments",
    response_model=CommentListResponse,
    tags=["tickets"],
    summary="Get admin comments on a ticket visible to the owner",
)
def get_ticket_comments(
    ticket_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CommentListResponse:
    """Return all admin notes on a ticket. Only accessible by the ticket owner."""
    ticket = db.get(TicketModel, ticket_id)
    if ticket is None or ticket.user_id != current_user.id:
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


def _read_outcome(ticket_id: str) -> dict[str, Any] | None:
    """A ticket's current outcome, or None if it doesn't exist."""
    with new_session() as db:
        ticket = db.get(TicketModel, ticket_id)
        return _outcome(ticket) if ticket else None


def _outcome(ticket: TicketModel) -> dict[str, Any]:
    """The fields that describe where a ticket stands."""
    return {
        "status": ticket.status,
        "resolution": ticket.resolution,
        "escalation_reason": ticket.escalation_reason,
        "assignee_group": ticket.assignee_group,
        "category": ticket.category,
        "trace_url": ticket.trace_url,
    }


async def _watch_ticket(ticket_id: str, websocket: WebSocket) -> dict[str, Any] | None:
    """Send a ticket's steps to a WebSocket until the ticket is finished.

    Returns the outcome stored in the database, or None if the client left first. When there were
    no live steps (Redis is down, or the run was already over), the result is sent as one.
    """
    async def _until_closed() -> None:
        while (await websocket.receive())["type"] != "websocket.disconnect":
            pass

    client_left = asyncio.create_task(_until_closed())
    sent = 0
    try:
        async with Watcher(ticket_id) as watcher:
            while not client_left.done():
                # Every step is published before the result is saved, so once the database says
                # "finished", one more read without waiting gets the rest.
                outcome = await asyncio.to_thread(_read_outcome, ticket_id)
                if outcome is None:
                    return {"status": "failed"}
                finished = outcome["status"] in TERMINAL_STATUSES
                for node, output in await watcher.steps(wait=not finished):
                    sent += 1
                    await websocket.send_json({"node": node, "status": "done", "output": output})
                if finished:
                    if not sent:
                        await websocket.send_json(
                            {"node": "action_node", "status": "done", "output": public_step_output(outcome)}
                        )
                    return outcome
        return None
    finally:
        client_left.cancel()


# ── WebSocket ─────────────────────────────────────────────────────────────────

@app.websocket("/ws/{ticket_id}")
async def websocket_ticket(
    websocket: WebSocket,
    ticket_id: str,
) -> None:
    """Show a ticket's progress live. The background worker runs it; this only watches.

    Protocol
    --------
    Client → server (first message)::

        {"token": "<JWT>"}

    Server → client, one message per finished step, then the end::

        {"node": "intake_node", "status": "done", "output": {...}}
        {"node": "graph", "status": "complete", "ticket_status": "...", "resolution": "...", "trace_url": "..."}

    A problem is sent as ``{"error": "...", "code": "..."}``.
    """
    await websocket.accept()
    log.info("ws.accepted", ticket_id=ticket_id)

    async def _refuse(error: str, code: str) -> None:
        await websocket.send_json({"error": error, "code": code})
        await websocket.close(1008)

    try:
        try:
            payload: dict = await asyncio.wait_for(websocket.receive_json(), timeout=5.0)
        except TimeoutError:
            await _refuse("Auth timeout", "WS_AUTH_TIMEOUT")
            return
        refusal = await asyncio.to_thread(_ws_refusal, ticket_id, str(payload.get("token", "")))
        if refusal is not None:
            await _refuse(*refusal)
            return

        outcome = await _watch_ticket(ticket_id, websocket)
        if outcome is None:
            log.info("ws.client_gone", ticket_id=ticket_id)
            return
        await websocket.send_json({
            "node": "graph",
            "status": "complete",
            "ticket_status": outcome["status"],
            "resolution": employee_reply(outcome["status"], outcome.get("resolution")),
            "escalation_reason": outcome.get("escalation_reason"),
            "trace_url": outcome.get("trace_url"),
        })
        log.info("ws.complete", ticket_id=ticket_id, status=outcome["status"])
    except (WebSocketDisconnect, RuntimeError):
        log.info("ws.disconnect", ticket_id=ticket_id)
    except Exception:
        log.exception("ws.error", ticket_id=ticket_id)
        with suppress(Exception):
            await websocket.send_json({"error": "An internal error occurred.", "code": "WS_ERROR"})
    finally:
        with suppress(Exception):
            await websocket.close()


def _ws_refusal(ticket_id: str, token: str) -> tuple[str, str] | None:
    """Check the token and the ticket's owner. Returns (message, code) to refuse, or None."""
    with new_session() as db:
        try:
            claims = _decode_token(token)
            jti = claims.get("jti")
            if jti and db.get(TokenBlocklistModel, jti):
                raise PermissionError("token revoked")
        except Exception:
            return "Unauthorized", "WS_UNAUTHORIZED"
        ticket = db.get(TicketModel, ticket_id)
        if ticket is None:
            return "ticket not found", "TICKET_NOT_FOUND"
        if ticket.user_id != claims.get("sub"):
            return "Ticket not owned by caller", "WS_FORBIDDEN"
    return None


# ── SPA catch-all — must be registered LAST ───────────────────────────────────
# Serves index.html for every path not handled by the API routes above.
# React Router then handles client-side navigation.

@app.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
async def serve_spa(full_path: str) -> FileResponse:
    """Return the React SPA shell for any unknown path."""
    index = os.path.join(_FRONTEND_DIST, "index.html")
    if os.path.isfile(index):
        return FileResponse(index)
    raise HTTPException(status_code=404, detail="Frontend not built — run: cd frontend && npm run build")
