"""Count the AI tokens a ticket uses, so they can be charged to its organisation.

A run is wrapped in ``metered()``; every model call inside it, on whatever thread,
reports to the same meter (context variables are copied into worker threads).
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Meter:
    """Running total of one ticket's model calls."""

    tokens: int = 0
    calls: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, tokens: int) -> None:
        """Add one call."""
        with self._lock:
            self.tokens += tokens
            self.calls += 1


_current: ContextVar[Meter | None] = ContextVar("neuradesk_usage_meter", default=None)


@contextmanager
def metered() -> Iterator[Meter]:
    """Collect the usage of every model call made inside the block."""
    meter = Meter()
    token = _current.set(meter)
    try:
        yield meter
    finally:
        _current.reset(token)


def add_tokens(total: Any) -> None:
    """Report one call's tokens (ignored outside ``metered()`` or when not a number)."""
    meter = _current.get()
    if meter is not None and isinstance(total, int):
        meter.add(total)
