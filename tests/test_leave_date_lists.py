"""Leave requests that name several dates: none may be silently dropped."""

from __future__ import annotations

from datetime import date
from unittest.mock import AsyncMock, patch

import pytest

from agents.action_node import action_node
from agents.intake_node import _find_leave_periods, parse_leave_dates

TODAY = date(2026, 12, 2)  # a Wednesday


@pytest.mark.parametrize(("text", "start", "end"), [
    ("I'd like to take annual leave on 29 December and 30 December", "2026-12-29", "2026-12-30"),
    ("leave on 29 and 30 December please", "2026-12-29", "2026-12-30"),
    ("leave on 29 & 30 Dec 2026", "2026-12-29", "2026-12-30"),
    ("off on the 29th and 30th of December", "2026-12-29", "2026-12-30"),
    ("off on 29 December and the 30th", "2026-12-29", "2026-12-30"),
    ("off on December 29 and 30", "2026-12-29", "2026-12-30"),
    ("off on December 29 and December 30, 2026", "2026-12-29", "2026-12-30"),
    ("off on December 29, 30 and 31, 2026 for a trip", "2026-12-29", "2026-12-31"),
    ("29, 30 and 31 December", "2026-12-29", "2026-12-31"),
    ("29 December, 30 December and 31 December", "2026-12-29", "2026-12-31"),
    ("2026-12-29 and 2026-12-30", "2026-12-29", "2026-12-30"),
    ("Tuesday 29 December and Wednesday 30 December", "2026-12-29", "2026-12-30"),
    ("31 December and 1 January", "2026-12-31", "2027-01-01"),
    ("December 31 and 1 January", "2026-12-31", "2027-01-01"),
    ("22 to 24 December and 25 December", "2026-12-22", "2026-12-25"),
    ("21 December and 22-24 December", "2026-12-21", "2026-12-24"),
    ("Friday 11 December and Monday 14 December", "2026-12-11", "2026-12-14"),  # only a weekend between
    ("Monday and Tuesday off", "2026-12-07", "2026-12-08"),
    ("next Monday and next Tuesday off", "2026-12-07", "2026-12-08"),
    ("today and tomorrow off", "2026-12-02", "2026-12-03"),
    ("tomorrow and the day after off", "2026-12-03", "2026-12-04"),
    # A range written with "between" or a bare last day
    ("leave between 22 December and 24 December", "2026-12-22", "2026-12-24"),
    ("leave between 22 and 24 December", "2026-12-22", "2026-12-24"),
    ("leave between December 22 and 24", "2026-12-22", "2026-12-24"),
    ("leave from 22 December to the 24th", "2026-12-22", "2026-12-24"),
    # Later numbers and dates that aren't leave days
    ("leave on 22 December and 2 colleagues cover for me", "2026-12-22", "2026-12-22"),
    ("leave on December 22 and 2 colleagues cover for me", "2026-12-22", "2026-12-22"),
    ("leave on 22 December. My manager agreed on 1 December", "2026-12-22", "2026-12-22"),
    ("leave on 22 December and I am back after", "2026-12-22", "2026-12-22"),
])
def test_dates_in_a_row_become_one_period(text: str, start: str, end: str) -> None:
    assert parse_leave_dates(text, today=TODAY) == (start, end)


@pytest.mark.parametrize(("text", "periods"), [
    ("22 December and 29 December", [("2026-12-22", "2026-12-22"), ("2026-12-29", "2026-12-29")]),
    ("22 and 29 December", [("2026-12-22", "2026-12-22"), ("2026-12-29", "2026-12-29")]),
    ("December 22 and 29", [("2026-12-22", "2026-12-22"), ("2026-12-29", "2026-12-29")]),
    ("Monday and Friday off", [("2026-12-07", "2026-12-07"), ("2026-12-11", "2026-12-11")]),
    ("21-22 December and 29-30 December", [("2026-12-21", "2026-12-22"), ("2026-12-29", "2026-12-30")]),
    ("29 December and 4-6 January", [("2026-12-29", "2026-12-29"), ("2027-01-04", "2027-01-06")]),
])
def test_dates_with_a_working_day_between_stay_separate(text: str, periods: list[tuple[str, str]]) -> None:
    found = _find_leave_periods(text, TODAY)
    assert found and [(a.isoformat(), b.isoformat()) for a, b in found[1]] == periods
    assert parse_leave_dates(text, today=TODAY) is None


async def _act(text: str):
    from agents.intake_node import _extract_entities

    state = {"ticket_id": "t", "user_id": "ada@corp.com", "intent": "leave_approval", "category": "leave_approval",
             "confidence": 0.95, "raw_text": text, "entities": _extract_entities(text), "approval": {"granted_by": "Kim"}}
    with patch("agents.action_node._post_enterprise", new_callable=AsyncMock, return_value={"success": True}) as post:
        return await action_node(state), post  # type: ignore[arg-type]


async def test_both_days_are_recorded_and_shown() -> None:
    out, post = await _act("Annual leave on 29 December 2026 and 30 December 2026")
    body = post.call_args[0][1]
    assert (body["start_date"], body["end_date"], body["days"]) == ("2026-12-29", "2026-12-30", 2)
    assert "from 29 Dec 2026 to 30 Dec 2026 (2 working days)" in out["resolution"]


async def test_separate_days_go_to_a_person_with_every_date_named() -> None:
    out, post = await _act("Annual leave on 22 December 2026 and 29 December 2026")
    post.assert_not_called()
    assert out["status"] == "escalated" and "22 Dec 2026, 29 Dec 2026" in out["escalation_reason"]
