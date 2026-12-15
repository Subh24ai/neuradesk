"""Action node — fulfils tickets through the mock enterprise APIs, in development only.

No v1 action has a real system behind it, so everywhere else (``APP_ENV`` is anything but
"development") a ticket that needs one goes to a person [T13]. v2 connectors replace this.
"""

from __future__ import annotations

import asyncio
import os
import re
from datetime import date, timedelta
from typing import Any

import httpx
import structlog

from agents import executions
from agents.state import EnterpriseCall, PendingAction, Refusal, TicketState
from agents.targets import TargetResources, resolve_resources, resolve_user
from core.config import get_settings
from core.env import is_development
from core.redaction import redact
from tracing.langsmith import traceable

_cfg = get_settings()

log = structlog.get_logger(__name__)

# Intents that require explicit human confirmation before any API call.
_DESTRUCTIVE_INTENTS: frozenset[str] = frozenset({
    "access_revoke", "account_lock", "account_delete",
})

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

# Intents that act on a named system.
_RESOURCE_INTENTS: frozenset[str] = frozenset({"access_request", "access_revoke"})

# Reply used when the action ran but the org's knowledge base had no article
# for it. Accurate to what the enterprise call actually did — no invented policy.
_STANDARD_REPLY: dict[str, str] = {
    "password_reset": "Your password reset has been started. Check your email for a temporary password and change it at your next sign-in.",
    "software_install": "Your software request has been sent to your manager for approval.",
    "leave_approval": "Your leave request has been recorded.",
    "incident_report": "An incident has been opened and routed to the support team.",
    "account_lock": "The requested account lock has been applied.",
    "account_delete": "The requested account deletion has been completed.",
}


