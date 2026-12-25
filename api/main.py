"""FastAPI application — ticket routes, WebSocket streaming, health endpoint."""

import asyncio
import os
import time
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable, Coroutine
from contextlib import asynccontextmanager, nullcontext, suppress
from datetime import UTC, datetime, timedelta
from typing import Any, TypeVar

import structlog
from dotenv import load_dotenv
from fastapi import (
    Depends,
    FastAPI,
    HTTPException,
    Query,
    Request,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from sqlalchemy import func, or_
from sqlalchemy import text as sa_text
from sqlalchemy.orm import Session

from agents.action_node import NEEDS_APPROVAL
from agents.escalation_node import escalation_node
from agents.graph import build_graph, build_initial_state, get_checkpointer
from agents.graph import graph as langgraph_graph
from api import approvals, audit, resume, retention, targets
from api.a2a import router as a2a_router
from api.admin import _publish_sse, admin_router
from api.approvals import approvals_router
from api.auth import _decode_token, _revoke_other_sessions, auth_router, caller, get_current_user
from api.conversation import conversation_router
from api.desks import alert_email
from api.email import send_ticket_notification
from api.kb_access import readable_docs
from api.models import (
    MAX_OFFSET,
    Base,
    OrganizationModel,
    OrgConfigModel,
    SessionLocal,
    TicketCreateRequest,
    TicketListResponse,
    TicketModel,
    TicketResponse,
    TokenBlocklistModel,
    UserModel,
    UserSessionModel,
    engine,
    get_db,
    release_db,
    require_pgvector,
)
from api.org import has_other_active_admin, org_router
from api.row_security import enable_row_security, is_active, limit_to_org, one_at_a_time
from api.ticket_view import employee_reply, reply_is_visible, to_response, to_responses
from api.usage import LIMIT_REACHED_MESSAGE, limit_reached, record_usage
from core.alerts import install_alerts
from core.config import get_settings
from core.desks import HR, desk_of
from core.dspy_config import configure_dspy
from core.llm import has_key
from core.llm import models as llm_models
from core.ratelimit import make_limiter
from core.security import input_guard
from core.threads import in_slow_thread, start_slow, ticket_slot
from core.usage import metered
from storage.gcs import upload_image_b64
from tracing.langsmith import get_trace_url

_cfg = get_settings()
T = TypeVar("T")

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
# Production only; keyed on the real client IP behind proxies (core/ratelimit.py).
limiter = make_limiter()

# Fields forwarded to the client in per-node WebSocket events.
_STREAM_FIELDS = frozenset(
    ("category", "confidence", "resolution", "status", "escalation_reason", "action_taken",
     "assignee_group", "trace_url")
)

# Maximum seconds the LangGraph execution may run before the WebSocket is aborted.
_GRAPH_EXECUTION_TIMEOUT: int = _cfg.graph_execution_timeout

# How often the stale-ticket recovery job runs (seconds).
_STALE_TICKET_POLL_SECONDS: int = _cfg.stale_ticket_poll_seconds


# Shown to the employee when a run dies, times out or crashes. Technical detail
# stays in the logs and trace.
_FAILED_MESSAGE: str = (
    "We couldn't finish processing this request. Please submit it again — "
    "if it's urgent, contact your support team."
)

# Statuses a ticket only holds while a runner is working on it. A ticket left in
# one of these after its run should have finished belongs to a dead run.
_IN_FLIGHT_STATUSES: tuple[str, ...] = ("processing", "triaging", "retrieving", "acting")


def _recover_stale_tickets() -> None:
    """Mark tickets whose run died as failed, without touching queued tickets.

    In flight ('processing' or an intermediate graph status) → failed once the run
    has exceeded the graph timeout, measured from the claim (``updated_at``), not
    from creation — so a ticket that waited in a queue, or a destructive action
    confirmed hours later, is never failed for its age alone.

    'pending' → left for the background worker, which processes every queued
    ticket; only one waiting longer than ``pending_ticket_max_age_seconds`` (no
    worker alive for a long time) is failed. A burst of tickets therefore queues
    instead of being failed before it runs.
    """
    now = datetime.now(UTC)
    run_cutoff = now - timedelta(seconds=_GRAPH_EXECUTION_TIMEOUT)
    queue_cutoff = now - timedelta(seconds=_cfg.pending_ticket_max_age_seconds)
    db = SessionLocal()
    try:
        stale = (
            db.query(TicketModel)
            .filter(
                or_(
                    (TicketModel.status.in_(_IN_FLIGHT_STATUSES)) & (TicketModel.updated_at < run_cutoff),
                    (TicketModel.status == "pending") & (TicketModel.updated_at < queue_cutoff),
                )
            )
            .all()
        )
        for ticket in stale:
            ticket.status = "failed"
            ticket.escalation_reason = _FAILED_MESSAGE
            log.error("stale_ticket_recovery.recovered", ticket_id=ticket.id)
        if stale:
            db.commit()
    except Exception:
        db.rollback()
        log.exception("stale_ticket_recovery.db_error")
    finally:
        db.close()


def _delete_old_audit_entries() -> None:
    """Remove activity entries older than the retention period."""
    with SessionLocal() as db:
        audit.delete_old_entries(db, _cfg.audit_retention_days)


def _delete_expired_sign_ins() -> None:
    """Remove sessions and signed-out tokens that have expired: they are refused by their date alone."""
    with SessionLocal() as db:
        now = datetime.now(UTC)
        for model in (UserSessionModel, TokenBlocklistModel):
            db.query(model).filter(model.expires_at < now).delete(synchronize_session=False)
        db.commit()


def _handle_approval_timeouts() -> None:
    """Pass on or close requests for approval that nobody decided in time."""
    with SessionLocal() as db:
        approvals.handle_timeouts(db)


def _close_unanswered_tickets() -> None:
    """Close requests whose employee never answered NeuraDesk's question."""
    with SessionLocal() as db:
        resume.close_unanswered(db)


def _alert_overdue_tickets() -> None:
    """Remind the team of tickets that wait longer than their response target."""
    with SessionLocal() as db:
        targets.alert_overdue(db)


def _delete_expired_tickets() -> None:
    """Delete screenshots and closed tickets after each organisation's own period."""
    with SessionLocal() as db:
        retention.delete_expired(db)


# The loops below share the event loop with every request, so their database work runs
# in threads: waiting for a connection on the event loop would stop the whole server.

async def _stale_ticket_recovery_loop() -> None:
    """Run _recover_stale_tickets every _STALE_TICKET_POLL_SECONDS indefinitely."""
    while True:
        await asyncio.sleep(_STALE_TICKET_POLL_SECONDS)
        try:
            await asyncio.to_thread(_recover_stale_tickets)
        except Exception:
            log.exception("stale_ticket_recovery.loop_error")
        for clean_up in (_delete_old_audit_entries, _delete_expired_sign_ins, _handle_approval_timeouts,
                         _close_unanswered_tickets, _alert_overdue_tickets, _delete_expired_tickets):
            try:
                await asyncio.to_thread(clean_up)
            except Exception:
                log.exception("cleanup.loop_error", job=clean_up.__name__)


# How often the worker scans for unclaimed tickets, and how long it waits before
# claiming one (a grace window that lets a browser WebSocket claim first so the
# user still gets the live per-node timeline).
_PENDING_TICKET_POLL_SECONDS: float = 2.0
_PENDING_TICKET_GRACE_SECONDS: int = 5


def _unclaimed_ticket_ids() -> list[str]:
    """The oldest pending tickets whose grace period is over."""
    cutoff = datetime.now(UTC) - timedelta(seconds=_PENDING_TICKET_GRACE_SECONDS)
    with SessionLocal() as db:
        return [
            r.id
            for r in db.query(TicketModel.id)
            .filter(TicketModel.status == "pending", TicketModel.created_at < cutoff)
            .order_by(TicketModel.created_at.asc())
            .limit(20)
            .all()
        ]


# Tickets being worked on right now, whoever asked for them.
_in_work: set[asyncio.Task[Any]] = set()


async def _run_ticket(ticket_id: str, **options: Any) -> dict:
    """Process a claimed ticket in a task of its own, so it outlives the connection that asked for it."""
    return await _outlive_the_caller(_process_ticket(ticket_id, **options))


async def _claim_and_run(ticket_id: str, **options: Any) -> dict | None:
    """Wait until there is room for one more ticket, then claim and process it.

    The time limit counts from the claim, so a waiting ticket stays "pending". Returns
    None when someone else claimed it first.
    """
    async def _run() -> dict | None:
        async with ticket_slot():
            if not await asyncio.to_thread(_claim_ticket, ticket_id):
                return None
            return await _process_ticket(ticket_id, **options)

    return await _outlive_the_caller(_run())


async def _outlive_the_caller(work: Coroutine[Any, Any, T]) -> T:
    """Go on when the caller is cancelled, and let shutdown wait for it."""
    task = asyncio.create_task(work)
    _in_work.add(task)
    task.add_done_callback(_in_work.discard)
    return await asyncio.shield(task)


async def _finish_tickets_in_work() -> None:
    """Shutting down, e.g. because a new version goes live: let running tickets finish first."""
    if not _in_work:
        return
    log.info("app.finishing_tickets", count=len(_in_work))
    _, late = await asyncio.wait(_in_work, timeout=_cfg.shutdown_grace_seconds)
    for task in late:
        task.cancel()
    if late:
        await asyncio.wait(late)


async def _pending_ticket_worker() -> None:
    """Process tickets that no WebSocket claimed (API clients, dropped connections).

    Ticket processing is decoupled from the client connection: every ticket is
    guaranteed to run here even if a WebSocket never opens. The claim is atomic,
    so this never double-runs a ticket a WebSocket is already handling.

    A few tickets run at once, so one slow AI answer doesn't hold up everyone behind
    it. A ticket is only claimed when it can start: the time limit counts from the claim.
    """
    running: dict[str, asyncio.Task[None]] = {}

    async def _run(tid: str) -> None:
        try:
            await _claim_and_run(tid)
        except Exception:
            log.exception("pending_worker.process_error", ticket_id=tid)
        finally:
            running.pop(tid, None)

    try:
        while True:
            if len(running) >= _cfg.background_ticket_concurrency:
                await asyncio.wait(running.values(), return_when=asyncio.FIRST_COMPLETED)
            else:
                await asyncio.sleep(_PENDING_TICKET_POLL_SECONDS)
            try:
                for tid in await asyncio.to_thread(_unclaimed_ticket_ids):
                    if len(running) >= _cfg.background_ticket_concurrency:
                        break
                    if tid not in running:  # it may still be waiting for its turn
                        running[tid] = asyncio.create_task(_run(tid))
            except Exception:
                log.exception("pending_worker.loop_error")
    finally:
        for waiting in list(running.values()):  # the tickets themselves go on: see _finish_tickets_in_work
            waiting.cancel()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Startup: create DB tables, configure DSPy, init checkpointer, start recovery loop.
    Shutdown: cancel recovery loop, release checkpointer connection.
    """
    global langgraph_graph
    install_alerts()
    require_pgvector(engine)
    with one_at_a_time(engine):
        Base.metadata.create_all(bind=engine)
        enable_row_security(engine)
    configure_dspy()

    checkpointer_cm = get_checkpointer()
    async with (checkpointer_cm if checkpointer_cm is not None else nullcontext()) as checkpointer:
        if checkpointer is not None:
            with one_at_a_time(engine):
                await checkpointer.setup()
            langgraph_graph = build_graph(checkpointer)
            log.info("app.startup", db_url=str(engine.url), checkpointer="postgres")
        else:
            log.info("app.startup", db_url=str(engine.url), checkpointer="none")

        recovery_task = asyncio.create_task(_stale_ticket_recovery_loop())
        pending_worker_task = asyncio.create_task(_pending_ticket_worker())
        try:
            yield
        finally:
            log.info("app.shutdown")
            for task in (recovery_task, pending_worker_task):
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            await _finish_tickets_in_work()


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
        os.getenv("APP_ENV", "development"),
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
        "style-src 'self' 'unsafe-inline'; "
        "font-src 'self'; img-src 'self' data: blob: https:; "
        "connect-src 'self' ws: wss:; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
    ),
}


@app.middleware("http")
async def _reject_nul(request: Request, call_next: Callable[[Request], Awaitable[Any]]) -> Any:
    """Answer 400 to a NUL character in the URL; Postgres can't take one in any lookup."""
    if "%00" in request.scope.get("query_string", b"").decode("latin-1") or "\x00" in request.url.path:
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"detail": {"error": "The address contains an invalid character.", "code": "INVALID_CHARACTER"}},
        )
    return await call_next(request)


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


