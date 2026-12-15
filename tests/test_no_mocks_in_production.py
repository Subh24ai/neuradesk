"""Outside development no v1 action runs: there is no real system behind it, so a person gets it [T13]."""

from __future__ import annotations

import pytest
from structlog.testing import capture_logs

import agents.action_node as action_mod
from api.models import ActionExecutionModel, OrganizationModel, OrgConfigModel, TicketModel
from tests.desk import Desk

# One request per v1 action, worded so every earlier gate lets it through.
_REQUESTS: dict[str, str] = {
    "password_reset": "I forgot my password, please reset it",
    "access_request": "I need access to Jira",
    "leave_approval": "I want annual leave from 2027-03-01 to 2027-03-02",
    "incident_report": "The VPN is down for the whole office",
    "software_install": "Please install Slack on my laptop",
    "access_revoke": "Remove my access to Jira",
    "account_lock": "Lock my account",
    "account_delete": "Delete my account",
}


def _set_itsm_url(desk: Desk, url: str) -> None:
    """Give the desk's only org its own ITSM address."""
    with desk.session() as db:
        db.add(OrgConfigModel(org_id=db.query(OrganizationModel.id).scalar(), itsm_url=url))
        db.commit()


def _assert_handed_off(desk: Desk, ticket: TicketModel) -> None:
    """The ticket is with a person, nothing was called and nothing is claimed as done."""
    assert desk.calls == []
    assert ticket.status == "escalated"
    assert ticket.assignee_group
    assert "support agent" in (ticket.escalation_reason or "")
    assert not ticket.resolution
    with desk.session() as db:
        assert db.query(ActionExecutionModel).count() == 0


def test_every_v1_action_is_covered() -> None:
    """A new action can't be added without a production test."""
    assert set(_REQUESTS) == set(action_mod._ENDPOINT_MAP)


@pytest.mark.parametrize("itsm_url", [None, "https://itsm.corp.example"])
@pytest.mark.parametrize("intent", sorted(_REQUESTS))
async def test_production_never_calls_mock_enterprise_api(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, intent: str, itsm_url: str | None,
) -> None:
    """Every v1 action hands off, even when the org has an ITSM address, and the hand-off is logged."""
    monkeypatch.setenv("APP_ENV", "production")
    if itsm_url:
        _set_itsm_url(desk, itsm_url)
    with capture_logs() as logs:
        ticket = await desk.submit(_REQUESTS[intent], intent)
    _assert_handed_off(desk, ticket)
    assert ticket.pending_action is None  # nobody is asked to confirm or approve something that can't run
    assert [e["intent"] for e in logs if e["event"] == "action_node.no_real_system"] == [intent]


@pytest.mark.parametrize("env", [None, "", "staging", "Production"])
async def test_anything_but_development_is_production(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, env: str | None,
) -> None:
    """A forgotten or unknown APP_ENV fails closed."""
    if env is None:
        monkeypatch.delenv("APP_ENV", raising=False)
    else:
        monkeypatch.setenv("APP_ENV", env)
    _assert_handed_off(desk, await desk.submit(_REQUESTS["password_reset"], "password_reset"))


async def test_action_confirmed_before_the_switch_still_hands_off(
    desk: Desk, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A go-ahead given in development doesn't let the action run in production."""
    waiting = await desk.submit(_REQUESTS["account_lock"], "account_lock")
    assert waiting.status == "awaiting_confirmation"
    monkeypatch.setenv("APP_ENV", "production")
    _assert_handed_off(desk, await desk.run(waiting.id, "account_lock", confirmed=True))


async def test_development_still_uses_the_mock(desk: Desk) -> None:
    """The offline demo keeps working."""
    ticket = await desk.submit(_REQUESTS["password_reset"], "password_reset")
    assert ticket.status == "resolved"
    assert [endpoint for endpoint, _ in desk.calls] == ["/itsm/reset-password"]


async def test_the_call_itself_refuses_outside_development(monkeypatch: pytest.MonkeyPatch) -> None:
    """Even if a later change skipped the hand-off, the call is refused before anything is recorded."""
    monkeypatch.setenv("APP_ENV", "production")
    call = {"endpoint": "/itsm/reset-password", "payload": {}, "idempotency_key": "k"}
    with pytest.raises(action_mod.MockInProductionError):
        await action_mod._execute(call, "t", "http://localhost:8001", None)


@pytest.mark.parametrize("path, body", [
    ("/itsm/notify-manager", {"user_id": "u", "message": "m"}),
    ("/iam/lock-account", {"user_id": "u"}),
])
def test_mock_answers_are_labelled(enterprise_client, enterprise_token, path: str, body: dict[str, str]) -> None:
    """Every answer from the stub services says it is a mock."""
    reply = enterprise_client.post(path, json=body, headers={"Authorization": f"Bearer {enterprise_token}"})
    assert reply.json()["is_mock"] is True
