"""Limits on every API request outside /auth, per client IP and per organisation [P10].

/auth has its own, stricter table in api/auth.py.
"""

from __future__ import annotations

from fastapi import HTTPException, status
from starlette.requests import HTTPConnection

from api.auth import _decode_token
from core.config import get_settings
from core.ratelimit import client_ip, limiter

# Route name -> (limit per client IP, limit per org), on top of the general limits.
_STRICTER: dict[str, tuple[str, str]] = {
    "create_ticket": ("30/minute", "120/minute"),
}


def _org(request: HTTPConnection) -> str | None:
    """The org in the caller's token. The route itself refuses a missing or invalid token."""
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer":
        return None
    try:
        return str(_decode_token(token).get("org_id") or "") or None
    except HTTPException:
        return None


def limit_request(request: HTTPConnection) -> None:
    """Count the request; 429 with ``Retry-After`` when its IP address or org is over a limit."""
    route = request.scope.get("route")
    if not limiter.enabled or request.scope["type"] != "http" or route is None:
        return
    # Health checks and the web app's files are not limited, and /auth limits itself.
    if not getattr(route, "include_in_schema", False) or request.url.path.startswith(("/auth/", "/health")):
        return
    cfg = get_settings()
    org = _org(request)
    checks = [("api", "ip", client_ip(request), cfg.rate_limit_per_ip)]
    if org:
        checks.append(("api", "org", org, cfg.rate_limit_per_org))
    if route.name in _STRICTER:
        per_ip, per_org = _STRICTER[route.name]
        checks.append((route.name, "ip", client_ip(request), per_ip))
        if org:
            checks.append((route.name, "org", org, per_org))
    for scope, kind, identity, rule in checks:
        if (wait := limiter.hit(rule, scope, kind, identity)) is not None:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={"error": "Too many requests. Please wait a moment and try again.", "code": "RATE_LIMITED"},
                headers={"Retry-After": str(wait)},
            )
