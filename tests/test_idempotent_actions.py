"""Audit problem 5: a failure after an action must not cause the action to repeat."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pytest_httpx import HTTPXMock

import agents.action_node as action_mod
from api.models import TicketModel
from tests.desk import Desk

_OK = {"success": True, "result": {"ref": "PWD-1"}}


@pytest.fixture()
def live_desk(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> Desk:
    """The desk with the real HTTP function (answers come from ``httpx_mock``) and no retry delays."""
    desk.real_http = True
    monkeypatch.setattr(action_mod, "_RETRY_DELAYS", [0.0, 0.0, 0.0])
    return desk


def _keys(httpx_mock: HTTPXMock) -> list[str | None]:
    return [r.headers.get("Idempotency-Key") for r in httpx_mock.get_requests()]


def _reopen(desk: Desk, tid: str) -> None:
    """Put a ticket back in the queue, as an admin or a recovery job would."""
    with desk.session() as db:
        db.get(TicketModel, tid).status = "pending"
        db.commit()


# ── Idempotency key ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_retries_reuse_one_key_per_ticket_and_action(live_desk: Desk, httpx_mock: HTTPXMock) -> None:
    """The first try may have worked before the connection dropped; the retry carries the same key."""
    httpx_mock.add_response(status_code=503)
    httpx_mock.add_exception(httpx.ReadTimeout("slow"))
    httpx_mock.add_exception(httpx.RemoteProtocolError("dropped"))
    httpx_mock.add_response(json=_OK)
    t = await live_desk.submit("I forgot my password", "password_reset")
    assert t.status == "resolved"
    assert _keys(httpx_mock) == [f"{t.id}:password_reset"] * 4


@pytest.mark.asyncio
async def test_each_resource_has_its_own_key(live_desk: Desk, httpx_mock: HTTPXMock) -> None:
    """Two systems on one ticket are two actions."""
    httpx_mock.add_response(json=_OK, is_reusable=True)
    t = await live_desk.submit("I need access to Slack and Zoom", "access_request")
    keys = _keys(httpx_mock)
    assert len(set(keys)) == 2 and all(k and k.startswith(f"{t.id}:access_request:") for k in keys)


@pytest.mark.asyncio
async def test_rerun_after_success_does_not_call_again(live_desk: Desk, httpx_mock: HTTPXMock) -> None:
    """The reset worked, then the process died before saving the ticket: the re-run uses the stored result."""
    httpx_mock.add_response(json=_OK)
    t = await live_desk.submit("I forgot my password", "password_reset")
    _reopen(live_desk, t.id)
    t = await live_desk.run(t.id, "password_reset")
    assert t.status == "resolved"
    assert len(httpx_mock.get_requests()) == 1


@pytest.mark.asyncio
async def test_rerun_after_unknown_outcome_reuses_the_key(live_desk: Desk, httpx_mock: HTTPXMock) -> None:
    """Every try timed out, so we can't know: a later run sends the same key, never a new one."""
    for _ in range(4):
        httpx_mock.add_exception(httpx.ReadTimeout("slow"))
    t = await live_desk.submit("I forgot my password", "password_reset")
    assert t.status == "escalated"
    httpx_mock.add_response(json=_OK)
    _reopen(live_desk, t.id)
    await live_desk.run(t.id, "password_reset")
    assert _keys(httpx_mock) == [f"{t.id}:password_reset"] * 5


@pytest.mark.asyncio
async def test_partial_success_is_reported_and_only_the_rest_is_retried(
    live_desk: Desk, httpx_mock: HTTPXMock,
) -> None:
    """Slack worked and Zoom was refused: the employee hears both, and a re-run only does Zoom."""
    httpx_mock.add_response(json=_OK)
    httpx_mock.add_response(json={"success": False})
    t = await live_desk.submit("I need access to Slack and Zoom", "access_request")
    assert t.status == "escalated" and "Slack" in t.escalation_reason
    httpx_mock.add_response(json=_OK)
    _reopen(live_desk, t.id)
    t = await live_desk.run(t.id, "access_request")
    assert t.status == "resolved" and len(httpx_mock.get_requests()) == 3


@pytest.mark.asyncio
async def test_nothing_is_sent_when_the_action_cannot_be_recorded(
    live_desk: Desk, httpx_mock: HTTPXMock, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without a record a later run could repeat the action, so a human takes over."""
    def _down(*_: object) -> None:
        raise RuntimeError("db down")

    monkeypatch.setattr("agents.executions.begin", _down)
    t = await live_desk.submit("I forgot my password", "password_reset")
    assert t.status == "escalated" and httpx_mock.get_requests() == []


def test_enterprise_api_replays_a_repeated_key(enterprise_client: TestClient, enterprise_token: str) -> None:
    """The receiving side honours the key: the same key returns the first answer, not a second reset."""
    body = {"user_id": "ada@corp.com", "email": "ada@corp.com"}

    def reset(key: str, token: str = enterprise_token) -> httpx.Response:
        return enterprise_client.post("/itsm/reset-password", json=body,
                                      headers={"Authorization": f"Bearer {token}", "Idempotency-Key": key})

    first, again, other = reset("t1:password_reset"), reset("t1:password_reset"), reset("t2:password_reset")
    assert first.status_code == 200 and again.json() == first.json()
    assert other.json()["result"] != first.json()["result"]
    assert reset("t1:password_reset", token="wrong").status_code == 401


# ── What is retried, and what counts as done ─────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [400, 401, 403, 404, 409, 422, 501])
async def test_permanent_errors_are_not_retried(live_desk: Desk, httpx_mock: HTTPXMock, status: int) -> None:
    """Asking again can't help."""
    httpx_mock.add_response(status_code=status)
    t = await live_desk.submit("I forgot my password", "password_reset")
    assert t.status == "escalated" and len(httpx_mock.get_requests()) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [408, 425, 429, 500, 502, 503, 504])
async def test_transient_errors_are_retried(live_desk: Desk, httpx_mock: HTTPXMock, status: int) -> None:
    """Busy or briefly unavailable: try again."""
    httpx_mock.add_response(status_code=status)
    httpx_mock.add_response(json=_OK)
    t = await live_desk.submit("I forgot my password", "password_reset")
    assert t.status == "resolved" and len(httpx_mock.get_requests()) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [{"success": False, "error": "locked by HR"}, {"status": "ok"}, {}, []])
async def test_unsuccessful_answer_is_never_resolved(live_desk: Desk, httpx_mock: HTTPXMock, body: object) -> None:
    """HTTP 200 alone isn't success, and a refusal isn't retried."""
    httpx_mock.add_response(json=body)
    t = await live_desk.submit("I forgot my password", "password_reset")
    assert t.status == "escalated" and t.resolution is None
    assert "support agent" in t.escalation_reason
    assert len(httpx_mock.get_requests()) == 1


# ── Wording ──────────────────────────────────────────────────────────────────


def test_nobody_is_told_to_send_a_request_again() -> None:
    """A second ticket would be a second action."""
    root = Path(__file__).resolve().parent.parent
    files = [*root.glob("agents/*.py"), *root.glob("api/*.py"), *root.glob("frontend/src/**/*.ts*")]
    phrases = ("submit it again", "submit again", "send a new request", "resubmit this")
    hits = [(f.name, p) for f in files for p in phrases if p in f.read_text().lower()]
    assert len(files) > 20 and hits == []
