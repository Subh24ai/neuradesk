"""Rate limiting shared by every router: who is the client, and where counts live.

Behind a proxy (Cloud Run, a load balancer) the TCP peer is the proxy, so keying
limits on it puts every user in one bucket. Each trusted proxy APPENDS the address
it saw to X-Forwarded-For, so the real client is the entry ``TRUSTED_PROXY_HOPS``
from the right; anything further left was written by the client and is ignored
(so it can't be spoofed to dodge a limit).

Settings (environment):
    TRUSTED_PROXY_HOPS      0 = use the TCP peer (default; direct exposure, local
                            dev, docker-compose). 1 = one proxy in front (Cloud Run).
    RATE_LIMIT_STORAGE_URI  "memory://" (default, per process) or a shared store such
                            as "redis://host:6379" so limits hold across instances.
"""

from __future__ import annotations

import os

from slowapi import Limiter
from starlette.requests import Request

_TRUSTED_HOPS: int = int(os.getenv("TRUSTED_PROXY_HOPS", "0") or 0)
_STORAGE_URI: str = os.getenv("RATE_LIMIT_STORAGE_URI", "memory://")
_ENABLED: bool = os.getenv("APP_ENV", "development") == "production"


def client_ip(request: Request) -> str:
    """Return the client address to rate-limit on (see module docstring)."""
    peer = request.client.host if request.client else "unknown"
    if _TRUSTED_HOPS <= 0:
        return peer
    chain = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
    if len(chain) >= _TRUSTED_HOPS:
        return chain[-_TRUSTED_HOPS]
    return peer


def make_limiter() -> Limiter:
    """A limiter keyed on the real client IP; enabled in production only."""
    return Limiter(key_func=client_ip, enabled=_ENABLED, storage_uri=_STORAGE_URI)
