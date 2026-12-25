"""Leave and access wait until someone else has said yes, and only then are carried out."""

import json
import threading
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

import api.main as main_mod
from api import approvals
from api.models import (
    ApprovalModel,
    OrgConfigModel,
    TicketModel,
    UserModel,
)

LEAVE = "Please book annual leave from 22 December 2026 to 24 December 2026"
ACCESS = "I need access to Jira"

# ── Asking ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(("text", "summary"), [
    (LEAVE, "Annual leave from 22 Dec 2026 to 24 Dec 2026 (3 working days)"), (ACCESS, "Access to Jira")])
async def test_nothing_happens_before_the_approval(co, text: str, summary: str) -> None:
    result = await co.send(text)
    co.post.assert_not_called()
    assert result["status"] == "awaiting_approval" and not result["resolution"]
    ticket = co.call("ada", "GET", "/tickets/t1").json()
    assert ticket["status"] == "awaiting_approval" and ticket["resolution"] is None
    assert "Nothing has been changed yet" in ticket["escalation_reason"]
    assert ticket["approval"]["summary"] == summary and ticket["approval"]["status"] == "pending"


async def test_the_manager_is_asked_and_told_what_it_is_about(co) -> None:
    co.edit(UserModel, "ada", manager_id="mona")
    await co.send(LEAVE)
    to, subject, _, body = co.mails[0]
    assert to == "mona@a.com" and "Ada" in subject and "22 Dec 2026" in body
    assert "Mona" in co.call("ada", "GET", "/tickets/t1").json()["escalation_reason"]
    assert [a["requester_name"] for a in co.call("mona", "GET", "/approvals").json()["waiting"]] == ["Ada"]


async def test_without_a_manager_an_admin_is_asked(co) -> None:
    """The support address can be a shared mailbox, so the mail says nothing about the leave."""
    await co.send(LEAVE)
    assert co.mails[0][0] in ("boss@a.com", "vera@a.com") and "leave" not in co.mails[0][3].lower()
    assert co.approval().approver_id is None


@pytest.mark.parametrize("change", [{"is_active": False}, {"is_verified": False}, {"org_id": "b"}])
async def test_a_manager_who_cannot_decide_is_not_asked(co, change: dict) -> None:
    co.edit(UserModel, "ada", manager_id="mona")
    co.edit(UserModel, "mona", **change)
    await co.send(LEAVE)
    assert co.approval().approver_id is None


async def test_the_only_admin_is_not_left_waiting_for_themselves(co) -> None:
    co.edit(UserModel, "vera", is_active=False)
    result = await co.send(LEAVE, who="boss")
    assert result["status"] == "escalated" and "nobody else" in result["escalation_reason"]
    assert co.approval() is None
    co.post.assert_not_called()


# ── Deciding ──────────────────────────────────────────────────────────────────

async def test_after_a_yes_exactly_the_approved_request_is_carried_out(co) -> None:
    """The AI isn't asked again, and a changed text can't change what was approved."""
    co.edit(UserModel, "ada", manager_id="mona")
    await co.send(LEAVE)
    asked = co.ai.call_count
    assert co.decide("mona").json()["status"] == "approved"
    co.post.assert_not_called()  # the queue does it, not the approver's request
    co.edit(TicketModel, "t1", raw_text="leave from 1 March 2027 to 30 April 2027")
    result = await co.run()
    body = co.post.call_args[0][1]
    assert (body["start_date"], body["end_date"], body["days"]) == ("2026-12-22", "2026-12-24", 3)
    assert body["user_id"] == "ada@a.com"
    assert result["status"] == "resolved" and result["resolution"].startswith("Approved by Mona.")
    assert co.ai.call_count == asked and co.post.call_count == 1
    assert co.audit() == ["approval.asked", "approval.approved", "action.done"]