@app.exception_handler(Exception)
async def _unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    """Log (and so alert about) any error no endpoint handled; show the user no detail."""
    # The route's pattern, not the address: addresses can hold IDs and tokens.
    route = getattr(request.scope.get("route"), "path", "unknown")
    log.error("http.unexpected_error", route=route, exc_type=type(exc).__name__)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": {"error": "Something went wrong on our side. Please try again in a minute.",
                            "code": "INTERNAL_ERROR"}},
    )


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
app.include_router(approvals_router)
app.include_router(conversation_router)
app.include_router(a2a_router)


# ── Health ────────────────────────────────────────────────────────────────────

@app.get("/health", tags=["meta"], summary="Liveness probe")
def health() -> dict:
    """Return 200 when the API process is running."""
    return {"status": "ok", "version": "0.1.0"}


@app.get("/health/deep", tags=["meta"], summary="Readiness probe — checks DB and RAG index")
def health_deep() -> dict:
    """Verify DB connectivity and RAG index availability. Returns 503 if any dependency is down."""
    checks: dict[str, str] = {}

    # Database check
    try:
        db = SessionLocal()
        db.execute(sa_text("SELECT 1"))
        db.close()
        checks["db"] = "ok"
    except Exception as exc:
        # Details go to the logs only — this endpoint is public.
        log.error("health.db_failed", exc_type=type(exc).__name__, error=str(exc))
        checks["db"] = "error"

    # RAG index check
    try:
        from rag.retriever import HybridRetriever
        HybridRetriever.get()
        checks["rag"] = "ok"
    except Exception as exc:
        log.error("health.rag_failed", exc_type=type(exc).__name__, error=str(exc))
        checks["rag"] = "error"

    # LLM provider config check — cheap (verifies a key is present, no round-trip),
    # so the UI "agents online" badge reflects real reachability, not just liveness.
    try:
        checks["llm"] = "ok" if any(has_key(m) for m in llm_models()) else "error: not configured"
    except ValueError:  # unknown LLM_PROVIDER
        checks["llm"] = "error: not configured"

    all_ok = all(v == "ok" for v in checks.values())
    if not all_ok:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=checks)
    return {"status": "ok", "checks": checks, "row_security": "on" if is_active(engine) else "off"}


