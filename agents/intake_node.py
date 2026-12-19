"""Intake node — DSPy triage + Groq vision for multimodal IT/HR tickets."""

from __future__ import annotations

import os
import re
import uuid
from datetime import UTC, date, datetime, timedelta

import structlog

from agents.state import TicketState
from core.config import get_settings
from core.security import apply_injection_guard, input_guard
from dspy_modules.triage import classify
from tracing.langsmith import traceable

_cfg = get_settings()

log = structlog.get_logger(__name__)

_GROQ_VISION_MODEL: str = _cfg.groq_vision_model

_CRITICAL_KEYWORDS: frozenset[str] = frozenset({
    "outage", "down", "critical", "crashed", "breach", "attack", "emergency",
})
# Whole words only: "download" or "breakdown" must not read as "down".
_CRITICAL_PATTERN: re.Pattern[str] = re.compile(
    r"\b(?:" + "|".join(sorted(_CRITICAL_KEYWORDS)) + r")\b", re.IGNORECASE
)

_PRIORITY_MAP: dict[str, str] = {
    "incident_report": "HIGH",
    "access_request": "MEDIUM",
    "software_install": "MEDIUM",
    "password_reset": "MEDIUM",
    "leave_approval": "LOW",
    "access_revoke": "HIGH",
    "account_lock": "HIGH",
    "account_delete": "HIGH",
    "unknown": "MEDIUM",
}

_KNOWN_SOFTWARE: frozenset[str] = frozenset({
    "adobe", "confluence", "docker", "excel", "github", "gitlab",
    "intellij", "jira", "notion", "outlook", "postman", "python",
    "salesforce", "slack", "tableau", "teams", "vs code", "vscode",
    "word", "zoom",
})


# ── Vision extraction ─────────────────────────────────────────────────────────


def _extract_text_from_image(image_b64: str, api_key: str, typed_text: str = "") -> str:
    """Call the Groq vision model to extract an issue description from a screenshot.

    The model is told to copy product names, error codes and messages exactly
    (an early test turned "GlobalConnect" into "GlobalProtect") and is given what
    the employee typed, which usually names the product correctly.

    Args:
        image_b64: Base-64 encoded image bytes (PNG or JPEG).
        api_key: Groq API key.
        typed_text: What the employee typed alongside the screenshot.

    Returns:
        Extracted issue description string, or empty string on any error.
    """
    try:
        from groq import Groq  # type: ignore[import-untyped]

        client = Groq(api_key=api_key)
        response = client.chat.completions.create(
            model=_GROQ_VISION_MODEL,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/png;base64,{image_b64}"},
                        },
                        {
                            "type": "text",
                            "text": (
                                "You are an IT/HR helpdesk assistant. "
                                "Describe the specific IT or HR issue visible in this screenshot "
                                "in 1–2 sentences. Copy product names, error codes and error "
                                "messages exactly as they are written in the image; never guess "
                                "or substitute a similar name. If text is unreadable, say so."
                                + (f'\nThe employee wrote: "{typed_text[:500]}"' if typed_text.strip() else "")
                            ),
                        },
                    ],
                }
            ],
            # Headroom for reasoning models, which think before answering.
            max_tokens=600,
            temperature=0,
        )
        return _clean_vision_text(response.choices[0].message.content or "")
    except Exception as exc:
        log.exception("intake_node.vision_error", error=str(exc))
        return ""


def _clean_vision_text(text: str) -> str:
    """Drop a reasoning model's <think>…</think> block and surrounding whitespace."""
    return re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()


# ── Entity extraction ─────────────────────────────────────────────────────────


