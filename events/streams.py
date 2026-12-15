"""Reading Redis Streams as a consumer group [P2].

A message stays with its group until it is acknowledged, so one whose consumer died is still there.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from redis.exceptions import ResponseError

from core.redis_client import client, key


@dataclass(frozen=True)
class Delivery:
    """One message handed to this consumer."""

    stream: str
    group: str
    entry_id: str
    fields: dict[str, str]


def _ensure_group(stream: str, group: str) -> None:
    """Create the stream and group if missing. Starts at 0, so nothing published earlier is skipped."""
    try:
        client().xgroup_create(key(stream), group, id="0", mkstream=True)
    except ResponseError as exc:
        if "BUSYGROUP" not in str(exc):
            raise


def read(stream: str, group: str, consumer: str, count: int, wait_seconds: float = 0) -> list[Delivery]:
    """Return up to ``count`` new messages. Raises ``RedisError`` if Redis is unavailable."""
    reply: Any = None
    for attempt in (1, 2):
        try:
            reply = client(wait_seconds).xreadgroup(
                group, consumer, {key(stream): ">"}, count=count, block=int(wait_seconds * 1000) or None
            )
            break
        except ResponseError as exc:
            if attempt == 2 or "NOGROUP" not in str(exc):
                raise
            _ensure_group(stream, group)  # first use, or Redis lost its data
    entries = reply[0][1] if reply else []
    return [Delivery(stream, group, entry_id, fields) for entry_id, fields in entries]


def ack(delivery: Delivery) -> None:
    """Finish with a message: the group forgets it and it leaves the stream."""
    pipe = client().pipeline(transaction=True)
    pipe.xack(key(delivery.stream), delivery.group, delivery.entry_id)
    pipe.xdel(key(delivery.stream), delivery.entry_id)
    pipe.execute()
