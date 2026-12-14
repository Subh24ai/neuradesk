"""Log setup: structlog's usual console output, with secrets removed from every line.

Importing this module configures structlog and the standard ``logging`` module.
``core/config.py`` imports it, so any process that uses the app's settings gets it.
Importing DSPy replaces the structlog configuration, so every module that imports
DSPy calls ``configure_logging()`` straight after.
"""

from __future__ import annotations

import logging
import traceback
from collections.abc import MutableMapping
from typing import Any

import structlog

from core.redaction import redact, redact_text


class _RedactingRenderer:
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
        safe: dict[str, Any] = redact(dict(event))
        if exc_info is not None:
            safe["exc_info"] = exc_info
        return redact_text(self._render(logger, name, safe))


def configure_logging() -> None:
    """Install the redacting renderer in place of structlog's default one."""
    processors = [
        p for p in structlog.get_config()["processors"]
        if not isinstance(p, structlog.dev.ConsoleRenderer | _RedactingRenderer)
    ]
    structlog.configure(processors=[*processors, _RedactingRenderer()])


def _redacting_record(*args: Any, **kwargs: Any) -> logging.LogRecord:
    """Build a standard log record without secrets (httpx logs full URLs, webhooks included)."""
    record = logging.LogRecord(*args, **kwargs)
    if isinstance(record.args, tuple):
        # Only replace the arguments that change: uvicorn's formatter needs the rest as they are.
        record.args = tuple(
            safe if (safe := redact_text(str(a))) != str(a) else a for a in record.args
        )
    try:
        message = record.getMessage()
    except (TypeError, ValueError):  # bad format string: logging itself reports it
        return record
    if (safe_message := redact_text(message)) != message:
        record.msg, record.args = safe_message, ()
    if record.exc_info and record.exc_info[0] is not None:
        record.exc_text = redact_text("".join(traceback.format_exception(*record.exc_info)).rstrip())
    return record


configure_logging()
logging.setLogRecordFactory(_redacting_record)
