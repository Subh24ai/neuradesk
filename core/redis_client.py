"""Redis connections and key names [P2, P10].

Redis only carries work and short-lived data; Postgres stays the source of truth. Every call has a
timeout, and callers decide what an outage means for them.
"""

from __future__ import annotations

from functools import lru_cache

from redis import Redis
from redis import asyncio as aioredis
from redis.backoff import NoBackoff
from redis.retry import Retry

from core.config import get_settings

_TIMEOUT_SECONDS: float = 1.0


@lru_cache(maxsize=8)
def _client(url: str, timeout: float) -> Redis:
    """One connection pool per server and timeout."""
    return Redis.from_url(url, decode_responses=True, socket_connect_timeout=_TIMEOUT_SECONDS,
                          socket_timeout=timeout, retry=Retry(NoBackoff(), 1), health_check_interval=30)


def client(block_seconds: float = 0) -> Redis:
    """Return the shared client. ``block_seconds`` is how long a blocking read may wait."""
    return _client(get_settings().redis_url, _TIMEOUT_SECONDS + block_seconds)


def async_client(block_seconds: float = 0) -> aioredis.Redis:
    """Return a new client for one event loop; the caller closes it (``async with``)."""
    return aioredis.Redis.from_url(
        get_settings().redis_url, decode_responses=True, socket_connect_timeout=_TIMEOUT_SECONDS,
        socket_timeout=_TIMEOUT_SECONDS + block_seconds,
    )


def key(name: str) -> str:
    """Return the full name of a key or stream, with the configured prefix."""
    return f"{get_settings().redis_key_prefix}{name}"
