"""Slack incoming-webhook notifications for escalation alerts."""

import httpx
import structlog

from core.config import get_settings
from core.db.models import OrgConfigModel
from core.db.session import new_session

_cfg = get_settings()

log = structlog.get_logger(__name__)


def org_webhook_url(org_id: str | None) -> str | None:
    """Return the organisation's Slack webhook URL, or None.

    Looked up when an alert is sent because the URL is a credential: it must not
    travel through agent state, which is traced and checkpointed.
    """
    if not org_id:
        return None
    db = new_session()
    try:
        config = db.get(OrgConfigModel, org_id)
        return config.slack_webhook_url if config else None
    finally:
        db.close()


def send_slack_escalation(
    webhook_url: str,
    ticket_id: str,
    reason: str,
    assignee_group: str,
    priority: str,
    org_name: str,
) -> None:
    """POST an escalation alert to a Slack incoming webhook. Never raises."""
    text = (
        f":rotating_light: *Ticket escalated* — `{ticket_id}`\n"
        f"*Org:* {org_name}  |  *Priority:* {priority}  |  *Assignee:* {assignee_group}\n"
        f"*Reason:* {reason}"
    )
    try:
        resp = httpx.post(webhook_url, json={"text": text}, timeout=_cfg.slack_webhook_timeout)
        resp.raise_for_status()
        log.info("slack.escalation_sent", ticket_id=ticket_id)
    except Exception as exc:
        log.warning("slack.escalation_failed", ticket_id=ticket_id, error=str(exc))
