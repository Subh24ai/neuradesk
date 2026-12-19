"""Multi-tenancy: each organisation's data and integration settings stay its own."""

from __future__ import annotations

import os
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from sqlalchemy.orm import sessionmaker

from agents.action_node import _post_enterprise as real_post_enterprise
from agents.action_node import action_node
from core.outbound import UnsafeUrlError, check_outbound_url
from core.secretbox import SecretUnreadableError, decrypt, encrypt
from tests.test_api import _register_and_verify, _register_member

URL = "https://itsm.alpha.example"
SECRET = "alpha-secret-123"
SLACK = "https://hooks.slack.com/services/T000/B000/XXXX"


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _context(client, db_engine, token: str) -> dict:
    """What the agents are given for a new ticket from this user."""
    from api.main import _load_org_context
    from api.models import TicketModel

    tid = client.post("/tickets", headers=_auth(token), json={"text": "hotel limit per night?"}).json()["ticket_id"]
    db = sessionmaker(bind=db_engine)()
    try:
        return _load_org_context(db, db.get(TicketModel, tid))
    finally:
        db.close()


# ── Two companies, one database ──────────────────────────────────────────────


def test_one_company_cannot_reach_another(test_client, db_engine) -> None:
    """An admin of Alpha can neither see nor change anything that belongs to Beta."""
    c = test_client
    alpha = _register_and_verify(c, "a@alpha.ai", "password123", "Alpha")
    beta = _register_and_verify(c, "b@beta.ai", "password123", "Beta")
    emp = _register_member(c, beta, "emp@beta.ai", "password123")
    kb = c.post("/admin/kb", headers=_auth(beta),
                json={"title": "Beta hotel", "content": "BETASECRET hotel limit is 999."}).json()["id"]
    ticket = c.post("/tickets", headers=_auth(emp), json={"text": "BETASECRET ticket"}).json()["ticket_id"]
    invite = c.post("/admin/invites", headers=_auth(beta), json={}).json()
    members = c.get("/orgs/members", headers=_auth(beta)).json()["members"]
    emp_id = next(m["id"] for m in members if m["email"] == "emp@beta.ai")
    c.patch("/orgs/settings", headers=_auth(beta), json={"support_email": "help@beta.ai"})

    for path in ("/admin/tickets", "/admin/tickets?q=BETASECRET", "/admin/tickets?q=beta.ai", "/admin/kb",
                 "/admin/invites", "/orgs/members", "/orgs/me", "/orgs/settings", "/tickets/", "/tickets/?q=BETASECRET"):
        text = c.get(path, headers=_auth(alpha)).text
        assert not any(x in text for x in ("BETASECRET ", "beta.ai", invite["code"])), path

    for method, path, body in (
        ("GET", f"/tickets/{ticket}", None), ("GET", f"/tickets/{ticket}/comments", None),
        ("POST", f"/tickets/{ticket}/confirm-action", None), ("POST", f"/tickets/{ticket}/cancel", None),
        ("PATCH", f"/admin/tickets/{ticket}", {"status": "resolved"}),
        ("POST", f"/admin/tickets/{ticket}/comments", {"content": "x"}),
        ("GET", f"/admin/tickets/{ticket}/comments", None),
        ("DELETE", f"/admin/kb/{kb}", None), ("DELETE", f"/admin/invites/{invite['id']}", None),
        ("PATCH", f"/orgs/members/{emp_id}", {"is_active": False}),
    ):
        assert c.request(method, path, headers=_auth(alpha), json=body).status_code == 404, (method, path)


def test_agents_get_only_their_own_companys_context(test_client, db_engine) -> None:
    """Policies, system address, password, Slack and support email never mix."""
    c = test_client
    alpha = _register_and_verify(c, "a@alpha.ai", "password123", "Alpha")
    beta = _register_and_verify(c, "b@beta.ai", "password123", "Beta")
    c.post("/admin/kb", headers=_auth(alpha), json={"title": "Hotel", "content": "Hotel limit is 100."})
    r = c.patch("/orgs/settings", headers=_auth(alpha), json={
        "api_url": URL + "/", "api_secret": SECRET, "slack_webhook_url": SLACK, "support_email": "help@alpha.ai"})
    assert r.status_code == 200, r.text

    ctx = _context(c, db_engine, alpha)
    assert ctx["org_api_url"] == URL and ctx["support_email"] == "help@alpha.ai"
    assert decrypt(ctx["org_api_secret"]) == SECRET and decrypt(ctx["slack_webhook_url"]) == SLACK
    other = _context(c, db_engine, beta)
    assert other["org_kb_docs"] == [] and other["support_email"] == "b@beta.ai"
    assert not (other["org_api_url"] or other["org_api_secret"] or other["slack_webhook_url"])


