"""Action node — calls mock enterprise APIs to fulfil resolved tickets."""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import structlog

from agents.details import MAX_QUESTIONS, asks_about_rules, missing, wants_it_done
from agents.state import TicketState
from agents.systems import available_actions
from core.config import get_settings
from core.outbound import check_outbound_url
from core.secretbox import decrypt
from tracing.langsmith import traceable

_cfg = get_settings()

log = structlog.get_logger(__name__)

# Intents that require explicit human confirmation before any API call.
_DESTRUCTIVE_INTENTS: frozenset[str] = frozenset({
    "access_revoke", "account_lock", "account_delete",
})

# Someone other than the employee must allow these.
NEEDS_APPROVAL: frozenset[str] = frozenset({"leave_approval", "access_request"})

# Maps DSPy-classified intent labels to enterprise API endpoint paths.
_ENDPOINT_MAP: dict[str, str] = {
    "password_reset": "/itsm/reset-password",
    "access_request": "/itsm/provision-access",
    "leave_approval": "/hr/approve-leave",
    "incident_report": "/itsm/create-incident",
    "software_install": "/itsm/notify-manager",
    "access_revoke": "/iam/revoke-access",
    "account_lock": "/iam/lock-account",
    "account_delete": "/iam/delete-account",
}

# What the employee is told once the IT/HR system has accepted the action. It must say
# only what that answer proves: not that an email arrived or that a manager agreed.
_STANDARD_REPLY: dict[str, str] = {
    "password_reset": "Your organisation's IT system has accepted your password reset. If you still can't sign in, contact your support team.",
    "access_request": "Your organisation's IT system has accepted your access request. Sign out and back in if the new access doesn't appear.",
    "software_install": "Your software request has been sent to your organisation's IT system.",
    "leave_approval": "Your leave request has been recorded.",
    "incident_report": "An incident has been opened in your organisation's IT system.",
    "access_revoke": "Your organisation's IT system has removed the access.",
    "account_lock": "Your organisation's IT system has locked your account.",
    "account_delete": "Your organisation's IT system has deleted your account.",
}

DEMO_NOTE: str = "Demo mode: this was only simulated. No real IT or HR system was changed."

_NOT_CONNECTED: str = (
    "Your organisation hasn't connected its IT/HR system, so nothing has been changed yet. "
    "Your support team will handle this."
)


# Plain-language confirmation prompts shown to the user (never raw intent names).
_CONFIRM_PROMPT: dict[str, str] = {
    "access_revoke": "This will remove access from your account. Please confirm before we proceed.",
    "account_lock": "This will lock your account and sign you out — you won't be able to sign in until an admin unlocks it. Please confirm before we proceed.",
    "account_delete": "This will permanently delete your account and sign you out of NeuraDesk. It can't be undone. Please confirm before we proceed.",
}


def _render(template: str, values: dict[str, str]) -> str:
    """Substitute only known ``{placeholders}``.

    LLM-generated resolution text can contain stray braces; ``str.format`` would
    raise on them and crash the node, so unknown braces are left untouched.
    """
    out = template
    for key, value in values.items():
        out = out.replace("{" + key + "}", value)
    return out


_PRIORITY_TO_SEVERITY: dict[str, str] = {
    "CRITICAL": "P1",
    "HIGH": "P2",
    "MEDIUM": "P3",
    "LOW": "P4",
}


_RETRY_DELAYS: list[float] = _cfg.action_retry_delays

# Below this confidence the action node escalates instead of calling any API.
_CONFIDENCE_THRESHOLD: float = _cfg.escalation_confidence_threshold


class ActionRefusedError(RuntimeError):
    """The IT/HR system answered, but said that it did not carry out the action."""


def _without_secret(inputs: dict[str, Any]) -> dict[str, Any]:
    """Trace inputs minus the API password, which must never reach LangSmith."""
    return {k: v for k, v in inputs.items() if k != "secret"}


