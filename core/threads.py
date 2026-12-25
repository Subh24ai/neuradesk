"""Threads for slow work (AI calls, document search, email), apart from everything else.

Python gives each process one shared pool with few threads (6 on a server with 2 CPUs),
and all database work goes through it. When AI calls that take seconds used it too, a
few busy tickets kept every other request waiting.
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypeVar
from weakref import WeakKeyDictionary

from core.config import get_settings

T = TypeVar("T")
_cfg = get_settings()

_slow = ThreadPoolExecutor(
    max_workers=_cfg.max_tickets_at_once + _cfg.a2a_max_concurrent_subscriptions,
    thread_name_prefix="slow-work",
)
# One per event loop: a semaphore must not be shared between loops.
_slots: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = WeakKeyDictionary()


async def in_slow_thread(func: Callable[..., T], *args: Any) -> T:
    """Like asyncio.to_thread, but in the pool for slow work."""
    context = contextvars.copy_context()  # keeps the trace and the token meter
    return await asyncio.get_running_loop().run_in_executor(_slow, functools.partial(context.run, func, *args))


def start_slow(func: Callable[..., Any], *args: Any) -> None:
    """Start slow work that nobody waits for, such as an email."""
    _slow.submit(contextvars.copy_context().run, func, *args)


def slow_node(node: Callable[[Any], T]) -> Callable[[Any], Awaitable[T]]:
    """Let a step of the agent graph run in the pool for slow work."""

    # No functools.wraps: LangGraph would read the inner signature and pass it more arguments.
    async def run(state: Any) -> T:
        return await in_slow_thread(node, state)

    return run


def ticket_slot() -> asyncio.Semaphore:
    """``async with ticket_slot():`` waits until this process may work on one more ticket."""
    return _slots.setdefault(asyncio.get_running_loop(), asyncio.Semaphore(_cfg.max_tickets_at_once))
