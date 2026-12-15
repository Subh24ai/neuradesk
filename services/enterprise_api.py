"""Mock enterprise API — ITSM and HR endpoints for NeuraDesk integration.

Run with:
    uvicorn services.enterprise_api:app --port 8001

Every endpoint requires:
    Authorization: Bearer <ENTERPRISE_API_SECRET>

Every call is appended to services/audit.jsonl via async write.
"""

import os
import secrets
import time
import uuid
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import structlog
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

import core.logging  # noqa: F401 — log lines without secrets
from services.audit_log import log_audit
from services.iam_api import router as iam_router

load_dotenv()

log = structlog.get_logger(__name__)



def _shared_secret() -> str:
    """Return ENTERPRISE_API_SECRET as currently configured (read per request)."""
    return os.environ.get("ENTERPRISE_API_SECRET", "")
_http_bearer = HTTPBearer(auto_error=True)

app = FastAPI(
    title="NeuraDesk Mock Enterprise API",
    version="0.1.0",
    description="Stub ITSM/HR/IAM service endpoints — local dev and testing only.",
)

# Mount the destructive IAM endpoints (/iam/*) on the same app/base URL so the
# action node reaches them via the existing ENTERPRISE_API_BASE_URL.
app.include_router(iam_router)


# ── Idempotency ───────────────────────────────────────────────────────────────

# Answers by (path, Authorization, Idempotency-Key). In memory: this is a stub service.
_MAX_REPLAYS = 10_000
_replays: OrderedDict[tuple[str, str, str], bytes] = OrderedDict()


@app.middleware("http")
async def _replay_repeated_keys(
    request: Request, call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    """Return the first successful answer again when a request repeats an Idempotency-Key."""
    key = request.headers.get("Idempotency-Key")
    if request.method != "POST" or not key:
        return await call_next(request)
    slot = (request.url.path, request.headers.get("Authorization", ""), key)
    if slot in _replays:
        log.info("enterprise.replayed", path=request.url.path)
        return Response(_replays[slot], media_type="application/json", headers={"Idempotent-Replayed": "true"})
    response = await call_next(request)
    if response.status_code != status.HTTP_200_OK:
        return response
    body = b"".join([chunk async for chunk in response.body_iterator])  # type: ignore[attr-defined]
    _replays[slot] = body
    if len(_replays) > _MAX_REPLAYS:
        _replays.popitem(last=False)
    return Response(body, media_type="application/json")


# ── Auth dependency ───────────────────────────────────────────────────────────

def verify_token(
    credentials: HTTPAuthorizationCredentials = Depends(_http_bearer),
) -> str:
    """Validate the Bearer token against ENTERPRISE_API_SECRET; raise 401 on mismatch."""
    secret = _shared_secret()
    if not secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error": "ENTERPRISE_API_SECRET is not configured", "code": "SECRET_NOT_CONFIGURED"},
        )
    if not secrets.compare_digest(credentials.credentials, secret):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": "Invalid API token", "code": "TOKEN_INVALID"},
        )
    return credentials.credentials


# ── Response envelope ─────────────────────────────────────────────────────────

def _envelope(action: str, destructive: bool, result: dict[str, Any]) -> dict[str, Any]:
    """Wrap result data in the standard enterprise API response shape."""
    return {
        "success": True,
        "is_mock": True,  # T13: nothing real happened
        "action": action,
        "destructive": destructive,
        "result": result,
        "timestamp": datetime.now(UTC).isoformat(),
    }


# ── Request schemas ───────────────────────────────────────────────────────────

class ResetPasswordRequest(BaseModel):
    """Body for POST /itsm/reset-password."""

    user_id: str
    email: str


class ProvisionAccessRequest(BaseModel):
    """Body for POST /itsm/provision-access."""

    user_id: str
    resource: str
    role: str


class ApproveLeaveRequest(BaseModel):
    """Body for POST /hr/approve-leave."""

    user_id: str
    start_date: str
    end_date: str
    days: int
    leave_type: str = "annual"  # annual | sick | parental | bereavement


class CreateIncidentRequest(BaseModel):
    """Body for POST /itsm/create-incident."""

    user_id: str
    description: str
    severity: str


class NotifyManagerRequest(BaseModel):
    """Body for POST /itsm/notify-manager."""

    user_id: str
    message: str


# ── Endpoints ─────────────────────────────────────────────────────────────────

@app.post(
    "/itsm/reset-password",
    summary="Reset a user's password (DESTRUCTIVE)",
    tags=["itsm"],
)
async def reset_password(
    req: ResetPasswordRequest,
    token: str = Depends(verify_token),
) -> dict:
    """Generate a temporary password for the user. Requires explicit upstream confirmation."""
    response_status = 500
    start = time.monotonic()
    try:
        result = _envelope(
            action="reset-password",
            destructive=True,
            result={
                "user_id": req.user_id,
                "email": req.email,
                "temp_password": f"Tmp-{uuid.uuid4().hex[:8]}!",
                "expires_in_hours": 24,
                "ref": f"PWD-{uuid.uuid4().hex[:6].upper()}",
            },
        )
        response_status = 200
        log.info("enterprise.reset-password", user_id=req.user_id, email=req.email)
        return result
    except Exception as exc:
        log.exception("enterprise.reset-password.error", user_id=req.user_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"error": str(exc), "code": "RESET_FAILED"},
        ) from exc
    finally:
        await log_audit(
            "/itsm/reset-password", token, req.model_dump(),
            response_status, (time.monotonic() - start) * 1000,
        )


