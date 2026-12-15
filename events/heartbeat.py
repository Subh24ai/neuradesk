"""A sign of life from the workers, read by the API's deep health check."""

from __future__ import annotations

import time

from core.redis_client import client, key

_KEY: str = "nd:worker:heartbeat"
BEAT_SECONDS: float = 10.0
MAX_AGE_SECONDS: int = 45


def beat() -> None:
    """Record that a worker is running. Raises ``RedisError`` if Redis is unavailable."""
    client().set(key(_KEY), str(time.time()), ex=MAX_AGE_SECONDS)


def age_seconds() -> int | None:
    """Return how long ago a worker last reported, or None if none did recently."""
    last = client().get(key(_KEY))
    return None if last is None else max(0, int(time.time() - float(str(last))))