# ── Helpers ───────────────────────────────────────────────────────────────────

# Statuses whose stored reply is meant for the employee. On any other status the
# stored text is at most an AI draft the system chose not to act on (e.g. "use the
# temporary password that was issued" on a request that was escalated instead) —
# admins see it as a draft; employees must not.
def _public_node_output(node_output: dict[str, Any]) -> dict[str, str]:
    """Fields of a graph node's output that may be streamed to the employee."""
    out = {
        k: str(v)
        for k, v in node_output.items()
        if k in _STREAM_FIELDS and v is not None
    }
    if "resolution" in out and not reply_is_visible(node_output.get("status")):
        del out["resolution"]
    return out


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
    offset: int = Query(0, ge=0, le=MAX_OFFSET),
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
        return TicketListResponse(tickets=to_responses(db, rows), total=total, limit=limit, offset=offset)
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
    summary="Create a ticket — processed server-side; open /ws/{ticket_id} for the live timeline",
)
@limiter.limit("30/minute", key_func=caller)  # per person: a whole office shares one address
def create_ticket(
    request: Request,
    req: TicketCreateRequest,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TicketResponse:
    """Persist a pending ticket and return immediately.

    Processing is decoupled from the client: a background worker runs the agent
    graph whether or not a WebSocket connects, so API clients work too. Opening
    ``/ws/{ticket_id}`` claims the ticket first and streams the live per-node
    timeline; the result is always persisted and visible in ticket history.
    """
    ticket_id = str(uuid.uuid4())
    try:
        image_url: str | None = None
        if req.image_b64:
            image_url = upload_image_b64(ticket_id, req.image_b64)

        ticket = TicketModel(
            id=ticket_id,
            user_id=current_user.id,
            org_id=current_user.org_id,
            raw_text=req.text,
            raw_image_b64=req.image_b64,
            image_url=image_url,
            channel="image" if req.image_b64 else "text",
            status="pending",
        )
        db.add(ticket)
        db.commit()
        db.refresh(ticket)
        log.info("tickets.create.pending", ticket_id=ticket.id)
        return to_response(db, ticket)
    except Exception as exc:
        db.rollback()
        log.exception("tickets.create.error", ticket_id=ticket_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"error": "Request could not be processed.", "code": "TICKET_CREATE_FAILED", "ticket_id": ticket_id},
        ) from exc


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
        return to_response(db, ticket)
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
async def confirm_action(
    ticket_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TicketResponse:
    """Execute a destructive action the owner has explicitly confirmed.

    Atomically moves the ticket from 'awaiting_confirmation' to 'processing' so a
    double-click (or two tabs) can never run the action twice, then resumes the
    graph from the ORIGINAL triage (no LLM re-classification) through the same
    _process_ticket path as every other ticket — persistence, admin SSE and the
    owner email included.

    Returns 404 if the ticket does not exist or is not owned by the caller.
    Returns 409 if the ticket is not awaiting confirmation (or is already being confirmed),
    or if it would remove the organisation's only active admin.
    """
    ticket = db.get(TicketModel, ticket_id)
    if ticket is None or ticket.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "Ticket not found", "code": "TICKET_NOT_FOUND"},
        )
    if (
        ticket.status == "awaiting_confirmation"
        and (ticket.intent or ticket.category) in _SIGN_IN_ENDING_INTENTS
        and current_user.role == "admin"
        and not has_other_active_admin(db, current_user)
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error": "You're the only admin of your organisation. Make someone else an admin "
                             "first, or cancel this request.", "code": "LAST_ADMIN"},
        )
    if ticket.status != "awaiting_confirmation" or not _claim_ticket(
        ticket_id, from_status="awaiting_confirmation"
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error": "Ticket is not awaiting confirmation", "code": "INVALID_TICKET_STATUS"},
        )

    audit.record(db, "action.confirmed", org_id=ticket.org_id, actor=current_user,
                 ticket_id=ticket_id, intent=ticket.intent or ticket.category)
    db.commit()
    release_db(db)  # others may use the connection while the action runs
    await _run_ticket(ticket_id, resume_confirmed=True)

    ticket = await asyncio.to_thread(db.get, TicketModel, ticket_id)  # read again: it was just changed
    log.info("tickets.confirm_action.done", ticket_id=ticket_id, status=ticket.status)
    return to_response(db, ticket)


