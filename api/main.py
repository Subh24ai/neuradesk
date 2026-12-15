"""FastAPI application — ticket routes, WebSocket streaming, health endpoint."""

import asyncio
import os
import time
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager, nullcontext, suppress
from datetime import UTC, datetime, timedelta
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
from sqlalchemy import text as sa_text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import Pool, QueuePool

from agents.graph import build_graph, build_initial_state, get_checkpointer
from agents.graph import graph as langgraph_graph
from agents.state import TicketState
from api.a2a import router as a2a_router
from api.admin import _publish_sse, admin_router
from api.auditing import record, record_refusal
from api.auth import _decode_token, auth_router, get_current_user
from api.middleware import TraceMiddleware
from api.models import (
    CommentListResponse,
    CommentResponse,
    OrganizationModel,
    OrgConfigModel,
    OrgKnowledgeDocModel,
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
from core.config import get_settings
from core.db.models import InboundEventModel
from core.db.session import new_session
from core.db_schema import assert_schema_at_head
from core.dspy_config import configure_dspy
from core.env import is_development
from core.logging import json_format, use_json_for_standard_logs
from core.ratelimit import make_limiter
from events import outbox
from events.intake import accept_portal_ticket, find_by_key
from events.schemas import RUNS_STREAM, RunCommand
from notifications.email import send_ticket_notification
from storage.gcs import upload_image_b64
from tracing.langsmith import get_trace_url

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

# Fields forwarded to the client in per-node WebSocket events.
_STREAM_FIELDS = frozenset(
    ("category", "confidence", "resolution", "status", "escalation_reason", "action_taken",
     "assignee_group", "trace_url")
)

# The app never creates tables; startup checks the database against these scripts.
_ALEMBIC_DIR: Path = Path(__file__).resolve().parent.parent / "alembic"

# Maximum seconds the LangGraph execution may run before the WebSocket is aborted.
_GRAPH_EXECUTION_TIMEOUT: int = _cfg.graph_execution_timeout

# How often the stale-ticket recovery job runs (seconds).
_STALE_TICKET_POLL_SECONDS: int = _cfg.stale_ticket_poll_seconds

# How often each worker polls the FAISS sentinel file for cross-worker index updates.
_FAISS_RELOAD_POLL_SECONDS: int = _cfg.faiss_reload_poll_seconds


# Shown to the employee when a run dies, times out or crashes. Technical detail
# stays in the logs and trace.
_FAILED_MESSAGE: str = (
    "We couldn't finish processing this request, so it's with your support team now. "
    "You don't need to send it again."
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
    ticket (timed from when it was queued, so one approved days later isn't failed); only one waiting longer than ``pending_ticket_max_age_seconds`` (no
    worker alive for a long time) is failed. A burst of tickets therefore queues
    instead of being failed before it runs.
    """
    now = datetime.now(UTC)
    run_cutoff = now - timedelta(seconds=_GRAPH_EXECUTION_TIMEOUT)
    queue_cutoff = now - timedelta(seconds=_cfg.pending_ticket_max_age_seconds)
    db = new_session()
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
            log.warning("stale_ticket_recovery.recovered", ticket_id=ticket.id)
        if stale:
            db.commit()
    except Exception:
        db.rollback()
        log.exception("stale_ticket_recovery.db_error")
    finally:
        db.close()


async def _stale_ticket_recovery_loop() -> None:
    """Run _recover_stale_tickets every _STALE_TICKET_POLL_SECONDS indefinitely."""
    while True:
        await asyncio.sleep(_STALE_TICKET_POLL_SECONDS)
        try:
            await asyncio.to_thread(_recover_stale_tickets)
        except Exception:
            log.exception("stale_ticket_recovery.loop_error")


async def _faiss_reload_loop() -> None:
    """Per-worker sentinel poller: reload the in-process FAISS retriever when
    another worker has persisted an updated index after a KB upload.

    Each worker maintains its own last_ts so a freshly-started worker whose
    __init__ already loaded from disk does not immediately trigger a redundant
    reload on the first poll.
    """
    sentinel_path = Path(os.environ.get("FAISS_RELOAD_SENTINEL", "faiss_reload.sentinel"))
    last_ts: float = 0.0
    while True:
        await asyncio.sleep(_FAISS_RELOAD_POLL_SECONDS)
        try:
            if sentinel_path.exists():
                ts = float(sentinel_path.read_text().strip())
                if ts > last_ts:
                    from rag.retriever import get_retriever
                    await asyncio.to_thread(lambda: get_retriever().reload())
                    last_ts = ts
                    log.info("faiss_reload.triggered", sentinel_ts=ts)
        except Exception:
            log.exception("faiss_reload.loop_error")


# How often the worker looks for queued tickets.
_PENDING_TICKET_POLL_SECONDS: float = 0.5


def _worker_slots(pool: Pool) -> int:
    """How many tickets this process runs at once: the setting, kept below the DB pool size."""
    size = pool.size() if isinstance(pool, QueuePool) else 2
    return max(1, min(_cfg.worker_concurrency, size - 1))


def _queued_ticket_ids(limit: int) -> list[str]:
    """The oldest queued tickets."""
    with new_session() as db:
        rows = (
            db.query(TicketModel.id).filter(TicketModel.status == "pending")
            .order_by(TicketModel.created_at.asc()).limit(limit).all()
        )
        return [row.id for row in rows]


async def _run_claimed(ticket_id: str) -> None:
    """Process one claimed ticket; a failure must not stop the worker."""
    try:
        await _process_ticket(ticket_id)
    except Exception:
        log.exception("pending_worker.process_error", ticket_id=ticket_id)


async def _pending_ticket_worker() -> None:
    """Run every queued ticket. This is the only place the agent graph runs.

    Requests and WebSockets only queue or watch tickets, so a burst waits here, at most
    ``_worker_slots`` at a time, instead of exhausting the API's threads and database
    connections. The claim is atomic, so several server processes can share the queue.
    """
    slots = _worker_slots(engine.pool)
    log.info("pending_worker.started", slots=slots)
    running: set[asyncio.Task[None]] = set()
    try:
        while True:
            try:
                free = slots - len(running)
                for tid in await asyncio.to_thread(_queued_ticket_ids, free) if free else []:
                    if await asyncio.to_thread(_claim_ticket, tid):
                        running.add(asyncio.create_task(_run_claimed(tid)))
            except Exception:
                log.exception("pending_worker.loop_error")
            if running:
                _, running = await asyncio.wait(
                    running, timeout=_PENDING_TICKET_POLL_SECONDS, return_when=asyncio.FIRST_COMPLETED
                )
            else:
                await asyncio.sleep(_PENDING_TICKET_POLL_SECONDS)
    finally:
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Startup: check the schema is at Alembic head, configure DSPy, init checkpointer, start recovery loop.
    Shutdown: cancel recovery loop, release checkpointer connection.
    """
    global langgraph_graph
    if json_format():
        use_json_for_standard_logs()
    assert_schema_at_head(engine, _ALEMBIC_DIR)
    configure_dspy()

    checkpointer_cm = get_checkpointer()
    async with (checkpointer_cm if checkpointer_cm is not None else nullcontext()) as checkpointer:
        if checkpointer is not None:
            await checkpointer.setup()
            langgraph_graph = build_graph(checkpointer)
            log.info("app.startup", db_url=str(engine.url), checkpointer="postgres")
        else:
            log.info("app.startup", db_url=str(engine.url), checkpointer="none")

        recovery_task = asyncio.create_task(_stale_ticket_recovery_loop())
        faiss_reload_task = asyncio.create_task(_faiss_reload_loop())
        pending_worker_task = asyncio.create_task(_pending_ticket_worker())
        try:
            yield
        finally:
            log.info("app.shutdown")
            for task in (recovery_task, faiss_reload_task, pending_worker_task):
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task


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
        db = new_session()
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
    provider = os.getenv("LLM_PROVIDER", "groq").lower()
    _key_var = {
        "groq": "GROQ_API_KEY",
        "anthropic": "ANTHROPIC_API_KEY",
        "openai": "OPENAI_API_KEY",
    }.get(provider)
    if _key_var and os.getenv(_key_var):
        checks["llm"] = "ok"
    else:
        checks["llm"] = "error: not configured"

    all_ok = all(v == "ok" for v in checks.values())
    if not all_ok:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=checks)
    return {"status": "ok", "checks": checks}


# ── Helpers ───────────────────────────────────────────────────────────────────

# Statuses whose stored reply is meant for the employee. On any other status the
# stored text is at most an AI draft the system chose not to act on (e.g. "use the
# temporary password that was issued" on a request that was escalated instead) —
# admins see it as a draft; employees must not.
_EMPLOYEE_VISIBLE_REPLY: frozenset[str] = frozenset({"resolved", "cancelled"})


def _employee_reply(status: str | None, resolution: str | None) -> str | None:
    """Return the reply an employee may see for a ticket in this status."""
    return resolution if status in _EMPLOYEE_VISIBLE_REPLY else None


def _public_node_output(node_output: dict[str, Any]) -> dict[str, str]:
    """Fields of a graph node's output that may be streamed to the employee."""
    out = {
        k: str(v)
        for k, v in node_output.items()
        if k in _STREAM_FIELDS and v is not None
    }
    if "resolution" in out and node_output.get("status") not in _EMPLOYEE_VISIBLE_REPLY:
        del out["resolution"]
    return out


def _orm_to_response(ticket: TicketModel) -> TicketResponse:
    """Map a TicketModel ORM row to the employee-facing response schema."""
    return TicketResponse(
        ticket_id=ticket.id,
        status=ticket.status,
        raw_text=ticket.raw_text,
        category=ticket.category,
        confidence=ticket.confidence,
        resolution=_employee_reply(ticket.status, ticket.resolution),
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


# ── Ticket processing (decoupled from the client connection) ──────────────────
# Only the background worker runs the agent graph. WebSockets watch: they read the
# steps from _progress when this process runs the ticket, and the database otherwise.

# Public output of each finished node, for tickets this process is running.
_progress: dict[str, list[tuple[str, dict[str, str]]]] = {}

_TERMINAL_STATUSES: frozenset[str] = frozenset(
    {"resolved", "escalated", "failed", "awaiting_confirmation", "awaiting_approval", "cancelled"}
)
# Statuses the agent graph itself ends in (everything else means it stopped early).
_GRAPH_END_STATUSES: frozenset[str] = frozenset(
    {"resolved", "escalated", "awaiting_confirmation", "awaiting_approval"}
)


def _load_org_context(db: Session, ticket: TicketModel) -> dict:
    """Return org-scoped runtime context (KB docs, API override). Never a secret: it goes into agent state."""
    ctx: dict = {
        "org_name": "",
        "org_kb_docs": [],
        "org_api_url": None,
        "support_email": os.getenv("SUPPORT_EMAIL", ""),
    }
    if ticket.org_id:
        kb_rows = (
            db.query(OrgKnowledgeDocModel)
            .filter(OrgKnowledgeDocModel.org_id == ticket.org_id)
            .all()
        )
        ctx["org_kb_docs"] = [{"title": r.title, "content": r.content} for r in kb_rows]
        org_cfg = db.get(OrgConfigModel, ticket.org_id)
        if org_cfg:
            ctx["org_api_url"] = org_cfg.itsm_url or None
        org_obj = db.get(OrganizationModel, ticket.org_id)
        ctx["org_name"] = org_obj.name if org_obj else ""
    return ctx


def _queue_extra_requests(db: Session, ticket: TicketModel, extra: list[str]) -> str:
    """Create a pending ticket for each extra request found in this ticket.

    The background worker picks them up like any other ticket, so each request
    gets its own triage, safety gates and outcome. Returns the sentence that
    tells the employee about them ('' when there are none).
    """
    texts = [t.strip() for t in extra if t and t.strip()][:3]
    for text in texts:
        # Same id on every run of the parent, so a re-run doesn't queue the request twice.
        child_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{ticket.id}:{text}"))
        if db.get(TicketModel, child_id) is not None:
            continue
        db.add(TicketModel(
            id=child_id, user_id=ticket.user_id, org_id=ticket.org_id,
            raw_text=text[:4000], channel="text", status="pending",
        ))
        outbox.add(db, RUNS_STREAM, RunCommand(command="start", ticket_id=child_id, org_id=ticket.org_id,
                                               reason="new_ticket"))
    if not texts:
        return ""
    log.info("ticket.extra_requests_queued", ticket_id=ticket.id, count=len(texts))
    quoted = "; ".join(f"“{t}”" for t in texts)
    noun = "request" if len(texts) == 1 else "requests"
    return f"Your other {noun} ({quoted}) will be handled separately — see My Tickets."


def _claim_ticket(ticket_id: str) -> bool:
    """Atomically move a ticket from 'pending' to 'processing'.

    Returns True only for the single caller that won the claim, so two server
    processes never run the same ticket.
    """
    db = new_session()
    try:
        updated = (
            db.query(TicketModel)
            .filter(TicketModel.id == ticket_id, TicketModel.status == "pending")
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


def _load_run(ticket_id: str) -> tuple[TicketState, str] | None:
    """Build the graph's starting state from the database: (state, owner's email), or None if gone.

    A ticket with a stored action that someone has since confirmed or approved resumes
    from its saved triage, so the LLM never re-classifies it.
    """
    with new_session() as db:
        ticket = db.get(TicketModel, ticket_id)
        if ticket is None:
            return None
        owner = db.get(UserModel, ticket.user_id)
        user_email = owner.email if owner else ""
        state = build_initial_state(
            ticket.raw_text,
            user_email or ticket.user_id,
            ticket.channel or "text",
            org_id=ticket.org_id,
            raw_image_b64=ticket.raw_image_b64,
            user_email=user_email,
            ticket_id=ticket_id,
            **_load_org_context(db, ticket),
        )
        if ticket.pending_action and ticket.authorized_at and ticket.authorized_by:
            by_owner = ticket.authorized_by == ticket.user_id
            state["category"] = ticket.category  # type: ignore[typeddict-item]
            state["intent"] = ticket.intent or ticket.category
            state["priority"] = ticket.priority
            state["confidence"] = ticket.confidence
            state["pending_action"] = ticket.pending_action  # type: ignore[typeddict-item]
            # The owner confirms destructive actions; only someone else approves access.
            state["action_confirmed"] = by_owner
            state["action_approved"] = not by_owner
        return state, user_email


def _save_run(ticket_id: str, final_state: dict[str, Any], trace_url: str | None, user_email: str) -> dict[str, Any]:
    """Persist a finished run and tell the admin dashboard. Returns the ticket's public outcome.

    Only a graph that reached an ending may set the ticket's status: a run that crashed
    or timed out part-way is 'failed'. Nothing is written if the ticket is no longer
    'processing' (an admin or the recovery job has dealt with it).
    """
    final_status = final_state.get("status")
    failed = final_status not in _GRAPH_END_STATUSES
    with new_session() as db:
        ticket = db.get(TicketModel, ticket_id, with_for_update=True)
        if ticket is None:
            return {"status": "failed"}
        if ticket.status != "processing":
            log.warning("ticket.changed_during_run", ticket_id=ticket_id, status=ticket.status)
            return {"status": ticket.status}
        if failed:
            log.error("ticket.incomplete_run", ticket_id=ticket_id, last_status=final_status)
        ticket.status = "failed" if failed else str(final_status)
        ticket.category = final_state.get("category")
        ticket.intent = final_state.get("intent")
        ticket.confidence = final_state.get("confidence")
        ticket.resolution = None if failed else final_state.get("resolution")
        ticket.escalation_reason = _FAILED_MESSAGE if failed else final_state.get("escalation_reason")
        ticket.assignee_group = final_state.get("assignee_group")
        ticket.priority = final_state.get("priority")
        ticket.trace_url = trace_url or final_state.get("trace_url")
        ticket.pending_action = (
            final_state.get("pending_action") if ticket.status.startswith("awaiting_") else None
        )
        if ticket.pending_action:
            # A new question needs a new answer: an earlier go-ahead doesn't carry over.
            ticket.authorized_by = ticket.authorized_at = None
        if not failed:
            note = _queue_extra_requests(db, ticket, final_state.get("extra_requests") or [])
            if note:
                # Tell the employee where the rest of their message went.
                if ticket.status in _EMPLOYEE_VISIBLE_REPLY:
                    ticket.resolution = f"{ticket.resolution or ''} {note}".strip()
                else:
                    ticket.escalation_reason = f"{ticket.escalation_reason or ''} {note}".strip()
        db.commit()
        log.info("ticket.processed", ticket_id=ticket_id, status=ticket.status)
        result = _outcome(ticket)
        event = {**result, "ticket_id": ticket.id, "user_email": user_email or None, "priority": ticket.priority}
        org_id = ticket.org_id
    if org_id:
        _publish_sse(org_id, event)
    return result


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


def _requeue(ticket_id: str) -> None:
    """Put a ticket back in the queue when the server stops in the middle of its run."""
    with new_session() as db:
        db.query(TicketModel).filter(
            TicketModel.id == ticket_id, TicketModel.status == "processing"
        ).update({"status": "pending", "updated_at": datetime.now(UTC)}, synchronize_session=False)
        db.commit()


async def _process_ticket(ticket_id: str) -> dict[str, Any]:
    """Run the agent graph for an already-claimed ticket, persist, and notify.

    Called by the background worker only. Database sessions are opened before and after
    the run, in a thread, so no connection is held while the agents wait for an LLM.
    Returns the ticket's outcome.
    """
    loaded = await asyncio.to_thread(_load_run, ticket_id)
    if loaded is None:
        return {"status": "failed"}
    initial_state, user_email = loaded
    final_state: dict[str, Any] = {}
    steps = _progress[ticket_id] = []

    async def _run() -> None:
        # LangGraph runs the nodes that block (LLM, models, search) in worker threads.
        async for chunk in langgraph_graph.astream(
            initial_state,
            config={"configurable": {"thread_id": ticket_id}},
            stream_mode="updates",
        ):
            for node_name, node_output in chunk.items():
                final_state.update(node_output)
                steps.append((node_name, _public_node_output(node_output)))

    try:
        try:
            await asyncio.wait_for(_run(), timeout=_GRAPH_EXECUTION_TIMEOUT)
        except TimeoutError:
            log.error("ticket.process_timeout", ticket_id=ticket_id)
            final_state["status"] = None
        except asyncio.CancelledError:
            # The server is stopping. Idempotency keys make running it again safe.
            log.warning("ticket.requeued_on_shutdown", ticket_id=ticket_id)
            _requeue(ticket_id)
            raise
        except Exception as exc:
            log.exception("ticket.process_error", ticket_id=ticket_id, error=str(exc))
            final_state["status"] = None
        result = await asyncio.to_thread(_save_run, ticket_id, final_state, get_trace_url(), user_email)
    finally:
        _progress.pop(ticket_id, None)

    # Owner email on resolution (escalations notify from escalation_node).
    if result["status"] == "resolved" and user_email:
        try:
            await asyncio.to_thread(
                send_ticket_notification, user_email, ticket_id, result["status"],
                result["resolution"], result["escalation_reason"],
            )
        except Exception as exc:
            log.warning("ticket.notify_failed", ticket_id=ticket_id, error=str(exc))
    return result


def _read_outcome(ticket_id: str) -> dict[str, Any] | None:
    """A ticket's current outcome, or None if it doesn't exist."""
    with new_session() as db:
        ticket = db.get(TicketModel, ticket_id)
        return _outcome(ticket) if ticket else None


# How often a WebSocket looks for new steps, and how often it asks the database.
_WATCH_STEP_SECONDS: float = 0.1
_WATCH_DB_SECONDS: float = 1.0


async def _watch_ticket(ticket_id: str, websocket: WebSocket) -> dict[str, Any] | None:
    """Send a ticket's steps to a WebSocket until the ticket is finished.

    Returns the outcome stored in the database, or None if the client left first. A
    ticket run by another process has no live steps, so its result is sent as one.
    """
    async def _until_closed() -> None:
        while (await websocket.receive())["type"] != "websocket.disconnect":
            pass

    client_left = asyncio.create_task(_until_closed())
    steps: list[tuple[str, dict[str, str]]] | None = None
    sent = 0
    next_read = 0.0
    try:
        while not client_left.done():
            running = _progress.get(ticket_id)
            # This process has just finished the run: the result is in the database now.
            finished_here = steps is not None and running is None
            steps = running if running is not None else steps
            outcome = None
            if finished_here or time.monotonic() >= next_read:
                outcome = await asyncio.to_thread(_read_outcome, ticket_id)
                next_read = time.monotonic() + _WATCH_DB_SECONDS
                if outcome is None:
                    return {"status": "failed"}
            for node, output in (steps or [])[sent:]:
                sent += 1
                await websocket.send_json({"node": node, "status": "done", "output": output})
            if outcome and outcome["status"] in _TERMINAL_STATUSES:
                if not sent:
                    await websocket.send_json(
                        {"node": "action_node", "status": "done", "output": _public_node_output(outcome)}
                    )
                return outcome
            await asyncio.sleep(_WATCH_STEP_SECONDS)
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
            "resolution": _employee_reply(outcome["status"], outcome.get("resolution")),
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
