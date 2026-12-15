"""LangSmith trace URL utilities and @traceable re-export.

Helpers
-------
get_trace_url   — resolve a run URL from an explicit ID or the current run tree
print_trace_url — print that URL to stdout (no-op when tracing is off)
traceable       — re-exported from langsmith so callers import from one place
"""

from __future__ import annotations

import os
import urllib.parse
from typing import Any

from dotenv import load_dotenv
from langsmith import Client, run_trees, traceable  # noqa: F401  traceable is re-exported

from core.redaction import redact_pii

load_dotenv()


class RedactingClient(Client):
    """LangSmith client that removes secrets, images, emails and phone numbers before anything is queued or sent.

    Every trace in the process goes through the one shared client: our @traceable
    nodes, LangGraph's own run and the chat-model calls.
    """

    def __init__(self, **kwargs: Any) -> None:
        # ``anonymizer`` sees inputs and outputs as plain JSON, whatever objects they were.
        super().__init__(anonymizer=redact_pii, hide_metadata=redact_pii, **kwargs)

    def create_run(self, *args: Any, **kwargs: Any) -> None:
        """Redact the fields the anonymizer does not cover, then record the run."""
        super().create_run(*args, **_redact_extras(kwargs))

    def update_run(self, *args: Any, **kwargs: Any) -> None:
        """Redact the fields the anonymizer does not cover, then update the run."""
        super().update_run(*args, **_redact_extras(kwargs))


def _redact_extras(kwargs: dict[str, Any]) -> dict[str, Any]:
    """Redact a run's error text and events."""
    return {k: redact_pii(v) if k in ("error", "events") else v for k, v in kwargs.items()}


# The shared client LangSmith and LangChain both fall back to. There is no public
# setter; tests/test_redaction.py fails if an upgrade stops honouring this one.
run_trees._CLIENT = RedactingClient()


def get_trace_url(run_id: str | None = None) -> str | None:
    """Return the LangSmith trace URL for the given run ID (or the current active run).

    When run_id is None, attempts to resolve the ID from the currently executing
    run tree (only works inside a @traceable-decorated call stack).  Returns None
    when LANGCHAIN_TRACING_V2 is "false" or no active run can be found.

    Args:
        run_id: Explicit LangSmith run UUID.  Pass None to auto-detect.

    Returns:
        Full HTTPS URL string, or None.
    """
    if os.getenv("LANGCHAIN_TRACING_V2", "false").lower() != "true":
        return None

    if run_id is None:
        try:
            from langsmith.run_helpers import get_current_run_tree  # type: ignore[import]

            tree = get_current_run_tree()
            if tree is None:
                return None
            run_id = str(tree.id)
        except Exception:
            return None

    project = urllib.parse.quote(
        os.getenv("LANGCHAIN_PROJECT", "neuradesk-dev"), safe=""
    )
    return f"https://smith.langchain.com/projects/{project}/r/{run_id}"


def print_trace_url(run_id: str | None = None) -> None:
    """Print the LangSmith trace URL to stdout after a graph run.

    No-op when tracing is disabled or the URL cannot be resolved.

    Args:
        run_id: Optional explicit run ID.  Defaults to auto-detect from run tree.
    """
    url = get_trace_url(run_id)
    if url:
        print(f"\n[LangSmith] Trace: {url}\n", flush=True)


__all__ = ["get_trace_url", "print_trace_url", "traceable"]