@app.post(
    "/tickets/{ticket_id}/cancel",
    response_model=TicketResponse,
    tags=["tickets"],
    summary="Cancel a request that waits for your confirmation, your answer or for approval",
)
def cancel_action(
    ticket_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TicketResponse:
    """Close a ticket that waits for confirmation, details or approval, without doing anything.

    Returns 404 if the ticket does not exist or is not owned by the caller.
    Returns 409 if the ticket isn't waiting for any of them.
    """
    ticket = db.get(TicketModel, ticket_id)
    if ticket is None or ticket.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "Ticket not found", "code": "TICKET_NOT_FOUND"},
        )
    # One conditional UPDATE, so only one of "go ahead" and "cancel" can win: a ticket
    # must never say "Nothing was changed" while the action runs.
    cancelled = db.query(TicketModel).filter(
        TicketModel.id == ticket_id, TicketModel.status.in_(("awaiting_confirmation", "awaiting_approval", "awaiting_details")),
    ).update({"status": "cancelled", "resume": None, "updated_at": datetime.now(UTC)}, synchronize_session=False)
    if cancelled != 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error": "This request can no longer be cancelled", "code": "INVALID_TICKET_STATUS"},
        )
    approvals.cancelled(db, ticket_id)

    # The employee changed their mind: the ticket is closed, not handed to a person.
    ticket.escalation_reason = None
    ticket.resolution = "You cancelled this request. Nothing was changed."
    audit.record(db, "action.cancelled", org_id=ticket.org_id, actor=current_user,
                 ticket_id=ticket_id, intent=ticket.intent or ticket.category)
    db.commit()
    db.refresh(ticket)

    log.info("tickets.cancel_action.done", ticket_id=ticket_id)
    return to_response(db, ticket)


