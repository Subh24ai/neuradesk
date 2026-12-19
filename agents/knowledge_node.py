"""Knowledge node — hybrid RAG retrieval + LLM resolution generation."""

from __future__ import annotations

import re
from datetime import date

import structlog
from langchain_core.messages import HumanMessage, SystemMessage

from agents.state import RetrievedChunk, TicketState
from core.config import get_settings
from core.llm import ask, with_fallback
from core.security import (
    DATA_REMINDER,
    DATA_RULE,
    asks_for_secret,
    drop_unknown_links,
    fenced,
    without_instructions,
)
from rag.retriever import get_retriever
from tracing.langsmith import traceable

_cfg = get_settings()

log = structlog.get_logger(__name__)

# Cross-encoder scores below this threshold indicate the KB has no useful answer.
# ms-marco-MiniLM-L-6-v2 returns raw logits (not 0–1 probabilities): on-topic
# passages typically score > 1, off-topic ones are strongly negative.
_RAG_SCORE_THRESHOLD: float = _cfg.rag_score_threshold

# Number of top-ranked chunks fed to the LLM when generating the resolution.
_GROUNDING_CHUNKS: int = 3

_RESOLUTION_SYSTEM_PROMPT: str = (
    "You are an IT/HR support assistant replying directly to the employee who "
    "asked. Answer their question using ONLY the knowledge base excerpts provided. "
    "Answer every part of the question (e.g. both 'how many' and 'how do I'), "
    "include concrete steps, names of tools and deadlines from the excerpts, and "
    "leave out information they did not ask about. Use at most three short "
    "sentences, address them as 'you', and never mention their name or email. "
    "If the excerpts don't answer the question, reply with exactly NOT_COVERED and nothing else. "
    "The employee has already sent this request to the helpdesk: never tell them to "
    "submit, open or raise a ticket with NeuraDesk or the helpdesk. "
    "Never add anything the excerpts don't state — no invented timelines, emails, "
    "contacts, statuses or generic advice. "
    "You cannot see any records about this employee: never state or calculate how much leave, "
    "budget or allowance they have used or have left. If that is what they ask, reply NOT_COVERED. "
    + DATA_RULE
)

# Sentinel the model returns when the excerpts don't answer the question at all.
_NOT_COVERED: str = "NOT_COVERED"

# Sentinel the model returns when the excerpts hold no follow-up guidance for an
# action NeuraDesk is already performing; the reply then uses the standard text.
_NO_GUIDANCE: str = "NONE"


# Claims about the employee's own record ("You have used 3 days", "you should have 23
# days remaining"). NeuraDesk has no such data, so the model made them up.
_AMOUNT = r"(?:[$£€]\s?)?\d[\d.,]*"
_PERSONAL_BALANCE = re.compile(
    rf"\byou(?:['’]ve|\s+have|\s+had)?\s+(?:already\s+|now\s+|so\s+far\s+)?(?:used|taken|spent|claimed)\s+"
    rf"(?:up\s+)?{_AMOUNT}"
    rf"|\b(?:you(?:['’]ll|['’]ve|r)?|leaving|leaves)\b[^.!?\n]*{_AMOUNT}[^.!?\n]*\b(?:remaining|left)\b"
    rf"|\byour\s+(?:(?:remaining|current|leave|annual|new)\s+)*(?:balance|remaining\s+\w+)\b[^.!?\n]*{_AMOUNT}",
    re.I,
)
# Policy rules may mention the same words ("If you have 5 days left in December, ...").
_CONDITIONAL = re.compile(r"\b(?:if|when|unless|until|up\s+to)\b", re.I)


def _drop_invented_balances(reply: str) -> str:
    """Remove sentences that state the employee's own usage or balance."""
    parts = re.split(r"(?<=[.!?])(\s+)|(\n+)", reply)
    kept = [
        p for p in parts
        if p and not (_PERSONAL_BALANCE.search(p) and not _CONDITIONAL.search(p))
    ]
    return "".join(kept).strip()


def _day(iso: str) -> str:
    """'2026-12-07' → '7 Dec' (raw value if unparseable)."""
    try:
        d = date.fromisoformat(iso)
    except ValueError:
        return iso
    return f"{d.day} {d.strftime('%b')}"


