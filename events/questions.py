"""Asking the worker a knowledge question and waiting for the answer [A2A, P1].

The API has no models, so it can't search the knowledge base itself. A question lives only as long
as someone waits for it: it doesn't go through the outbox, and an expired one is skipped.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass

import structlog
from redis.exceptions import RedisError

from core.redis_client import async_client, client, key
from events import streams

log = structlog.get_logger(__name__)

_STREAM: str = "nd:questions"
_GROUP: str = "questions"
_MAX_WAITING: int = 1000
_REPLY_TTL_SECONDS: int = 60


class QueueUnavailableError(Exception):
    """Redis can't be reached, so nobody will answer."""


@dataclass(frozen=True)
class Answer:
    """The worker's answer and where it came from. ``text`` is None when the search itself failed."""

    text: str | None
    sources: list[str]


@dataclass(frozen=True)
class Question:
    """A question taken by the worker."""

    text: str
    reply_to: str
    delivery: streams.Delivery


async def send(text: str, timeout_seconds: float) -> str:
    """Send a question; returns the token to wait with. Raises ``QueueUnavailableError``."""
    reply_to = str(uuid.uuid4())
    try:
        async with async_client() as redis:
            await redis.xadd(key(_STREAM), {"text": text, "reply_to": reply_to,
                                            "expires_at": str(time.time() + timeout_seconds)}, maxlen=_MAX_WAITING)
    except RedisError as exc:
        log.warning("questions.send_failed", error_class="transient", exc_type=type(exc).__name__)
        raise QueueUnavailableError from exc
    return reply_to


async def wait(reply_to: str, timeout_seconds: float) -> Answer:
    """Wait for the answer. Raises ``TimeoutError`` or ``QueueUnavailableError``."""
    try:
        async with async_client(timeout_seconds) as redis:
            reply = await redis.blpop([_reply_key(reply_to)], timeout=timeout_seconds)  # type: ignore[misc]
    except RedisError as exc:
        log.warning("questions.wait_failed", error_class="transient", exc_type=type(exc).__name__)
        raise QueueUnavailableError from exc
    if reply is None:
        raise TimeoutError("no answer in time")
    return Answer(**json.loads(reply[1]))


def take(consumer: str, wait_seconds: float) -> Question | None:
    """Return the next question that someone still waits for, if any."""
    for delivery in streams.read(_STREAM, _GROUP, consumer, 1, wait_seconds):
        fields = delivery.fields
        if float(fields["expires_at"]) > time.time():
            return Question(fields["text"], fields["reply_to"], delivery)
        streams.ack(delivery)
    return None


def answer(question: Question, found: Answer) -> None:
    """Send the answer back and finish with the question."""
    pipe = client().pipeline(transaction=True)
    pipe.rpush(_reply_key(question.reply_to), json.dumps(asdict(found)))
    pipe.expire(_reply_key(question.reply_to), _REPLY_TTL_SECONDS)
    pipe.execute()
    streams.ack(question.delivery)


def _reply_key(reply_to: str) -> str:
    """The list the answer arrives on."""
    return key(f"nd:reply:{reply_to}")
