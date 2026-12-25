"""Idempotency-Key support for the mock enterprise API.

NeuraDesk retries a call when the answer is lost (a timeout, a dropped connection),
although the first attempt may have worked. Each call therefore carries an
``Idempotency-Key``: the first call with a key does the work, and every repeat gets
the first answer back, so leave is recorded once and one password is issued.

A real IT/HR system should behave the same way; see README.md, "Connect your IT/HR system".
Results are kept in memory, which is enough for a mock.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import structlog
from fastapi import Request, status
from fastapi.responses import JSONResponse, Response

log = structlog.get_logger(__name__)

_MAX_KEYS = 10_000


@dataclass
class _Entry:
    """One key: the request it belongs to and, once finished, the answer."""

    body_hash: str
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    body: bytes | None = None
    status_code: int = 200
    media_type: str = "application/json"


_entries: OrderedDict[str, _Entry] = OrderedDict()


def _scope(request: Request, key: str) -> str:
    """Keys are separate per caller, organisation and endpoint."""
    parts = (request.headers.get("authorization", ""), request.headers.get("x-neuradesk-org-id", ""),
             request.url.path, key)
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def _replay(entry: _Entry) -> Response:
    """The first answer again, marked as a repeat."""
    return Response(entry.body, entry.status_code, media_type=entry.media_type,
                    headers={"Idempotent-Replayed": "true"})


async def idempotency_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Run a keyed POST once; answer repeats from the stored result.

    Only successful answers are stored, so a failed call can be tried again. A repeat
    that arrives while the first call is still running waits for it. Reusing a key
    for different content is refused: it would hide a bug in the caller.
    """
    key = request.headers.get("idempotency-key")
    if request.method != "POST" or not key:
        return await call_next(request)

    body_hash = hashlib.sha256(await request.body()).hexdigest()
    scope = _scope(request, key)
    entry = _entries.setdefault(scope, _Entry(body_hash))
    while len(_entries) > _MAX_KEYS:
        _entries.popitem(last=False)

    async with entry.lock:
        if entry.body is not None:
            if entry.body_hash != body_hash:
                return JSONResponse(
                    {"detail": {"error": "This Idempotency-Key was used for a different request",
                                "code": "IDEMPOTENCY_KEY_REUSED"}},
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                )
            log.info("enterprise.idempotent_replay", path=request.url.path)
            return _replay(entry)

        response = await call_next(request)
        body = b"".join([chunk async for chunk in response.body_iterator])  # type: ignore[attr-defined]
        if response.status_code < 300:
            entry.body_hash, entry.body, entry.status_code = body_hash, body, response.status_code
            entry.media_type = response.headers.get("content-type", entry.media_type)
        return Response(body, response.status_code, headers=dict(response.headers))
