"""Middleware that runs around every request."""

from __future__ import annotations

from starlette.types import ASGIApp, Receive, Scope, Send

from core import trace


class TraceMiddleware:
    """Give every request and WebSocket its own trace ID, for its logs, audit events and queue messages [O2].

    The caller's ``traceparent`` is ignored: on a public API it would let anyone attach their
    requests to another trace.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Run the request inside a new trace."""
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        with trace.use(None):
            await self.app(scope, receive, send)
