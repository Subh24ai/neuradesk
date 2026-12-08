"""Credentials never travel in LangGraph state or LangSmith traces (B20, P0-S1).

Tracing is switched on with a fake LangSmith client, and ``RunTree.post`` /
``RunTree.patch`` are patched to record exactly what would be sent: the inputs
and outputs of every ``@traceable`` call (all four agent nodes and
``_post_enterprise``). A full graph run with a known fake Slack webhook must
deliver the alert to that webhook, yet the webhook must appear nowhere in the
final state or in any recorded trace payload.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest
from cryptography.fernet import Fernet
from langsmith import Client
from langsmith.run_helpers import tracing_context
from langsmith.run_trees import RunTree
from sqlalchemy import text
from sqlalchemy.orm import Session

# Imported at collection time, before conftest's autouse fixture replaces it with a mock.
from agents.action_node import _post_enterprise as _real_post_enterprise
from agents.graph import build_initial_state, graph
from agents.state import TicketState
from api.models import OrganizationModel, OrgConfigModel
from api.models import engine as app_engine
from core.crypto import ENCRYPTION_KEY_ENV
from core.redact import REDACTED, SECRET_KEY_PATTERN, redact_secrets

FAKE_WEBHOOK: str = "https://hooks.slack.com/services/TB20FAKE/BB20FAKE/b20-fake-webhook-secret"
FAKE_ENTERPRISE_SECRET: str = "ent-secret-b20-must-not-be-traced"
FAKE_TEMP_PASSWORD: str = "Tmp-b20-temp-password!"
ORG_ID: str = "org-b20"


@pytest.fixture
def captured_traces() -> Iterator[list[dict[str, Any]]]:
    """Enable tracing with a fake client and record every run payload that would be sent."""
    seen: list[dict[str, Any]] = []

    def _post(self: RunTree, *args: Any, **kwargs: Any) -> None:
        seen.append({"name": self.name, "inputs": self.inputs})

    def _patch(self: RunTree, *args: Any, **kwargs: Any) -> None:
        seen.append({"name": self.name, "inputs": self.inputs, "outputs": self.outputs,
                     "error": self.error})

    with (
        patch.object(RunTree, "post", _post),
        patch.object(RunTree, "patch", _patch),
        tracing_context(enabled=True, client=MagicMock(spec=Client)),
    ):
        yield seen


@pytest.fixture
def org_with_webhook(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Store an org whose (encrypted) Slack webhook is FAKE_WEBHOOK in the app's test DB."""
    monkeypatch.setenv(ENCRYPTION_KEY_ENV, Fernet.generate_key().decode())
    with Session(app_engine) as s:
        s.add(OrganizationModel(id=ORG_ID, name="B20 Corp", slug="b20-corp",
                                invite_code="INV-B20", created_at=datetime(2026, 1, 1, tzinfo=UTC)))
        s.add(OrgConfigModel(org_id=ORG_ID, slack_webhook_url=FAKE_WEBHOOK))
        s.commit()
    yield ORG_ID
    with app_engine.begin() as conn:
        conn.execute(text("DELETE FROM org_configs WHERE org_id = :o"), {"o": ORG_ID})
        conn.execute(text("DELETE FROM organizations WHERE id = :o"), {"o": ORG_ID})


def test_ticket_state_has_no_credential_fields() -> None:
    """No TicketState field is named like a credential (webhook, password, secret, token, key)."""
    credential_like = [f for f in TicketState.__annotations__ if SECRET_KEY_PATTERN.search(f)]
    assert credential_like == []
    assert "slack_webhook_url" not in TicketState.__annotations__


def test_build_initial_state_has_no_webhook() -> None:
    """The initial state carries org_id, not the webhook."""
    state = build_initial_state("hi", org_id=ORG_ID)
    assert state["org_id"] == ORG_ID
    assert "slack_webhook_url" not in state


def test_full_graph_run_never_traces_or_stores_the_webhook(
    org_with_webhook: str, captured_traces: list[dict[str, Any]]
) -> None:
    """Escalation posts to the org's webhook, resolved at send time; state and traces never hold it."""
    state = build_initial_state(
        "The quantum flux capacitor in building 7 hums in B-flat",
        user_id="b20-user@corp.test", org_id=org_with_webhook, org_name="B20 Corp",
    )
    with (
        patch("notifications.slack.httpx.post") as mock_post,
        patch("agents.escalation_node.send_escalation_alert"),
        patch("agents.escalation_node.send_ticket_notification"),
    ):
        final = asyncio.run(graph.ainvoke(state))

    assert final["status"] == "escalated"
    mock_post.assert_called_once()
    assert mock_post.call_args.args[0] == FAKE_WEBHOOK  # delivered via org_configs lookup

    assert captured_traces, "tracing capture recorded nothing; the check would be vacuous"
    assert {t["name"] for t in captured_traces} >= {"intake_node", "escalation_node"}
    assert FAKE_WEBHOOK not in repr(final)
    assert "b20-fake-webhook-secret" not in repr(captured_traces)