@traceable(name="_post_enterprise", run_type="tool", metadata={"layer": "enterprise_api"},
           process_inputs=_without_secret)
async def _post_enterprise(
    endpoint: str,
    payload: dict[str, Any],
    base_url: str,
    secret: str,
    org_id: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """POST payload to the enterprise API with exponential-backoff retry.

    Makes up to 4 attempts (1 initial + 3 retries) on transient
    network/timeout errors.
    4xx client errors are not retried. ``org_id`` tells the receiving system
    which organisation the request belongs to. ``idempotency_key`` is the same on
    every attempt: a call that timed out may still have worked, and the key lets the
    receiving system ignore the repeat.
    """
    headers = {"Authorization": f"Bearer {secret}"}
    if org_id:
        headers["X-NeuraDesk-Org-Id"] = org_id
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    last_exc: Exception | None = None
    for attempt, delay in enumerate([(0.0)] + _RETRY_DELAYS, start=1):
        if delay:
            await asyncio.sleep(delay)
        try:
            async with httpx.AsyncClient(timeout=_cfg.enterprise_api_timeout) as client:
                resp = await client.post(
                    f"{base_url}{endpoint}",
                    json=payload,
                    headers=headers,
                )
                resp.raise_for_status()
                result = resp.json()
                if isinstance(result, dict) and result.get("success") is False:
                    raise ActionRefusedError(f"{endpoint} answered success=false")
                return result
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code < 500:
                raise  # 4xx — no retry
            last_exc = exc
            log.warning("action_node.retry", attempt=attempt, status=exc.response.status_code, endpoint=endpoint)
        except (httpx.TimeoutException, httpx.ConnectError) as exc:
            last_exc = exc
            log.warning("action_node.retry", attempt=attempt, error=str(exc), endpoint=endpoint)
    raise last_exc  # type: ignore[misc]


def _action_id(state: TicketState, intent: str, target: str = "") -> str:
    """A stable, unique ID for one action of one ticket.

    The same ticket always gives the same ID, so a retry, a re-run after a crash or a
    reopened ticket can't record leave twice. ``target`` separates the calls of a
    ticket that asks for several systems.
    """
    raw = "|".join((str(state.get("ticket_id")), intent, target.strip().lower()))
    return f"nd-{hashlib.sha256(raw.encode()).hexdigest()[:40]}"


# Access requests for elevated or sweeping privileges are never auto-provisioned:
# they need a named owner's approval, so a human handles them.
_PRIVILEGED_ACCESS = re.compile(
    r"\b(admin(?:istrator)?s?|root|super\s*-?user|sudo|privileged|domain\s+admin|"
    r"production|prod\s+(?:db|database|server)s?|payroll|"
    r"(?:all|every|any)\s+(?:the\s+)?(?:systems?|servers?|databases?|drives?|accounts?|repos(?:itories)?))\b",
    re.IGNORECASE,
)


def _privileged_access_target(state: TicketState) -> str | None:
    """Return the privileged term in an access request, or None for standard access."""
    if (state.get("intent") or state.get("category")) != "access_request":
        return None
    text = state.get("extracted_text") or state.get("raw_text") or ""
    m = _PRIVILEGED_ACCESS.search(text)
    return m.group(0) if m else None


def _mentioned_other_user(state: TicketState) -> str | None:
    """Return a third-party identity named in the ticket, or None.

    The intake node regex-extracts the first email in the ticket text into
    ``entities["username"]``.  That value is an *untrusted hint* — it must never
    become the action target (doing so lets any employee act on another account
    by naming it in free text).  This helper reports when the ticket names an
    identity that differs from the authenticated submitter so the caller can
    route it to a human instead of auto-acting.
    """
    authenticated: str = (state.get("user_id") or "").strip().lower()
    mentioned: str = str((state.get("entities") or {}).get("username") or "").strip().lower()
    if not mentioned or mentioned in ("unknown", ""):
        return None
    if mentioned == authenticated:
        return None
    return mentioned


# ── Requests about someone else, with no email named ─────────────────────────
# The email check above only sees addresses. People usually write names or roles
# ("reset Bob's password", "unlock the account of Priya", "for my manager"), and
# acting on such a ticket would hit the *submitter's* account. These phrasings go
# to a human instead. Matching errs towards escalation: a false positive costs a
# person a glance; a false negative acts on the wrong account.

_TARGET = (
    r"(?:password|passcode|pin|account|login|log-?in|sign-?in|access|laptop|computer|"
    r"e-?mail|mailbox|mfa|2fa|credentials?|vpn|permissions?|leave|profile)"
)
_ROLE = (
    r"(?:colleague|co-?worker|teammate|team\s+member|manager|boss|employee|intern|"
    r"new\s+(?:hire|joiner|starter)|direct\s+report|contractor|assistant|friend|"
    r"wife|husband)"
)
_NAMED_TARGET = r"(?:password|passcode|account|login|log-?in|credentials|mailbox|laptop)"

# Words that look like an owner in "X's ..." but are not another person.
_NOT_A_PERSON: frozenset[str] = frozenset({
    "let", "it", "that", "what", "here", "there", "who", "where", "today", "tomorrow",
    "yesterday", "company", "team", "department", "org", "organisation", "organization",
    "office", "everyone", "everybody", "one", "year", "week", "month", "system", "app",
    "i", "my", "me",
})
# Capitalised words after "password for ..." that are products or dates, not people.
_NOT_A_NAME: frozenset[str] = frozenset({
    "adobe", "confluence", "docker", "excel", "github", "gitlab", "intellij", "jira",
    "notion", "outlook", "postman", "python", "salesforce", "slack", "tableau", "teams",
    "word", "zoom", "windows", "mac", "macos", "linux", "google", "gmail", "microsoft",
    "office", "azure", "aws", "okta", "workday", "vpn", "sap", "figma", "zendesk",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december", "the", "my", "our", "this", "that",
})

_POSSESSIVE = re.compile(rf"\b([a-z]+)['’]s\s+(?:[a-z-]+\s+)?{_TARGET}\b", re.I)
_PRONOUN_TARGET = re.compile(rf"\b(?:his|her|their)\s+(?:[a-z-]+\s+)?{_TARGET}\b", re.I)
_FOR_ROLE = re.compile(
    rf"\b(?:for|of)\s+(?:him|her|them|someone(?:\s+else)?|(?:(?:my|our|a|the|one\s+of\s+my)\s+)?{_ROLE}s?)\b(?!['’]s)",
    re.I,
)
_ON_BEHALF = re.compile(r"\bon\s+behalf\s+of\b|\bsomeone\s+else\b", re.I)
# Case-sensitive: a capitalised name right after "password for/of".
_FOR_NAME = re.compile(rf"(?i:\b{_NAMED_TARGET})\s+(?i:for|of)\s+([A-Z][a-z]+)\b")


def _third_party_reference(text: str) -> str | None:
    """Return the phrase showing a ticket is about another person, or None.

    Catches requests that name someone without an email address: possessives
    ("Bob's password", "my colleague's account"), pronouns ("her login"),
    "for/of" a person or role ("the account of Priya", "for my manager") and
    "on behalf of". The submitter's own phrasing ("my manager's approval", "my
    team's shared drive", "password for Outlook") is not matched.

    Args:
        text: Ticket text (vision-extracted text when present).

    Returns:
        The matching phrase, or None if the request is about the submitter.
    """
    for m in _POSSESSIVE.finditer(text):
        if m.group(1).lower() not in _NOT_A_PERSON:
            return m.group(0)
    for pattern in (_PRONOUN_TARGET, _ON_BEHALF, _FOR_ROLE):
        hit = pattern.search(text)
        if hit:
            return hit.group(0)
    for m in _FOR_NAME.finditer(text):
        if m.group(1).lower() not in _NOT_A_NAME:
            return m.group(0)
    return None


def _may_ask(state: TicketState) -> bool:
    """Not once a request was approved or carried out in part: a change needs a person then."""
    return not (state.get("approval") or {}).get("granted_by") and not state.get("retry")


def _hand_over(state: TicketState, reason: str) -> TicketState:
    """A person goes on from here."""
    return {**state, "escalated": True, "escalation_reason": reason, "status": "escalated"}  # type: ignore[return-value]


def _ask_employee(state: TicketState, question: str) -> TicketState:
    """Ask for what is missing. After two answers that didn't help, a person takes over."""
    asked = state.get("details_asked") or 0
    if not _may_ask(state) or asked >= MAX_QUESTIONS:
        why = "We asked twice and still don't have what we need. " if asked else f"{question} "
        return _hand_over(state, f"{why}Nothing has been changed. A support agent will follow up.")
    log.info("action_node.awaiting_details", ticket_id=state.get("ticket_id"), asked=asked + 1)
    return {
        **state, "resolution": None, "action_result": None, "error": None, "status": "awaiting_details",
        "escalation_reason": f"We couldn't find that in your answer. {question}" if asked else question,
    }  # type: ignore[return-value]


def _details_gate(state: TicketState, intent: str, entities: dict[str, str]) -> TicketState | None:
    """Stop a request that can't be carried out as it is (None: go on).

    Asks for a missing or impossible detail. A question about the rules is answered from the
    organisation's documents instead.
    """
    # What was approved is carried out as the approver saw it; leave can't go without dates.
    question = missing(state) if _may_ask(state) or intent == "leave_approval" else None
    if question:
        if asks_about_rules(state):
            if state.get("kb_grounded") and state.get("resolution_template"):
                return {
                    **state,
                    "action_taken": "knowledge_answer",
                    "action_result": None,
                    "resolution": state["resolution_template"],
                    "escalated": False,
                    "status": "resolved",
                    "error": None,
                }
            if not wants_it_done(state):
                return _hand_over(state, "We couldn't answer this from your organisation's documents. "
                                         "A support agent will follow up.")
        return _ask_employee(state, question)
    if intent != "leave_approval":
        return None
    if separate := entities.get("separate_dates"):
        dates = ", ".join(" to ".join(_fmt_day(d) for d in part.split(" to ")) for part in separate.split(", "))
        return _hand_over(state, (
            f"You asked for separate leave dates ({dates}), which can't be recorded together "
            "automatically. Nothing has been recorded yet; a support agent will follow up. "
            "You can also send one request for each date."
        ))
    problem = _leave_date_problem(entities["start_date"], entities.get("end_date") or entities["start_date"])
    return _ask_employee(state, f"{problem} Which dates do you need?") if problem else None


def approval_summary(intent: str, entities: dict[str, str]) -> str:
    """What the approver is asked to allow, in the exact terms of what will be carried out."""
    if intent == "leave_approval":
        return f"{entities.get('leave_type', 'annual').capitalize()} leave {_leave_dates(entities)}"
    return f"Access to {_join_names(_requested_resources(entities))}"


def _approval_gate(state: TicketState, intent: str, entities: dict[str, str]) -> TicketState | None:
    """Stop leave and access requests until someone else has approved them (None: go on).

    The organisation's own rules may let short leave or listed systems through.
    """
    approval = state.get("approval") or {}
    if intent not in NEEDS_APPROVAL or approval.get("granted_by"):
        return None
    if intent == "leave_approval":
        days = _working_days(entities["start_date"], entities.get("end_date") or entities["start_date"])
        allowed = days <= (approval.get("leave_days") or 0)
    else:
        listed = {name.casefold() for name in approval.get("access") or []}
        allowed = all(r.casefold() in listed for r in _requested_resources(entities))
    if allowed:
        log.info("action_node.auto_approved", ticket_id=state.get("ticket_id"), intent=intent)
        return None
    # Nothing was done: the answer written for afterwards must not be shown yet.
    waiting = {**state, "resolution": None, "action_result": None, "error": None}
    if not approval.get("possible"):
        return {
            **waiting,
            "escalated": True,
            "escalation_reason": (
                "This needs someone's approval, and nobody else in your organisation can give it yet. "
                "Nothing has been changed; your support team will follow up."
            ),
            "status": "escalated",
        }  # type: ignore[return-value]
    return {**waiting, "status": "awaiting_approval"}  # type: ignore[return-value]


def _today() -> date:
    """Today in UTC, the clock intake uses to resolve dates (tests pin it)."""
    return datetime.now(UTC).date()


def _leave_date_problem(start_iso: str, end_iso: str) -> str | None:
    """Say why these leave dates can't be recorded automatically (None if they can)."""
    try:
        start, end = date.fromisoformat(start_iso), date.fromisoformat(end_iso)
    except ValueError:
        return "We couldn't read the leave dates."
    if end < start:
        return f"The leave ends ({_fmt_day(end_iso)}) before it starts ({_fmt_day(start_iso)})."
    if start < _today():
        return f"The leave starts on {_fmt_day(start_iso)}, which is in the past."
    return None


async def _enterprise_target(state: TicketState) -> tuple[str, str]:
    """Return (base URL, password) of the IT/HR system for this ticket's organisation.

    An organisation with its own system always uses its own password. The shared address
    and password belong to the mock, so they are used in demo mode only.
    """
    org_url = state.get("org_api_url")
    if not org_url:
        if available_actions(org_url) != "demo":
            raise RuntimeError("The organisation has no IT/HR system connected")
        return (os.getenv("ENTERPRISE_API_BASE_URL", "http://localhost:8001"),
                os.getenv("ENTERPRISE_API_SECRET", ""))
    stored = state.get("org_api_secret")
    if not stored:
        raise RuntimeError("The organisation's IT/HR system has no password set")
    # Checked again here: the name may resolve to another address than when saved.
    return await asyncio.to_thread(check_outbound_url, org_url), decrypt(stored)


def _requested_resources(entities: dict[str, str]) -> list[str]:
    """Each system an access request names ("Jira and Confluence" → two).

    Splits on commas and "and" but not "&", which is usually part of a name
    ("Research & Development wiki"). Falls back to a known tool name, then to a
    generic resource.
    """
    named = entities.get("resource") or ""
    parts = [p.strip() for p in re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+", named) if p.strip()]
    if parts:
        return parts
    return [entities.get("software") or "corporate-systems"]


def _join_names(names: list[str]) -> str:
    """['A', 'B', 'C'] → 'A, B and C'."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _fmt_day(iso: str) -> str:
    """'2026-12-03' → '3 Dec 2026' (falls back to the raw value)."""
    try:
        d = date.fromisoformat(iso)
    except ValueError:
        return iso
    return f"{d.day} {d.strftime('%b %Y')}"


def _leave_dates(entities: dict[str, str]) -> str:
    """'from 22 Dec 2026 to 24 Dec 2026 (3 working days)'."""
    start, end = entities.get("start_date", ""), entities.get("end_date") or entities.get("start_date", "")
    days = _working_days(start, end)
    when = f"on {_fmt_day(start)}" if start == end else f"from {_fmt_day(start)} to {_fmt_day(end)}"
    return f"{when} ({days} working {'day' if days == 1 else 'days'})"


def _leave_reply(entities: dict[str, str]) -> str:
    """Confirm exactly what was recorded, so a misread date is visible at once."""
    kind = entities.get("leave_type", "annual")
    return (
        f"Your {kind} leave {_leave_dates(entities)} has been recorded. "
        "If the dates are wrong, send a new request with the correct dates and let your manager know."
    )


def _working_days(start_iso: str, end_iso: str) -> int:
    """Count Monday–Friday days from start to end inclusive (at least 1)."""
    try:
        start, end = date.fromisoformat(start_iso), date.fromisoformat(end_iso)
    except ValueError:
        return 1
    days = sum(
        1 for i in range((end - start).days + 1)
        if (start + timedelta(days=i)).weekday() < 5
    )
    return max(days, 1)


def _build_payload(
    intent: str,
    state: TicketState,
) -> dict[str, Any]:
    """Construct the request body for the enterprise API call.

    The target ``user_id`` is always the authenticated submitter
    (``state["user_id"]``) — never a value parsed from the ticket text.

    Args:
        intent: Classified ticket intent (one of _ENDPOINT_MAP keys).
        state: Full ticket state.

    Returns:
        Dict ready to be JSON-serialised into the API request body.
    """
    # The action target is ALWAYS the authenticated submitter. The username in
    # fmt is derived from state["user_id"] (the JWT identity), never from text.
    user_id: str = state.get("user_id") or "unknown"
    entities: dict[str, str] = state.get("entities") or {}
    raw: str = state.get("extracted_text") or state.get("raw_text") or ""

    if intent == "password_reset":
        return {"user_id": user_id, "email": user_id}

    if intent == "access_request":
        return {
            "user_id": user_id,
            # What the employee asked for ("Finance shared drive"), then a known
            # tool name, and only then a generic fallback.
            "resource": entities.get("resource") or entities.get("software") or "corporate-systems",
            "role": "reader",
        }

    if intent == "leave_approval":
        # Intake parses "22 December to 24 December" into ISO dates; fall back to
        # the raw text (or TBD) when no date could be parsed.
        start: str = entities.get("start_date") or entities.get("date", "TBD")
        end: str = entities.get("end_date") or start
        return {
            "user_id": user_id,
            "start_date": start,
            "end_date": end,
            "days": _working_days(start, end),
            "leave_type": entities.get("leave_type", "annual"),
        }

    if intent == "incident_report":
        severity = _PRIORITY_TO_SEVERITY.get(state.get("priority") or "MEDIUM", "P3")
        return {
            "user_id": user_id,
            "description": raw or "No description provided",
            "severity": severity,
        }

    if intent == "access_revoke":
        return {
            "user_id": user_id,
            "resource": entities.get("software", "all-systems"),
            "reason": raw or "Access revocation requested",
        }

    if intent == "account_lock":
        return {
            "user_id": user_id,
            "reason": raw or "Account lock requested",
        }

    if intent == "account_delete":
        # confirm=True is safe here: _build_payload is only reached after the
        # destructive gate is satisfied (action_confirmed=True), so the explicit
        # body-level confirmation the IAM endpoint requires is justified.
        return {
            "user_id": user_id,
            "confirm": True,
            "reason": raw or "Account deletion requested",
        }

    # software_install → /itsm/notify-manager
    return {"user_id": user_id, "message": raw or "Support requested"}


@traceable(name="action_node", run_type="chain", metadata={"agent": "action", "version": "1.0"})
async def action_node(state: TicketState) -> TicketState:
    """Execute the appropriate enterprise API call for the resolved intent.

    Routing:
      - "unknown" intent → escalate immediately, no API call.
      - No IT/HR system connected (and not demo mode) → a person takes over.
      - Destructive intents (access_revoke, account_lock, account_delete) →
        blocked until action_confirmed=True.
      - Mapped intents → POST to enterprise API via _post_enterprise().

    Reads:  intent, entities, resolution_template, action_confirmed, user_id, priority
    Writes: action_taken, action_result, action_confirmed, resolution, status,
            escalated, escalation_reason, error
    """
    intent: str = state.get("intent") or "unknown"
    entities: dict[str, str] = state.get("entities") or {}

    log.info("action_node.start", ticket_id=state.get("ticket_id"), intent=intent)

    # 1. Unknown category → no enterprise action exists for it. If the org's
    #    knowledge base answered it (a policy / how-to question) and the input
    #    isn't flagged as suspicious, reply with that grounded answer — no API
    #    call is made. Otherwise escalate.
    if intent == "unknown":
        confidence_u = state.get("confidence")
        if (
            state.get("kb_grounded")
            and state.get("resolution_template")
            and confidence_u is not None
            and confidence_u >= _CONFIDENCE_THRESHOLD
        ):
            answer = _render(
                state["resolution_template"],  # type: ignore[arg-type]
                {"username": state.get("user_id") or "there", "user_id": state.get("user_id") or ""},
            )
            log.info("action_node.knowledge_answer", ticket_id=state.get("ticket_id"))
            return {
                **state,
                "action_taken": "knowledge_answer",
                "action_result": None,
                "resolution": answer,
                "escalated": False,
                "status": "resolved",
                "error": None,
            }  # type: ignore[return-value]
        log.warning("action_node.unknown_intent", ticket_id=state.get("ticket_id"))
        return {
            **state,
            "escalated": True,
            "escalation_reason": "category_unknown",
            "status": "escalated",
        }  # type: ignore[return-value]

    # 2. Confidence gate — never touch an enterprise API on a low-confidence
    #    triage/retrieval (also catches prompt-injection, which caps confidence).
    #    This MUST run before the API call, not only in the post-action router.
    confidence = state.get("confidence")
    if confidence is not None and confidence < _CONFIDENCE_THRESHOLD:
        log.warning(
            "action_node.low_confidence_escalate",
            ticket_id=state.get("ticket_id"),
            confidence=confidence,
        )
        return {
            **state,
            "escalated": True,
            "escalation_reason": f"Low triage/retrieval confidence ({confidence:.2f}) — routed to a human.",
            "status": "escalated",
        }  # type: ignore[return-value]

    # 3. Authorization gate — a ticket that names a *different* identity than the
    #    authenticated submitter is a cross-user request. These require human /
    #    delegated authority; the agent never auto-acts on another account.
    other_user = _mentioned_other_user(state) or _third_party_reference(
        state.get("extracted_text") or state.get("raw_text") or ""
    )
    if other_user is not None:
        log.warning(
            "action_node.third_party_target",
            ticket_id=state.get("ticket_id"),
            submitter=state.get("user_id"),
            mentioned=other_user,
        )
        return {
            **state,
            "escalated": True,
            "escalation_reason": (
                "This is about someone else's account, so a support agent needs to check it first."
            ),
            "status": "escalated",
        }  # type: ignore[return-value]

    # 3a. Privileged-access gate — admin/production/"every system" access is
    #     approved by its owner, never auto-provisioned.
    privileged = _privileged_access_target(state)
    if privileged is not None:
        log.warning("action_node.privileged_access_escalate", ticket_id=state.get("ticket_id"), term=privileged)
        return {
            **state,
            "escalated": True,
            "escalation_reason": (
                "This kind of access needs approval from the person who owns the system, "
                "so a support agent will arrange it."
            ),
            "status": "escalated",
        }  # type: ignore[return-value]

    # 3b. A request without what it needs (leave dates, the system's name) can't be carried out.
    details_gate = _details_gate(state, intent, entities)
    if details_gate is not None:
        return details_gate

    # 3c. Approval gate: leave and access wait for a manager or an admin.
    approval_gate = _approval_gate(state, intent, entities)
    if approval_gate is not None:
        return approval_gate
    granted_by: str | None = (state.get("approval") or {}).get("granted_by")

    # 3d. Nothing to carry the action out with. Checked before asking for confirmation:
    #     nobody should confirm something that can't happen.
    actions = available_actions(state.get("org_api_url"))
    if actions == "none":
        log.info("action_node.no_system", ticket_id=state.get("ticket_id"), intent=intent)
        return {
            **state,
            "escalated": True,
            "escalation_reason": f"Approved by {granted_by}. {_NOT_CONNECTED}" if granted_by else _NOT_CONNECTED,
            "status": "escalated",
        }  # type: ignore[return-value]

    # 4. Destructive gate — block until caller sends action_confirmed=True.
    if intent in _DESTRUCTIVE_INTENTS and not state.get("action_confirmed"):
        log.warning("action_node.awaiting_confirmation", intent=intent)
        return {
            **state,
            "action_confirmed": False,
            "status": "awaiting_confirmation",
            "escalation_reason": _CONFIRM_PROMPT.get(
                intent, "This change needs your explicit confirmation before we proceed."
            ),
            "error": f"Confirmation required for '{intent}'",
        }  # type: ignore[return-value]

    # 5. Build substitution context for the resolution template. "username" is
    #    the authenticated submitter only — free-text entities (software, date)
    #    are allowed through, but they can never override identity.
    authenticated_user: str = state.get("user_id") or "unknown"
    fmt: dict[str, str] = {"user_id": authenticated_user, "username": authenticated_user}
    for k, v in entities.items():
        if k == "username":
            continue  # identity is authoritative — never templated from text
        fmt[k] = str(v) if v is not None else "unknown"

    # Lead with what was actually done, then add the org's guidance when its
    # knowledge base covered it — the user must always learn what happened.
    if intent == "leave_approval":
        done: str = _leave_reply(entities)
    elif intent == "access_request" and entities.get("resource"):
        done = (f"Your organisation's IT system has accepted your request for access to "
                f"{_join_names(_requested_resources(entities))}. Sign out and back in if it doesn't appear.")
    else:
        done = _STANDARD_REPLY.get(intent, "Your request has been completed.")
    # Confirmed destructive actions get no guidance: policy text about them says how
    # to ask and confirm, which reads as "confirm again" once the action is done.
    guidance: str = (
        _render(state["resolution_template"], fmt)  # type: ignore[arg-type]
        if intent not in _DESTRUCTIVE_INTENTS and state.get("kb_grounded") and state.get("resolution_template")
        else ""
    )
    if guidance:
        # What the documents say in general, not something that happened to this request.
        guidance = f"Your organisation's documents say: {guidance}"
    approved = f"Approved by {granted_by}." if granted_by else ""
    resolution: str = " ".join(filter(None, (approved, done, guidance, DEMO_NOTE if actions == "demo" else "")))

    # 6. Call the enterprise API for the mapped intent.
    endpoint: str | None = _ENDPOINT_MAP.get(intent)
    action_result: dict[str, Any] = {}

    try:
        if endpoint:
            base_url, secret = await _enterprise_target(state)
            org_id = state.get("org_id")
            payload = _build_payload(intent, state)
            if intent == "access_request":
                # One provisioning call per named system.
                results = [
                    await _post_enterprise(endpoint, {**payload, "resource": res}, base_url, secret,
                                           org_id=org_id, idempotency_key=_action_id(state, intent, res))
                    for res in _requested_resources(entities)
                ]
                action_result = results[0] if len(results) == 1 else {"results": results}
            else:
                action_result = await _post_enterprise(endpoint, payload, base_url, secret,
                                                       org_id=org_id, idempotency_key=_action_id(state, intent))

        updates: dict = {
            "action_taken": f"{intent}_executed",
            "action_result": action_result,
            "action_confirmed": True,
            "resolution": resolution,
            "status": "resolved",
            "error": None,
        }

        log.info(
            "action_node.done",
            action_taken=updates["action_taken"],
            ticket_id=state.get("ticket_id"),
        )
        return {**state, **updates}  # type: ignore[return-value]

    except Exception as exc:
        log.exception("action_node.error", ticket_id=state.get("ticket_id"))
        return {
            **state,
            "status": "escalated",
            "action_failed": True,
            "error": str(exc),
        }  # type: ignore[return-value]
