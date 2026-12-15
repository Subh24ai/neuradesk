"""Every action the audit log may hold, by kind (DATA_MODEL §4.1a, Q13).

``append`` refuses anything else, so this is the complete list of what can appear in the log.
"""

from __future__ import annotations

_BY_KIND: dict[str, tuple[str, ...]] = {
    "state_change": ("chain.opened", "ticket.created"),
    # Written once by the v2_01_audit migration, from v1 history.
    "legacy": (
        "legacy.approval.approved", "legacy.ticket.resolved",
        "legacy.tool.call.started", "legacy.tool.call.succeeded", "legacy.tool.call.failed",
    ),
}

ACTIONS: dict[str, str] = {action: kind for kind, actions in _BY_KIND.items() for action in actions}
