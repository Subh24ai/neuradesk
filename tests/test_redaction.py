"""Audit problem 3: secrets must not reach LangSmith, the logs or the agent state.

The end-to-end test runs the real graph in its own process with tracing switched on
the way production does, sends traces to a local HTTP server, and searches every byte
received plus everything the process logged.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

_REPO_ROOT: Path = Path(__file__).resolve().parent.parent
_ENTERPRISE_SECRET = "ent-SECRET-5f2c91aa"
_TEMP_PASSWORD = "Tmp-PASSWORD-77xyz"
_OTP = "482913"
_IMAGE = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ" * 12
_WEBHOOK = "https://hooks.slack.com/services/T0/B0/WEBHOOKSECRET"

_SCRIPT = '''
import asyncio, logging, os
import httpx
from unittest.mock import patch
import structlog
from langsmith import traceable
import agents.graph as g

state = g.build_initial_state(
    "Reset my password please. The verification code is {otp}", user_id="ada@corp.com",
    channel="image", raw_image_b64=os.environ["T_IMAGE"])

@traceable(name="failing_tool")
def failing_tool(headers):
    raise RuntimeError("upstream said: Authorization: Bearer " + os.environ["ENTERPRISE_API_SECRET"])

def noisy(authorization):
    local_copy = authorization
    raise ValueError("boom")

async def main():
    with patch("agents.intake_node.classify", return_value=("password_reset", 0.95)), \\
         patch("agents.knowledge_node.get_retriever") as r:
        r.return_value.search.return_value = []
        out = await g.graph.ainvoke(state)
    print("STATUS", out["status"])
    print("IN_STATE", "{temp}" in repr(out))
    try: failing_tool({{"Authorization": "Bearer " + os.environ["ENTERPRISE_API_SECRET"]}})
    except RuntimeError: pass
    log = structlog.get_logger("t")
    log.info("x", headers={{"authorization": "Bearer abcdef123456"}}, otp="{otp}", temp_password="{temp}",
             image_b64=os.environ["T_IMAGE"], body="Your verification code is: {otp}")
    log.warning("slack.failed", error="404 for url {hook}")
    logging.getLogger("httpx").info("HTTP Request: %s %s", "POST", httpx.URL("{hook}"))
    try: noisy("Bearer " + os.environ["ENTERPRISE_API_SECRET"])
    except ValueError: log.exception("noisy.failed")

asyncio.run(main())
from langsmith.run_trees import get_cached_client
get_cached_client().flush()
'''


class _Capture(BaseHTTPRequestHandler):
    """LangSmith and the enterprise API in one: records bodies, answers a password reset."""

    def log_message(self, *args: object) -> None:
        """Keep the test output quiet."""

    def _reply(self, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        """LangSmith server info."""
        self._reply({"version": "0.0.0", "batch_ingest_config": {
            "use_multipart_endpoint": True, "size_limit": 100, "size_limit_bytes": 20_000_000,
            "scale_up_nthreads_limit": 2, "scale_up_qsize_trigger": 1000, "scale_down_nempty_trigger": 4}})

    def do_POST(self) -> None:
        """Enterprise action, or a trace upload."""
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            body = b""
            while size := int(self.rfile.readline().strip() or b"0", 16):
                body += self.rfile.read(size)
                self.rfile.readline()
            self.rfile.readline()
        else:
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.path.startswith("/itsm"):
            assert self.headers["Authorization"] == f"Bearer {_ENTERPRISE_SECRET}"
            self._reply({"success": True, "result": {"temp_password": _TEMP_PASSWORD, "ref": "PWD-1"}})
        else:
            self.server.traces.append(body)  # type: ignore[attr-defined]
            self._reply({})


@pytest.fixture
def capture_server() -> Iterator[ThreadingHTTPServer]:
    """Local HTTP server collecting trace uploads in ``.traces``."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Capture)
    server.traces = []  # type: ignore[attr-defined]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()


def test_no_secret_reaches_traces_or_logs(capture_server: ThreadingHTTPServer, make_database: Any) -> None:
    """Run a password reset with a screenshot, traced: none of the secrets leaves the process."""
    url = f"http://127.0.0.1:{capture_server.server_address[1]}"
    env = {
        **os.environ, "PYTHONPATH": str(_REPO_ROOT), "DATABASE_URL": make_database(empty=True),
        "LANGCHAIN_TRACING_V2": "true", "LANGSMITH_TRACING": "true", "LANGCHAIN_ENDPOINT": url,
        "LANGSMITH_ENDPOINT": url, "LANGCHAIN_API_KEY": "ls-KEY-123456", "LANGSMITH_API_KEY": "ls-KEY-123456",
        "LANGSMITH_DISABLE_RUN_COMPRESSION": "true", "ENTERPRISE_API_BASE_URL": url,
        "ENTERPRISE_API_SECRET": _ENTERPRISE_SECRET, "GROQ_API_KEY": "", "T_IMAGE": _IMAGE,
    }
    subprocess.run([sys.executable, "-m", "scripts.migrate_db"], cwd=_REPO_ROOT, env=env, check=True,
                   capture_output=True, timeout=120)
    script = _SCRIPT.format(otp=_OTP, temp=_TEMP_PASSWORD, hook=_WEBHOOK)
    done = subprocess.run([sys.executable, "-c", script], cwd=_REPO_ROOT, env=env,
                          capture_output=True, text=True, timeout=180)
    output = done.stdout + done.stderr
    assert done.returncode == 0, output[-3000:]
    assert "STATUS resolved" in output

    sent = b"\n".join(capture_server.traces).decode(errors="replace")  # type: ignore[attr-defined]
    for name in ("action_node", "_post_enterprise", "failing_tool"):
        assert name in sent, f"{name} was not traced, so this test would prove nothing"

    leaks = [] if "IN_STATE False" in output else ["temporary password in agent state"]
    for where, text in (("traces", sent), ("logs", output)):
        for label, value in (
            ("enterprise secret", _ENTERPRISE_SECRET), ("temporary password", _TEMP_PASSWORD),
            ("one-time code", _OTP), ("image", _IMAGE[:60]), ("webhook", "WEBHOOKSECRET"),
            ("auth header", "abcdef123456"), ("email address", "ada@corp.com"),
        ):
            if value in text:
                leaks.append(f"{label} in {where}")
    assert not leaks, "; ".join(leaks)


def test_agent_state_declares_no_secret_fields() -> None:
    """The state passed between nodes (and stored by a checkpointer) has no place for a secret."""
    from agents.state import TicketState

    risky = ("secret", "webhook", "token", "password", "api_key")
    assert [f for f in TicketState.__annotations__ if any(r in f for r in risky)] == []


def test_redact_keeps_ordinary_text() -> None:
    """Redaction must not blank out what people need to read in a trace."""
    from core.redaction import redact

    state = {"raw_text": "I forgot my password for Outlook", "category": "password_reset",
             "confidence": 0.93, "usage": {"max_tokens": 600}, "items": [1, None, True]}
    assert redact(state) == state