async def test_an_approved_request_needs_no_ai_allowance(co) -> None:
    await co.send(ACCESS)
    co.decide("boss")
    with patch.object(main_mod, "limit_reached", return_value=True):
        assert (await co.run())["status"] == "resolved"


async def test_a_yes_without_a_connected_system_claims_nothing(co, monkeypatch) -> None:
    from core.config import get_settings

    monkeypatch.setattr(get_settings(), "demo_mode", False)
    await co.send(ACCESS)
    co.decide("boss")
    result = await co.run()
    assert result["status"] == "escalated" and result["escalation_reason"].startswith("Approved by Boss.")
    assert "nothing has been changed" in result["escalation_reason"]
    co.post.assert_not_called()


async def test_a_no_needs_a_reason_and_closes_the_ticket(co) -> None:
    await co.send(LEAVE)
    co.mails.clear()
    assert co.decide("boss", approve=False).status_code == 422
    assert co.decide("boss", approve=False, comment="  ").status_code == 422
    assert co.decide("boss", approve=False, comment="Release week").status_code == 200
    ticket = co.call("ada", "GET", "/tickets/t1").json()
    assert ticket["status"] == "rejected" and "Release week" in ticket["resolution"]
    assert "Nothing was changed" in ticket["resolution"] and not ticket["can_reopen"]
    assert co.mails[0][0] == "ada@a.com"
    assert not main_mod._claim_ticket("t1")
    assert co.audit() == ["approval.asked", "approval.rejected"]
    co.post.assert_not_called()


async def test_nobody_approves_their_own_request(co) -> None:
    await co.send(ACCESS, who="boss")
    assert co.decide("boss").json()["detail"]["code"] == "SELF_APPROVAL"
    assert co.call("boss", "GET", "/approvals").json()["waiting"] == []
    # nor by answering the ticket in the dashboard, for anyone
    for admin in ("boss", "vera"):
        r = co.call(admin, "PATCH", "/admin/tickets/t1", status="resolved", admin_note="Done")
        assert r.status_code == 409 and r.json()["detail"]["code"] == "APPROVAL_PENDING"
    assert co.decide("vera").status_code == 200


async def test_only_the_manager_and_admins_of_the_organisation_may_decide(co) -> None:
    co.edit(UserModel, "ada", manager_id="mona")
    await co.send(LEAVE)
    for stranger in ("nils", "eve"):
        assert co.decide(stranger).status_code == 404
        assert co.call(stranger, "GET", "/approvals").json()["waiting"] == []
    assert co.approval().status == "pending"
    assert co.call("nils", "GET", "/approvals").json()["is_approver"] is False
    assert co.call("mona", "GET", "/approvals").json()["is_approver"] is True
    assert co.decide("vera").status_code == 200  # an admin steps in while the manager is away


async def test_a_request_of_a_deactivated_person_cannot_be_approved(co) -> None:
    await co.send(ACCESS)
    co.edit(UserModel, "ada", is_active=False)
    assert co.decide("boss").json()["detail"]["code"] == "REQUESTER_INACTIVE"


async def test_a_decision_counts_once(co) -> None:
    """Two admins at the same moment: one wins, and the request runs once."""
    await co.send(ACCESS)
    codes: list[int] = []
    start = threading.Barrier(2)

    def go(who: str, approve: bool) -> None:
        start.wait()
        codes.append(co.decide(who, approve=approve, comment="x").status_code)

    threads = [threading.Thread(target=go, args=a) for a in (("boss", True), ("vera", False))]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(codes) == [200, 409]
    approved = co.approval().status == "approved"
    assert co.get(TicketModel, "t1").status == ("pending" if approved else "rejected")
    assert co.decide("boss").status_code == 409


async def test_the_employee_can_cancel_while_waiting_but_not_after(co) -> None:
    await co.send(LEAVE)
    assert co.call("ada", "POST", "/tickets/t1/cancel").json()["status"] == "cancelled"
    assert co.decide("boss").status_code == 409 and co.approval().status == "cancelled"
    await co.send(LEAVE, ticket_id="t2")
    co.decide("boss")
    assert co.call("ada", "POST", "/tickets/t2/cancel").status_code == 409


