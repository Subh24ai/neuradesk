"""Remove secrets and images from anything that leaves the process: traces and log lines.

Two passes. Values stored under a sensitive key ("secret", "temp_password", "otp",
"raw_image_b64", ...) are dropped whole. All other text is searched for the configured
secrets themselves, authorization headers, tokens, webhook URLs, one-time codes and
long base64 runs, so a secret pasted into an error message is caught too.
"""

from __future__ import annotations

import os
import re
from typing import Any

REDACTED: str = "[REDACTED]"

_SENSITIVE_KEY = re.compile(
    r"secret|passw(?:or)?d$|^pass$|_pass$|passcode|authorization|api_?key|webhook_url|"
    r"^(?:access_|refresh_|id_|bearer_|auth_)?token$|(?:^|_)otp$|image_b64|^cookie$",
    re.IGNORECASE,
)

# Environment variables whose values must never appear in a trace or log line.
_SECRET_ENV_VARS: tuple[str, ...] = (
    "API_SECRET_KEY", "ENTERPRISE_API_SECRET", "ORG_CREATION_SECRET", "A2A_API_KEY",
    "GROQ_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "LANGCHAIN_API_KEY",
    "LANGSMITH_API_KEY", "SMTP_PASS",
)

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{6,}", re.I), rf"\1 {REDACTED}"),
    (re.compile(r"\beyJ[\w-]+\.[\w-]+\.[\w-]+"), REDACTED),  # JWT
    (re.compile(r"hooks\.slack\.com/\S+", re.I), f"hooks.slack.com/{REDACTED}"),
    (re.compile(r"(\w+://[^\s:/@]+:)[^\s@]+(?=@)"), rf"\1{REDACTED}"),  # user:password@host
    (re.compile(r"data:image/[\w.+-]+;base64,[A-Za-z0-9+/=]+"), REDACTED),
    (re.compile(r"[A-Za-z0-9+/]{200,}={0,2}"), REDACTED),  # base64 image or file
    (re.compile(r"\b(temp(?:orary)?[ _-]?password\W{1,4}(?:is\W+)?)[^\s\"',}]+", re.I), rf"\1{REDACTED}"),
    (re.compile(r"\b(password\s*(?:[:=]|is:)\s*)[^\s\"',}]+", re.I), rf"\1{REDACTED}"),
    # A six-digit number close to "code", "OTP" or "PIN" is a one-time code.
    (re.compile(r"\b((?:code|otp|pin)\b[^\d\n]{0,20})\d{6}\b", re.I), rf"\1{REDACTED}"),
)


def redact_text(text: str) -> str:
    """Return ``text`` without secrets, codes and embedded files."""
    for name in _SECRET_ENV_VARS:
        value = os.environ.get(name, "")
        if len(value) >= 8:
            text = text.replace(value, REDACTED)
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def redact(value: Any) -> Any:
    """Return a copy of ``value`` (dicts, lists, strings) that is safe to trace, log or store."""
    if isinstance(value, dict):
        return {
            k: REDACTED if v and isinstance(k, str) and _SENSITIVE_KEY.search(k) else redact(v)
            for k, v in value.items()
        }
    if isinstance(value, list | tuple):
        return [redact(v) for v in value]
    return redact_text(value) if isinstance(value, str) else value


_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b")
# International numbers, numbers written in groups (+91 98765 43210, (020) 555-0199) and bare
# ten-digit mobiles. Dates, UUIDs, IP addresses and decimals don't match.
_PHONE = re.compile(
    r"(?<![\w.+-])(?:\+\d{1,3}[ -]?)?(?:\(\d{2,4}\) ?)?\d{3,5}[ -]\d{3,4}(?:[ -]?\d{3,4})?(?![\w-]|\.\d)"
    r"|(?<![\w.])\+\d{10,14}(?!\w)|(?<![\w.+-])[6-9]\d{9}(?![\w-]|\.\d)"
)


def mask_pii(text: str) -> str:
    """Return ``text`` with email addresses and phone numbers replaced [S13]."""
    return _PHONE.sub("[PHONE]", _EMAIL.sub("[EMAIL]", text))


def redact_pii(value: Any) -> Any:
    """Like :func:`redact`, and also masks email addresses and phone numbers."""
    return _mask(redact(value))


def _mask(value: Any) -> Any:
    """Apply :func:`mask_pii` to every string in ``value``, dict keys included."""
    if isinstance(value, dict):
        return {mask_pii(k) if isinstance(k, str) else k: _mask(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_mask(v) for v in value]
    return mask_pii(value) if isinstance(value, str) else value
