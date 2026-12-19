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


def tokens_used(db: Session, org_id: str, since: date | None = None) -> int:
    """Tokens used since a day (default: today)."""
    total = (
        db.query(func.sum(OrgUsageModel.tokens))
        .filter(OrgUsageModel.org_id == org_id, OrgUsageModel.day >= (since or _today()))
        .scalar()
    )
    return int(total or 0)


def limit_reached(db: Session, org_id: str | None) -> bool:
    """True when today's allowance is used up."""
    if not org_id:
        return False
    limit = daily_limit(db, org_id)
    return limit > 0 and tokens_used(db, org_id) >= limit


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


def usage_summary(db: Session, org_id: str) -> dict[str, int | str | bool]:
    """What the admin page shows."""
    today = _today()
    limit, used = daily_limit(db, org_id), tokens_used(db, org_id, today)
    midnight = datetime.combine(today + timedelta(days=1), datetime.min.time(), tzinfo=UTC)
    return {
        "tokens_today": used,
        "tokens_this_month": tokens_used(db, org_id, today.replace(day=1)),
        "daily_limit": limit,
        "limit_reached": limit > 0 and used >= limit,
        "resets_at": midnight.isoformat(),
    }
