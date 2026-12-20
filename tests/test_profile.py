"""Every signed-in person, member or admin, sees their own profile and nobody else's."""

from __future__ import annotations

from datetime import datetime

from tests.test_api import _register_and_verify, _register_member


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_member_and_admin_each_get_their_own_profile(test_client) -> None:
    """Role, team and join date belong to the caller; an admin's change shows at once."""
    admin = _register_and_verify(test_client, "boss@profile.ai", "password123", "Profile Org")
    member = _register_member(test_client, admin, "worker@profile.ai", "password123")

    boss = test_client.get("/auth/me", headers=_auth(admin)).json()
    worker = test_client.get("/auth/me", headers=_auth(member)).json()
    assert (boss["email"], boss["role"]) == ("boss@profile.ai", "admin")
    assert (worker["email"], worker["role"], worker["team"]) == ("worker@profile.ai", "member", None)
    assert worker["org_name"] == boss["org_name"] == "Profile Org"
    assert datetime.fromisoformat(worker["joined_at"]).tzinfo is not None
    assert not any("password" in k or "otp" in k for k in worker)

    people = test_client.get("/orgs/members", headers=_auth(admin)).json()["members"]
    worker_id = next(m["id"] for m in people if m["email"] == "worker@profile.ai")
    changed = test_client.patch(f"/orgs/members/{worker_id}", json={"team": "HR"}, headers=_auth(admin))
    assert changed.status_code == 200, changed.text
    assert test_client.get("/auth/me", headers=_auth(member)).json()["team"] == "HR"

    saved = test_client.patch("/auth/me", json={"first_name": "Wo", "last_name": "Rker"}, headers=_auth(member)).json()
    assert (saved["first_name"], saved["team"]) == ("Wo", "HR")
    assert test_client.get("/auth/me", headers=_auth(admin)).json()["first_name"] != "Wo"
    assert test_client.get("/auth/me").status_code in (401, 403)
