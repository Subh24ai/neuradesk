"""NeuraDesk never tells an employee that something happened when it didn't."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from pydantic import ValidationError

from agents.action_node import (
    _ENDPOINT_MAP,
    DEMO_NOTE,
    ActionRefusedError,
    _post_enterprise,
    action_node,
)
from agents.knowledge_node import knowledge_node
from core.config import Settings, get_settings

_TEXTS = {
    "password_reset": "I forgot my password",
    "access_request": "I need access to the Finance shared drive",
    "leave_approval": "I'd like leave on Friday",
    "incident_report": "The office wifi is down",
    "software_install": "Please install Slack",
    "access_revoke": "Remove my VPN access",
    "account_lock": "Lock my account",
    "account_delete": "Delete my account",
}


def _state(intent: str = "password_reset", **changes) -> dict:
    return {
        "ticket_id": "t-1", "user_id": "sam@example.com", "org_id": "org-1", "raw_text": _TEXTS[intent],
        "category": intent, "intent": intent, "confidence": 0.95, "status": "acting",
        "approval": {"granted_by": "Kim"} if intent in ("access_request", "leave_approval") else None,
        "entities": {"start_date": "2027-03-01", "end_date": "2027-03-01"} if intent == "leave_approval" else {},
        **changes,
    }


@pytest.fixture
def no_demo(monkeypatch):
    """The setting every real installation has."""
    monkeypatch.setattr(get_settings(), "demo_mode", False)


# ── No IT/HR system connected ────────────────────────────────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("intent", sorted(_ENDPOINT_MAP))
async def test_without_a_system_a_person_takes_over(no_demo, intent: str) -> None:
    """Nothing is called, claimed or put up for confirmation; the reply says why."""
    with patch("agents.action_node._post_enterprise") as post:
        out = await action_node(_state(intent))
    post.assert_not_called()
    assert out["status"] == "escalated" and not out.get("resolution")
    assert "nothing has been changed" in out["escalation_reason"]


@pytest.mark.asyncio
async def test_without_a_system_policy_questions_are_still_answered(no_demo) -> None:
    out = await action_node({**_state(), "intent": "unknown", "category": "unknown",
                             "kb_grounded": True, "resolution_template": "You get 26 days."})
    assert out["status"] == "resolved" and out["resolution"] == "You get 26 days."


def test_without_a_system_the_ai_is_not_told_that_the_action_ran(no_demo) -> None:
    """The draft for the person taking over must not start from something untrue."""
    seen: list = []
    retriever = MagicMock()
    retriever.search.return_value = [{"source": "kb", "content": "Resets need your staff ID.", "score": 5.0}]
    with patch("agents.knowledge_node.get_retriever", return_value=retriever), \
         patch("agents.knowledge_node.with_fallback", side_effect=lambda call: call("m")), \
         patch("agents.knowledge_node.ask", side_effect=lambda m, msgs: seen.append(msgs) or "Have your staff ID ready."):
        knowledge_node(_state())
    assert seen and "has already" not in seen[0][1].content


def _follow_up(reply: str, **state) -> dict:
    """The knowledge step for a password reset when the AI answers ``reply``."""
    retriever = MagicMock()
    retriever.search.return_value = [{"source": "org-kb:1", "content": "A temporary password is emailed.", "score": 5.0}]
    with patch("agents.knowledge_node.get_retriever", return_value=retriever), \
         patch("agents.knowledge_node.with_fallback", return_value=reply):
        return knowledge_node(_state(**state))


@pytest.mark.parametrize("claim", [
    # Written by the real model in a live check.
    "Use the temporary password that was sent to your personal email address to sign in, then change it immediately.",
    "A temporary password has been emailed to you.",
    "Your manager has approved the request.",
    "We've sent you a link.",
    "Your new password was generated automatically.",
    "Your request has been recorded and will be routed to your manager within 2 business days.",
    "You will be emailed a link.",
])
def test_the_ai_cannot_claim_that_something_else_happened(claim: str) -> None:
    """Only the action's own result may be reported, whatever the AI writes."""
    out = _follow_up(f"{claim} Remember the temporary password expires after 24 hours.")
    assert out["resolution_template"] == "Remember the temporary password expires after 24 hours."
    assert not _follow_up(claim)["kb_grounded"]  # nothing left: the standard reply is used


@pytest.mark.parametrize("rule", [
    "Change the temporary password at your first sign-in.",
    "Once a temporary password has been sent, it is valid for 24 hours.",
    "New passwords must have 14 characters.",
    "Software is installed within two working days.",
])
def test_rules_from_the_policy_stay(rule: str) -> None:
    assert _follow_up(rule)["resolution_template"] == rule