def _action_summary(category: str, entities: dict[str, str]) -> str:
    """Plain description of the action NeuraDesk takes for this ticket.

    Given to the LLM so its follow-up guidance can't contradict what happened
    (e.g. calling bereavement leave 'annual leave', or 'submit it in PeopleHub'
    for leave that is already recorded).
    """
    if category == "leave_approval":
        start, end = entities.get("start_date", ""), entities.get("end_date") or entities.get("start_date", "")
        when = f"on {_day(start)}" if start == end else f"from {_day(start)} to {_day(end)}"
        return f"recorded {entities.get('leave_type', 'annual')} leave {when}"
    if category == "access_request":
        return f"requested access to {entities.get('resource') or entities.get('software') or 'the system'}"
    return {
        "password_reset": "started a password reset; a temporary password is sent by email",
        "software_install": "sent the software request to the employee's manager for approval",
        "incident_report": "opened an incident with the support team",
        "access_revoke": "prepared the access removal (it runs once the employee confirms)",
        "account_lock": "prepared the account lock (it runs once the employee confirms)",
        "account_delete": "prepared the account deletion (it runs once the employee confirms)",
    }.get(category, f"handled this {category.replace('_', ' ')} request")


@traceable(name="knowledge_node", run_type="chain", metadata={"agent": "knowledge", "version": "1.0"})
def knowledge_node(state: TicketState) -> TicketState:
    """Retrieve relevant KB chunks and generate a resolution via LLM.

    Builds a hybrid FAISS + BM25 query from the ticket category and text,
    retrieves the top-3 chunks, then invokes the LLM to produce a one-sentence
    resolution from the highest-scoring chunk.

    Sets ``kb_grounded`` to report whether the knowledge base actually answered
    the ticket (top passage cleared ``rag_score_threshold``). It deliberately does
    NOT touch ``confidence``: that is the triage/injection signal the action node
    uses to decide whether it may act at all. A missing KB article must not stop a
    well-understood action (e.g. a password reset) — it only means the reply
    uses a standard message instead of a grounded one.

    Reads:  category, extracted_text, raw_text, org_kb_docs, trace_id
    Writes: retrieved_chunks, kb_grounded, resolution_template, resolution, status
    """
    category: str = state.get("category") or "unknown"
    # A leave "request" with no dates is really a question ("Can I take tomorrow
    # off?", "I'm sick, what do I do?"). No action will run for it, so answer it
    # from policy instead of writing follow-up text for an action.
    answering: bool = category == "unknown" or (
        category == "leave_approval" and not (state.get("entities") or {}).get("start_date")
    )
    ticket_text: str = (
        state.get("extracted_text") or state.get("raw_text") or ""
    )[:300]
    # Prepend the category only when it carries signal — "unknown" is a routing
    # label, not a search term, and would otherwise pollute the retrieval query.
    query: str = ticket_text if category == "unknown" else f"{category} {ticket_text}"

    log.info("knowledge_node.start", ticket_id=state.get("ticket_id"), category=category)

    org_kb_docs: list[dict] = state.get("org_kb_docs") or []
    chunks: list[RetrievedChunk] = []
    # Every document of the organisation is hidden from this person: the bundled
    # sample policies must not answer in their place.
    all_hidden = bool(state.get("org_has_kb")) and not org_kb_docs and not _cfg.kb_sample_fallback
    if not all_hidden:
        chunks = get_retriever().search(query, top_k=3, org_chunks=org_kb_docs or None)

    # No results → the KB has no answer for this ticket.
    if not chunks:
        log.warning(
            "knowledge_node.empty_retrieval",
            ticket_id=state.get("ticket_id"),
            query_preview=query[:80],
            threshold=_RAG_SCORE_THRESHOLD,
        )
        return {
            **state,
            "retrieved_chunks": [],
            "kb_grounded": False,
            "status": "acting",
        }  # type: ignore[return-value]

    # Far below the threshold → the KB has nothing on this; don't spend an LLM call.
    # Between the floor and the threshold → let the LLM check the passages
    # (it replies NOT_COVERED when they don't answer).
    top_chunk = chunks[0]
    borderline: bool = top_chunk["score"] < _RAG_SCORE_THRESHOLD
    if top_chunk["score"] < _cfg.rag_verify_floor:
        log.warning(
            "knowledge_node.low_rag_score",
            score=top_chunk["score"],
            threshold=_RAG_SCORE_THRESHOLD,
            ticket_id=state.get("ticket_id"),
        )
        return {
            **state,
            "retrieved_chunks": chunks,
            "kb_grounded": False,
            "status": "acting",
        }  # type: ignore[return-value]
    try:
        # Ground the resolution on the top-ranked chunks (not just the single
        # best) so multi-step answers aren't truncated to one paragraph.
        # Sentences addressed to the AI itself are left out (see core/security.py).
        passages = [without_instructions(c["content"]) for c in chunks[:_GROUNDING_CHUNKS]]
        context: str = "\n\n".join(p for p in passages if p.strip())
        if not context:
            log.warning("knowledge_node.no_safe_passage", ticket_id=state.get("ticket_id"))
            return {**state, "retrieved_chunks": chunks, "kb_grounded": False, "status": "acting"}
        # For an actionable request NeuraDesk performs the action itself, so the
        # reply must add only follow-up guidance — never "submit a ticket" or
        # steps the system has already done.
        situation: str = (
            ""
            if answering
            else (
                f"\n\nNeuraDesk has already {_action_summary(category, state.get('entities') or {})} "
                "for this employee. Give only follow-up guidance from the excerpts that applies to "
                "exactly this case (rules, limits, what to do next). It is done: do not tell them to "
                "submit, request, record or log it anywhere else (no other system, portal or ticket), "
                "do not restate what was done, and never contradict it. If the excerpts contain no "
                f"such guidance, reply exactly {_NO_GUIDANCE}."
            )
        )
        messages = [
            SystemMessage(content=_RESOLUTION_SYSTEM_PROMPT),
            HumanMessage(
                content=(
                    f"Employee's request:\n{fenced('REQUEST', ticket_text)}\n\n"
                    f"Knowledge base excerpts:\n{fenced('EXCERPTS', context)}{situation}"
                    f"\n\n{DATA_REMINDER}"
                )
            ),
        ]
        raw_reply: str = with_fallback(lambda model: ask(model, messages)).strip()
        resolution: str = _drop_invented_balances(raw_reply)
        if resolution != raw_reply:
            log.warning("knowledge_node.invented_balance_removed", ticket_id=state.get("ticket_id"))
        resolution = drop_unknown_links(resolution, context)
        if asks_for_secret(resolution):
            # Whatever led to it, the rest of such an answer can't be trusted either.
            log.warning("security.answer_asked_for_secret", ticket_id=state.get("ticket_id"))
            return {**state, "retrieved_chunks": chunks, "kb_grounded": False, "status": "acting"}
        if not resolution:
            return {**state, "retrieved_chunks": chunks, "kb_grounded": False, "status": "acting"}
        if resolution.strip(" .").upper() == _NOT_COVERED:
            log.info("knowledge_node.not_covered", ticket_id=state.get("ticket_id"),
                     score=top_chunk["score"], borderline=borderline)
            return {**state, "retrieved_chunks": chunks, "kb_grounded": False, "status": "acting"}
        if resolution.strip(" .").upper() == _NO_GUIDANCE:
            # Nothing in the KB adds to the action's own confirmation message.
            log.info("knowledge_node.no_followup_guidance", ticket_id=state.get("ticket_id"))
            return {**state, "retrieved_chunks": chunks, "kb_grounded": False, "status": "acting"}
    except Exception as exc:
        log.exception(
            "knowledge_node.llm_error",
            ticket_id=state.get("ticket_id"),
            exc_type=type(exc).__name__,
            error=str(exc),
            hint="LLM call failed — no written answer, not a retrieval failure",
        )
        # A raw policy passage isn't an answer: it may be cut off or off the point.
        # A question goes to a person; an action still runs with its standard reply.
        return {**state, "retrieved_chunks": chunks, "kb_grounded": False, "status": "acting"}

    # The reply is shown to the employee as-is (second person, no identifiers).
    resolution_template: str = resolution

    updates: dict = {
        "retrieved_chunks": chunks,
        "kb_grounded": True,
        "resolution_template": resolution_template,
        "resolution": resolution,
        "status": "acting",
    }

    log.info(
        "knowledge_node.done",
        chunks_retrieved=len(chunks),
        ticket_id=state.get("ticket_id"),
    )
    return {**state, **updates}  # type: ignore[return-value]