# ── Ticket processing (decoupled from the client connection) ──────────────────
# The agent graph runs here, not inside the WebSocket. Both the WebSocket (for a
# live timeline) and the background worker (for API clients / dropped sockets)
# call _process_ticket after winning an atomic claim, so a ticket is always
# processed exactly once regardless of whether a client is watching.

_TERMINAL_STATUSES: frozenset[str] = frozenset(
    {"resolved", "escalated", "failed", "awaiting_confirmation", "awaiting_approval", "awaiting_details",
     "cancelled", "rejected"}
)
# Statuses the agent graph itself ends in (everything else means it stopped early).
_GRAPH_END_STATUSES: frozenset[str] = frozenset(
    {"resolved", "escalated", "awaiting_confirmation", "awaiting_approval", "awaiting_details"}
)


def _load_org_context(db: Session, ticket: TicketModel) -> dict:
    """Return org-scoped runtime context (KB docs, API/SMTP/Slack overrides)."""
    ctx: dict = {
        "org_name": "",
        "org_kb_docs": [],
        "org_has_kb": False,
        "org_api_url": None,
        "org_api_secret": None,
        # Only for tickets without an organisation; see alert_email().
        "support_email": os.getenv("SUPPORT_EMAIL", ""),
        "hr_support_email": None,
        "slack_webhook_url": None,
    }
    if ticket.org_id:
        # Only what the employee may read: the AI can't repeat what it never sees.
        ctx["org_kb_docs"], ctx["org_has_kb"] = readable_docs(
            db, ticket.org_id, db.get(UserModel, ticket.user_id)
        )
        org_cfg = db.get(OrgConfigModel, ticket.org_id)
        if org_cfg:
            ctx["org_api_url"] = org_cfg.itsm_url or None
            ctx["org_api_secret"] = org_cfg.itsm_secret_enc or None
            ctx["slack_webhook_url"] = org_cfg.slack_webhook_url or None
        ctx["support_email"] = alert_email(db, ticket.org_id) or ""
        ctx["hr_support_email"] = alert_email(db, ticket.org_id, HR)
        org_obj = db.get(OrganizationModel, ticket.org_id)
        ctx["org_name"] = org_obj.name if org_obj else ""
    return ctx


def is_gap(final_state: dict, raw_text: str) -> bool:
    """Did an employee ask something that the documents don't answer?"""
    return bool(
        final_state.get("kb_gap") and final_state.get("status") == "escalated"
        and final_state.get("category") in ("unknown", "leave_approval")
        and final_state.get("confidence")  # zero: the AI couldn't read it at all
        and not input_guard(raw_text)
    )


def _queue_extra_requests(db: Session, ticket: TicketModel, extra: list[str]) -> str:
    """Create a pending ticket for each extra request found in this ticket.

    The background worker picks them up like any other ticket, so each request
    gets its own triage, safety gates and outcome. Returns the sentence that
    tells the employee about them ('' when there are none).
    """
    texts = [t.strip() for t in extra if t and t.strip()][:3]
    for text in texts:
        db.add(TicketModel(
            id=str(uuid.uuid4()), user_id=ticket.user_id, org_id=ticket.org_id,
            raw_text=text[:4000], channel="text", status="pending",
        ))
    if not texts:
        return ""
    log.info("ticket.extra_requests_queued", ticket_id=ticket.id, count=len(texts))
    quoted = "; ".join(f"“{t}”" for t in texts)
    noun = "request" if len(texts) == 1 else "requests"
    return f"Your other {noun} ({quoted}) will be handled separately — see My Tickets."


# Confirmed actions after which the employee must not be able to sign in here.
_SIGN_IN_ENDING_INTENTS: frozenset[str] = frozenset({"account_lock", "account_delete"})


def _end_sign_in(db: Session, owner: UserModel, final_state: dict) -> str:
    """Switch off the NeuraDesk sign-in after a confirmed account lock or deletion.

    The enterprise API only changes the corporate account. Without this the reply
    says the account is gone while its NeuraDesk login still works. The user row
    stays (tickets and audit history refer to it), deactivated exactly as when an
    admin does it, so an admin can reactivate it. Returns the sentence to add to
    the reply, or '' when nothing was done. The caller commits.
    """
    intent = final_state.get("intent")
    executed = final_state.get("action_taken") == f"{intent}_executed"
    if intent not in _SIGN_IN_ENDING_INTENTS or not executed or final_state.get("status") != "resolved":
        return ""
    owner.is_active = False
    _revoke_other_sessions(db, owner.id, keep_jti=None)
    log.info("ticket.sign_in_ended", user_id=owner.id, intent=intent)
    return "Your NeuraDesk sign-in has been turned off too."


