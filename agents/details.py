"""What a request still needs from the employee, and how their answer completes it.

"I need leave" can't be carried out, but a person isn't needed either: NeuraDesk asks for
the dates and goes on. The answer only fills the gap. It can't turn the request into
another one, and the whole text goes through the same safety checks as before.
"""

from __future__ import annotations

import re

from agents.intake_node import extract_entities, names_a_thing
from agents.state import TicketState

# After this many questions a person takes over.
MAX_QUESTIONS = 2

_QUESTION: dict[str, str] = {
    "leave_approval": "Which dates do you need? For example “22 to 24 December”, or “tomorrow”.",
    "access_request": "Which system or folder do you need access to?",
    "software_install": "Which software do you need?",
}

# Asks about the rules instead of asking for leave.
_ABOUT_RULES = re.compile(
    r"\?|\b(?:how|what|when|where|which|why|policy|policies|rules?|entitle\w*|allowance|balance|remaining|"
    r"carry\s?-?over|eligible|allowed|is\s+there|are\s+there)\b", re.IGNORECASE)
_WANTS_LEAVE = re.compile(
    r"\b(?:i\s+(?:need|want|would\s+like)|i['’]d\s+like|(?:can|could|may)\s+i\s+(?:please\s+)?(?:take|have|get|book)|"
    r"book|apply\s+for|request)\b", re.IGNORECASE)
# "Please install some software on my laptop": nothing in it names the software.
_NAMES_NO_SOFTWARE = re.compile(
    r"^\W*(?:(?:hi|hello|hey|please|can|could|you|i|we|need|want|would|like|to|get|have|a|an|the|some|any|new|more|my|on|"
    r"laptop|computer|pc|install|installed|installation|installing|software|programs?|apps?|applications?|tools?|"
    r"for|me|it|help|with|request|and|thanks|thank|work|something)\b\W*)+$", re.IGNORECASE)
_CHANGED_MIND = re.compile(
    r"\b(?:never\s*mind|cancel|forget\s+it|no\s+longer|don['’]?t\s+(?:know|need|want)|not\s+sure|no\s+idea)\b", re.IGNORECASE)
_LEAD_IN = re.compile(
    r"^(?:(?:it['’]?s|it\s+is|i\s+(?:need|want|mean)|i['’]d\s+like|to|for|please|access|the|sorry|hi|hello)\b[\s,:]*)+", re.IGNORECASE)
_THANKS = re.compile(r"[\s,.!]*(?:\b(?:please|thanks|thank\s+you|cheers)\b[\s,.!]*)*$", re.IGNORECASE)


def text_of(state: TicketState) -> str:
    """The employee's request, with what was read from a screenshot and what they added."""
    return state.get("extracted_text") or state.get("raw_text") or ""


def missing(state: TicketState) -> str | None:
    """The question whose answer the request still needs, or None."""
    intent = state.get("intent") or state.get("category") or ""
    entities = state.get("entities") or {}
    lacking = {
        "leave_approval": not entities.get("start_date"),
        "access_request": not (entities.get("resource") or entities.get("software")),
        "software_install": bool(_NAMES_NO_SOFTWARE.match(text_of(state))),
    }
    return _QUESTION[intent] if lacking.get(intent) else None


def asks_about_rules(state: TicketState) -> bool:
    """A question ("How much leave do I get?") to answer from the documents.

    Not once we asked for details: then it is a request, whatever words the answer uses.
    """
    return not state.get("details_asked") and bool(_ABOUT_RULES.search(text_of(state)))


def wants_it_done(state: TicketState) -> bool:
    """A question that is also a request: "Can I take a few days off?"."""
    return state.get("intent") != "leave_approval" or bool(_WANTS_LEAVE.search(text_of(state)))


def _named_thing(answer: str) -> str | None:
    """The system in an answer such as "It's the finance drive, thanks"."""
    if "?" in answer or _CHANGED_MIND.search(answer):
        return None
    name = _THANKS.sub("", _LEAD_IN.sub("", answer.strip().splitlines()[0] if answer.strip() else ""))
    return name if 2 <= len(name) <= 80 and names_a_thing(name) else None


def complete(category: str, request: str, answer: str) -> tuple[str, dict[str, str]]:
    """Put the employee's answer into their request: (whole text, entities)."""
    entities, added = extract_entities(request), extract_entities(answer)
    if category == "leave_approval" and added.get("start_date"):
        # All of the dates or none: an old end date must not stay with a new start.
        for key in ("date", "start_date", "end_date", "separate_dates"):
            entities.pop(key, None)
            if key in added:
                entities[key] = added[key]
    if added["leave_type"] != "annual":
        entities["leave_type"] = added["leave_type"]
    if category == "access_request" and (thing := added.get("resource") or _named_thing(answer)):
        entities["resource"] = thing
    for key in ("username", "software"):  # someone else's address must be noticed
        if key in added:
            entities[key] = added[key]
    return f"{request}\n{answer}", entities
