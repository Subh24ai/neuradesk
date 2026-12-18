"""Rate limiting shared by every router: who is the client, and where counts live [P10].

Counts live in Redis, so a limit holds across API instances. If Redis is down each process counts
in its own memory until it is back: limits get looser, never disappear.

Behind a proxy (Cloud Run, a load balancer) the TCP peer is the proxy, so keying
limits on it puts every user in one bucket. Each trusted proxy APPENDS the address
it saw to X-Forwarded-For, so the real client is the entry ``TRUSTED_PROXY_HOPS``
from the right; anything further left was written by the client and is ignored
(so it can't be spoofed to dodge a limit).

``TRUSTED_PROXY_HOPS`` (environment): 0 = use the TCP peer (default; direct exposure, local dev,
docker-compose). 1 = one proxy in front (Cloud Run).
"""

from __future__ import annotations

import hashlib
import os
import time

import structlog
from limits import RateLimitItem, parse
from limits.storage import MemoryStorage, RedisStorage
from limits.strategies import FixedWindowRateLimiter
from redis.exceptions import RedisError
from starlette.requests import HTTPConnection

from core.config import get_settings
from core.env import is_development
from core.redis_client import client, key

log = structlog.get_logger(__name__)

_TRUSTED_HOPS: int = int(os.getenv("TRUSTED_PROXY_HOPS", "0") or 0)

# After Redis failed, count in memory for this long before trying it again.
_OUTAGE_SECONDS: float = 5.0


def client_ip(request: HTTPConnection) -> str:
    """Return the client address to rate-limit on (see module docstring)."""
    peer = request.client.host if request.client else "unknown"
    if _TRUSTED_HOPS <= 0:
        return peer
    chain = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
    if len(chain) >= _TRUSTED_HOPS:
        return chain[-_TRUSTED_HOPS]
    return peer


class RateLimiter:
    """Counts hits per limit and identity. On unless APP_ENV is "development"."""

    def __init__(self) -> None:
        """Start with empty in-memory counts."""
        self.enabled: bool = not is_development()
        self._memory = FixedWindowRateLimiter(MemoryStorage())
        self._memory_until = 0.0

    def reset(self) -> None:
        """Forget the in-memory counts and any outage."""
        self._memory.storage.reset()
        self._memory_until = 0.0

    def hit(self, rule: str, scope: str, kind: str, identity: str) -> int | None:
        """Count one request against ``rule`` ("20/minute"). Returns the seconds to wait if it is over the limit.

        The identity (an IP address, email, user or org) is hashed, so Redis holds no personal data.
        """
        limit: RateLimitItem = parse(rule)
        who = (scope, kind, hashlib.sha256(identity.encode()).hexdigest()[:32])
        if time.monotonic() >= self._memory_until:
            try:
                storage = RedisStorage(get_settings().redis_url, connection_pool=client().connection_pool,
                                       key_prefix=key("nd:limit"))
                return None if FixedWindowRateLimiter(storage).hit(limit, *who) else limit.get_expiry()
            except RedisError as exc:
                self._memory_until = time.monotonic() + _OUTAGE_SECONDS
                log.warning("ratelimit.using_memory", error_class="transient", exc_type=type(exc).__name__)
        return None if self._memory.hit(limit, *who) else limit.get_expiry()


limiter = RateLimiter()