def _extract_entities(text: str) -> dict[str, str]:
    """Extract structured entities from ticket text using regex patterns.

    Extracts username (email address), date (first date or range), and
    software name (first recognised tool from _KNOWN_SOFTWARE).

    Args:
        text: Raw ticket or vision-extracted text.

    Returns:
        Dict of entity name → extracted value.  Keys present only when found.
    """
    entities: dict[str, str] = {}
    today = datetime.now(UTC).date()

    email = re.search(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", text)
    if email:
        entities["username"] = email.group()

    span = _find_date_span(text, today)
    if span:
        raw, start, end = span
        entities["date"] = raw
        entities["start_date"] = start.isoformat()
        entities["end_date"] = end.isoformat()
    entities["leave_type"] = _leave_type(text)
    res = _RESOURCE_RE.search(text)
    if res:
        entities["resource"] = res.group("r").strip(" ,")

    text_lower = text.lower()
    for sw in sorted(_KNOWN_SOFTWARE):  # sorted for deterministic first-match
        # Word-boundary match so "word" does not match inside "password" and
        # "teams" does not match inside "teamsters".
        if re.search(rf"\b{re.escape(sw)}\b", text_lower):
            entities["software"] = sw
            break

    return entities


# ── Several requests in one ticket ───────────────────────────────────────────

# Connectives that join two requests. Ordered longest first so "and also" isn't
# read as "and". A bare sentence break only splits when a connective follows
# ("Install Zoom. Also, …"), so "VPN is down. Nobody can connect." stays one.
_SPLIT_RE: re.Pattern[str] = re.compile(
    r"\s*[;\n]+\s*"
    r"|[.!?]\s+(?:and\s+)?(?:also|plus|additionally)\b,?\s*"
    r"|,?\s+and\s+also\s+"
    r"|,?\s+(?:also|plus|additionally)\s+(?:can\s+you\s+|could\s+you\s+|please\s+)?"
    r"|,?\s+and\s+(?:then\s+)?(?:can\s+you\s+|could\s+you\s+|please\s+)?",
    re.IGNORECASE,
)
_QUESTION_START: re.Pattern[str] = re.compile(
    r"^(?:what|how|when|where|who|why|which|can|could|is|are|do|does|am|may|should)\b", re.IGNORECASE
)
_MAX_PARTS = 3


def _split_requests(text: str) -> tuple[str, str, float, list[str]] | None:
    """Detect several separate requests in one ticket.

    Splits on connectives, classifies each part and treats the ticket as several
    requests only when at least two parts are real requests of DIFFERENT kinds
    (or a request plus a question). "Access to Jira and Confluence", "install
    Slack and Zoom" or "VPN is slow and keeps dropping" stay one request.

    Returns:
        (first part, its category, its confidence, other parts) or None.
    """
    if not _SPLIT_RE.search(text):
        return None
    parts = [p.strip(" .,;!") for p in _SPLIT_RE.split(text)]
    parts = [p for p in parts if len(p.split()) >= 2 and len(p) >= 8]
    if len(parts) < 2 or len(parts) > _MAX_PARTS:
        return None
    classified: list[tuple[str, str, float]] = []
    for part in parts:
        cat, conf = classify(part)
        actionable = cat != "unknown" and conf >= _cfg.escalation_confidence_threshold
        question = cat == "unknown" and (part.endswith("?") or bool(_QUESTION_START.match(part)))
        if actionable or question:
            classified.append((part, cat, conf))
    kinds = {cat for _, cat, _ in classified}
    if len(classified) < 2 or len(kinds) < 2:
        return None
    first_text, first_cat, first_conf = classified[0]
    log.info("intake_node.multi_request", parts=len(classified), kinds=sorted(kinds))
    return first_text, first_cat, first_conf, [p for p, _, _ in classified[1:]]


# ── Leave type and requested resource ────────────────────────────────────────

_LEAVE_TYPES: list[tuple[str, re.Pattern[str]]] = [
    ("sick", re.compile(r"\b(?:sick|ill|unwell|doctor|flu|fever|migraine|medical|hospital)\b", re.I)),
    ("parental", re.compile(r"\b(?:parental|maternity|paternity|baby|adoption)\b", re.I)),
    ("bereavement", re.compile(r"\b(?:bereavement|funeral|passed\s+away|death\s+in)\b", re.I)),
]


def _leave_type(text: str) -> str:
    """Return sick / parental / bereavement / annual for a leave request."""
    for kind, pattern in _LEAVE_TYPES:
        if pattern.search(text):
            return kind
    return "annual"


# "access to the Finance shared drive for the Q3 audit" → "Finance shared drive"
_RESOURCE_RE: re.Pattern[str] = re.compile(
    r"\baccess\s+(?:to|for|on)\s+(?:the\s+|our\s+|my\s+|a\s+)?"
    r"(?P<r>[A-Za-z0-9][\w&.,'\- ]{0,80}?)"
    r"(?=,?\s+(?:for|so|because|as|since|by|to|in\s+order|please|asap|today|tomorrow)\b|[.;!?]|$)",
    re.IGNORECASE,
)


# ── Date extraction ───────────────────────────────────────────────────────────

_MONTHS: dict[str, int] = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_MONTH_RE = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_DAY_RE = r"(?:3[01]|[12]\d|0?[1-9])(?:st|nd|rd|th)?"
_RANGE_SEP = r"\s*(?:-|–|—|to|until|till|through|thru)\s*"

# An optional year straight after a date: " 2026", ", 2026".
_YEAR_RE = r"(?:,?\s+(?P<{name}>20\d{{2}})\b)?"
# An optional weekday straight before a date: "Tuesday 22 December", "Tue, 22 Dec".
_WEEKDAY_PREFIX = (
    r"(?:(?:mon|tues?|wed(?:nes)?|thu(?:rs?)?|fri|sat(?:ur)?|sun)(?:day)?\b,?\s+)?"
)

# One date: "22 December", "the 3rd of Jan", "December 22, 2026", "2026-12-22".
_ONE_DATE = (
    rf"(?:the\s+)?(?P<d1>{_DAY_RE})\s+(?:of\s+)?(?P<m1>{_MONTH_RE})\b{_YEAR_RE.format(name='y1')}"
    rf"|(?P<m2>{_MONTH_RE})\s+(?P<d2>{_DAY_RE})\b{_YEAR_RE.format(name='y2')}"
    r"|(?P<iso>\d{4}-\d{2}-\d{2})"
)
_DATE_PATTERNS: list[re.Pattern[str]] = [
    # "10-14 June" — shared month after the range
    re.compile(rf"\b(?P<a>{_DAY_RE}){_RANGE_SEP}(?P<b>{_DAY_RE})\s+(?:of\s+)?(?P<m>{_MONTH_RE})\b"
               + _YEAR_RE.format(name="y"), re.I),
    # "June 10-14" — shared month before the range (not "June 10 to July 2")
    re.compile(rf"\b(?P<m>{_MONTH_RE})\s+(?P<a>{_DAY_RE}){_RANGE_SEP}(?P<b>{_DAY_RE})\b(?!\s*(?:of\s+)?{_MONTH_RE})"
               + _YEAR_RE.format(name="y"), re.I),
]
_ONE_DATE_RE: re.Pattern[str] = re.compile(rf"\b{_WEEKDAY_PREFIX}(?:{_ONE_DATE})", re.I)
_WEEKDAYS: dict[str, int] = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
}
# "today", "tomorrow", "the day after tomorrow", "Monday", "this Friday", "next Friday".
_RELATIVE_RE: re.Pattern[str] = re.compile(
    r"\b(?:(?P<rel>(?:the\s+)?day\s+after\s+tomorrow|today|tonight|tomorrow)"
    r"|(?:(?P<mod>this|next|coming)\s+)?(?P<wd>monday|tuesday|wednesday|thursday|friday|saturday|sunday))\b",
    re.I,
)
_SEP_RE: re.Pattern[str] = re.compile(_RANGE_SEP, re.I)


