"""Escalation node — routes unresolvable tickets to a human agent group."""

import structlog

from agents.state import TicketState
from api.email import send_escalation_alert, send_ticket_notification
from core.desks import HR, desk_of, group_for
from core.secretbox import decrypt
from notifications.slack import send_slack_escalation
from tracing.langsmith import traceable

log = structlog.get_logger(__name__)


@traceable(name="escalation_node", run_type="chain", metadata={"agent": "escalation", "version": "1.0"})
def escalation_node(state: TicketState) -> TicketState:
    """Determine escalation reason and assign to the appropriate support group.

    Reads:  status, error, action_result, priority, confidence, category, trace_id
    Writes: escalated, escalation_reason, assignee_group, status
    """
    error = state.get("error")
    confidence = state.get("confidence") or 1.0
    category = state.get("category", "")
    priority = state.get("priority", "MEDIUM")

    log.info("escalation_node.start", ticket_id=state.get("ticket_id"), error=error)

    # Determine the most specific reason for escalation.
    # Reasons are shown to the employee and the admin, so they are plain
    # language; numbers and raw errors go to the logs/trace, not the ticket.
    if category == "unknown" and state.get("confidence") == 0.0:
        # The AI could not be reached, so nothing is known about the request.
        reason = "NeuraDesk couldn't read this request just now, so a support agent will pick it up."
    elif category == "unknown":
        reason = "This isn't something NeuraDesk can handle automatically, so a support agent will pick it up."
    elif confidence < 0.6:
        reason = "We weren't confident enough to act on this automatically, so a support agent will review it."
    elif error and "confirm" in error.lower():
        reason = "This change needs confirmation before anything happens."
    elif error:
        log.warning("escalation_node.action_failed", ticket_id=state.get("ticket_id"), error=error)
        reason = "We couldn't complete this automatically because a system didn't respond, so a support agent will finish it."
    else:
        # Keep the specific reason an upstream gate recorded (e.g. the
        # authorization gate's "about someone else's account") rather
        # than replacing it with a generic one.
        reason = state.get("escalation_reason") or "Routed to a support agent for review."

    desk = desk_of(category, state.get("extracted_text") or state.get("raw_text"))
    assignee = group_for(desk, priority)

    updates: dict = {
        "escalated": True,
        "escalation_reason": reason,
        "assignee_group": assignee,
        "status": "escalated",
    }

    log.info(
        "escalation_node.done",
        reason=reason,
        assignee_group=assignee,
        ticket_id=state.get("ticket_id"),
    )

    if not state.get("retry"):  # they were told when it failed the first time
        _send_escalation_notifications(state, reason, assignee, priority, private=desk == HR)

    return {**state, **updates}  # type: ignore[return-value]


def _send_escalation_notifications(
    state: TicketState,
    reason: str,
    assignee: str,
    priority: str,
    *,
    private: bool = False,
) -> None:
    """Fire support-team and user emails; log warnings on failure, never raise.

    ``private``: an HR ticket. A shared mailbox or Slack channel only learns that there is one.
    """
    ticket_id: str = state.get("ticket_id") or ""
    support_email: str = (state.get("hr_support_email") if private else None) or state.get("support_email") or ""
    team_reason = "An HR request needs a person. Open NeuraDesk to read it." if private else reason
    user_email: str = state.get("user_email") or ""
    org_name: str = state.get("org_name") or state.get("org_id") or "Unknown org"

    try:
        if support_email:
            send_escalation_alert(
                ticket_id=ticket_id,
                reason=team_reason,
                assignee_group=assignee,
                priority=priority,
                org_name=org_name,
                support_email=support_email,
            )
        else:
            log.warning(
                "escalation_node.no_support_email",
                ticket_id=ticket_id,
                hint="Set a support email in Admin → Settings to receive escalation alerts",
            )
    except Exception as exc:
        log.warning("escalation_node.support_email_failed", ticket_id=ticket_id, error=str(exc))

    try:
        if user_email:
            send_ticket_notification(
                email=user_email,
                ticket_id=ticket_id,
                status="escalated",
                resolution=None,
                escalation_reason=reason,
                assignee_group=assignee,
            )
        else:
            log.warning(
                "escalation_node.no_user_email",
                ticket_id=ticket_id,
                hint="user_email not in state — user will not receive an escalation notification",
            )
    except Exception as exc:
        log.warning("escalation_node.user_email_failed", ticket_id=ticket_id, error=str(exc))

    slack_webhook_url: str = state.get("slack_webhook_url") or ""
    try:
        if slack_webhook_url:
            send_slack_escalation(
                webhook_url=decrypt(slack_webhook_url),
                ticket_id=ticket_id,
                reason=team_reason,
                assignee_group=assignee,
                priority=priority,
                org_name=org_name,
            )
    except Exception as exc:
        log.warning("escalation_node.slack_failed", ticket_id=ticket_id, error=str(exc))
