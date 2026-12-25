"""Deleting old data after the period an organisation chose, and the settings for it."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import text

from api import retention
from api.models import ApprovalModel, OrgConfigModel, TicketCommentModel, TicketModel, UserModel


@pytest.fixture
def add(co):
    def _add(ticket_id: str, days: float, status: str = "resolved", org: str = "a", **values) -> None:
        with co.S() as db:
            db.add(TicketModel(id=ticket_id, user_id="ada" if org == "a" else "eve", org_id=org, raw_text="x",
                               channel="text", status=status, updated_at=datetime.now(UTC) - timedelta(days=days),
                               created_at=datetime.now(UTC) - timedelta(days=400), **values))
            db.commit()
    return _add


def _run(co) -> list[str]:
    """Run the job and return the tickets that are left."""
    with co.S() as db:
        retention.delete_expired(db)
        return sorted(i for (i,) in db.query(TicketModel.id))


# ── Deleting ──────────────────────────────────────────────────────────────────

def test_nothing_is_deleted_until_an_admin_chooses_a_period(co, add) -> None:
    add("old", 3000, raw_image_b64="img")
    co.edit(OrgConfigModel, "a", support_email="help@a.com")
    assert _run(co) == ["old"] and co.get(TicketModel, "old").raw_image_b64 == "img"


def test_old_closed_tickets_go_and_everything_else_stays(co, add) -> None:
    co.edit(OrgConfigModel, "a", keep_tickets_days=90)
    for status in ("resolved", "cancelled", "failed", "rejected"):
        add(f"old-{status}", 91, status)
    for status in ("escalated", "pending", "awaiting_approval", "awaiting_confirmation"):
        add(f"open-{status}", 300, status)
    add("recent", 89)
    add("other-organisation", 300, org="b")
    with co.S() as db:
        db.add(TicketCommentModel(ticket_id="old-resolved", user_id="ada", content="hi", is_admin_note=False))
        db.add(ApprovalModel(org_id="a", ticket_id="old-resolved", requester_id="ada", intent="access_request",
                             summary="s", snapshot="{}", status="approved", expires_at=datetime.now(UTC)))
        db.commit()
    assert _run(co) == ["open-awaiting_approval", "open-awaiting_confirmation", "open-escalated", "open-pending",
                        "other-organisation", "recent"]
    with co.S() as db:
        assert db.query(TicketCommentModel).count() == db.query(ApprovalModel).count() == 0
    assert co.audit() == ["retention.deleted"]
    _run(co)
    assert co.audit() == ["retention.deleted"]  # nothing more to say


def test_screenshots_can_go_earlier_than_the_ticket(co, add) -> None:
    co.edit(OrgConfigModel, "a", keep_screenshots_days=7, keep_tickets_days=30)
    add("t", 10, raw_image_b64="img", resolution="Done")
    add("open", 10, "escalated", raw_image_b64="img")
    before = co.get(TicketModel, "t").updated_at
    assert _run(co) == ["open", "t"]
    row = co.get(TicketModel, "t")
    assert row.raw_image_b64 is None and row.resolution == "Done" and row.updated_at == before
    assert co.get(TicketModel, "open").raw_image_b64 == "img"


@pytest.mark.parametrize("period", ["keep_screenshots_days", "keep_tickets_days"])
def test_a_stored_file_that_could_not_be_deleted_is_tried_again(co, add, period: str) -> None:
    """The ticket is the only record of the file, so it must not go first."""
    co.edit(OrgConfigModel, "a", **{period: 30})
    add("t", 40, image_url="https://storage/x.png")
    with patch("api.retention.delete_image", return_value=False):
        assert _run(co) == ["t"] and co.get(TicketModel, "t").image_url and co.audit() == []
    with patch("api.retention.delete_image", return_value=True) as delete:
        left = _run(co)
    delete.assert_called_once_with("t")
    assert left == [] if period == "keep_tickets_days" else co.get(TicketModel, "t").image_url is None


def test_the_agents_own_copies_are_deleted_too(co, add) -> None:
    """Crash recovery stores the whole ticket, screenshot included, in its own tables."""
    co.edit(OrgConfigModel, "a", keep_screenshots_days=7)
    add("t", 10, raw_image_b64="img")
    with co.S() as db:
        db.execute(text("CREATE TABLE checkpoints (thread_id TEXT, data TEXT)"))
        db.execute(text("INSERT INTO checkpoints VALUES ('t', 'img'), ('other', 'x')"))
        db.commit()
    try:
        _run(co)
        with co.S() as db:
            assert [r[0] for r in db.execute(text("SELECT thread_id FROM checkpoints"))] == ["other"]
    finally:
        with co.S() as db:
            db.execute(text("DROP TABLE checkpoints"))
            db.commit()


def test_a_problem_in_one_organisation_does_not_stop_the_others(co, add) -> None:
    for org in ("a", "b"):
        co.edit(OrgConfigModel, org, keep_tickets_days=30)
        add(f"t-{org}", 40, org=org, image_url="u")

    def delete(ticket_id: str) -> bool:
        if ticket_id == "t-a":
            raise RuntimeError("storage broken")
        return True

    with patch("api.retention.delete_image", side_effect=delete):
        assert _run(co) == ["t-a"]


def test_deleting_from_storage_only_counts_when_certain(monkeypatch) -> None:
    from storage import gcs

    monkeypatch.setattr(gcs, "_BUCKET_NAME", "")
    assert gcs.delete_image("t") is False
    monkeypatch.setattr(gcs, "_BUCKET_NAME", "bucket")
    with patch.dict("sys.modules", {"google.cloud": None}):
        assert gcs.delete_image("t") is False


# ── Settings ──────────────────────────────────────────────────────────────────

def test_rules_can_be_set_and_cleared_and_are_logged(co) -> None:
    rules = {"auto_approve_leave_days": 3, "auto_approve_access": ["Jira", "Slack"], "approval_timeout_hours": 24,
             "response_hours": {"HIGH": 2}, "keep_screenshots_days": 30, "keep_tickets_days": 365}
    r = co.call("boss", "PATCH", "/orgs/settings", **rules)
    assert r.status_code == 200, r.text
    got = co.call("boss", "GET", "/orgs/settings").json()
    assert {k: got[k] for k in rules if k != "response_hours"} == {k: v for k, v in rules.items() if k != "response_hours"}
    assert got["response_hours"] == {"CRITICAL": 1, "HIGH": 2, "MEDIUM": 24, "LOW": 72}
    entry = co.call("boss", "GET", "/admin/audit").json()["events"][0]
    assert entry["action"] == "settings.changed" and "365" in str(entry)

    co.call("boss", "PATCH", "/orgs/settings", **dict.fromkeys(rules))
    got = co.call("boss", "GET", "/orgs/settings").json()
    assert got["auto_approve_leave_days"] is got["keep_tickets_days"] is got["keep_screenshots_days"] is None
    assert got["auto_approve_access"] == [] and got["approval_timeout_hours"] == 48 and got["response_hours"]["HIGH"] == 4


def test_changing_one_rule_keeps_the_others(co) -> None:
    co.call("boss", "PATCH", "/orgs/settings", keep_tickets_days=365)
    co.call("boss", "PATCH", "/orgs/settings", auto_approve_leave_days=2)
    assert co.call("boss", "GET", "/orgs/settings").json()["keep_tickets_days"] == 365


@pytest.mark.parametrize("wrong", [
    {"auto_approve_leave_days": 11}, {"auto_approve_leave_days": 0}, {"keep_tickets_days": 1},
    {"keep_screenshots_days": 0}, {"approval_timeout_hours": 0}, {"response_hours": {"HIGH": 0}},
    {"response_hours": {"URGENT": 1}}, {"auto_approve_access": ["a,b"]}, {"auto_approve_access": [" "]},
])
def test_wrong_rules_are_refused(co, wrong: dict) -> None:
    assert co.call("boss", "PATCH", "/orgs/settings", **wrong).status_code == 422


def test_members_cannot_change_rules(co) -> None:
    assert co.call("ada", "PATCH", "/orgs/settings", auto_approve_leave_days=5).status_code == 403


# ── Managers ──────────────────────────────────────────────────────────────────

def test_an_admin_sets_the_manager(co) -> None:
    r = co.call("boss", "PATCH", "/orgs/members/ada", manager_id="mona")
    assert r.status_code == 200 and r.json()["manager_id"] == "mona"
    co.call("boss", "PATCH", "/orgs/members/ada", team="HR")  # keeps the manager
    members = {m["id"]: m for m in co.call("boss", "GET", "/orgs/members").json()["members"]}
    assert members["ada"]["manager_id"] == "mona"
    assert co.call("boss", "PATCH", "/orgs/members/ada", manager_id=None).json()["manager_id"] is None
    assert co.audit() == ["member.manager", "member.team", "member.manager"]


@pytest.mark.parametrize("manager", ["ada", "eve", "nobody-at-all", "nils"])
def test_who_cannot_be_the_manager(co, manager: str) -> None:
    """Not oneself, nobody from another organisation, nobody who can't sign in."""
    co.edit(UserModel, "nils", is_active=False)
    assert co.call("boss", "PATCH", "/orgs/members/ada", manager_id=manager).status_code == 422
    assert co.get(UserModel, "ada").manager_id is None


def test_an_employee_cannot_choose_their_manager(co) -> None:
    assert co.call("ada", "PATCH", "/orgs/members/ada", manager_id="mona").status_code == 403
