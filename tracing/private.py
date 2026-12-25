"""Keep people's data out of LangSmith.

LangGraph and LangChain send the complete state of every step to LangSmith: ticket text,
email address, screenshot and the company's documents. This client passes on only what is
needed to follow a run: IDs, category, status, timings and token counts.
"""

from __future__ import annotations

import re
from typing import Any

from langsmith import Client

_KEPT_FIELDS: tuple[str, ...] = ("ticket_id", "org_id", "category", "status")
_TOKEN_FIELDS: tuple[str, ...] = ("input_tokens", "output_tokens", "total_tokens")
_ERROR_TYPE = re.compile(r"[A-Za-z_][\w.]*")


def _token_usage(value: Any, depth: int = 0) -> dict[str, int] | None:
    """The first token count found in a model's answer."""
    if depth > 8:
        return None
    if isinstance(value, dict):
        usage = value.get("usage_metadata")
        if isinstance(usage, dict):
            counts = {k: usage[k] for k in _TOKEN_FIELDS if isinstance(usage.get(k), int)}
            if counts:
                return counts
        value = list(value.values())
    if isinstance(value, list | tuple):
        for item in value:
            if found := _token_usage(item, depth + 1):
                return found
    return None


def safe_fields(data: Any) -> dict[str, Any]:
    """What may leave the server of a step's input or output."""
    if not isinstance(data, dict):
        return {}
    kept: dict[str, Any] = {k: data[k] for k in _KEPT_FIELDS if isinstance(data.get(k), str)}
    if usage := _token_usage(data):
        kept["usage_metadata"] = usage
    return kept


def safe_error(error: str | None) -> str | None:
    """The kind of error only: messages and tracebacks can quote the ticket."""
    if not error:
        return error
    kind = _ERROR_TYPE.match(error.strip())
    return kind.group(0) if kind else "Error"


def _scrub(run: dict[str, Any]) -> dict[str, Any]:
    """Clean every part of a run that can hold content."""
    for name in ("inputs", "outputs"):
        if run.get(name) is not None:
            run[name] = safe_fields(run[name])
    if run.get("error"):
        run["error"] = safe_error(run["error"])
    for name in ("events", "attachments"):
        if run.get(name):
            run[name] = type(run[name])()
    return run


class PrivateClient(Client):
    """A LangSmith client that removes content before anything is sent."""

    def __init__(self, **kwargs: Any) -> None:
        # The environment settings that hide everything would also drop the kept fields.
        super().__init__(**{**kwargs, "hide_inputs": False, "hide_outputs": False})

    def create_run(self, name: str, inputs: dict[str, Any], run_type: Any, **kwargs: Any) -> None:
        """Send the start of a step."""
        run = _scrub({"inputs": inputs, **kwargs})
        super().create_run(name, run.pop("inputs") or {}, run_type, **run)

    def update_run(self, run_id: Any, **kwargs: Any) -> None:
        """Send the end of a step."""
        super().update_run(run_id, **_scrub(kwargs))