@app.post(
    "/itsm/provision-access",
    summary="Provision resource access for a user (DESTRUCTIVE)",
    tags=["itsm"],
)
async def provision_access(
    req: ProvisionAccessRequest,
    token: str = Depends(verify_token),
) -> dict:
    """Grant a user a role on a named resource. Requires explicit upstream confirmation."""
    response_status = 500
    start = time.monotonic()
    try:
        result = _envelope(
            action="provision-access",
            destructive=True,
            result={
                "user_id": req.user_id,
                "resource": req.resource,
                "role": req.role,
                "ticket_ref": f"ACC-{uuid.uuid4().hex[:6].upper()}",
                "effective_immediately": True,
            },
        )
        response_status = 200
        log.info("enterprise.provision-access", user_id=req.user_id, resource=req.resource, role=req.role)
        return result
    except Exception as exc:
        log.exception("enterprise.provision-access.error", user_id=req.user_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"error": str(exc), "code": "PROVISION_FAILED"},
        ) from exc
    finally:
        await log_audit(
            "/itsm/provision-access", token, req.model_dump(),
            response_status, (time.monotonic() - start) * 1000,
        )


@app.post(
    "/hr/approve-leave",
    summary="Approve an employee leave request",
    tags=["hr"],
)
async def approve_leave(
    req: ApproveLeaveRequest,
    token: str = Depends(verify_token),
) -> dict:
    """Approve the requested leave dates and return an approval reference."""
    response_status = 500
    start = time.monotonic()
    try:
        result = _envelope(
            action="approve-leave",
            destructive=False,
            result={
                "user_id": req.user_id,
                "start_date": req.start_date,
                "end_date": req.end_date,
                "days_approved": req.days,
                "leave_type": req.leave_type,
                "approval_ref": f"LVE-{uuid.uuid4().hex[:6].upper()}",
                "approver": "system-auto",
            },
        )
        response_status = 200
        log.info("enterprise.approve-leave", user_id=req.user_id, days=req.days)
        return result
    except Exception as exc:
        log.exception("enterprise.approve-leave.error", user_id=req.user_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"error": str(exc), "code": "LEAVE_FAILED"},
        ) from exc
    finally:
        await log_audit(
            "/hr/approve-leave", token, req.model_dump(),
            response_status, (time.monotonic() - start) * 1000,
        )


@app.post(
    "/itsm/create-incident",
    summary="Open a new incident record",
    tags=["itsm"],
)
async def create_incident(
    req: CreateIncidentRequest,
    token: str = Depends(verify_token),
) -> dict:
    """Create an incident ticket and route it to the appropriate team."""
    response_status = 500
    start = time.monotonic()
    try:
        assigned = "sre-oncall" if req.severity.lower() in ("p1", "critical") else "tier-2-support"
        result = _envelope(
            action="create-incident",
            destructive=False,
            result={
                "incident_id": f"INC-{uuid.uuid4().hex[:8].upper()}",
                "user_id": req.user_id,
                "severity": req.severity,
                "description_preview": req.description[:200],
                "status": "open",
                "assigned_team": assigned,
            },
        )
        response_status = 200
        log.info("enterprise.create-incident", user_id=req.user_id, severity=req.severity, team=assigned)
        return result
    except Exception as exc:
        log.exception("enterprise.create-incident.error", user_id=req.user_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"error": str(exc), "code": "INCIDENT_FAILED"},
        ) from exc
    finally:
        await log_audit(
            "/itsm/create-incident", token, req.model_dump(),
            response_status, (time.monotonic() - start) * 1000,
        )


@app.post(
    "/itsm/notify-manager",
    summary="Send a notification to the user's manager",
    tags=["itsm"],
)
async def notify_manager(
    req: NotifyManagerRequest,
    token: str = Depends(verify_token),
) -> dict:
    """Deliver an email notification to the reporting manager of the given user."""
    response_status = 500
    start = time.monotonic()
    try:
        result = _envelope(
            action="notify-manager",
            destructive=False,
            result={
                "user_id": req.user_id,
                "message_preview": req.message[:100],
                "notification_id": f"NTF-{uuid.uuid4().hex[:6].upper()}",
                "channel": "email",
                "delivered": True,
            },
        )
        response_status = 200
        log.info("enterprise.notify-manager", user_id=req.user_id)
        return result
    except Exception as exc:
        log.exception("enterprise.notify-manager.error", user_id=req.user_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"error": str(exc), "code": "NOTIFY_FAILED"},
        ) from exc
    finally:
        await log_audit(
            "/itsm/notify-manager", token, req.model_dump(),
            response_status, (time.monotonic() - start) * 1000,
        )
