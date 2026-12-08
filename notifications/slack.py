"""Slack incoming-webhook notifications for escalation alerts.

The webhook URL is a credential (anyone holding it can post to the channel). It
is stored encrypted in ``org_configs.slack_webhook_url`` and looked up here, at
send time, from the org id. It never enters LangGraph state, a traced function's
arguments, or a log line (B20).
"""

import httpx
import structlog

from api.models import OrgConfigModel, SessionLocal
from core.config import get_settings

_cfg = get_settings()

log = structlog.get_logger(__name__)


def resolve_slack_webhook(org_id: str) -> str | None:
    """Return the org's Slack webhook URL (decrypted by the ORM), or None if not configured."""
    db = SessionLocal()
    try:
        cfg = db.get(OrgConfigModel, org_id)
        return (cfg.slack_webhook_url or None) if cfg else None
    finally:
        db.close()


def send_slack_escalation(
    org_id: str,
    ticket_id: str,
    reason: str,
    assignee_group: str,
    priority: str,
    org_name: str,
) -> bool:
    """POST an escalation alert to the org's Slack webhook. Never raises.

    Returns True when Slack accepted the alert, False when the org has no webhook
    or sending failed. Failures are logged by type and status only: httpx error
    messages contain the request URL, which is the secret.
    """
    try:
        webhook_url = resolve_slack_webhook(org_id)
    except Exception as exc:
        log.warning("slack.webhook_lookup_failed", ticket_id=ticket_id, org_id=org_id,
                    error_type=type(exc).__name__)
        return False
    if not webhook_url:
        return False

    text = (
        f":rotating_light: *Ticket escalated* — `{ticket_id}`\n"
        f"*Org:* {org_name}  |  *Priority:* {priority}  |  *Assignee:* {assignee_group}\n"
        f"*Reason:* {reason}"
    )
    try:
        resp = httpx.post(webhook_url, json={"text": text}, timeout=_cfg.slack_webhook_timeout)
        resp.raise_for_status()
    except httpx.HTTPStatusError as exc:
        log.warning("slack.escalation_failed", ticket_id=ticket_id,
                    status=exc.response.status_code)
        return False
    except Exception as exc:
        log.warning("slack.escalation_failed", ticket_id=ticket_id,
                    error_type=type(exc).__name__)
        return False
    log.info("slack.escalation_sent", ticket_id=ticket_id)
    return True