def _day(token: str) -> int:
    """Return the day number from '22', '3rd', '01'."""
    return int(re.match(r"\d+", token).group())  # type: ignore[union-attr]


def _resolve(month: int, day: int, today: date) -> date | None:
    """Build the next occurrence of month/day on or after today (None if invalid)."""
    for year in (today.year, today.year + 1):
        try:
            candidate = date(year, month, day)
        except ValueError:
            return None
        if candidate >= today:
            return candidate
    return None


def _safe_date(year: int, month: int, day: int) -> date | None:
    """date(year, month, day), or None when no such day exists (30 February)."""
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _year_of(m: re.Match[str]) -> int | None:
    """The year written in a _ONE_DATE_RE match, or None when it was left out."""
    if m.group("iso"):
        return int(m.group("iso")[:4])
    year = m.group("y1") or m.group("y2")
    return int(year) if year else None


def _match_to_date(m: re.Match[str], today: date) -> date | None:
    """Convert a _ONE_DATE_RE match to a date (a written year is used as is)."""
    if m.group("iso"):
        try:
            return date.fromisoformat(m.group("iso"))
        except ValueError:
            return None
    day, month = (m.group("d1"), m.group("m1")) if m.group("d1") else (m.group("d2"), m.group("m2"))
    month_no, day_no, year = _MONTHS[month[:3].lower()], _day(day), _year_of(m)
    return _safe_date(year, month_no, day_no) if year else _resolve(month_no, day_no, today)


