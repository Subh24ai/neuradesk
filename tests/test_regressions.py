"""Regression tests for bugs found in the 2 Dec 2026 review (priority, dates,
third-party targets, LLM provider config)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from unittest.mock import MagicMock, patch

import pytest

from agents.action_node import action_node
from agents.intake_node import _assign_priority, _extract_entities, parse_leave_dates

# ── Priority keywords match whole words only ─────────────────────────────────

@pytest.mark.parametrize("text", [
    "Please download Figma on my laptop",
    "I need a breakdown of my leave balance",
    "Can I get the attachment downloaded",
])
def test_priority_keywords_do_not_match_inside_words(text: str) -> None:
    """'download' / 'breakdown' must not trip the CRITICAL 'down' keyword."""
    assert _assign_priority("software_install", text) != "CRITICAL"


@pytest.mark.parametrize("text", ["The VPN is down for everyone", "Possible breach on my laptop", "Jira crashed"])
def test_priority_keywords_still_escalate_real_outages(text: str) -> None:
    """Genuine severity words still force CRITICAL."""
    assert _assign_priority("incident_report", text) == "CRITICAL"


# ── Leave dates ──────────────────────────────────────────────────────────────

_TODAY = date(2026, 12, 2)


@pytest.mark.parametrize(("text", "start", "end"), [
    ("I'd like to take annual leave from 22 December to 24 December", "2026-12-22", "2026-12-24"),
    ("leave from June 10 to June 14", "2027-06-10", "2027-06-14"),
    ("Off on 22 Dec", "2026-12-22", "2026-12-22"),
    ("vacation 10-14 June", "2027-06-10", "2027-06-14"),
    ("vacation June 10-14", "2027-06-10", "2027-06-14"),
    ("leave 2026-12-28 to 2027-01-02", "2026-12-28", "2027-01-02"),
    ("from 30 December to 2 January", "2026-12-30", "2027-01-02"),
    ("on the 3rd of January", "2027-01-03", "2027-01-03"),
])
def test_leave_dates_are_parsed(text: str, start: str, end: str) -> None:
    """Day-first, month-first, ranges and ISO dates all resolve to real dates."""
    assert parse_leave_dates(text, today=_TODAY) == (start, end)


def test_no_date_returns_none() -> None:
    """Text with no date yields None, never a guess."""
    assert parse_leave_dates("I want some time off soon", today=_TODAY) is None


def test_entities_include_parsed_leave_dates() -> None:
    """Intake exposes start/end dates the action agent can send to HR."""
    ents = _extract_entities("annual leave from 22 December to 24 December")
    assert ents["start_date"].endswith("-12-22")
    assert ents["end_date"].endswith("-12-24")


def _leave_state(raw_text: str, entities: dict) -> dict:
    """Minimal state for a leave_approval action."""
    return {
        "ticket_id": "t-leave", "user_id": "ada@corp.com", "created_at": datetime.now(UTC),
        "trace_id": "tr", "channel": "text", "raw_text": raw_text, "raw_image_b64": None,
        "extracted_text": None, "category": "leave_approval", "intent": "leave_approval",
        "priority": "LOW", "confidence": 0.95, "entities": entities,
        "retrieved_chunks": None, "resolution_template": None, "kb_grounded": False,
        "action_taken": None, "action_result": None, "action_confirmed": None,
        "resolution": None, "escalated": None, "escalation_reason": None,
        "assignee_group": None, "status": "acting", "error": None, "trace_url": None,
    }


@pytest.mark.asyncio
async def test_leave_payload_sends_real_range_and_working_days() -> None:
    """22 Dec 2026 (Tue) to 24 Dec 2026 (Thu) is 3 working days."""
    state = _leave_state("leave 22 December to 24 December",
                         {"date": "22 December to 24 December",
                          "start_date": "2026-12-22", "end_date": "2026-12-24"})
    with patch("agents.action_node._post_enterprise", return_value={"success": True}) as post:
        await action_node(state)  # type: ignore[arg-type]
    payload = post.call_args[0][1]
    assert payload["start_date"] == "2026-12-22"
    assert payload["end_date"] == "2026-12-24"
    assert payload["days"] == 3


# ── Third-party targets without an email ─────────────────────────────────────

def _reset_state(raw_text: str) -> dict:
    """Password-reset state whose text names no email at all."""
    st = _leave_state(raw_text, {})
    st.update(category="password_reset", intent="password_reset", priority="MEDIUM")
    return st


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [
    "Reset Bob's password, he is locked out",
    "Please reset the password for Bob",
    "Reset her password please",
    "Unlock the account of Priya Sharma",
    "Can you reset my colleague's password?",
    "Reset the password for my manager",
    "Please do this on behalf of my teammate",
    "Reset his login",
])
async def test_request_about_someone_else_escalates(text: str) -> None:
    """A named or implied other person must never turn into an action on the submitter."""
    with patch("agents.action_node._post_enterprise") as post:
        result = await action_node(_reset_state(text))  # type: ignore[arg-type]
    post.assert_not_called()
    assert result["status"] == "escalated"


@pytest.mark.asyncio
@pytest.mark.parametrize(("text", "intent"), [
    ("I forgot my password and I'm locked out of my laptop", "password_reset"),
    ("Please install Figma, my manager's approval is attached", "software_install"),
    ("I need access to my team's Jira", "access_request"),
    ("Reset my password for Outlook", "password_reset"),
    ("Reset the password for my Jira account", "password_reset"),
    ("Let's reset my password, it's expired", "password_reset"),
    ("Please install Figma, I need it for my manager's review", "software_install"),
    ("Reset the password on my user account", "password_reset"),
    ("I need Jira access for a client project", "access_request"),
])
async def test_own_requests_still_run_automatically(text: str, intent: str) -> None:
    """Everyday self-service phrasing is not mistaken for a third-party request."""
    with patch("agents.action_node._post_enterprise", return_value={"success": True}) as post:
        state = {**_reset_state(text), "category": intent, "intent": intent}
        result = await action_node(state)  # type: ignore[arg-type]
    post.assert_called_once()
    assert result["status"] == "resolved"


# ── LLM provider configuration ───────────────────────────────────────────────

def test_configure_dspy_supports_openai(monkeypatch) -> None:
    """LLM_PROVIDER=openai configures DSPy instead of crashing the app at import."""
    import core.dspy_config as cfg

    fake = MagicMock()
    fake.settings.lm = None
    monkeypatch.setattr(cfg, "dspy", fake)
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    cfg.configure_dspy()
    model = fake.LM.call_args[0][0]
    assert model.startswith("openai/")
    fake.configure.assert_called_once()


def test_configure_dspy_default_is_groq(monkeypatch) -> None:
    """Groq stays the default provider (free tier)."""
    import core.dspy_config as cfg

    fake = MagicMock()
    fake.settings.lm = None
    monkeypatch.setattr(cfg, "dspy", fake)
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    cfg.configure_dspy()
    assert fake.LM.call_args[0][0].startswith("groq/")
