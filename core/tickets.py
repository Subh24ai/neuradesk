"""What a ticket's status means, and which parts of it its owner may see. Shared by the API and the worker."""

from __future__ import annotations

from typing import Any

# Nothing more happens to the ticket until a person acts.
TERMINAL_STATUSES: frozenset[str] = frozenset(
    {"resolved", "escalated", "failed", "awaiting_confirmation", "awaiting_approval", "cancelled"}
)

# Statuses whose stored reply is meant for the employee. On any other status the
# stored text is at most an AI draft the system chose not to act on (e.g. "use the
# temporary password that was issued" on a request that was escalated instead) —
# admins see it as a draft; employees must not.
EMPLOYEE_VISIBLE_REPLY: frozenset[str] = frozenset({"resolved", "cancelled"})

# Fields forwarded to the client for each finished step.
_STEP_FIELDS: frozenset[str] = frozenset(
    ("category", "confidence", "resolution", "status", "escalation_reason", "action_taken",
     "assignee_group", "trace_url")
)


def employee_reply(status: str | None, resolution: str | None) -> str | None:
    """Return the reply an employee may see for a ticket in this status."""
    return resolution if status in EMPLOYEE_VISIBLE_REPLY else None


def public_step_output(output: dict[str, Any]) -> dict[str, str]:
    """Return the fields of a step's output that may be streamed to the employee."""
    out = {k: str(v) for k, v in output.items() if k in _STEP_FIELDS and v is not None}
    if "resolution" in out and output.get("status") not in EMPLOYEE_VISIBLE_REPLY:
        del out["resolution"]
    return out
