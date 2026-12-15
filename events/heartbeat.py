"""A sign of life from the workers and the state of their classifier, read by the API's deep health check."""

from __future__ import annotations

import time
from typing import Literal

from core.redis_client import client, key

_KEY: str = "nd:worker:heartbeat"
_CLASSIFIER: str = "nd:worker:classifier"
_REFUSED: str = "nd:worker:refused"
BEAT_SECONDS: float = 10.0
MAX_AGE_SECONDS: int = 45
# The platform keeps restarting a worker that refuses to start, and each attempt renews the note.
_REFUSED_SECONDS: int = 900


def beat(*, classifier_loaded: bool) -> None:
    """Record that a worker is running, and with which classifier. Raises ``RedisError`` without Redis."""
    client().set(key(_KEY), str(time.time()), ex=MAX_AGE_SECONDS)
    client().set(key(_CLASSIFIER), "ok" if classifier_loaded else "not_loaded", ex=MAX_AGE_SECONDS)


def refused_to_start() -> None:
    """Record that a worker stopped because its classifier didn't load. Raises ``RedisError``."""
    client().set(key(_REFUSED), str(time.time()), ex=_REFUSED_SECONDS)


def started() -> None:
    """Forget earlier refusals: a worker has started since. Raises ``RedisError``."""
    client().delete(key(_REFUSED))


def classifier() -> Literal["ok", "not_loaded", "unknown"]:
    """Return the workers' classifier state. One refusal counts, even beside an older worker that runs."""
    refused, state = client().mget(key(_REFUSED), key(_CLASSIFIER))  # type: ignore[misc]
    if refused is not None or state == "not_loaded":
        return "not_loaded"
    return "ok" if state == "ok" else "unknown"


def age_seconds() -> int | None:
    """Return how long ago a worker last reported, or None if none did recently."""
    last = client().get(key(_KEY))
    return None if last is None else max(0, int(time.time() - float(str(last))))
