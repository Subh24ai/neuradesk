"""Every action the audit log may hold, by kind (DATA_MODEL §4.1a, Q13).

``append`` refuses anything else, so this is the complete list of what can appear in the log.
"""

from __future__ import annotations

_BY_KIND: dict[str, tuple[str, ...]] = {
    "state_change": (
        "chain.opened", "org.created", "org.invite_regenerated",
        "user.registered", "user.verified", "user.profile_updated", "user.deactivated", "user.reactivated",
        "role.granted", "role.revoked", "invite.created", "invite.revoked",
        "auth.code_issued", "auth.code_tried", "auth.password_changed", "auth.session_started", "auth.session_ended",
        "ticket.created", "ticket.status_changed", "ticket.comment_added", "queue.message_retried",
        "kb.document.created", "kb.document.deleted",
    ),
    "approval": ("approval.requested", "approval.approved", "approval.declined"),
    "denial": ("auth.forbidden", "executor.refused"),
    "tool_call": ("tool.call.started", "tool.call.succeeded", "tool.call.failed"),
    "sensitive_read": ("data.read_sensitive",),
    # Written once by the v2_01_audit migration, from v1 history.
    "legacy": (
        "legacy.approval.approved", "legacy.ticket.resolved",
        "legacy.tool.call.started", "legacy.tool.call.succeeded", "legacy.tool.call.failed",
    ),
}

ACTIONS: dict[str, str] = {action: kind for kind, actions in _BY_KIND.items() for action in actions}
