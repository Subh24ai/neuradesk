"""Audit problem 2: access is default-deny.

Only systems on the low-risk allow-list are granted automatically. Everything else
waits for an administrator of the same organisation, who is not the requester.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from api.auth import create_access_token
from api.main import app
from api.models import TicketModel, UserModel, get_db
from tests.desk import REQUESTER, Desk


@pytest.fixture()
def api(desk: Desk) -> Iterator[TestClient]:
    """API client on the same database as ``desk``; Bob is the organisation's admin."""
    with desk.session() as db:
        db.query(UserModel).filter_by(email="bob@corp.com").one().role = "admin"
        db.commit()

    def _db() -> Iterator[object]:
        with desk.session() as session:
            yield session

    app.dependency_overrides[get_db] = _db
    yield TestClient(app)
    app.dependency_overrides.pop(get_db, None)


def _as(desk: Desk, email: str) -> dict[str, str]:
    """Authorization header for a member."""
    with desk.session() as db:
        user = db.query(UserModel).filter_by(email=email).one()
        return {"Authorization": f"Bearer {create_access_token(user.id, user.email, user.org_id, 'Corp', user.role)}"}


@pytest.mark.asyncio
@pytest.mark.parametrize(("text", "resource"), [
    ("I need access to prod", "Production"),
    ("Give me access to the HR salary database", "HR salary database"),
    ("I need access to the AWS billing account", "AWS billing"),
    ("I need access to the Finance shared drive", "Finance shared drive"),
    ("I need access to the Quantum Ledger", "Quantum Ledger"),  # not in the catalogue
    ("I need access to Slack and prod", "Production"),  # one sensitive system holds the whole request
])
async def test_sensitive_access_pauses_for_approval(desk: Desk, text: str, resource: str) -> None:
    """Prod, HR salary DB, AWS billing and anything unknown: nothing is granted yet."""
    t = await desk.submit(text, "access_request")
    assert t.status == "awaiting_approval", t.status
    assert resource in t.escalation_reason
    assert desk.calls == []


@pytest.mark.asyncio
async def test_low_risk_access_is_granted(desk: Desk) -> None:
    """The allow-list still works without a person."""
    t = await desk.submit("I need access to Slack and Zoom", "access_request")
    assert t.status == "resolved"
    assert [p["resource"] for _, p in desk.calls] == ["Slack", "Zoom"]


@pytest.mark.asyncio
async def test_emptying_the_allow_list_stops_all_automatic_access(
    desk: Desk, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Default-deny: being in the catalogue is not enough."""
    from core.config import get_settings

    monkeypatch.setattr(get_settings(), "auto_grant_resources", [])
    t = await desk.submit("I need access to Slack", "access_request")
    assert t.status == "awaiting_approval" and desk.calls == []


@pytest.mark.asyncio
async def test_approval_runs_the_stored_request_once(desk: Desk, api: TestClient) -> None:
    """Approval queues the ticket; the run grants exactly what was requested, to the requester."""
    t = await desk.submit("I need access to prod", "access_request")
    r = api.post(f"/admin/tickets/{t.id}/approve", headers=_as(desk, "bob@corp.com"))
    assert r.status_code == 200, r.text
    assert desk.calls == []  # the API only queues it
    assert api.post(f"/admin/tickets/{t.id}/approve", headers=_as(desk, "bob@corp.com")).status_code == 409

    t = await desk.run(t.id)
    assert t.status == "resolved"
    assert [(e, p["user_id"], p["resource"]) for e, p in desk.calls] == [
        ("/itsm/provision-access", REQUESTER, "Production")
    ]
    with desk.session() as db:
        row = db.get(TicketModel, t.id)
        assert db.get(UserModel, row.authorized_by).email == "bob@corp.com" and row.authorized_at


@pytest.mark.asyncio
async def test_only_another_admin_of_the_org_can_approve(desk: Desk, api: TestClient) -> None:
    """Members, the requester and other organisations' admins are refused."""
    from api.models import OrganizationModel

    with desk.session() as db:
        org = OrganizationModel(name="Evil", slug="evil", invite_code="evil-invite-1")
        db.add(org)
        db.flush()
        db.add(UserModel(email="eve@evil.com", hashed_password="x", is_verified=True, org_id=org.id, role="admin"))
        db.query(UserModel).filter_by(email=REQUESTER).one().role = "admin"
        db.commit()
    t = await desk.submit("I need access to prod", "access_request")
    for email, code in ((REQUESTER, 403), ("will@corp.com", 403), ("eve@evil.com", 404)):
        for verb in ("approve", "reject"):
            if (email, verb) == (REQUESTER, "reject"):
                continue
            assert api.post(f"/admin/tickets/{t.id}/{verb}", headers=_as(desk, email)).status_code == code
    # The employee's own confirm button can't stand in for an approval either.
    assert api.post(f"/tickets/{t.id}/confirm-action", headers=_as(desk, REQUESTER)).status_code == 409
    assert desk.ticket(t.id).status == "awaiting_approval" and desk.calls == []


@pytest.mark.asyncio
async def test_an_old_approval_does_not_cover_a_new_request(desk: Desk, api: TestClient) -> None:
    """Re-running an approved ticket asks again; putting it back in the queue isn't an approval."""
    t = await desk.submit("I need access to prod", "access_request")
    admin = _as(desk, "bob@corp.com")
    api.post(f"/admin/tickets/{t.id}/approve", headers=admin)
    await desk.run(t.id)
    for _ in range(2):
        api.patch(f"/admin/tickets/{t.id}", json={"status": "pending"}, headers=admin)
        assert (await desk.run(t.id, "access_request")).status == "awaiting_approval"
    assert len(desk.calls) == 1


@pytest.mark.asyncio
async def test_rejection_closes_the_request(desk: Desk, api: TestClient) -> None:
    """A rejected request is closed, with nothing granted and no way to approve it later."""
    t = await desk.submit("I need access to the HR salary database", "access_request")
    r = api.post(f"/admin/tickets/{t.id}/reject", headers=_as(desk, "bob@corp.com"))
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert "declined" in r.json()["resolution"]
    assert api.post(f"/admin/tickets/{t.id}/approve", headers=_as(desk, "bob@corp.com")).status_code == 409
    assert desk.calls == []


@pytest.mark.asyncio
async def test_stats_count_requests_awaiting_approval(desk: Desk, api: TestClient) -> None:
    """Admins can see that something is waiting for them."""
    await desk.submit("I need access to prod", "access_request")
    stats = api.get("/admin/stats", headers=_as(desk, "bob@corp.com")).json()
    assert stats["awaiting_approval"] == 1