def test_post_enterprise_trace_has_no_bearer_secret_or_temp_password(
    monkeypatch: pytest.MonkeyPatch,
    httpx_mock: Any,
    captured_traces: list[dict[str, Any]],
) -> None:
    """The enterprise call sends the bearer secret, but the trace holds neither it nor the temp password."""
    monkeypatch.setenv("ENTERPRISE_API_SECRET", FAKE_ENTERPRISE_SECRET)
    httpx_mock.add_response(
        url="http://enterprise.test/itsm/reset-password",
        json={"success": True, "result": {"temp_password": FAKE_TEMP_PASSWORD, "ticket_ref": "T-1"}},
    )

    result = asyncio.run(_real_post_enterprise(
        "/itsm/reset-password", {"user_id": "u1"}, "http://enterprise.test",
    ))

    request = httpx_mock.get_request()
    assert request.headers["Authorization"] == f"Bearer {FAKE_ENTERPRISE_SECRET}"
    assert result["result"]["temp_password"] == FAKE_TEMP_PASSWORD  # caller still gets it
    traces = repr(captured_traces)
    assert any(t["name"] == "_post_enterprise" for t in captured_traces)
    assert FAKE_ENTERPRISE_SECRET not in traces
    assert FAKE_TEMP_PASSWORD not in traces


@pytest.mark.asyncio
async def test_action_result_in_state_is_redacted() -> None:
    """A temp password returned by the enterprise API is redacted before it enters state."""
    from agents.action_node import action_node

    state = build_initial_state("I forgot my password", user_id="u@corp.test")
    state.update({  # type: ignore[typeddict-item]
        "category": "password_reset", "intent": "password_reset", "priority": "MEDIUM",
        "confidence": 0.95, "entities": {"username": "u@corp.test"}, "status": "acting",
    })
    response = {"success": True, "result": {"temp_password": FAKE_TEMP_PASSWORD, "ticket_ref": "T-1"}}
    with patch("agents.action_node._post_enterprise", return_value=response):
        result = await action_node(state)

    assert result["status"] == "resolved"
    assert result["action_result"]["result"]["temp_password"] == REDACTED
    assert result["action_result"]["result"]["ticket_ref"] == "T-1"
    assert FAKE_TEMP_PASSWORD not in repr(result)


# ── core.redact ───────────────────────────────────────────────────────────────

def test_redact_secrets_nested() -> None:
    """Credential-named keys are redacted at any depth; other values and the input are untouched."""
    data = {
        "result": {"temp_password": "p", "ticket_ref": "T"},
        "items": [{"api_key": "k", "name": "n"}, {"Authorization_Token": "t"}],
        "webhook_url": "w", "client_secret": "s", "count": 3,
    }
    out = redact_secrets(data)
    assert out == {
        "result": {"temp_password": REDACTED, "ticket_ref": "T"},
        "items": [{"api_key": REDACTED, "name": "n"}, {"Authorization_Token": REDACTED}],
        "webhook_url": REDACTED, "client_secret": REDACTED, "count": 3,
    }
    assert data["result"]["temp_password"] == "p"


def test_redact_secrets_keeps_none_and_scalars() -> None:
    """None, scalars and empty containers pass through."""
    assert redact_secrets(None) is None
    assert redact_secrets("x") == "x"
    assert redact_secrets({}) == {}
    assert redact_secrets({"password": None}) == {"password": None}


def test_slack_failure_log_never_contains_webhook(
    org_with_webhook: str, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    """httpx errors embed the request URL; the failure log must not echo them."""
    from notifications.slack import send_slack_escalation

    request = httpx.Request("POST", FAKE_WEBHOOK)
    error = httpx.HTTPStatusError(
        f"Client error '404' for url '{FAKE_WEBHOOK}'", request=request,
        response=httpx.Response(404, request=request),
    )
    with patch("notifications.slack.httpx.post", side_effect=error):
        sent = send_slack_escalation(org_id=org_with_webhook, ticket_id="t1", reason="r",
                                     assignee_group="g", priority="HIGH", org_name="B20 Corp")
    assert sent is False
    out, err = capsys.readouterr()
    assert "b20-fake-webhook-secret" not in out + err + caplog.text


def test_slack_skipped_when_org_has_no_webhook() -> None:
    """No org_configs row (or no webhook) → no HTTP call, returns False."""
    from notifications.slack import send_slack_escalation

    with patch("notifications.slack.httpx.post") as mock_post:
        sent = send_slack_escalation(org_id="org-without-config", ticket_id="t1", reason="r",
                                     assignee_group="g", priority="LOW", org_name="X")
    assert sent is False
    mock_post.assert_not_called()
