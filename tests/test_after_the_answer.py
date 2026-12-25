"""What happens after the first answer: replies, reopening, assignment, response targets, feedback."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

from api import targets
from api.models import OrgConfigModel, TicketModel
from core.config import get_settings
from core.secretbox import encrypt


def _hours_ago(hours: float) -> datetime:
    return datetime.now(UTC) - timedelta(hours=hours)


@pytest.fixture
def ticket(co):
    """Add a ticket of Ada's, in any state."""
    def add(ticket_id: str = "t1", *, who: str = "ada", org: str = "a", **values) -> str:
        with co.S() as db:
            db.add(TicketModel(id=ticket_id, user_id=who, org_id=org, raw_text="The wifi is down",
                               channel="text", **{"status": "escalated", "priority": "HIGH", **values}))
            db.commit()
        return ticket_id
    return add


@pytest.fixture
def mails():
    """Messages to the team and to admins."""
    sent: list[tuple] = []
    with patch("api.conversation.send_notice", side_effect=lambda *a: sent.append(a)), \
         patch("api.admin.send_notice", side_effect=lambda *a: sent.append(a)), \
         patch("api.targets.send_notice", side_effect=lambda *a: sent.append(a)):
        yield sent


# ── Replies ───────────────────────────────────────────────────────────────────

def test_an_employee_can_reply_and_the_admin_reads_it(co, ticket, mails) -> None:
    ticket()
    assert co.call("ada", "POST", "/tickets/t1/comments", content="It works on my phone").status_code == 201
    seen = co.call("boss", "GET", "/admin/tickets/t1/comments").json()["comments"]
    assert [(c["content"], c["is_admin_note"]) for c in seen] == [("It works on my phone", False)]
    assert mails[0][0] in ("boss@a.com", "vera@a.com")
    assert "phone" not in str(mails)  # the message stays in the app


def test_nobody_else_can_read_or_write_there(co, ticket, mails) -> None:
    ticket()
    for who in ("nils", "boss", "eve"):
        assert co.call(who, "GET", "/tickets/t1/comments").status_code == 404
        assert co.call(who, "POST", "/tickets/t1/comments", content="hi").status_code == 404
        assert co.call(who, "POST", "/tickets/t1/reopen", content="hi").status_code == 404
        assert co.call(who, "PUT", "/tickets/t1/feedback", helpful=True).status_code == 404
    assert not mails


@pytest.mark.parametrize("status", ["resolved", "cancelled", "failed", "rejected"])
def test_a_reply_on_a_closed_ticket_is_refused_instead_of_lost(co, ticket, status: str) -> None:
    ticket(status=status)
    assert co.call("ada", "POST", "/tickets/t1/comments", content="hello?").json()["detail"]["code"] == "TICKET_CLOSED"


def test_an_empty_reply_is_refused(co, ticket) -> None:
    ticket()
    assert co.call("ada", "POST", "/tickets/t1/comments", content="   ").status_code == 422


# ── Reopening ─────────────────────────────────────────────────────────────────

def test_a_reopened_ticket_goes_to_a_person(co, ticket, mails) -> None:
    ticket(status="resolved", resolution="Restart the router", first_response_at=_hours_ago(5), resolved_by="boss")
    r = co.call("ada", "POST", "/tickets/t1/reopen", content="Still down").json()
    assert r["status"] == "escalated" and r["helpful"] is False and r["resolution"] is None
    row = co.get(TicketModel, "t1")
    assert row.due_at and row.first_response_at is None and row.resolved_by is None
    assert co.audit() == ["ticket.reopened"] and len(mails) == 1
    assert co.call("ada", "GET", "/tickets/t1/comments").json()["comments"][0]["content"] == "Still down"
    assert co.call("ada", "POST", "/tickets/t1/reopen", content="again").status_code == 409


@pytest.mark.parametrize(("status", "days", "allowed"), [
    ("resolved", 29, True), ("resolved", 31, False), ("failed", 1, True),
    ("cancelled", 1, False), ("rejected", 1, False), ("awaiting_approval", 1, False),
])
def test_what_can_be_reopened(co, ticket, status: str, days: int, allowed: bool) -> None:
    ticket(status=status, updated_at=_hours_ago(24 * days))
    assert co.call("ada", "GET", "/tickets/t1").json()["can_reopen"] is allowed
    assert (co.call("ada", "POST", "/tickets/t1/reopen", content="x").status_code == 200) is allowed


