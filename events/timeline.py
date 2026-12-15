"""A ticket's live steps, from the worker that runs it to the WebSockets that watch it [P1].

Steps are kept for an hour in one Redis stream per ticket. They are a convenience: if Redis is
down, watchers still get the result from the database. ``run_events`` (B4) makes them permanent.

Each run writes a ``start`` entry, its steps and, once the result is saved, an ``end`` entry.
"""

from __future__ import annotations

import asyncio
import json
from types import TracebackType
from typing import Self

import structlog
from redis.exceptions import RedisError

from core.redis_client import async_client, client, key

log = structlog.get_logger(__name__)

_TTL_SECONDS: int = 3600
_MAX_ENTRIES: int = 200
_MAX_WAIT_SECONDS: float = 1.0

Step = tuple[str, dict[str, str]]


def _stream(ticket_id: str) -> str:
    """The stream of one ticket."""
    return key(f"nd:live:{ticket_id}")


def _write(ticket_id: str, entry: dict[str, str]) -> None:
    """Add an entry. Never raises: a run must not fail because nobody can watch it."""
    try:
        pipe = client().pipeline(transaction=True)
        pipe.xadd(_stream(ticket_id), entry, maxlen=_MAX_ENTRIES)  # type: ignore[arg-type]
        pipe.expire(_stream(ticket_id), _TTL_SECONDS)
        pipe.execute()
    except RedisError as exc:
        log.warning("timeline.write_failed", ticket_id=ticket_id, error_class="transient", exc_type=type(exc).__name__)


def start(ticket_id: str) -> None:
    """Mark the beginning of a run."""
    _write(ticket_id, {"mark": "start"})


def step(ticket_id: str, node: str, output: dict[str, str]) -> None:
    """Add a finished step. ``output`` must already be safe for the employee to see."""
    _write(ticket_id, {"node": node, "output": json.dumps(output)})


def end(ticket_id: str) -> None:
    """Mark that the run's result is in the database."""
    _write(ticket_id, {"mark": "end"})


class Watcher:
    """Reads one ticket's steps as they arrive. Use as ``async with Watcher(ticket_id) as watcher``."""

    def __init__(self, ticket_id: str) -> None:
        """Start before the first entry."""
        self._stream = _stream(ticket_id)
        self._after = ""
        self._redis = async_client(_MAX_WAIT_SECONDS)

    async def __aenter__(self) -> Self:
        """Return the watcher; the connection opens on first use."""
        return self

    async def __aexit__(self, *_: type[BaseException] | BaseException | TracebackType | None) -> None:
        """Close the connection."""
        await self._redis.aclose()

    async def steps(self, *, wait: bool) -> list[Step]:
        """Return new steps. ``wait`` allows up to a second for something to happen."""
        try:
            if not self._after:
                found = self._current_run(await self._redis.xrange(self._stream))
                if found or not wait:
                    return found
            reply = await self._redis.xread(
                {self._stream: self._after or "0"}, block=int(_MAX_WAIT_SECONDS * 1000) if wait else None
            )
        except RedisError as exc:
            log.warning("timeline.read_failed", error_class="transient", exc_type=type(exc).__name__)
            if wait:
                await asyncio.sleep(_MAX_WAIT_SECONDS)
            return []
        entries = reply[0][1] if reply else []
        if entries:
            self._after = entries[-1][0]
        return _steps(entries)

    def _current_run(self, entries: list[tuple[str, dict[str, str]]]) -> list[Step]:
        """Return the steps of the run in progress; an earlier, finished run is not shown again."""
        self._after = entries[-1][0] if entries else "0"
        marks = [i for i, (_, fields) in enumerate(entries) if "mark" in fields]
        if marks and entries[marks[-1]][1]["mark"] == "end":
            return []
        return _steps(entries[marks[-1]:] if marks else entries)


def _steps(entries: list[tuple[str, dict[str, str]]]) -> list[Step]:
    """Return the steps among stream entries, without the marks."""
    return [(fields["node"], json.loads(fields["output"])) for _, fields in entries if "node" in fields]