def test_an_approved_request_is_not_told_to_wait_for_approval() -> None:
    """Approval happens in NeuraDesk before the action, whatever a policy says about it."""
    out = _follow_up("Managers must approve leave within 2 days. Tell your team before you go.",
                     intent="leave_approval", category="leave_approval", raw_text="leave on 1 March", approval=None,
                     entities={"start_date": "2027-03-01", "end_date": "2027-03-01"})
    assert out["resolution_template"] == "Tell your team before you go."


def test_sample_policies_are_not_presented_as_the_organisations_own() -> None:
    """The bundled samples must not add 'your organisation's documents say' to an action."""
    retriever = MagicMock()
    retriever.search.return_value = [{"source": "leave-policy.md", "content": "Give 5 days notice.", "score": 5.0}]
    with patch("agents.knowledge_node.get_retriever", return_value=retriever), \
         patch("agents.knowledge_node.with_fallback", return_value="Give 5 days notice.") as ai:
        assert not knowledge_node(_state())["kb_grounded"]
    ai.assert_not_called()


@pytest.mark.asyncio
async def test_policy_text_is_marked_as_policy(no_demo) -> None:
    """A rule such as 'resets are recorded' must not read like a report of what was done."""
    state = _state(org_api_url="https://itsm.example.com", kb_grounded=True, resolution_template="Every reset is recorded.")
    with patch("agents.action_node._enterprise_target", new_callable=AsyncMock, return_value=("https://itsm.example.com", "s")), \
         patch("agents.action_node._post_enterprise", new_callable=AsyncMock, return_value={"success": True}):
        out = await action_node(state)
    assert "Your organisation's documents say: Every reset is recorded." in out["resolution"]


# ── Demo mode ────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("intent", sorted(_ENDPOINT_MAP))
async def test_demo_replies_say_so(monkeypatch, intent: str) -> None:
    monkeypatch.setattr(get_settings(), "demo_mode", True)
    with patch("agents.action_node._post_enterprise", new_callable=AsyncMock, return_value={"success": True}):
        out = await action_node(_state(intent, action_confirmed=True))
    assert out["status"] == "resolved" and out["resolution"].endswith(DEMO_NOTE)


def test_demo_mode_is_refused_in_production() -> None:
    with pytest.raises(ValidationError, match="DEMO_MODE"):
        Settings(_env_file=None, app_env="production", demo_mode=True)
    assert Settings(_env_file=None, app_env="production", demo_mode=False).demo_mode is False


def test_demo_mode_is_off_unless_chosen(monkeypatch) -> None:
    monkeypatch.delenv("DEMO_MODE", raising=False)
    assert Settings(_env_file=None).demo_mode is False


# ── A connected system ───────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_connected_system_replies_carry_no_demo_note(no_demo) -> None:
    state = _state(org_api_url="https://itsm.example.com", org_api_secret="x")
    with patch("agents.action_node._enterprise_target", new_callable=AsyncMock, return_value=("https://itsm.example.com", "s")), \
         patch("agents.action_node._post_enterprise", new_callable=AsyncMock, return_value={"success": True}):
        out = await action_node(state)
    assert out["status"] == "resolved" and "Demo" not in out["resolution"]
    # The system accepted a request. Nobody knows whether an email was sent.
    assert "email" not in out["resolution"]


def _system_answering(body: dict):
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=body))
    real = httpx.AsyncClient
    return patch("agents.action_node.httpx.AsyncClient", side_effect=lambda **kw: real(transport=transport))


@pytest.mark.asyncio
async def test_a_refusal_is_not_reported_as_done() -> None:
    """HTTP 200 with success=false means the action was not carried out."""
    # conftest replaces _post_enterprise; this test needs the real one.
    with _system_answering({"success": False, "message": "user not found"}), \
         patch("agents.action_node._post_enterprise", _post_enterprise):
        with pytest.raises(ActionRefusedError):
            await _post_enterprise("/itsm/reset-password", {}, base_url="http://localhost:8001", secret="s")
        out = await action_node(_state())
    assert out["status"] == "escalated" and "accepted" not in (out.get("resolution") or "")


# ── The app shows it ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("demo", [True, False])
def test_the_app_is_told_whether_actions_are_real(monkeypatch, auth_client, demo: bool) -> None:
    monkeypatch.setattr(get_settings(), "demo_mode", demo)
    me = auth_client.get("/auth/me")
    assert me.status_code == 200 and me.json()["actions"] == ("demo" if demo else "none")


# ── Emails ───────────────────────────────────────────────────────────────────

def test_escalation_email_promises_no_response_time() -> None:
    from api import email

    with patch.object(email, "_send") as send:
        email.send_ticket_notification("a@example.com", "t-1", "escalated", None, "Needs a person", assignee_group="it-support")
    text = str(send.call_args)
    assert "it-support" in text
    assert not any(w in text.lower() for w in ("expected response", "minutes", "hour"))
