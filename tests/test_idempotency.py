"""Every action carries a stable ID, and a repeat never acts twice."""

import asyncio
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from agents import action_node as mod
from agents.action_node import _post_enterprise as real_post_enterprise
from agents.graph import build_initial_state
from services import idempotency
from services.enterprise_api import app as enterprise_app

LEAVE = {"user_id": "a@corp.com", "start_date": "2026-12-22", "end_date": "2026-12-24", "days": 3}
AUTH = {"Authorization": "Bearer test-enterprise-secret"}


@pytest.fixture(autouse=True)
def _empty_store(monkeypatch):
    idempotency._entries.clear()
    monkeypatch.setenv("ENTERPRISE_API_SECRET", "test-enterprise-secret")


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=enterprise_app), base_url="http://mock")


async def _post(c, key, body=LEAVE, path="/hr/approve-leave", **headers):
    return await c.post(path, json=body, headers={**AUTH, "Idempotency-Key": key, **headers})


async def test_repeat_returns_the_first_answer():
    async with _client() as c:
        first, repeat = await _post(c, "k1"), await _post(c, "k1")
    assert first.status_code == repeat.status_code == 200
    assert first.json() == repeat.json()  # same approval reference: recorded once
    assert "idempotent-replayed" not in first.headers
    assert repeat.headers["idempotent-replayed"] == "true"


async def test_simultaneous_repeats_act_once():
    async with _client() as c:
        answers = await asyncio.gather(*[_post(c, "k2") for _ in range(8)])
    assert len({a.json()["result"]["approval_ref"] for a in answers}) == 1


async def test_different_keys_organisations_and_callers_are_separate():
    async with _client() as c:
        a, b = await _post(c, "k3"), await _post(c, "k4")
        other_org = await _post(c, "k3", **{"X-NeuraDesk-Org-Id": "org-b"})
        no_auth = await c.post("/hr/approve-leave", json=LEAVE,
                               headers={"Authorization": "Bearer wrong", "Idempotency-Key": "k3"})
    refs = {r.json()["result"]["approval_ref"] for r in (a, b, other_org)}
    assert len(refs) == 3
    assert no_auth.status_code == 401  # a stored answer is never given to another caller


async def test_key_reused_for_other_content_is_refused():
    async with _client() as c:
        await _post(c, "k5")
        r = await _post(c, "k5", {**LEAVE, "end_date": "2026-12-31"})
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "IDEMPOTENCY_KEY_REUSED"


async def test_failed_call_can_be_tried_again():
    async with _client() as c:
        bad = await _post(c, "k6", {"user_id": "a"}, )
        good = await _post(c, "k6")
    assert bad.status_code == 422 and good.status_code == 200


async def test_retry_after_lost_answer_sends_the_same_key(monkeypatch):
    """The first call works but its answer is lost; the retry must not act again."""
    monkeypatch.setattr(mod, "_RETRY_DELAYS", [0.0])
    inner, seen, refs = httpx.ASGITransport(app=enterprise_app), [], []

    async def handler(request: httpx.Request) -> httpx.Response:
        response = await inner.handle_async_request(request)
        body = await response.aread()
        seen.append(request.headers["idempotency-key"])
        refs.append(body)
        if len(seen) == 1:
            raise httpx.ReadTimeout("answer lost", request=request)
        return httpx.Response(response.status_code, content=body)

    real = httpx.AsyncClient
    monkeypatch.setattr(mod.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    result = await real_post_enterprise("/hr/approve-leave", LEAVE, "http://mock",
                                        "test-enterprise-secret", idempotency_key="nd-x")
    assert seen == ["nd-x", "nd-x"]
    assert refs[0] == refs[1]
    assert result["success"]


async def _keys_for(ticket_id: str, resource: str) -> list[str]:
    state = {**build_initial_state("access please", "a@corp.com", ticket_id=ticket_id),
             "category": "access_request", "intent": "access_request", "confidence": 0.9,
             "entities": {"resource": resource}, "approval": {"granted_by": "Kim"}}
    with patch("agents.action_node._post_enterprise", new_callable=AsyncMock, return_value={"success": True}) as post:
        await mod.action_node(state)
    return [c.kwargs["idempotency_key"] for c in post.await_args_list]


async def test_action_ids_are_stable_per_ticket_and_unique_per_system():
    first = await _keys_for("t-1", "Jira and Confluence")
    again = await _keys_for("t-1", "Jira and Confluence")
    other = await _keys_for("t-2", "Jira and Confluence")
    assert first == again
    assert len(set(first + other)) == 4


def test_state_keeps_the_stored_ticket_id():
    assert build_initial_state("x", ticket_id="db-id")["ticket_id"] == "db-id"
    assert build_initial_state("x")["ticket_id"]
