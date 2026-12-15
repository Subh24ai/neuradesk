"""The worker's own liveness endpoint: ``GET /health``, status only."""

from __future__ import annotations

import asyncio
import time

import structlog
from redis.exceptions import RedisError

from core.config import get_settings
from events import heartbeat

log = structlog.get_logger(__name__)

_MAX_SILENCE_SECONDS: float = 60.0
_last_tick: float = 0.0


def tick() -> None:
    """Note that the consumer loop is still turning. A Redis outage doesn't stop it; a hang does."""
    global _last_tick
    _last_tick = time.monotonic()


def alive() -> bool:
    """Return whether the consumer loop turned recently."""
    return time.monotonic() - _last_tick < _MAX_SILENCE_SECONDS


async def _reply(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """Answer one HTTP request; the only path is /health."""
    try:
        request = await asyncio.wait_for(reader.readline(), timeout=5)
        path = request.split(b" ")[1] if request.count(b" ") >= 2 else b""
        ok = alive()
        status = b"404 Not Found" if path != b"/health" else b"200 OK" if ok else b"503 Service Unavailable"
        body = b'{"status": "ok"}' if status.startswith(b"200") else b'{"status": "error"}'
        writer.write(b"HTTP/1.1 " + status + b"\r\nContent-Type: application/json\r\nContent-Length: "
                     + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body)
        await writer.drain()
    except (TimeoutError, OSError, ValueError):
        pass  # the caller went away or sent something that isn't HTTP
    finally:
        writer.close()


async def serve(*, classifier_loaded: bool) -> None:
    """Answer health checks and report the heartbeat, for as long as the worker runs."""
    tick()
    server = await asyncio.start_server(_reply, host="0.0.0.0", port=get_settings().worker_port)  # noqa: S104
    async with server:
        while True:
            if alive():
                try:
                    await asyncio.to_thread(heartbeat.beat, classifier_loaded=classifier_loaded)
                except RedisError as exc:
                    log.warning("worker.heartbeat_failed", error_class="transient", exc_type=type(exc).__name__)
            await asyncio.sleep(heartbeat.BEAT_SECONDS)