def _claim_ticket(ticket_id: str, from_status: str = "pending") -> bool:
    """Atomically move a ticket from ``from_status`` to 'processing'.

    Returns True only for the single caller that won the claim, so the WebSocket
    and the background worker never process the same ticket twice — and a
    confirmed destructive action can never be executed twice.
    """
    db = SessionLocal()
    try:
        updated = (
            db.query(TicketModel)
            .filter(TicketModel.id == ticket_id, TicketModel.status == from_status)
            # updated_at records when the run started; stale-ticket recovery times
            # the run from here, not from when the ticket was created.
            .update(
                {"status": "processing", "updated_at": datetime.now(UTC)},
                synchronize_session=False,
            )
        )
        db.commit()
        return updated == 1
    except Exception:
        db.rollback()
        log.exception("ticket.claim_failed", ticket_id=ticket_id)
        return False
    finally:
        db.close()


async def _process_ticket(
    ticket_id: str,
    on_node: Callable[[str, dict], Awaitable[None]] | None = None,
    resume_confirmed: bool = False,
) -> dict:
    """Run the agent graph for an already-claimed ticket, persist, and notify.

    Call with ``on_node`` to stream per-node events to a WebSocket; call without
    it from the background worker. Opens its own DB session and never depends on
    a live client connection. Returns the terminal {status, resolution,
    escalation_reason, assignee_group, trace_url}.

    With ``resume_confirmed=True`` the graph resumes a ticket the owner has
    confirmed: the persisted triage is carried in (intake_node short-circuits, so
    the LLM never re-classifies) and ``action_confirmed`` is set.
    """
    db = SessionLocal()  # one step at a time uses it, each in a thread

    def _prepare() -> tuple[TicketModel, UserModel | None, str, Any, bool] | None:
        ticket = db.get(TicketModel, ticket_id)
        if ticket is None:
            return None
        limit_to_org(db, ticket.org_id)
        owner = db.get(UserModel, ticket.user_id)
        user_email = owner.email if owner else ""
        ctx = _load_org_context(db, ticket)
        approval = approvals.context(db, ticket, owner)

        initial_state = build_initial_state(
            ticket.raw_text,
            user_email or ticket.user_id,
            ticket.channel or "text",
            org_id=ticket.org_id,
            raw_image_b64=ticket.raw_image_b64,
            user_email=user_email,
            ticket_id=ticket_id,
            approval=approval,
            **ctx,
        )
        initial_state.update(resume.start_from(ticket))  # type: ignore[typeddict-item]
        granted: dict = (approval or {}).get("request") or {}
        initial_state.update(granted)  # type: ignore[typeddict-item]
        if resume_confirmed:
            initial_state["category"] = ticket.category  # type: ignore[typeddict-item]
            initial_state["intent"] = ticket.intent or ticket.category  # type: ignore[typeddict-item]
            initial_state["priority"] = ticket.priority
            initial_state["confidence"] = ticket.confidence
            initial_state["action_confirmed"] = True
        # A confirmed, approved or repeated action was already paid for: it needs no AI to run.
        over_limit = not resume_confirmed and not granted and not initial_state.get("retry") and limit_reached(db, ticket.org_id)
        # Return the connection to the pool while the agents work (up to minutes when
        # the LLM is busy). Holding one per ticket let a handful of simultaneous
        # tickets use up the pool and freeze the whole server.
        db.commit()
        return ticket, owner, user_email, initial_state, over_limit

    def _answered_by_a_person() -> bool:
        """Did an admin close or take over the ticket while the agents were working?

        Their answer stands: the employee was already emailed it. Locks the ticket.
        """
        db.refresh(ticket, with_for_update=True)
        return ticket.resolved_by is not None and ticket.status in ("resolved", "escalated")

    def _kept() -> dict:
        db.commit()
        log.info("ticket.kept_admin_answer", ticket_id=ticket_id, status=ticket.status)
        return {
            "status": ticket.status, "resolution": ticket.resolution,
            "escalation_reason": ticket.escalation_reason, "assignee_group": ticket.assignee_group,
            "category": ticket.category, "trace_url": ticket.trace_url, "kept": True,
        }

    def _save_timeout() -> None:
        if _answered_by_a_person():
            _kept()
            return
        ticket.status = "failed"
        ticket.escalation_reason = _FAILED_MESSAGE
        db.commit()

    def _save_result() -> dict:
        trace_url: str | None = get_trace_url() or final_state.get("trace_url")
        final_status = final_state.get("status")
        # Only a graph that reached an ending may set the ticket's status. A run
        # that crashed part-way leaves an intermediate status ('retrieving',
        # 'acting') in final_state — persisting it would strand the ticket.
        if _answered_by_a_person():
            if str(final_state.get("action_taken") or "").endswith("_executed"):
                audit.record(db, "action.done", org_id=ticket.org_id, target=user_email or None,
                             ticket_id=ticket_id, intent=final_state.get("intent"))
            return _kept()
        failed_reason: str | None = None
        if not final_state:
            failed_reason = _FAILED_MESSAGE
        elif final_status not in _GRAPH_END_STATUSES:
            log.error("ticket.incomplete_run", ticket_id=ticket_id, last_status=final_status)
            failed_reason = _FAILED_MESSAGE
        ticket.status = "failed" if failed_reason else str(final_status)
        ticket.category = final_state.get("category")
        ticket.intent = final_state.get("intent")
        ticket.confidence = final_state.get("confidence")
        ticket.resolution = None if failed_reason else final_state.get("resolution")
        ticket.escalation_reason = failed_reason or final_state.get("escalation_reason")
        ticket.assignee_group = final_state.get("assignee_group")
        ticket.priority = final_state.get("priority")
        ticket.trace_url = trace_url
        retried = bool(initial_state.get("retry"))
        text = final_state.get("extracted_text") or ticket.raw_text
        if not retried:  # a person may have moved it to the other team since
            ticket.desk = desk_of(ticket.category, text)
            ticket.kb_gap = is_gap(final_state, ticket.raw_text) or None
        if str(final_state.get("action_taken") or "").endswith("_executed"):
            if final_state.get("intent") in NEEDS_APPROVAL and not (
                    final_state.get("approval") or {}).get("granted_by"):
                audit.record(db, "approval.auto", org_id=ticket.org_id, target=user_email or None,
                             ticket_id=ticket_id, intent=final_state.get("intent"))
            # Recorded even if a later step failed: the IT/HR system was already changed.
            audit.record(db, "action.done", org_id=ticket.org_id, target=user_email or None,
                         ticket_id=ticket_id, intent=final_state.get("intent"))
        if ticket.status == "escalated" and not retried:  # trying again doesn't buy more time
            targets.start_clock(db, ticket)
        details_email = resume.remember(db, ticket, final_state)
        approval_email = None
        if ticket.status == "awaiting_approval" and owner is not None:
            approval_email = approvals.ask(db, ticket, owner, final_state)
        if (resume_confirmed or final_state.get("action_confirmed")) and not failed_reason and owner is not None:
            note = _end_sign_in(db, owner, final_state)
            if note:
                ticket.resolution = f"{ticket.resolution or ''} {note}".strip()
        if not failed_reason:
            note = _queue_extra_requests(db, ticket, final_state.get("extra_requests") or [])
            if note:
                # Tell the employee where the rest of their message went.
                if reply_is_visible(ticket.status):
                    ticket.resolution = f"{ticket.resolution or ''} {note}".strip()
                else:
                    ticket.escalation_reason = f"{ticket.escalation_reason or ''} {note}".strip()
        db.commit()
        log.info("ticket.processed", ticket_id=ticket_id, status=ticket.status)
        for email in filter(None, (approval_email, details_email)):
            start_slow(approvals.send_quietly, *email)

        result = {
            "status": ticket.status,
            "resolution": ticket.resolution,
            "escalation_reason": ticket.escalation_reason,
            "assignee_group": ticket.assignee_group,
            "category": ticket.category,
            "trace_url": trace_url,
        }

        if ticket.org_id:
            _publish_sse(ticket.org_id, {
                "ticket_id": ticket.id,
                "status": ticket.status,
                "category": ticket.category,
                "resolution": ticket.resolution,
                "escalation_reason": ticket.escalation_reason,
                "user_email": user_email or None,
                "priority": ticket.priority,
                "assignee_group": ticket.assignee_group,
            }, ticket.desk)
        return result

    try:
        prepared = await asyncio.to_thread(_prepare)
        if prepared is None:
            return {"status": "failed"}
        ticket, owner, user_email, initial_state, over_limit = prepared
        final_state: dict = {}

        async def _run() -> None:
            if over_limit:
                log.warning("ticket.usage_limit_reached", ticket_id=ticket_id, org_id=initial_state["org_id"])
                handed_over = await in_slow_thread(
                    escalation_node, {**initial_state, "escalation_reason": LIMIT_REACHED_MESSAGE}
                )
                final_state.update(handed_over)
                if on_node is not None:
                    await on_node("escalation_node", dict(handed_over))
                return
            async for chunk in langgraph_graph.astream(
                initial_state,
                config={"configurable": {"thread_id": ticket_id}},
                stream_mode="updates",
            ):
                for node_name, node_output in chunk.items():
                    final_state.update(node_output)
                    if on_node is not None:
                        await on_node(node_name, node_output)

        try:
            with metered() as meter:
                try:
                    await asyncio.wait_for(_run(), timeout=_GRAPH_EXECUTION_TIMEOUT)
                finally:
                    await asyncio.to_thread(record_usage, db, initial_state["org_id"], meter)
        except TimeoutError:
            log.error("ticket.process_timeout", ticket_id=ticket_id)
            await asyncio.to_thread(_save_timeout)
            return {"status": "failed", "escalation_reason": _FAILED_MESSAGE}
        except asyncio.CancelledError:
            # Client vanished (WS path) — keep going so results still persist.
            log.info("ticket.process_cancelled", ticket_id=ticket_id)
        except Exception as exc:
            log.exception("ticket.process_error", ticket_id=ticket_id, error=str(exc))

        result = await asyncio.to_thread(_save_result)

        # Owner email on resolution (escalations notify from escalation_node).
        if result["status"] == "resolved" and user_email and not result.pop("kept", False):
            try:
                start_slow(
                    send_ticket_notification, user_email, ticket_id, result["status"],
                    result["resolution"], result["escalation_reason"],
                )
            except Exception:
                log.warning("ticket.notify_failed", ticket_id=ticket_id)

        return result
    finally:
        db.close()