def test_escalations_never_fall_back_to_the_platform_inbox(test_client, db_engine, monkeypatch) -> None:
    """Without a support email the company's own admin is alerted, not SUPPORT_EMAIL."""
    monkeypatch.setenv("SUPPORT_EMAIL", "operator@platform.example")
    token = _register_and_verify(test_client, "a@alpha.ai", "password123", "Alpha")
    assert _context(test_client, db_engine, token)["support_email"] == "a@alpha.ai"
    assert test_client.get("/orgs/settings", headers=_auth(token)).json()["escalations_go_to"] == "a@alpha.ai"


# ── The settings API ─────────────────────────────────────────────────────────


def test_settings_are_admin_only(test_client) -> None:
    """Employees and signed-out callers can neither read nor change settings."""
    admin = _register_and_verify(test_client, "a@alpha.ai", "password123", "Alpha")
    member = _register_member(test_client, admin, "e@alpha.ai", "password123")
    assert test_client.get("/orgs/settings", headers=_auth(member)).status_code == 403
    assert test_client.patch("/orgs/settings", headers=_auth(member), json={"support_email": "x@y.ai"}).status_code == 403
    assert test_client.get("/orgs/settings").status_code in (401, 403)


def test_secrets_are_encrypted_and_never_returned(auth_client, db_engine) -> None:
    """Responses say only that a secret is set; the database holds ciphertext."""
    from api.models import OrgConfigModel

    r = auth_client.patch("/orgs/settings", json={"api_url": URL, "api_secret": SECRET, "slack_webhook_url": SLACK})
    assert r.json()["api_secret_set"] and r.json()["slack_connected"]
    for text in (r.text, auth_client.get("/orgs/settings").text):
        assert SECRET not in text and "hooks.slack.com" not in text and "enc:" not in text
    db = sessionmaker(bind=db_engine)()
    row = db.query(OrgConfigModel).one()
    assert SECRET not in row.itsm_secret_enc and "slack" not in row.slack_webhook_url
    db.close()


def test_saved_password_is_not_reused_for_another_address(auth_client) -> None:
    """Changing only the address would send the old password to the new place."""
    assert auth_client.patch("/orgs/settings", json={"api_url": URL}).status_code == 422
    assert auth_client.patch("/orgs/settings", json={"api_secret": SECRET}).status_code == 422
    assert auth_client.patch("/orgs/settings", json={"api_url": URL, "api_secret": SECRET}).status_code == 200
    assert auth_client.patch("/orgs/settings", json={"api_url": "https://evil.example"}).status_code == 422
    assert auth_client.patch("/orgs/settings", json={"api_secret": None}).status_code == 422
    assert auth_client.get("/orgs/settings").json()["api_url"] == URL
    assert auth_client.patch("/orgs/settings", json={"api_secret": "rotated-secret"}).status_code == 200


def test_fields_change_independently_and_can_be_cleared(auth_client) -> None:
    """Omitted fields are kept; null removes one, and the password goes with its address."""
    auth_client.patch("/orgs/settings", json={"api_url": URL, "api_secret": SECRET, "slack_webhook_url": SLACK})
    s = auth_client.patch("/orgs/settings", json={"support_email": "help@alpha.ai"}).json()
    assert s["api_secret_set"] and s["slack_connected"] and s["escalations_go_to"] == "help@alpha.ai"
    s = auth_client.patch("/orgs/settings", json={"api_url": None}).json()
    assert s["api_url"] is None and not s["api_secret_set"] and s["slack_connected"]
    s = auth_client.patch("/orgs/settings", json={"slack_webhook_url": None, "support_email": None}).json()
    assert not s["slack_connected"] and s["support_email"] is None


@pytest.mark.parametrize("body", [
    {"slack_webhook_url": "https://evil.example/services/x"},
    {"slack_webhook_url": "https://hooks.slack.com.evil.example/x"},
    {"slack_webhook_url": "https://hooks.slack.com@evil.example/x"},
    {"support_email": "not-an-email"},
    {"api_url": "ftp://x.example", "api_secret": SECRET},
    {"api_url": "https://user:pw@x.example", "api_secret": SECRET},
    {"api_url": URL, "api_secret": "has\r\nnewline"},
])
def test_bad_settings_are_refused(auth_client, body: dict) -> None:
    """Wrong hosts, addresses and header-breaking passwords get a 422."""
    assert auth_client.patch("/orgs/settings", json=body).status_code == 422


