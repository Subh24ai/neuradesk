"""Which mode the app runs in. Anything not explicitly "development" is production.

A forgotten APP_ENV on a server must not switch on developer conveniences
(sign-in codes in responses, no rate limits, a built-in signing key).
"""

from __future__ import annotations

import os

from dotenv import load_dotenv

load_dotenv()  # modules read the mode at import time, so .env must be loaded first


def is_development() -> bool:
    """True only when APP_ENV is exactly "development" (read per call)."""
    return os.getenv("APP_ENV", "").strip().lower() == "development"
