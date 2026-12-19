"""Wait and retry when the LLM provider says "too many requests" (HTTP 429).

Providers limit tokens per minute, so several tickets at once can hit the limit for
a few seconds. Waiting gives the employee a proper answer; giving up at once does not.
"""

from __future__ import annotations

import random
import re
import time
from collections.abc import Callable
from typing import TypeVar

import structlog

from core.config import get_settings

log = structlog.get_logger(__name__)

T = TypeVar("T")

# Groq: "Please try again in 1.005s" / "in 350ms" / "in 7m12.5s".
_TRY_AGAIN = re.compile(r"try again in\s+(?:(\d+)h)?(?:(\d+)m(?!s))?(?:(\d+(?:\.\d+)?)(ms|s))?", re.I)


def is_rate_limit(exc: BaseException) -> bool:
    """True for a 429 from any provider SDK (Groq, OpenAI, Anthropic, LiteLLM)."""
    return getattr(exc, "status_code", None) == 429 or type(exc).__name__ == "RateLimitError"


def suggested_wait(exc: BaseException) -> float | None:
    """Seconds the provider asked us to wait, or None when it didn't say."""
    m = _TRY_AGAIN.search(str(exc))
    if not m or not any(m.groups()):
        return None
    hours, minutes, amount, unit = m.groups()
    seconds = float(amount or 0) / (1000 if unit and unit.lower() == "ms" else 1)
    return int(hours or 0) * 3600 + int(minutes or 0) * 60 + seconds


def retry_on_rate_limit(call: Callable[[], T], budget: float | None = None) -> T:
    """Run ``call``, waiting and retrying while the provider is rate limiting us.

    Gives up (re-raising the error) once the waits would exceed ``budget`` seconds
    (default ``llm_rate_limit_max_wait``), e.g. when a daily limit is used up.
    Other errors are raised immediately. Blocks, so call it from a worker thread.
    """
    if budget is None:
        budget = get_settings().llm_rate_limit_max_wait
    waited = 0.0
    attempt = 0
    while True:
        try:
            return call()
        except Exception as exc:
            if not is_rate_limit(exc):
                raise
            # Jitter keeps tickets that were limited together from retrying together.
            wait = max(suggested_wait(exc) or 0.0, 2.0**attempt) + random.uniform(0, 1)
            if waited + wait > budget:
                log.warning("llm.rate_limit_gave_up", waited=round(waited, 1), next_wait=round(wait, 1))
                raise
            log.info("llm.rate_limited", wait=round(wait, 1), attempt=attempt + 1)
            time.sleep(wait)
            waited += wait
            attempt += 1