# ── Assignment ────────────────────────────────────────────────────────────────

def test_a_ticket_can_be_given_to_an_admin_and_back(co, ticket, mails) -> None:
    ticket()
    ticket("t2")
    r = co.call("boss", "PUT", "/admin/tickets/t1/assignee", user_id="vera")
    assert r.json()["assigned_to"] == "vera" and r.json()["assigned_to_name"] == "Vera"
    assert [m[0] for m in mails] == ["vera@a.com"]
    co.call("boss", "PUT", "/admin/tickets/t1/assignee", user_id="vera")  # no change: no second mail
    assert len(mails) == 1 and co.audit() == ["ticket.assigned"]

    def ids(who: str, which: str) -> list[str]:
        return [t["ticket_id"] for t in co.call(who, "GET", f"/admin/tickets?assigned={which}").json()["tickets"]]

    assert ids("vera", "me") == ["t1"] and ids("boss", "me") == [] and ids("boss", "nobody") == ["t2"]
    co.call("ada", "POST", "/tickets/t1/comments", content="hello")
    assert mails[-1][0] == "vera@a.com"  # replies go to whoever looks after it
    assert co.call("boss", "PUT", "/admin/tickets/t1/assignee", user_id=None).json()["assigned_to"] is None


@pytest.mark.parametrize("person", ["ada", "eve", "nobody-at-all"])
def test_only_admins_of_the_organisation_can_be_assigned(co, ticket, person: str) -> None:
    ticket()
    assert co.call("boss", "PUT", "/admin/tickets/t1/assignee", user_id=person).status_code == 422


def test_only_admins_of_the_organisation_assign(co, ticket) -> None:
    ticket()
    assert co.call("ada", "PUT", "/admin/tickets/t1/assignee", user_id="boss").status_code == 403
    assert co.call("eve", "PUT", "/admin/tickets/t1/assignee", user_id="eve").status_code == 404


# ── Response targets ──────────────────────────────────────────────────────────

@pytest.mark.parametrize(("own", "hours"), [(None, 4), ('{"HIGH": 2}', 2), ('{"LOW": 9}', 4)])
def test_the_target_follows_the_priority(co, ticket, own: str | None, hours: int) -> None:
    co.edit(OrgConfigModel, "a", response_hours=own)
    ticket(status="resolved")
    co.call("ada", "POST", "/tickets/t1/reopen", content="x")
    left = co.get(TicketModel, "t1").due_at.replace(tzinfo=UTC) - datetime.now(UTC)
    assert timedelta(hours=hours, minutes=-1) < left <= timedelta(hours=hours)


async def test_a_ticket_the_ai_hands_over_gets_a_target(co) -> None:
    with patch("agents.escalation_node.send_escalation_alert"):
        assert (await co.send("I need access to Jira Production"))["status"] == "escalated"
    assert co.get(TicketModel, "t1").due_at is not None


def test_an_overdue_ticket_is_reported_once(co, ticket, mails) -> None:
    co.edit(OrgConfigModel, "a", support_email="help@a.com",
            slack_webhook_url=encrypt("https://hooks.slack.com/services/T/B/x"))
    closed = _hours_ago(3)
    ticket("late", due_at=_hours_ago(1), assigned_to="vera", updated_at=closed)
    ticket("soon", due_at=_hours_ago(-1))
    ticket("answered", due_at=_hours_ago(1), first_response_at=_hours_ago(2))
    ticket("done", due_at=_hours_ago(1), status="resolved")
    ticket("from-before-the-upgrade")
    with patch("api.targets.send_slack_message") as slack, co.S() as db:
        assert targets.alert_overdue(db) == 1
        assert targets.alert_overdue(db) == 0
    assert sorted(m[0] for m in mails) == ["help@a.com", "vera@a.com"]
    slack.assert_called_once()
    assert slack.call_args[0][0].startswith("https://hooks") and co.audit() == ["ticket.overdue"]

    listed = co.call("boss", "GET", "/admin/tickets?overdue=true").json()["tickets"]
    assert [(t["ticket_id"], t["overdue"]) for t in listed] == [("late", True)]
    assert co.call("boss", "GET", "/admin/stats").json()["overdue"] == 1
    assert co.call("eve", "GET", "/admin/stats").json()["overdue"] == 0


