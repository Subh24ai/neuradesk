"""The trace a piece of work belongs to: one ID from the request to the worker and the audit log [O2].

A W3C ``traceparent`` string travels between processes. OpenTelemetry takes over creating it in
B3; the format stays the same.
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

import structlog

_VALID = re.compile(r"00-(?!0{32})[0-9a-f]{32}-(?!0{16})[0-9a-f]{16}-[0-9a-f]{2}")
_current: ContextVar[str | None] = ContextVar("traceparent", default=None)


def new() -> str:
    """Return a new ``traceparent``."""
    return f"00-{secrets.token_hex(16)}-{secrets.token_hex(8)}-01"


def traceparent() -> str | None:
    """Return the current ``traceparent``, to send along with a message."""
    return _current.get()


def trace_id() -> str | None:
    """Return the current trace's 32-character ID, or None outside a trace."""
    current = _current.get()
    return current.split("-")[1] if current else None


@contextmanager
def use(parent: str | None, **ids: str | None) -> Iterator[None]:
    """Continue ``parent`` (or start a trace if it is missing or malformed) for the block.

    Every log line in the block carries the trace ID and ``ids``, such as ``ticket_id``.
    """
    token = _current.set(parent if parent and _VALID.fullmatch(parent) else new())
    bound = {"trace_id": trace_id(), **{k: v for k, v in ids.items() if v is not None}}
    try:
        with structlog.contextvars.bound_contextvars(**bound):
            yield
    finally:
        _current.reset(token)
