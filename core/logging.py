"""Log setup: secrets, emails and phone numbers are removed from every line [O2, S13].

Outside development each line is one JSON object with the trace ID; in development it is
structlog's console output. ``LOG_FORMAT`` (json or console) overrides that.

Importing this module configures structlog and the standard ``logging`` module.
``core/config.py`` imports it, so any process that uses the app's settings gets it.
Importing DSPy replaces the structlog configuration, so every module that imports
DSPy calls ``configure_logging()`` straight after.
"""

from __future__ import annotations

import json
import logging
import os
import traceback
from collections.abc import Iterable, MutableMapping
from datetime import UTC, datetime
from typing import Any

import structlog

from core.env import is_development
from core.redaction import mask_pii, redact_pii, redact_text


def _clean(text: str) -> str:
    """Return ``text`` without secrets, emails and phone numbers."""
    return mask_pii(redact_text(text))


def json_format() -> bool:
    """True when log lines are JSON."""
    chosen = os.getenv("LOG_FORMAT", "").strip().lower()
    return chosen == "json" or (chosen != "console" and not is_development())


class _ConsoleRenderer:
    """Console renderer whose input fields and final text are both redacted."""

    def __init__(self) -> None:
        # Plain tracebacks: structlog's default "rich" ones print every local
        # variable of every frame, which includes secrets and tokens.
        self._render = structlog.dev.ConsoleRenderer(
            exception_formatter=structlog.dev.plain_traceback
        )

    def __call__(self, logger: Any, name: str, event: MutableMapping[str, Any]) -> str:
        """Render one event."""
        exc_info = event.pop("exc_info", None)
        safe: dict[str, Any] = redact_pii(dict(event))
        if exc_info is not None:
            safe["exc_info"] = exc_info
        return _clean(self._render(logger, name, safe))


class _JsonRenderer:
    """Render an event as one redacted JSON object."""

    def __call__(self, logger: Any, name: str, event: MutableMapping[str, Any]) -> str:
        """Render one event."""
        structlog.processors.format_exc_info(logger, name, event)
        fields: dict[str, Any] = {**event, "timestamp": _now()}
        # Objects become text first, so what they print is redacted too.
        return json.dumps(redact_pii(json.loads(json.dumps(fields, default=str))), ensure_ascii=False)


class _JsonFormatter(logging.Formatter):
    """The same JSON for records of the standard ``logging`` module (already redacted below)."""

    def format(self, record: logging.LogRecord) -> str:
        """Format one record."""
        fields: dict[str, Any] = {
            "event": record.getMessage(), "level": record.levelname.lower(), "logger": record.name,
            "timestamp": _now(), **structlog.contextvars.get_contextvars(),
        }
        if record.exc_text:
            fields["exception"] = record.exc_text
        return json.dumps(redact_pii(fields), ensure_ascii=False, default=str)


def _now() -> str:
    """Return the current time in UTC."""
    return datetime.now(UTC).isoformat()


def configure_logging() -> None:
    """Configure structlog completely, so nothing is inherited from a library that configured it first."""
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            *([] if json_format() else [structlog.processors.TimeStamper(fmt="%Y-%m-%d %H:%M:%S", utc=False)]),
            _JsonRenderer() if json_format() else _ConsoleRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
        logger_factory=structlog.PrintLoggerFactory(),
        context_class=dict,
        cache_logger_on_first_use=False,
    )


def use_json_for_standard_logs(names: Iterable[str] = ("", "uvicorn", "uvicorn.access", "uvicorn.error")) -> None:
    """Make the handlers of these loggers write JSON. Call it after the server has set them up."""
    for name in names:
        for handler in logging.getLogger(name or None).handlers:
            handler.setFormatter(_JsonFormatter())


def _redacting_record(*args: Any, **kwargs: Any) -> logging.LogRecord:
    """Build a standard log record without secrets (httpx logs full URLs, webhooks included)."""
    record = logging.LogRecord(*args, **kwargs)
    if isinstance(record.args, tuple):
        # Only replace the arguments that change: uvicorn's formatter needs the rest as they are.
        record.args = tuple(
            safe if (safe := _clean(str(a))) != str(a) else a for a in record.args
        )
    try:
        message = record.getMessage()
    except (TypeError, ValueError):  # bad format string: logging itself reports it
        return record
    if (safe_message := _clean(message)) != message:
        record.msg, record.args = safe_message, ()
    if record.exc_info and record.exc_info[0] is not None:
        record.exc_text = _clean("".join(traceback.format_exception(*record.exc_info)).rstrip())
    return record


configure_logging()
logging.setLogRecordFactory(_redacting_record)
