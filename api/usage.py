"""Daily AI usage of each organisation, and its limit."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import structlog
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from api.models import OrgConfigModel, OrgUsageModel
from core.config import get_settings
from core.usage import Meter

log = structlog.get_logger(__name__)

LIMIT_REACHED_MESSAGE: str = (
    "Your organisation has used its automatic processing allowance for today, "
    "so a support agent will handle this request."
)


def _today() -> date:
    """Days are counted in UTC."""
    return datetime.now(UTC).date()


def daily_limit(db: Session, org_id: str) -> int:
    """Tokens this organisation may use per day (0 = no limit)."""
    cfg = db.get(OrgConfigModel, org_id)
    if cfg is not None and cfg.daily_token_limit is not None:
        return cfg.daily_token_limit
    return get_settings().org_daily_token_limit


def used_since(db: Session, org_id: str, day: date) -> tuple[int, int]:
    """(tokens, AI requests) used since a day."""
    tokens, requests = (
        db.query(func.sum(OrgUsageModel.tokens), func.sum(OrgUsageModel.ai_calls))
        .filter(OrgUsageModel.org_id == org_id, OrgUsageModel.day >= day)
        .one()
    )
    return int(tokens or 0), int(requests or 0)


def _share_used(db: Session, org_id: str) -> float:
    """How much of today's allowance is gone (1 = all): tokens or requests, whichever is more."""
    tokens, requests = used_since(db, org_id, _today())
    token_limit, request_limit = daily_limit(db, org_id), get_settings().org_daily_request_limit
    return max(tokens / token_limit if token_limit > 0 else 0.0,
               requests / request_limit if request_limit > 0 else 0.0)


def limit_reached(db: Session, org_id: str | None) -> bool:
    """True when today's allowance (tokens or requests) is used up."""
    return bool(org_id) and _share_used(db, org_id) >= 1


def record_usage(db: Session, org_id: str | None, meter: Meter) -> None:
    """Add one ticket's usage to today's total and commit. Never raises."""
    if not org_id or not meter.calls:
        return
    day = _today()

    def _add() -> int:
        return (
            db.query(OrgUsageModel)
            .filter(OrgUsageModel.org_id == org_id, OrgUsageModel.day == day)
            .update({"tokens": OrgUsageModel.tokens + meter.tokens,
                     "ai_calls": OrgUsageModel.ai_calls + meter.calls}, synchronize_session=False)
        )

    try:
        if not _add():
            try:
                with db.begin_nested():
                    db.add(OrgUsageModel(org_id=org_id, day=day, tokens=meter.tokens, ai_calls=meter.calls))
            except IntegrityError:
                _add()  # another ticket created today's row a moment ago
        db.commit()
    except Exception:
        db.rollback()
        log.exception("usage.record_failed", org_id=org_id)


def usage_summary(db: Session, org_id: str) -> dict[str, int | str | bool | None]:
    """What the admin page shows."""
    today = _today()
    tokens, requests = used_since(db, org_id, today)
    limit, request_limit = daily_limit(db, org_id), get_settings().org_daily_request_limit
    share = _share_used(db, org_id)
    midnight = datetime.combine(today + timedelta(days=1), datetime.min.time(), tzinfo=UTC)
    return {
        "tokens_today": tokens,
        "requests_today": requests,
        "tokens_this_month": used_since(db, org_id, today.replace(day=1))[0],
        "daily_limit": limit,
        "daily_request_limit": request_limit,
        "percent_used": min(100, round(share * 100)) if limit > 0 or request_limit > 0 else None,
        "limit_reached": share >= 1,
        "resets_at": midnight.isoformat(),
    }