async def test_an_approved_request_does_not_fail_for_its_age(co) -> None:
    """Approved the next day, it re-enters the queue; the old creation date must not matter."""
    await co.send(LEAVE)
    co.edit(TicketModel, "t1", created_at=datetime.now(UTC) - timedelta(days=2))
    co.decide("boss")
    main_mod._recover_stale_tickets()
    assert co.get(TicketModel, "t1").status == "pending"


# ── Rules that need nobody's approval ─────────────────────────────────────────

@pytest.mark.parametrize(("rule", "text", "status"), [
    ({"auto_approve_leave_days": 3}, LEAVE, "resolved"),
    ({"auto_approve_leave_days": 2}, LEAVE, "awaiting_approval"),
    ({"auto_approve_leave_days": 10}, ACCESS, "awaiting_approval"),
    ({"auto_approve_access": json.dumps(["jira", "Confluence"])}, "I need access to Jira and Confluence", "resolved"),
    ({"auto_approve_access": json.dumps(["Jira"])}, "I need access to Jira and Confluence", "awaiting_approval"),
    ({"auto_approve_access": json.dumps(["Jira"])}, "I need access to Jira Production", "escalated"),
    ({"auto_approve_access": json.dumps(["Jira"])}, LEAVE, "awaiting_approval"),
])
async def test_auto_approve_rules(co, rule: dict, text: str, status: str) -> None:
    co.edit(OrgConfigModel, "a", **rule)
    assert (await co.send(text))["status"] == status
    assert ("approval.auto" in co.audit()) is (status == "resolved")


async def test_rules_belong_to_one_organisation(co) -> None:
    co.edit(OrgConfigModel, "b", auto_approve_leave_days=10)
    assert (await co.send(LEAVE))["status"] == "awaiting_approval"


# ── Nobody decides ────────────────────────────────────────────────────────────

def _let_it_expire(co) -> None:
    co.edit(ApprovalModel, co.approval().id, expires_at=datetime.now(UTC) - timedelta(minutes=1))
    co.mails.clear()
    with co.S() as db:
        assert approvals.handle_timeouts(db) == 1
        assert approvals.handle_timeouts(db) == 0  # once is enough


async def test_an_undecided_request_goes_to_the_admins_and_then_to_support(co) -> None:
    co.edit(UserModel, "ada", manager_id="mona")
    await co.send(LEAVE)
    _let_it_expire(co)
    assert co.approval().status == "pending" and co.approval().approver_id is None
    assert "an admin" in co.get(TicketModel, "t1").escalation_reason and len(co.mails) == 1
    assert co.decide("mona").status_code == 404

    _let_it_expire(co)
    ticket = co.get(TicketModel, "t1")
    assert ticket.status == "escalated" and ticket.due_at and "Nobody approved" in ticket.escalation_reason
    assert co.approval().status == "expired" and "ada@a.com" in [m[0] for m in co.mails]
    assert co.decide("boss").status_code == 409
    assert co.audit() == ["approval.asked", "approval.passed_on", "approval.expired"]
    co.post.assert_not_called()


async def test_the_waiting_time_can_be_set(co) -> None:
    co.edit(OrgConfigModel, "a", approval_timeout_hours=5)
    await co.send(LEAVE)
    left = co.approval().expires_at.replace(tzinfo=UTC) - datetime.now(UTC)
    assert timedelta(hours=4, minutes=55) < left <= timedelta(hours=5)


async def test_a_mail_problem_does_not_undo_anything(co) -> None:
    with patch("api.approvals.send_notice", side_effect=RuntimeError("smtp down")):
        assert (await co.send(LEAVE))["status"] == "awaiting_approval"
        assert co.decide("boss", approve=False, comment="No").status_code == 200