def test_one_failing_mail_does_not_stop_the_other_alerts(co, ticket) -> None:
    ticket("t1", due_at=_hours_ago(1))
    ticket("t2", due_at=_hours_ago(1))
    with patch("api.targets.send_notice", side_effect=RuntimeError("smtp down")) as send, co.S() as db:
        assert targets.alert_overdue(db) == 2
    assert send.call_count == 2


@pytest.mark.parametrize("answer", ["comment", "resolve", "reply"])
def test_an_answer_from_an_admin_meets_the_target(co, ticket, answer: str) -> None:
    ticket(due_at=_hours_ago(1))
    with patch("api.admin.send_admin_reply"):
        if answer == "comment":
            r = co.call("boss", "POST", "/admin/tickets/t1/comments", content="Looking at it")
        elif answer == "resolve":
            r = co.call("boss", "PATCH", "/admin/tickets/t1", status="resolved", admin_note="Fixed")
        else:
            r = co.call("boss", "PATCH", "/admin/tickets/t1", status="escalated", admin_note="Looking at it")
    assert r.status_code < 300, r.text
    assert co.get(TicketModel, "t1").first_response_at is not None
    assert co.call("boss", "GET", "/admin/stats").json()["overdue"] == 0


def test_opening_a_closed_ticket_again_starts_the_clock(co, ticket) -> None:
    ticket(status="resolved")
    assert co.call("boss", "PATCH", "/admin/tickets/t1", status="escalated").status_code == 200
    row = co.get(TicketModel, "t1")
    assert row.due_at is not None and row.first_response_at is None


# ── Did this solve it? ────────────────────────────────────────────────────────

def test_feedback_is_stored_and_shown_to_admins(co, ticket) -> None:
    closed = _hours_ago(48)
    ticket("t1", status="resolved", category="password_reset", updated_at=closed)
    ticket("t2", status="resolved", category="password_reset")
    ticket("t3", status="resolved", category="software_install", who="eve", org="b")
    assert co.call("ada", "GET", "/tickets/t1").json()["helpful"] is None
    assert co.call("ada", "PUT", "/tickets/t1/feedback", helpful=True).json()["helpful"] is True
    assert co.call("ada", "PUT", "/tickets/t1/feedback", helpful=False).json()["helpful"] is False
    co.call("ada", "PUT", "/tickets/t2/feedback", helpful=True)
    co.call("eve", "PUT", "/tickets/t3/feedback", helpful=False)
    stats = co.call("boss", "GET", "/admin/stats").json()["feedback"]
    assert stats == {"yes": 1, "no": 1, "by_category": [{"category": "password_reset", "yes": 1, "no": 1}]}
    # A late answer doesn't make the ticket look freshly closed.
    assert abs(co.get(TicketModel, "t1").updated_at.replace(tzinfo=UTC) - closed) < timedelta(seconds=1)


@pytest.mark.parametrize("status", ["escalated", "pending", "awaiting_approval", "cancelled", "rejected", "failed"])
def test_only_an_answer_can_be_rated(co, ticket, status: str) -> None:
    ticket(status=status)
    assert co.call("ada", "PUT", "/tickets/t1/feedback", helpful=True).status_code == 409


def test_a_new_answer_is_rated_anew(co, ticket, mails) -> None:
    ticket(status="resolved", resolution="Restart it")
    co.call("ada", "POST", "/tickets/t1/reopen", content="No")
    with patch("api.admin.send_admin_reply"):
        co.call("boss", "PATCH", "/admin/tickets/t1", status="resolved", admin_note="Replaced the router")
    assert co.call("ada", "GET", "/tickets/t1").json()["helpful"] is None


def test_the_reopen_period_is_a_setting(co, ticket, monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "reopen_days", 0)
    ticket(status="resolved")
    assert co.call("ada", "GET", "/tickets/t1").json()["can_reopen"] is False