def _relative_to_date(m: re.Match[str], today: date) -> date:
    """Resolve a _RELATIVE_RE match against ``today``.

    "Monday" / "this Monday" / "coming Monday" → the next such day (a plain
    weekday never means today); "next Monday" → that day in NEXT week's
    Monday–Sunday. The reply shows the resolved dates so a misread is visible.
    """
    rel = (m.group("rel") or "").lower()
    if rel:
        if "after" in rel:
            return today + timedelta(days=2)
        return today + timedelta(days=1 if rel == "tomorrow" else 0)
    wd = _WEEKDAYS[m.group("wd").lower()]
    mod = (m.group("mod") or "").lower()
    if mod == "next":
        next_monday = today + timedelta(days=7 - today.weekday())
        return next_monday + timedelta(days=wd)
    ahead = (wd - today.weekday()) % 7
    if ahead == 0 and mod != "this":
        ahead = 7
    return today + timedelta(days=ahead)


def _date_at(text: str, pos: int, ref: date) -> tuple[re.Match[str], date] | None:
    """Match an absolute or relative date starting exactly at ``pos``."""
    m = _ONE_DATE_RE.match(text, pos)
    if m:
        d = _match_to_date(m, ref)
        return (m, d) if d else None
    r = _RELATIVE_RE.match(text, pos)
    return (r, _relative_to_date(r, ref)) if r else None


def _first_date(text: str, today: date) -> tuple[re.Match[str], date] | None:
    """The earliest absolute or relative date mention in text."""
    found = []
    m = _ONE_DATE_RE.search(text)
    if m:
        d = _match_to_date(m, today)
        if d:
            found.append((m, d))
    r = _RELATIVE_RE.search(text)
    if r:
        found.append((r, _relative_to_date(r, today)))
    return min(found, key=lambda x: x[0].start()) if found else None


def _find_date_span(text: str, today: date) -> tuple[str, date, date] | None:
    """Find the first date or date range in text.

    Returns (matched text, start, end). Dates without a year are taken as the
    next occurrence on or after ``today``; a range whose end falls before its
    start rolls the end into the following year ("30 Dec to 2 Jan"). A written
    year is always respected, so a date can be in the past, and an end written
    before the start is returned as is: the caller must not record either.
    """
    for pattern in _DATE_PATTERNS:
        m = pattern.search(text)
        if m:
            month = _MONTHS[m.group("m")[:3].lower()]
            day_a, day_b = _day(m.group("a")), _day(m.group("b"))
            start = (_safe_date(int(m.group("y")), month, day_a) if m.group("y")
                     else _resolve(month, day_a, today))
            end = _safe_date(start.year, month, day_b) if start else None
            if start is None or end is None:
                continue
            return m.group(), start, end

    found = _first_date(text, today)
    if not found:
        return None
    first, start = found
    end = start
    raw = first.group()
    sep = _SEP_RE.match(text, first.end())
    if sep:
        second = _date_at(text, sep.end(), start)  # resolve relative to the start
        if second is not None:
            end = second[1]
            # "1 to 3 December 2026" spelled "1 December to 3 December 2026": the
            # year belongs to both dates, not only to the second.
            end_year = _year_of(second[0]) if second[0].re is _ONE_DATE_RE else None
            if end_year and first.re is _ONE_DATE_RE and _year_of(first) is None:
                same_year = _safe_date(end_year, start.month, start.day)
                if same_year and same_year > end:  # "30 December to 2 January 2027"
                    same_year = _safe_date(end_year - 1, start.month, start.day)
                start = same_year or start
            raw = text[first.start():second[0].end()]
    return raw, start, end


def parse_leave_dates(text: str, today: date | None = None) -> tuple[str, str] | None:
    """Return (start, end) ISO dates for the first date or range in text, or None.

    Args:
        text: Ticket text, e.g. "leave from 22 December to 24 December".
        today: Reference date for dates without a year (defaults to today, UTC).

    Returns:
        Tuple of ISO date strings, or None when the text names no date.
    """
    span = _find_date_span(text, today or datetime.now(UTC).date())
    return (span[1].isoformat(), span[2].isoformat()) if span else None


# ── Priority assignment ───────────────────────────────────────────────────────


def _assign_priority(category: str, text: str) -> str:
    """Assign ticket priority from category and keyword signals.

    Critical keywords in the text override the category-based default.

    Args:
        category: Classified ticket category.
        text: Ticket text to scan for severity keywords.

    Returns:
        One of "CRITICAL", "HIGH", "MEDIUM", "LOW".
    """
    if _CRITICAL_PATTERN.search(text):
        return "CRITICAL"
    return _PRIORITY_MAP.get(category, "MEDIUM")