# Plain-language confirmation prompts shown to the user (never raw intent names).
_CONFIRM_PROMPT: dict[str, str] = {
    "access_revoke": "This will remove your access to {resources}. Please confirm before we proceed.",
    "account_lock": "This will lock your account — you won't be able to sign in until it's unlocked. Please confirm before we proceed.",
    "account_delete": "This will permanently delete your account. It can't be undone. Please confirm before we proceed.",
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


# Statuses that can succeed when asked again. Everything else is a final answer.
_TRANSIENT_STATUSES: frozenset[int] = frozenset({408, 425, 429, 500, 502, 503, 504})


class ActionRejectedError(Exception):
    """The enterprise API answered, but did not confirm that the action was done."""


class MockInProductionError(RuntimeError):
    """A v1 enterprise call was attempted outside development."""


async def _execute(call: EnterpriseCall, ticket_id: str, base_url: str, org_id: str | None) -> dict[str, Any]:
    """Run one enterprise call at most once per key, recording its outcome.

    Raises:
        MockInProductionError: Outside development. ``action_node`` hands off before
            this, so it only guards against a later change that skips that gate.
        executions.OutcomeNotRecordedError: The call worked but that couldn't be recorded.
    """
    if not is_development():
        await asyncio.to_thread(executions.refuse, call["endpoint"], ticket_id, org_id, "no_real_system")
        raise MockInProductionError(f"{call['endpoint']} is a mock and APP_ENV is not development")
    key = call["idempotency_key"]
    stored = await asyncio.to_thread(executions.begin, key, ticket_id, call["endpoint"], org_id)
    if stored is not None:
        log.info("action_node.already_done", ticket_id=ticket_id, endpoint=call["endpoint"])
        return stored
    try:
        response = await _post_enterprise(call["endpoint"], call["payload"], base_url, key)
        if not isinstance(response, dict) or response.get("success") is not True:
            raise ActionRejectedError(f"{call['endpoint']} did not report success")
    except Exception:
        await asyncio.to_thread(executions.finish, key, None, org_id)
        raise
    await asyncio.to_thread(executions.finish, key, response, org_id)
    return response


@traceable(name="_post_enterprise", run_type="tool", metadata={"layer": "enterprise_api"})
async def _post_enterprise(
    endpoint: str,
    payload: dict[str, Any],
    base_url: str,
    idempotency_key: str,
) -> dict[str, Any]:
    """POST payload to the enterprise API with exponential-backoff retry.

    Makes up to 4 attempts (1 initial + 3 retries), on network errors and the statuses
    in _TRANSIENT_STATUSES only. Every attempt carries the same idempotency key, so an
    attempt whose answer was lost isn't carried out twice.

    Raises:
        httpx.HTTPError: A permanent error, or a transient one after the last attempt.

    The shared secret is read here, not passed in: arguments of a traced function
    are recorded in the trace.
    """
    secret = os.getenv("ENTERPRISE_API_SECRET", "")
    last_exc: Exception | None = None
    for attempt, delay in enumerate([(0.0)] + _RETRY_DELAYS, start=1):
        if delay:
            await asyncio.sleep(delay)
        try:
            async with httpx.AsyncClient(timeout=_cfg.enterprise_api_timeout) as client:
                resp = await client.post(
                    f"{base_url}{endpoint}",
                    json=payload,
                    headers={"Authorization": f"Bearer {secret}", "Idempotency-Key": idempotency_key},
                )
                resp.raise_for_status()
                return resp.json()
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in _TRANSIENT_STATUSES:
                raise
            last_exc = exc
            log.warning("action_node.retry", attempt=attempt, status=exc.response.status_code, endpoint=endpoint)
        except httpx.TransportError as exc:  # timeouts, refused or dropped connections
            last_exc = exc
            log.warning("action_node.retry", attempt=attempt, error=str(exc), endpoint=endpoint)
    raise last_exc  # type: ignore[misc]


# Elevated or sweeping privileges ("admin", "every system") can't be expressed as a
# request for one system, so a human handles them instead of approving a grant.
_PRIVILEGED_ACCESS = re.compile(
    r"\b(admin(?:istrator)?s?|root|super\s*-?user|sudo|privileged|domain\s+admin|"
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


def _leave_gate(state: TicketState, entities: dict[str, str]) -> TicketState | None:
    """Decide whether a leave request may be recorded automatically.

    Returns None to let the request through, or the final state when it must not
    be recorded: no dates (a question, or a request we can't act on) or a length
    above ``max_auto_leave_days`` working days.
    """
    start, end = entities.get("start_date"), entities.get("end_date")
    if not start:
        # "Can I take tomorrow off?" / "I'm sick, what do I do?": answer from
        # policy when it covers it; never send HR a request without dates.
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
        return {
            **state,
            "escalated": True,
            "escalation_reason": (
                "We need the exact dates to record leave (for example 22 to 24 December). "
                "A support agent will ask you for them."
            ),
            "status": "escalated",
        }
    days = _working_days(start, end or start)
    if days > _cfg.max_auto_leave_days:
        return {
            **state,
            "escalated": True,
            "escalation_reason": (
                f"Leave of {days} working days is longer than can be recorded automatically "
                f"({_cfg.max_auto_leave_days}), so a person will review it."
            ),
            "status": "escalated",
        }
    return None


def _join_names(names: list[str]) -> str:
    """['A', 'B', 'C'] → 'A, B and C'."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _fmt_day(iso: str) -> str:
    """'2026-12-03' → '3 Dec' (falls back to the raw value)."""
    try:
        d = date.fromisoformat(iso)
    except ValueError:
        return iso
    return f"{d.day} {d.strftime('%b')}"


def _leave_reply(entities: dict[str, str]) -> str:
    """Confirm exactly what was recorded, so a misread date is visible at once."""
    kind = entities.get("leave_type", "annual")
    start, end = entities.get("start_date", ""), entities.get("end_date") or entities.get("start_date", "")
    days = _working_days(start, end)
    when = f"on {_fmt_day(start)}" if start == end else f"from {_fmt_day(start)} to {_fmt_day(end)}"
    plural = "day" if days == 1 else "days"
    return (
        f"Your {kind} leave {when} ({days} working {plural}) has been recorded. "
        "If the dates are wrong, tell your manager so they can be corrected."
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
    resource: str = "",
) -> dict[str, Any]:
    """Construct the request body for the enterprise API call.

    The target ``user_id`` is always the authenticated submitter
    (``state["user_id"]``) — never a value parsed from the ticket text.

    Args:
        intent: Classified ticket intent (one of _ENDPOINT_MAP keys).
        state: Full ticket state.
        resource: Validated resource name, for the access intents.

    Returns:
        Dict ready to be JSON-serialised into the API request body.
    """
    # The action target is ALWAYS the authenticated submitter. The username in
    # fmt is derived from state["user_id"] (the JWT identity), never from text.
    user_id: str = state.get("user_id") or "unknown"
    entities: dict[str, str] = state.get("entities") or {}
    raw: str = (state.get("extracted_text") or state.get("raw_text") or "")[:500]

    if intent == "password_reset":
        return {"user_id": user_id, "email": user_id}

    if intent == "access_request":
        return {
            "user_id": user_id,
            "resource": resource,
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
            "resource": resource,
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


def _plan_action(intent: str, state: TicketState, resources: TargetResources) -> PendingAction:
    """The exact enterprise calls for a ticket: one per resource, or one for the intent."""
    endpoint = _ENDPOINT_MAP.get(intent)
    names = [*resources["known"], *resources["unknown"]]
    targets = names if intent in _RESOURCE_INTENTS else [""]
    calls: list[EnterpriseCall] = [
        {
            "endpoint": endpoint, "payload": _build_payload(intent, state, resource),
            "idempotency_key": executions.action_key(state["ticket_id"], intent, resource),
        }
        for resource in targets if endpoint
    ]
    return {
        "intent": intent, "user_id": state.get("user_id") or "unknown",
        "resources": names, "calls": calls,
    }


def _auto_grantable(names: list[str]) -> bool:
    """True when every requested system is on the low-risk allow-list."""
    allowed = {name.lower() for name in get_settings().auto_grant_resources}
    return bool(names) and all(name.lower() in allowed for name in names)


def _confirmed_action(intent: str, state: TicketState) -> PendingAction | None:
    """The stored action the owner confirmed or an admin approved, or None if it isn't this user's or this intent's."""
    stored = state.get("pending_action")
    user_id = state.get("user_id")
    if (
        not stored or not user_id or not stored["calls"]
        or stored["intent"] != intent or stored["user_id"] != user_id
        or any(call["payload"].get("user_id") != user_id for call in stored["calls"])
    ):
        return None
    return stored


def _escalate(state: TicketState, reason: str) -> TicketState:
    """End the ticket with a human, having done nothing."""
    return {**state, "escalated": True, "escalation_reason": reason, "status": "escalated"}


@traceable(name="action_node", run_type="chain", metadata={"agent": "action", "version": "1.0"})
async def action_node(state: TicketState) -> TicketState:
    """Execute the appropriate enterprise API call for the resolved intent.

    Routing:
      - "unknown" intent → escalate immediately, no API call.
      - Destructive intents (access_revoke, account_lock, account_delete) →
        blocked until action_confirmed=True.
      - Any action outside development → escalate, no API call [T13].
      - Mapped intents → POST to the mock enterprise API via _post_enterprise().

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

    # 3. Privileged-access gate — admin or "every system" access is handled by a person.
    privileged = _privileged_access_target(state)
    if privileged is not None:
        log.warning("action_node.privileged_access_escalate", ticket_id=state.get("ticket_id"), term=privileged)
        return {
            **state,
            "escalated": True,
            "escalation_reason": (
                "Privileged or wide-ranging access needs approval from the system owner — "
                "routed to IT for review."
            ),
            "status": "escalated",
        }  # type: ignore[return-value]

    confirmed = bool(
        state.get("action_confirmed") if intent in _DESTRUCTIVE_INTENTS
        else state.get("action_approved") if intent == "access_request" else False
    )
    text = state.get("extracted_text") or state.get("raw_text") or ""
    resources: TargetResources = {"known": [], "unknown": []}

    if confirmed:
        # Run exactly what the person who confirmed or approved it was shown. The text is not read again.
        stored = _confirmed_action(intent, state)
        if stored is None:
            log.error("action_node.confirmed_action_missing", ticket_id=state.get("ticket_id"), intent=intent)
            return _escalate(state, "We couldn't match the go-ahead to a stored action, so nothing was "
                                    "changed. A support agent will finish it.")
        plan = stored
        resources = {"known": stored["resources"], "unknown": []}
    else:
        # 3a. Authorization gate — only the requester's own account is ever changed. A
        #    ticket about someone else, or one where that can't be excluded, needs a human.
        target = resolve_user(text, intent, state.get("user_id") or "", state.get("org_id"))
        if target["who"] != "self":
            log.warning("action_node.not_own_account", ticket_id=state.get("ticket_id"), who=target["who"])
            return _escalate(state, (
                "Request names another user's account — a human must authorize cross-user actions."
                if target["who"] == "other" else
                "We couldn't tell whose account this is about, so nothing was changed. "
                "A support agent will check it."
            ))
    # 3b. Leave needs real dates and a sensible length before anything is recorded.
    if intent == "leave_approval":
        leave_gate = _leave_gate(state, entities)
        if leave_gate is not None:
            return leave_gate

    # 3c. Resource gate — every system must be one we know; none is ever assumed.
    if not confirmed:
        if intent in _RESOURCE_INTENTS:
            resources = resolve_resources(text)
            # An admin can judge an unfamiliar name on an access request; nobody reviews
            # a removal, so there every name must be known.
            unclear = resources["unknown"] and intent != "access_request"
            if unclear or not (resources["known"] or resources["unknown"]):
                log.warning("action_node.unclear_resource", ticket_id=state.get("ticket_id"),
                            unknown=resources["unknown"])
                named = f" We don't recognise “{_join_names(resources['unknown'])}”." if resources["unknown"] else ""
                return _escalate(state, f"Which system do you mean?{named} Nothing was changed; "
                                        "a support agent will check the exact name with you.")
        plan = _plan_action(intent, state, resources)

    # 3d. No real system — outside development nothing here can be carried out, so a person
    #     gets the ticket before anyone is asked to confirm or approve it [T13]. An org's
    #     own itsm_url doesn't change that: nothing proves what it points at.
    if not is_development():
        log.warning("action_node.no_real_system", ticket_id=state.get("ticket_id"), intent=intent)
        refusal: Refusal = {"reason": "no_real_system", "intent": intent, "authorized": confirmed}
        return {**_escalate(state, "This can't be done automatically yet, so nothing was changed. "
                                   "A support agent will take care of it."), "refusal": refusal}

    # 3e. Access is default-deny: only systems on the low-risk allow-list are granted
    #     without an administrator.
    if intent == "access_request" and not confirmed and not _auto_grantable(plan["resources"]):
        log.warning("action_node.awaiting_approval", ticket_id=state.get("ticket_id"), resources=plan["resources"])
        return {
            **state,
            "pending_action": plan,
            "status": "awaiting_approval",
            "escalation_reason": (
                f"Access to {_join_names(plan['resources'])} needs an administrator's approval. "
                "Nothing has been granted yet."
            ),
        }

    # 4. Destructive gate — block until caller sends action_confirmed=True.
    if intent in _DESTRUCTIVE_INTENTS and not confirmed:
        log.warning("action_node.awaiting_confirmation", intent=intent)
        return {
            **state,
            "action_confirmed": False,
            "pending_action": plan,
            "status": "awaiting_confirmation",
            "escalation_reason": _CONFIRM_PROMPT.get(
                intent, "This change needs your explicit confirmation before we proceed."
            ).replace("{resources}", _join_names(resources["known"]) if resources["known"] else ""),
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
    elif intent == "access_request":
        done = (f"Access to {_join_names(plan['resources'])} has been processed. "
                "Sign out and back in if it doesn't appear.")
    elif intent == "access_revoke":
        done = f"Your access to {_join_names(resources['known'])} has been removed."
    else:
        done = _STANDARD_REPLY.get(intent, "Your request has been completed.")
    guidance: str = (
        _render(state["resolution_template"], fmt)  # type: ignore[arg-type]
        if state.get("kb_grounded") and state.get("resolution_template")
        else ""
    )
    resolution: str = f"{done} {guidance}".strip()

    # 6. Call the enterprise API for the mapped intent.
    results: list[dict[str, Any]] = []
    try:
        base_url = state.get("org_api_url") or os.getenv("ENTERPRISE_API_BASE_URL", "http://localhost:8001")
        for call in plan["calls"]:
            results.append(await _execute(call, state["ticket_id"], base_url, state.get("org_id")))
        action_result: dict[str, Any] = results[0] if len(results) == 1 else {"results": results}

        updates: dict = {
            "action_taken": f"{intent}_executed",
            "action_result": redact(action_result),  # the API returns a temporary password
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
        done_names = plan["resources"][:len(results)]
        return {
            **state,
            "status": "escalated",
            "error": str(exc),
            "escalation_reason": (
                "This was sent, but we couldn't record the result, so a support agent will check it. "
                "You don't need to do anything."
                if isinstance(exc, executions.OutcomeNotRecordedError) else
                ("The system turned this request down" if isinstance(exc, ActionRejectedError)
                 else "We couldn't complete this automatically because a system didn't respond")
                + (f" after {_join_names(done_names)} was done" if done_names else "")
                + ", so a support agent will finish it. You don't need to do anything."
            ),
        }