async def _observe_ticket(ticket_id: str, websocket: WebSocket) -> dict:
    """Stream a ticket's outcome to a WebSocket that did NOT win the claim.

    Used when another runner (the worker, or a prior connection) is already
    processing — polls the DB until terminal and emits a synthetic final event
    so the client's timeline still renders the result.
    """
    def _outcome() -> dict | None:
        with SessionLocal() as db:
            t = db.get(TicketModel, ticket_id)
            if t is None:
                return None
            return {
                "status": t.status,
                "resolution": t.resolution,
                "escalation_reason": t.escalation_reason,
                "assignee_group": t.assignee_group,
                "category": t.category,
                "trace_url": t.trace_url,
            }

    deadline = time.monotonic() + _GRAPH_EXECUTION_TIMEOUT
    while time.monotonic() < deadline:
        fields = await asyncio.to_thread(_outcome)
        if fields is None:
            return {"status": "failed"}
        if fields["status"] in _TERMINAL_STATUSES:
            with suppress(Exception):
                await websocket.send_json({
                    "node": "action_node",
                    "status": "done",
                    "output": _public_node_output(fields),
                })
            return fields
        await asyncio.sleep(0.4)
    return {"status": "failed"}


# ── WebSocket ─────────────────────────────────────────────────────────────────