# ── Node ──────────────────────────────────────────────────────────────────────


@traceable(name="intake_node", run_type="chain", metadata={"agent": "intake", "version": "1.0"})
def intake_node(state: TicketState) -> TicketState:
    """Classify the ticket, extract entities, and assign priority.

    For image-channel tickets, calls the Groq vision model to extract a
    text description before classification.  If GROQ_API_KEY is absent, falls
    back to using raw_text as-is with a warning log.

    Reads:  channel, raw_text, raw_image_b64, ticket_id, trace_id
    Writes: ticket_id, created_at, category, intent, priority, confidence,
            entities, extracted_text, status
    """
    log.info("intake_node.start", ticket_id=state.get("ticket_id"))

    channel: str = state.get("channel") or "text"
    raw_text: str = state.get("raw_text") or ""
    raw_image_b64: str | None = state.get("raw_image_b64")
    extracted_text: str | None = None

    # ── Resume short-circuit ───────────────────────────────────────────────────
    # When the ticket was already triaged (e.g. POST /confirm-action replays the
    # graph to execute a confirmed destructive action), re-classifying with the
    # LLM is both wasteful and unsafe: a non-deterministic re-triage could
    # execute a *different* action than the human authorized. Preserve the prior
    # classification and only re-derive the deterministic, regex-based fields.
    if state.get("category") and state.get("intent"):
        resume_text: str = state.get("extracted_text") or raw_text
        updates = {
            "created_at": state.get("created_at") or datetime.now(UTC),
            "entities": _extract_entities(resume_text),
            "priority": state.get("priority") or _assign_priority(state["category"], resume_text),
            "status": "retrieving",
        }
        log.info(
            "intake_node.resume",
            ticket_id=state.get("ticket_id"),
            category=state.get("category"),
        )
        return {**state, **updates}  # type: ignore[return-value]

    # ── Vision extraction ──────────────────────────────────────────────────────
    if channel == "image" and raw_image_b64:
        api_key = os.getenv("GROQ_API_KEY", "")
        if not api_key:
            log.warning(
                "intake_node.vision_fallback",
                reason="GROQ_API_KEY not set — using raw_text as extracted_text",
            )
            extracted_text = raw_text
        else:
            result = _extract_text_from_image(raw_image_b64, api_key, typed_text=raw_text)
            # Keep what the employee typed: it often names the product correctly,
            # and the screenshot adds the exact error.
            if result and raw_text.strip() and result.strip() != raw_text.strip():
                # Inline (no newline): a newline would read as a second request.
                extracted_text = f"{raw_text.strip()} (screenshot shows: {result})"
            else:
                extracted_text = result or raw_text

    classify_text: str = extracted_text if extracted_text is not None else raw_text

    # ── Several requests in one ticket ────────────────────────────────────────
    # "Reset my password and install Slack": handle the first here and queue the
    # others as their own tickets, so none is silently dropped.
    extra_requests: list[str] = []
    # Never split a ticket flagged as an injection attempt: it goes to a human
    # whole, and classifying its fragments only spends (and fails) LLM calls.
    split = None if input_guard(raw_text) or input_guard(classify_text) else _split_requests(classify_text)
    if split is not None:
        primary_text, category, raw_confidence, extra_requests = split
        extracted_text = classify_text = primary_text
    else:
        category, raw_confidence = classify(classify_text)
    # Injection guard over the WHOLE ticket, whichever part is handled here.
    confidence = apply_injection_guard(raw_text, apply_injection_guard(classify_text, raw_confidence))

    # ── Entities + priority ───────────────────────────────────────────────────
    entities = _extract_entities(classify_text)
    priority = _assign_priority(category, classify_text)

    updates: dict = {
        "ticket_id": state.get("ticket_id") or str(uuid.uuid4()),
        "created_at": state.get("created_at") or datetime.now(UTC),
        "category": category,
        "intent": category,
        "priority": priority,
        "confidence": confidence,
        "entities": entities,
        "extracted_text": extracted_text,
        "extra_requests": extra_requests or None,
        "status": "retrieving",
    }

    log.info(
        "intake_node.done",
        category=category,
        confidence=confidence,
        priority=priority,
        ticket_id=updates["ticket_id"],
    )
    return {**state, **updates}  # type: ignore[return-value]
