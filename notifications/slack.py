"""Slack incoming-webhook notifications for escalation alerts."""

import httpx
import structlog

from core.config import get_settings

_cfg = get_settings()

log = structlog.get_logger(__name__)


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
    send_slack_message(webhook_url, text, ticket_id)


def send_slack_message(webhook_url: str, text: str, ticket_id: str | None = None) -> None:
    """POST a message to a Slack incoming webhook. Never raises."""
    try:
        resp = httpx.post(webhook_url, json={"text": text}, timeout=_cfg.slack_webhook_timeout)
        resp.raise_for_status()
        log.info("slack.sent", ticket_id=ticket_id)
    except Exception as exc:
        # httpx puts the webhook URL in its messages, and that URL is a password.
        status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
        log.warning("slack.failed", ticket_id=ticket_id, error=type(exc).__name__, status=status)
