"""Structured logs with trace IDs, and no emails or phone numbers in logs, traces or prompts [O2, S13]."""

from __future__ import annotations

import json
import logging
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import structlog
from fastapi.testclient import TestClient

from agents.knowledge_node import knowledge_node
from core import trace
from core.logging import configure_logging, use_json_for_standard_logs
from core.redaction import mask_pii, redact_pii


@pytest.mark.parametrize("text, masked", [
    ("mail ada.love+x@mail.corp.co.in now", "mail [EMAIL] now"),
    ("call +91 98765 43210 or 98765 43210", "call [PHONE] or [PHONE]"),
    ("call 9876543210, +14155550123", "call [PHONE], [PHONE]"),
    ("call (020) 5550-0199 or 415-555-0123", "call [PHONE] or [PHONE]"),
])
def test_personal_contact_details_are_masked(text: str, masked: str) -> None:
    """Emails and the usual ways to write a phone number."""
    assert mask_pii(text) == masked


@pytest.mark.parametrize("text", [
    "leave from 2026-12-22 to 2026-12-24", "2026-12-15T07:57:50.123456Z", "host 192.168.100.200:5432",
    "ticket 3f2a1234-5678-4123-8123-123456789012", "score 0.7123456789", "200 OK in 1234 ms", "error 0x80070005",
    "10-14 June", "INC0012345", "port 8000 1234",
])
def test_other_numbers_are_left_alone(text: str) -> None:
    """Dates, IDs, addresses and measurements stay readable."""
    assert mask_pii(text) == text


def test_masking_reaches_nested_values() -> None:
    """Keys and lists too."""
    assert redact_pii({"a@b.com": ["x", {"to": "c@d.com"}], "n": 1}) == {"[EMAIL]": ["x", {"to": "[EMAIL]"}], "n": 1}


@pytest.fixture()
def json_logs(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Switch to JSON logs as outside development, then back."""
    monkeypatch.setenv("LOG_FORMAT", "json")
    configure_logging()
    yield
    monkeypatch.undo()
    configure_logging()


def test_log_lines_are_json_with_trace_and_ticket(json_logs: Any, capsys: Any) -> None:
    """One object per line, carrying the IDs that join it to its request, and nothing personal."""
    with trace.use(trace.new(), ticket_id="t-1", org_id="o-1"):
        structlog.get_logger("x").info("auth.login", email="ada@corp.com", token="abc", n=1)
        expected = trace.trace_id()
    structlog.get_logger("x").info("outside")
    first, second = (json.loads(line) for line in capsys.readouterr().out.splitlines())
    assert first["event"] == "auth.login" and first["level"] == "info" and first["n"] == 1 and first["timestamp"]
    assert (first["trace_id"], first["ticket_id"], first["org_id"]) == (expected, "t-1", "o-1")
    assert (first["email"], first["token"]) == ("[EMAIL]", "[REDACTED]")
    assert "trace_id" not in second


def test_exceptions_are_one_json_line(json_logs: Any, capsys: Any) -> None:
    """A traceback stays inside its line, masked."""
    try:
        raise ValueError("no such user bob@corp.com")
    except ValueError:
        structlog.get_logger("x").exception("failed")
    (line,) = capsys.readouterr().out.splitlines()
    assert "ValueError: no such user [EMAIL]" in json.loads(line)["exception"]


def test_library_logs_are_json_too(capsys: Any) -> None:
    """uvicorn, httpx and the rest use the same format."""
    logger = logging.getLogger("nd.test")
    handler = logging.StreamHandler()
    logger.addHandler(handler)
    try:
        use_json_for_standard_logs(("nd.test",))
        with trace.use(trace.new()):
            logger.warning("sent to %s", "ada@corp.com")
    finally:
        logger.removeHandler(handler)
    line = json.loads(capsys.readouterr().err.splitlines()[-1])
    assert (line["event"], line["level"], line["logger"]) == ("sent to [EMAIL]", "warning", "nd.test")
    assert len(line["trace_id"]) == 32


def test_console_format_stays_the_default_in_development(capsys: Any) -> None:
    """People read console lines; masking applies there as well."""
    structlog.get_logger("x").info("hello", email="ada@corp.com")
    out = capsys.readouterr().out
    assert "hello" in out and "ada@corp.com" not in out and not out.startswith("{")


# ── Trace IDs ─────────────────────────────────────────────────────────────────


def test_traceparent_round_trip() -> None:
    """The W3C form travels between processes; a bad one starts a new trace instead of failing."""
    parent = trace.new()
    with trace.use(parent):
        assert trace.traceparent() == parent and trace.trace_id() == parent.split("-")[1]
    assert trace.trace_id() is None
    with trace.use("garbage"):
        assert trace.trace_id() and trace.traceparent() != "garbage"


def test_each_request_has_one_trace_shared_by_its_audit_event(auth_client: TestClient, db_engine: Any) -> None:
    """The audit row links to the request's logs; a caller can't choose the ID."""
    from sqlalchemy.orm import Session

    from core.db.models import AuditEventModel

    forced = "00-" + "a" * 32 + "-" + "b" * 16 + "-01"
    for _ in range(2):
        assert auth_client.post("/tickets", json={"text": "hi"}, headers={"traceparent": forced}).status_code == 201
    with Session(db_engine) as db:
        ids = [e.trace_id for e in db.query(AuditEventModel).filter_by(action="ticket.created")]
    assert len(set(ids)) == 2 and all(i and len(i) == 32 and i != "a" * 32 for i in ids)


# ── Prompts ───────────────────────────────────────────────────────────────────

_TEXT = "Reset my password, I'm ada@corp.com, call 98765 43210"


def test_triage_prompt_has_no_contact_details() -> None:
    """The classifier sees the request without the email or number."""
    from dspy_modules import triage

    seen: list[str] = []

    def fake(ticket_text: str) -> Any:
        seen.append(ticket_text)
        return MagicMock(category="password_reset", confidence=0.9)

    with patch.object(triage, "_get_classifier", return_value=fake):
        triage.classify(_TEXT)
    assert seen == ["Reset my password, I'm [EMAIL], call [PHONE]"]


def test_reply_prompt_has_no_contact_details() -> None:
    """The knowledge reply prompt masks the employee's text; the article's own contact address stays."""
    llm, retriever = MagicMock(), MagicMock()
    llm.invoke.return_value = MagicMock(content="Use the portal.")
    retriever.search.return_value = [{"source": "s", "content": "Mail help@corp.com.", "score": 5.0}]
    with patch("agents.knowledge_node.get_llm", return_value=llm), \
         patch("agents.knowledge_node.get_retriever", return_value=retriever):
        knowledge_node({"ticket_id": "t", "raw_text": _TEXT, "category": "unknown"})  # type: ignore[typeddict-item]
    prompt = llm.invoke.call_args[0][0][1].content
    assert "ada@corp.com" not in prompt and "43210" not in prompt and "help@corp.com" in prompt


def test_screenshot_prompt_has_no_contact_details() -> None:
    """What the employee typed next to a screenshot is masked as well."""
    from agents import intake_node

    with patch("groq.Groq") as client:
        create = client.return_value.chat.completions.create
        create.return_value.choices = [MagicMock(message=MagicMock(content="an error"))]
        assert intake_node._extract_text_from_image("aGk=", "key", typed_text=_TEXT) == "an error"
    sent = str(create.call_args)
    assert "Reset my password" in sent and "ada@corp.com" not in sent and "43210" not in sent