@app.websocket("/ws/{ticket_id}")
async def websocket_ticket(
    websocket: WebSocket,
    ticket_id: str,
) -> None:
    """Run the agent graph for a pending ticket and stream the final result.

    Protocol
    --------
    Client → server (first message)::

        {"user_id": "..."}

    Server → client::

        {"node": "graph", "status": "complete", "resolution": "...", "trace_url": "..."}
    """
    log.info("ws.handler_entered", ticket_id=ticket_id)
    await websocket.accept()
    log.info("ws.accepted", ticket_id=ticket_id)
    db = SessionLocal()

    def _find_ticket() -> TicketModel | None:
        return db.query(TicketModel).filter_by(id=ticket_id).first()

    try:
        ticket = None
        for _ in range(_cfg.ticket_poll_attempts):
            ticket = await asyncio.to_thread(_find_ticket)
            if ticket:
                break
            await asyncio.sleep(_cfg.ticket_poll_interval)

        if ticket is None:
            await websocket.send_json({"error": "ticket not found", "code": "TICKET_NOT_FOUND"})
            await websocket.close(1008)
            return

        log.info("ws.ticket_found", ticket_id=ticket_id, status=ticket.status)
        owner_id: str = ticket.user_id
        db.close()  # don't hold a database connection while waiting for the client

        try:
            payload: dict = await asyncio.wait_for(
                websocket.receive_json(), timeout=5.0
            )
        except TimeoutError:
            await websocket.send_json({"error": "Auth timeout", "code": "WS_AUTH_TIMEOUT"})
            await websocket.close(1008)
            return

        # Validate JWT sent in the first message
        token: str = payload.get("token", "")
        try:
            jwt_payload = _decode_token(token)
            caller_id: str = jwt_payload.get("sub", "")
            jti = jwt_payload.get("jti")
            if jti and await asyncio.to_thread(db.get, TokenBlocklistModel, jti):
                raise PermissionError("token revoked")
        except Exception:
            await websocket.send_json({"error": "Unauthorized", "code": "WS_UNAUTHORIZED"})
            await websocket.close(1008)
            return

        db.close()  # nor while the agents work (the session reopens if used again)

        if owner_id != caller_id:
            await websocket.send_json({"error": "Ticket not owned by caller", "code": "WS_FORBIDDEN"})
            await websocket.close(1008)
            return

        # The WebSocket no longer runs the graph itself — processing is decoupled.
        # Win the atomic claim → run the graph here and stream the live timeline.
        # Lose it (the background worker or an earlier connection is already on it,
        # or it is already done) → observe the outcome from the DB. Either way the
        # ticket is guaranteed to be processed exactly once.
        async def _send_node(node_name: str, node_output: dict[str, Any]) -> None:
            with suppress(Exception):
                await websocket.send_json({
                    "node": node_name,
                    "status": "done",
                    "output": _public_node_output(node_output),
                })

        result = await _claim_and_run(ticket_id, on_node=_send_node)
        if result is None:
            result = await _observe_ticket(ticket_id, websocket)

        try:
            await asyncio.sleep(0.3)
            if result.get("status") == "failed":
                await websocket.send_json(
                    {"error": "An internal error occurred.", "code": "WS_PROCESSING_FAILED"}
                )
            else:
                await websocket.send_json({
                    "node": "graph",
                    "status": "complete",
                    "resolution": employee_reply(result.get("status"), result.get("resolution")),
                    "trace_url": result.get("trace_url"),
                })
            log.info("ws.complete", ticket_id=ticket_id, status=result.get("status"))
        except (WebSocketDisconnect, RuntimeError):
            log.info("ws.complete.client_gone", ticket_id=ticket_id)

    except WebSocketDisconnect:
        log.info("ws.disconnect", ticket_id=ticket_id)
    except Exception:
        log.exception("ws.error", ticket_id=ticket_id)
        with suppress(Exception):
            await websocket.send_json({"error": "An internal error occurred.", "code": "WS_ERROR"})
    finally:
        db.close()
        with suppress(Exception):
            await websocket.close()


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