# ── Addresses the server may call ────────────────────────────────────────────


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "192.168.1.1", "::1", "::ffff:10.0.0.5", "fd00::1"])
def test_production_refuses_internal_addresses(monkeypatch, ip: str) -> None:
    """A company can't aim NeuraDesk at its hosting network, even via a public name."""
    monkeypatch.setenv("APP_ENV", "production")
    found = [(0, 0, 0, "", ("93.184.216.34", 443)), (0, 0, 0, "", (ip, 443))]
    with patch("core.outbound.socket.getaddrinfo", return_value=found), pytest.raises(UnsafeUrlError):
        check_outbound_url("https://innocent.example")


def test_production_needs_https_and_development_allows_localhost(monkeypatch) -> None:
    """The mock API on localhost keeps working in development only."""
    assert check_outbound_url("http://localhost:8001/") == "http://localhost:8001"
    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(UnsafeUrlError):
        check_outbound_url("http://itsm.example")
    with patch("core.outbound.socket.getaddrinfo", return_value=[(0, 0, 0, "", ("93.184.216.34", 443))]):
        assert check_outbound_url("https://itsm.example/v1/") == "https://itsm.example/v1"


# ── What is sent, and to whom ────────────────────────────────────────────────


async def _run(**extra) -> tuple[dict, AsyncMock]:
    state = {"ticket_id": "t", "user_id": "ada@alpha.ai", "intent": "password_reset", "confidence": 0.95,
             "raw_text": "reset my password", "entities": {}, "org_id": "org-alpha", **extra}
    with patch("agents.action_node._post_enterprise", new_callable=AsyncMock, return_value={"success": True}) as post:
        out = await action_node(state)  # type: ignore[arg-type]
    return out, post


async def test_company_system_gets_its_own_password() -> None:
    """The company's address, password and id are used together."""
    out, post = await _run(org_api_url=URL, org_api_secret=encrypt(SECRET))
    assert out["status"] == "resolved"
    assert post.call_args.args[2:] == (URL, SECRET) and post.call_args.kwargs == {"org_id": "org-alpha"}


async def test_shared_password_is_only_for_the_shared_system() -> None:
    """Never sent to a company's address; without its own password the ticket escalates."""
    _, post = await _run()
    assert post.call_args.args[3] == os.environ["ENTERPRISE_API_SECRET"]
    out, post = await _run(org_api_url=URL, org_api_secret=None)
    post.assert_not_called()
    assert out["status"] == "escalated"


async def test_unreadable_password_escalates(monkeypatch) -> None:
    """After a key change the ticket goes to a person instead of using a wrong password."""
    stored = encrypt(SECRET)
    monkeypatch.setenv("SETTINGS_ENCRYPTION_KEY", "a-different-key")
    with pytest.raises(SecretUnreadableError):
        decrypt(stored)
    out, post = await _run(org_api_url=URL, org_api_secret=stored)
    post.assert_not_called()
    assert out["status"] == "escalated"


async def test_request_names_the_company_and_trace_omits_the_password() -> None:
    """The header identifies the organisation; LangSmith never receives the password."""
    from langsmith import Client, tracing_context

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"success": True})

    traced: list[str] = []

    class _Client(Client):
        def create_run(self, *args, **kwargs):  # type: ignore[no-untyped-def]
            traced.append(repr((args, kwargs)))

        def update_run(self, *args, **kwargs):  # type: ignore[no-untyped-def]
            traced.append(repr((args, kwargs)))

    real_client = httpx.AsyncClient
    with patch("agents.action_node.httpx.AsyncClient",
               lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw)), \
         tracing_context(enabled=True, client=_Client(api_key="x", api_url="http://localhost:1")):
        await real_post_enterprise("/itsm/reset-password", {"user_id": "u"}, URL, SECRET, org_id="org-alpha")
    assert seen[0].headers["X-NeuraDesk-Org-Id"] == "org-alpha"
    assert seen[0].headers["Authorization"] == f"Bearer {SECRET}"
    assert any("reset-password" in t for t in traced)  # it was traced…
    assert not any(SECRET in t for t in traced)        # …without the password


def test_slack_failure_does_not_log_the_webhook(caplog) -> None:
    """The webhook address is a password, so an error must not print it."""
    from notifications.slack import send_slack_escalation

    bad = httpx.Response(404, request=httpx.Request("POST", SLACK))
    with patch("notifications.slack.httpx.post", return_value=bad):
        send_slack_escalation(SLACK, "t", "r", "g", "LOW", "Alpha")
    assert "slack.escalation_failed" in caplog.text and "T000" not in caplog.text


def test_old_plain_text_webhooks_still_work_and_new_ones_fit() -> None:
    """Rows from before encryption are read as is; the longest address fits String(500)."""
    assert decrypt(SLACK) == SLACK
    assert len(encrypt("x" * 200)) <= 500
