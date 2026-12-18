"""Limits hold across API instances, per IP address and per org, and survive a Redis outage [P10]."""

from __future__ import annotations

from collections.abc import Callable, Iterator

import pytest
from fastapi.testclient import TestClient

from core.config import get_settings
from core.ratelimit import RateLimiter, limiter
from core.redis_client import client, key
from tests.test_audit_routes import World, world  # noqa: F401 — fixture


@pytest.fixture()
def limits_on(world: World, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:  # noqa: F811
    """Limits as in production, switched on after the world is set up."""
    monkeypatch.setattr(limiter, "enabled", True)
    limiter.reset()
    yield
    limiter.reset()


def _statuses(world: World, token: str, times: int, path: str = "/tickets/") -> list[int]:  # noqa: F811
    return [world.client.get(path, headers={"Authorization": f"Bearer {token}"}).status_code for _ in range(times)]


def test_two_instances_share_one_count() -> None:
    """A second API instance doesn't double the limit."""
    one, two = RateLimiter(), RateLimiter()
    assert [x.hit("3/minute", "s", "ip", "10.0.0.1") is None for x in (one, two, one, two)] == [True, True, True, False]


def test_redis_down_still_limits(redis_switch: Callable[[bool], None]) -> None:
    """The count moves into memory: looser across instances, but never unlimited."""
    redis_switch(False)
    one = RateLimiter()
    assert [one.hit("2/minute", "auth:login", "ip", "10.0.0.1") is None for _ in range(3)] == [True, True, False]


def test_sign_in_is_limited_while_redis_is_down(
    test_client: TestClient, monkeypatch: pytest.MonkeyPatch, redis_switch: Callable[[bool], None],
) -> None:
    """Auth routes keep working and keep their limits during an outage."""
    monkeypatch.setattr(limiter, "enabled", True)
    limiter.reset()
    redis_switch(False)
    codes = [test_client.post("/auth/login", json={"email": "a@corp.com", "password": "guess-guess"}).status_code
             for _ in range(12)]
    limiter.reset()
    assert codes[0] == 401 and codes[-1] == 429


def test_limit_per_ip(world: World, limits_on: None, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """One address is stopped whatever token it uses; the answer says when to come back."""
    monkeypatch.setattr(get_settings(), "rate_limit_per_ip", "3/minute")
    assert _statuses(world, world.member, 2) == [200, 200]
    assert _statuses(world, world.admin, 2) == [200, 429]
    refused = world.client.get("/v2/audit/events", headers={"Authorization": f"Bearer {world.admin}"})
    assert refused.json()["detail"]["code"] == "RATE_LIMITED" and int(refused.headers["Retry-After"]) == 60


def test_limit_per_org(world: World, limits_on: None, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """Members of one org share its limit even from different addresses; another org isn't affected."""
    from tests.test_api import _register_and_verify

    monkeypatch.setattr(limiter, "enabled", False)
    other = _register_and_verify(world.client, "eve@other.com", "password123", "Other")
    monkeypatch.setattr(limiter, "enabled", True)
    monkeypatch.setattr(get_settings(), "rate_limit_per_org", "3/minute")
    ips = iter(f"10.0.0.{i}" for i in range(1, 100))
    monkeypatch.setattr("api.limits.client_ip", lambda request: next(ips))
    assert _statuses(world, world.member, 2) + _statuses(world, world.admin, 2) == [200, 200, 200, 429]
    assert _statuses(world, other, 1) == [200]


def test_ticket_creation_is_stricter(world: World, limits_on: None) -> None:  # noqa: F811
    """30 a minute from one address, as before."""
    codes = [world.client.post("/tickets", json={"text": "help"}, headers={"Authorization": f"Bearer {world.member}"})
             .status_code for _ in range(31)]
    assert codes == [201] * 30 + [429]


def test_health_is_never_limited(world: World, limits_on: None, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """A busy address mustn't make the platform restart the API."""
    monkeypatch.setattr(get_settings(), "rate_limit_per_ip", "1/minute")
    assert _statuses(world, world.member, 5, "/health") == [200] * 5


def test_redis_holds_no_addresses_or_emails() -> None:
    """Identities are hashed."""
    RateLimiter().hit("3/minute", "auth:login", "account", "ada@corp.com")
    names = list(client().scan_iter(key("*")))
    assert names and not any("ada" in n or "corp" in n for n in names)
