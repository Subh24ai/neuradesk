"""Checks for web addresses that organisation admins enter and the server then calls.

Without them an admin of one organisation could point NeuraDesk at the hosting
network (cloud metadata, internal services) instead of their own IT/HR system.
"""

from __future__ import annotations

import ipaddress
import os
import socket
from urllib.parse import urlsplit

from core.config import get_settings


class UnsafeUrlError(ValueError):
    """The address may not be called; the message is safe to show to an admin."""


def _private_allowed() -> bool:
    """Private addresses and plain http are for local development or self-hosting only."""
    configured = get_settings().allow_private_org_urls
    return configured if configured is not None else os.environ.get("APP_ENV", "development") != "production"


def check_outbound_url(url: str) -> str:
    """Return the normalised base address, or raise UnsafeUrlError.

    Call it when the address is saved and again before each use, because the
    name may resolve somewhere else by then. HTTPS certificate checks cover the
    moment in between.
    """
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError as exc:
        raise UnsafeUrlError("Enter a valid web address, e.g. https://itsm.example.com") from exc
    host = parts.hostname
    if parts.scheme not in ("http", "https") or not host:
        raise UnsafeUrlError("Enter a valid web address, e.g. https://itsm.example.com")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise UnsafeUrlError("The address can't contain a user name, password, ? or #")
    if not _private_allowed():
        if parts.scheme != "https":
            raise UnsafeUrlError("The address must start with https://")
        try:
            found = socket.getaddrinfo(host, port or 443, type=socket.SOCK_STREAM)
        except (OSError, UnicodeError) as exc:
            raise UnsafeUrlError("This address can't be found. Check the spelling.") from exc
        for *_, sockaddr in found:
            ip = ipaddress.ip_address(str(sockaddr[0]).split("%")[0])
            ip = getattr(ip, "ipv4_mapped", None) or ip
            if not ip.is_global or ip.is_multicast:
                raise UnsafeUrlError("The address must be reachable on the public internet")
    return f"{parts.scheme}://{parts.netloc}{parts.path}".rstrip("/")
