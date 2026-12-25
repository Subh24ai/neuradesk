"""Which support team a ticket belongs to: IT or HR.

Leave always goes to HR. A general question goes there when its words are about pay, leave,
health, contracts or a conflict at work. Doubtful words count as HR: a needless look by HR
does less harm than private matters read by IT. Support staff can move a ticket.
"""

from __future__ import annotations

import re

IT, HR = "it", "hr"
DESKS: tuple[str, ...] = (IT, HR)
# Statuses in which nobody works on a ticket any more.
CLOSED: tuple[str, ...] = ("resolved", "cancelled", "failed", "rejected")
HR_CATEGORIES: frozenset[str] = frozenset({"leave_approval"})

_HR_WORDS: re.Pattern[str] = re.compile(
    r"\b(?:hr|human\s+resources|pay\s?(?:roll|slips?|check|rise|day)|pay|paid|salary|salaries|wages?|bonus(?:es)?|"
    r"overtime|expenses?|reimburse\w*|pension|benefits?|insurance|compensation|"
    r"leave|holidays?|vacation|(?:day|days|time)\s+off|sick\w*|ill|illness|unwell|medical|doctor|hospital|disab\w+|"
    r"pregnan\w+|maternity|paternity|parental|bereavement|funeral|mental\s+health|stress\w*|burn(?:ed|t)?\s?-?out|"
    r"harass\w*|bull(?:y|ied|ying)|discriminat\w*|grievance|complain\w*|misconduct|disciplinary|"
    r"resign\w*|notice\s+period|terminat\w+|redundan\w+|employment|contract|probation|appraisal|"
    r"performance\s+review|promotion|maternal|visa|onboarding|work(?:ing)?\s+from\s+home|remote\s+work)\b",
    re.IGNORECASE,
)

# IT tickets go to a level by priority; HR has one team.
_IT_GROUP: dict[str, str] = {
    "CRITICAL": "sre-oncall", "HIGH": "tier-2-support", "MEDIUM": "tier-1-support", "LOW": "tier-1-support",
}
HR_GROUP = "hr-support"


def desk_of(category: str | None, text: str | None) -> str:
    """The team for a ticket. Before it was sorted (no category) its words decide."""
    if category in HR_CATEGORIES:
        return HR
    if category in (None, "", "unknown") and _HR_WORDS.search(text or ""):
        return HR
    return IT


def group_for(desk: str | None, priority: str | None) -> str:
    """The support group a ticket is handed to."""
    return HR_GROUP if desk == HR else _IT_GROUP.get(priority or "MEDIUM", "tier-1-support")
