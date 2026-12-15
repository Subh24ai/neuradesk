"""Health checks: a public one that says only "up", and a detailed one for operators [O8]."""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from api.auth import get_current_user
from api.models import TicketModel, get_db
from core.config import get_settings
from core.db.session import new_session
from core.redis_client import client
from events import heartbeat

log = structlog.get_logger(__name__)

router = APIRouter(tags=["meta"])

_bearer = HTTPBearer()

# The oldest waiting ticket is this old → the queue isn't keeping up.
_MAX_QUEUE_AGE_SECONDS: int = 600


@router.get("/health", summary="Liveness probe")
def health() -> dict[str, str]:
    """Return 200 when the API process is running. Public, so it says nothing else."""
    return {"status": "ok"}


def _operator(
    credentials: HTTPAuthorizationCredentials = Depends(_bearer), db: Session = Depends(get_db),
) -> None:
    """Allow the internal token or an admin's session. The token works even when the database is down."""
    internal = get_settings().internal_health_token
    if internal and secrets.compare_digest(credentials.credentials.encode(), internal.encode()):
        return
    if get_current_user(credentials, db).role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail={"error": "Admin access required", "code": "FORBIDDEN"},
        )


def _database() -> dict[str, Any]:
    """Run a query."""
    started = time.monotonic()
    with new_session() as db:
        db.execute(text("SELECT 1"))
    return {"status": "ok", "latency_ms": round((time.monotonic() - started) * 1000)}


def _redis() -> dict[str, Any]:
    """Ping Redis."""
    started = time.monotonic()
    client().ping()
    return {"status": "ok", "latency_ms": round((time.monotonic() - started) * 1000)}


def _queue() -> dict[str, Any]:
    """How long the oldest queued ticket has waited. Read from the database, so it works without Redis."""
    with new_session() as db:
        oldest = db.query(func.min(TicketModel.updated_at)).filter(TicketModel.status == "pending").scalar()
    age = max(0, int((datetime.now(UTC) - oldest).total_seconds())) if oldest else 0
    return {"status": "ok" if age <= _MAX_QUEUE_AGE_SECONDS else "slow", "oldest_seconds": age}


def _worker() -> dict[str, Any]:
    """How long ago a worker last reported."""
    age = heartbeat.age_seconds()
    return {"status": "ok" if age is not None else "missing", "last_seen_seconds": age}


def _classifier() -> dict[str, Any]:
    """Whether the workers run with the compiled triage classifier."""
    return {"status": heartbeat.classifier()}


_CHECKS: dict[str, Callable[[], dict[str, Any]]] = {
    "database": _database, "redis": _redis, "queue": _queue, "worker": _worker, "classifier": _classifier,
}


@router.get("/health/deep", summary="Readiness of everything behind the API (admin or internal token)")
def health_deep(_: None = Depends(_operator)) -> dict[str, Any]:
    """Report the database, Redis, queue age, worker heartbeat and triage classifier. 503 if any is not ok.

    Errors are reported as "error"; the details, which can name hosts, go to the logs only.
    """
    checks: dict[str, dict[str, Any]] = {}
    for name, check in _CHECKS.items():
        try:
            checks[name] = check()
        except Exception as exc:
            log.error("health.check_failed", check=name, exc_type=type(exc).__name__, error=str(exc))
            checks[name] = {"status": "error"}
    if any(c["status"] != "ok" for c in checks.values()):
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=checks)
    return {"status": "ok", "checks": checks}
