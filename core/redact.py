"""Redact credential-like values from data that leaves the process (state, traces, logs).

Generic: matches on key names only, so nothing here knows which tool or pack
produced the data. Used for enterprise API results before they enter LangGraph
state and as ``process_outputs`` for traced tool calls (B20).
"""

from __future__ import annotations

import re
from typing import Any

REDACTED: str = "[REDACTED]"

# Key names that hold credentials. Searched case-insensitively anywhere in the key,
# so ``temp_password``, ``client_secret``, ``Authorization_Token`` and ``webhook_url`` match.
SECRET_KEY_PATTERN: re.Pattern[str] = re.compile(
    r"password|passwd|secret|token|api_?key|webhook|credential|private_?key",
    re.IGNORECASE,
)


def redact_secrets(value: Any) -> Any:
    """Return a copy of ``value`` with every credential-named dict key's value replaced.

    Recurses through dicts, lists and tuples. ``None`` values stay ``None`` (an
    absent secret reveals nothing). The input is never mutated.
    """
    if isinstance(value, dict):
        return {
            k: (REDACTED if v is not None and isinstance(k, str) and SECRET_KEY_PATTERN.search(k)
                else redact_secrets(v))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact_secrets(v) for v in value]
    if isinstance(value, tuple):
        return tuple(redact_secrets(v) for v in value)
    return value
