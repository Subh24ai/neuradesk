"""Tell the people who run NeuraDesk when something breaks.

Every error written to the log also becomes an alert, by email (``ALERT_EMAIL``) and/or
Slack (``ALERT_SLACK_WEBHOOK_URL``). The same error is sent at most once per
``alert_repeat_minutes``, with a count of the repeats. An alert names the error and the
ticket or organisation ID, never what an employee wrote.
"""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import MutableMapping
from typing import Any

import httpx
import structlog

from core.config import get_settings

log = structlog.get_logger(__name__)

# Only these parts of a log entry are sent. Error messages are not: they can quote a
# ticket, an email address or a password.
_SAFE_FIELDS: tuple[str, ...] = (
    "ticket_id", "org_id", "exc_type", "status", "models", "model", "route", "endpoint", "last_status",
)

_lock = threading.Lock()
_sent: dict[str, tuple[float, int]] = {}  # error → (when last sent, repeats since)
_inside_alert = threading.local()


def alerts_configured() -> bool:
    """True when there is somewhere to send alerts."""
    cfg = get_settings()
    return bool(cfg.alert_email or cfg.alert_slack_webhook_url)


def _due(event: str) -> int | None:
    """Repeats since the last alert if this error should be sent now, else None."""
    now, window = time.monotonic(), get_settings().alert_repeat_minutes * 60
    with _lock:
        last, repeats = _sent.get(event, (None, 0))
        if last is not None and now - last < window:
            _sent[event] = (last, repeats + 1)
            return None
        _sent[event] = (now, 0)
        return repeats


def deliver(subject: str, body: str) -> dict[str, str]:
    """Send one alert now. Returns the outcome per channel; never raises."""
    cfg = get_settings()
    outcome: dict[str, str] = {}
    _inside_alert.on = True  # an error while alerting must not cause another alert
    try:
        if cfg.alert_email:
            try:
                from html import escape

                from api.email import _send, _smtp_ready

                if _smtp_ready():
                    _send(cfg.alert_email, subject, body, f"<pre style='font-size:14px'>{escape(body)}</pre>")
                    outcome["email"] = "sent"
                else:
                    outcome["email"] = "not sent: SMTP is not configured"
            except Exception as exc:
                outcome["email"] = f"failed: {type(exc).__name__}"
        if cfg.alert_slack_webhook_url:
            try:
                httpx.post(cfg.alert_slack_webhook_url, json={"text": f":warning: *{subject}*\n{body}"},
                           timeout=cfg.slack_webhook_timeout).raise_for_status()
                outcome["slack"] = "sent"
            except Exception as exc:  # the address is a secret and httpx puts it in the message
                outcome["slack"] = f"failed: {type(exc).__name__}"
        if any(result != "sent" for result in outcome.values()):
            log.warning("alerts.not_delivered", **outcome)
        return outcome
    finally:
        _inside_alert.on = False


def alert_on_error(_logger: Any, method: str, entry: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    """structlog step: send an alert for errors, then pass the entry on unchanged."""
    if method not in ("error", "exception", "critical") or getattr(_inside_alert, "on", False):
        return entry
    if not alerts_configured():
        return entry
    event = str(entry.get("event", "error"))
    repeats = _due(event)
    if repeats is not None:
        facts = {k: entry[k] for k in _SAFE_FIELDS if entry.get(k) is not None}
        raised = sys.exc_info()[0]
        if raised is not None:
            facts.setdefault("exc_type", raised.__name__)
        lines = [f"Error: {event}", *(f"{k}: {v}" for k, v in facts.items())]
        if repeats:
            lines.append(f"It also happened {repeats} more time(s) since the last alert.")
        lines.append("Details are in the server log.")
        # Sending can take seconds; the request or ticket that failed doesn't wait for it.
        threading.Thread(target=deliver, args=(f"NeuraDesk error: {event}", "\n".join(lines)), daemon=True).start()
    return entry


def install_alerts() -> None:
    """Add the step to the app's log (once), just before entries are printed."""
    processors = list(structlog.get_config()["processors"])
    if alert_on_error not in processors:
        processors.insert(len(processors) - 1, alert_on_error)
        structlog.configure(processors=processors)
