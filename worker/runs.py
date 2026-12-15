"""Running one ticket: claim it, run the agent graph, save the result [P1, P2].

Database sessions are opened before and after the run, in a thread, so no connection is held while
the agents wait for an LLM.
"""

from __future__ import annotations

import asyncio
import os
import threading
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

import audit
from agents.graph import build_graph, build_initial_state
from agents.state import TicketState
from core.config import get_settings
from core.db.models import (
    OrganizationModel,
    OrgConfigModel,
    OrgKnowledgeDocModel,
    ProcessedMessageModel,
    TicketModel,
    UserModel,
)
from core.db.session import new_session
from core.tickets import EMPLOYEE_VISIBLE_REPLY, public_step_output
from events import admin_feed, outbox, timeline
from events.schemas import RUNS_STREAM, RunCommand
from events.streams import PROCESSED_BY
from notifications.email import send_ticket_notification
from tracing.langsmith import get_trace_url

log = structlog.get_logger(__name__)

# Replaced at start-up when a Postgres checkpointer is available.
graph: Any = build_graph()

# Shown to the employee when a run dies, times out or crashes. Technical detail
# stays in the logs and trace.
FAILED_MESSAGE: str = (
    "We couldn't finish processing this request, so it's with your support team now. "
    "You don't need to send it again."
)

# Statuses the agent graph itself ends in (everything else means it stopped early).
_GRAPH_END_STATUSES: frozenset[str] = frozenset(
    {"resolved", "escalated", "awaiting_confirmation", "awaiting_approval"}
)


AGENT = audit.Actor("agent", "agent:v1")
WORKER = audit.Actor("system", "system:worker")


def set_status(db: Session, ticket: TicketModel, status: str, actor: audit.Actor, **data: Any) -> None:
    """Change a ticket's status and record it, in the open transaction."""
    before, ticket.status = ticket.status, status
    _record(db, ticket, actor, "ticket.status_changed", data={"before": before, "after": status, **data})


def _record(db: Session, ticket: TicketModel, actor: audit.Actor, action: str, **event: Any) -> None:
    """Add an event about a ticket, in the open transaction."""
    audit.append(db, org_id=ticket.org_id, actor=actor, action=action, object_type="ticket", object_id=ticket.id,
                 ticket_id=ticket.id, **event)


# A lease is renewed every RENEW_SECONDS; after LEASE_SECONDS without that, another worker may take the ticket.
RENEW_SECONDS: float = 15.0
LEASE_SECONDS: float = 45.0


class Lease:
    """The right to run one ticket and save its result.

    The lease is the ticket's ``updated_at``: whoever changed it last holds it. Until ``runs`` exists
    (B4) there is no separate column for it.
    """

    def __init__(self, ticket_id: str, stamp: datetime) -> None:
        """Hold ``ticket_id`` since ``stamp``."""
        self.ticket_id = ticket_id
        self.stamp = stamp
        self.lock = threading.Lock()  # renewing and saving must not overlap
        self.released = False

    def renew(self) -> bool:
        """Extend the lease. False if another worker, the reconciler or an admin has taken the ticket."""
        with self.lock:
            if self.released:
                return True
            now = datetime.now(UTC)
            with new_session() as db:
                renewed = (
                    db.query(TicketModel)
                    .filter(TicketModel.id == self.ticket_id, TicketModel.status == "processing",
                            TicketModel.updated_at == self.stamp)
                    .update({"updated_at": now}, synchronize_session=False)
                )
                db.commit()
            if renewed:
                self.stamp = now
            return renewed == 1


def is_running(ticket: TicketModel) -> bool:
    """Return whether a live worker holds the ticket."""
    return ticket.status == "processing" and ticket.updated_at >= datetime.now(UTC) - timedelta(seconds=LEASE_SECONDS)


def already_done(message_key: str) -> bool:
    """Return whether this message's work was saved before."""
    with new_session() as db:
        return db.get(ProcessedMessageModel, (PROCESSED_BY, message_key)) is not None


def claim(ticket_id: str) -> Lease | None:
    """Take a ticket that is waiting, or whose run died (its lease ran out).

    Returns the lease for the single caller that won, so two workers never run the same ticket, and
    None for everyone else. Raises if the database can't answer; the message then stays in the queue.
    """
    now = datetime.now(UTC)
    with new_session() as db:
        ticket = db.get(TicketModel, ticket_id, with_for_update=True)
        if ticket is None:
            return None
        died = ticket.status == "processing" and not is_running(ticket)
        if ticket.status != "pending" and not died:
            return None
        ticket.updated_at = now
        set_status(db, ticket, "processing", WORKER, **({"why": "lease_expired"} if died else {}))
        db.commit()
    return Lease(ticket_id, now)


def _load_org_context(db: Session, ticket: TicketModel) -> dict[str, Any]:
    """Return org-scoped runtime context (KB docs, API override). Never a secret: it goes into agent state."""
    ctx: dict[str, Any] = {
        "org_name": "",
        "org_kb_docs": [],
        "org_api_url": None,
        "support_email": os.getenv("SUPPORT_EMAIL", ""),
    }
    if ticket.org_id:
        kb_rows = (
            db.query(OrgKnowledgeDocModel)
            .filter(OrgKnowledgeDocModel.org_id == ticket.org_id)
            .all()
        )
        ctx["org_kb_docs"] = [{"title": r.title, "content": r.content} for r in kb_rows]
        org_cfg = db.get(OrgConfigModel, ticket.org_id)
        if org_cfg:
            ctx["org_api_url"] = org_cfg.itsm_url or None
        org_obj = db.get(OrganizationModel, ticket.org_id)
        ctx["org_name"] = org_obj.name if org_obj else ""
    return ctx


def _queue_extra_requests(db: Session, ticket: TicketModel, extra: list[str]) -> str:
    """Create a pending ticket for each extra request found in this ticket.

    The background worker picks them up like any other ticket, so each request
    gets its own triage, safety gates and outcome. Returns the sentence that
    tells the employee about them ('' when there are none).
    """
    texts = [t.strip() for t in extra if t and t.strip()][:3]
    for text in texts:
        # Same id on every run of the parent, so a re-run doesn't queue the request twice.
        child_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{ticket.id}:{text}"))
        if db.get(TicketModel, child_id) is not None:
            continue
        child = TicketModel(
            id=child_id, user_id=ticket.user_id, org_id=ticket.org_id,
            raw_text=text[:4000], channel="text", status="pending",
        )
        db.add(child)
        _record(db, child, AGENT, "ticket.created", data={"channel": "text", "split_from": ticket.id})
        outbox.add(db, RUNS_STREAM, RunCommand(command="start", ticket_id=child_id, org_id=ticket.org_id,
                                               reason="new_ticket"))
    if not texts:
        return ""
    log.info("ticket.extra_requests_queued", ticket_id=ticket.id, count=len(texts))
    quoted = "; ".join(f"“{t}”" for t in texts)
    noun = "request" if len(texts) == 1 else "requests"
    return f"Your other {noun} ({quoted}) will be handled separately — see My Tickets."


def _load(ticket_id: str) -> tuple[TicketState, str] | None:
    """Build the graph's starting state from the database: (state, owner's email), or None if gone.

    A ticket with a stored action that someone has since confirmed or approved resumes
    from its saved triage, so the LLM never re-classifies it.
    """
    with new_session() as db:
        ticket = db.get(TicketModel, ticket_id)
        if ticket is None:
            return None
        owner = db.get(UserModel, ticket.user_id)
        user_email = owner.email if owner else ""
        state = build_initial_state(
            ticket.raw_text,
            user_email or ticket.user_id,
            ticket.channel or "text",
            org_id=ticket.org_id,
            raw_image_b64=ticket.raw_image_b64,
            user_email=user_email,
            ticket_id=ticket_id,
            **_load_org_context(db, ticket),
        )
        if ticket.pending_action and ticket.authorized_at and ticket.authorized_by:
            by_owner = ticket.authorized_by == ticket.user_id
            state["category"] = ticket.category  # type: ignore[typeddict-item]
            state["intent"] = ticket.intent or ticket.category
            state["priority"] = ticket.priority
            state["confidence"] = ticket.confidence
            state["pending_action"] = ticket.pending_action  # type: ignore[typeddict-item]
            # The owner confirms destructive actions; only someone else approves access.
            state["action_confirmed"] = by_owner
            state["action_approved"] = not by_owner
        return state, user_email



def _save(
    lease: Lease, message_key: str | None, final_state: dict[str, Any],
    trace_url: str | None, user_email: str,
) -> dict[str, Any]:
    """Persist a finished run and tell the admin dashboard. Returns the ticket's public outcome.

    Only a graph that reached an ending may set the ticket's status: a run that crashed or timed out
    part-way is 'failed'. Nothing is written to the ticket if this run lost it (an admin, the
    reconciler or another worker has dealt with it). The message is marked done in the same
    transaction.
    """
    ticket_id = lease.ticket_id
    final_status = final_state.get("status")
    failed = final_status not in _GRAPH_END_STATUSES
    with lease.lock, new_session() as db:
        ticket = db.get(TicketModel, ticket_id, with_for_update=True)
        if message_key is not None:
            db.execute(insert(ProcessedMessageModel)
                       .values(consumer=PROCESSED_BY, message_id=message_key).on_conflict_do_nothing())
        if ticket is None:
            db.commit()
            return {"status": "failed"}
        if ticket.status != "processing" or ticket.updated_at != lease.stamp:
            log.warning("ticket.changed_during_run", ticket_id=ticket_id, status=ticket.status)
            db.commit()
            return {"status": ticket.status}
        if failed:
            log.error("ticket.incomplete_run", ticket_id=ticket_id, last_status=final_status)
        status = "failed" if failed else str(final_status)
        ticket.category = final_state.get("category")
        ticket.intent = final_state.get("intent")
        ticket.confidence = final_state.get("confidence")
        ticket.resolution = None if failed else final_state.get("resolution")
        ticket.escalation_reason = FAILED_MESSAGE if failed else final_state.get("escalation_reason")
        ticket.assignee_group = final_state.get("assignee_group")
        ticket.priority = final_state.get("priority")
        ticket.trace_url = trace_url or final_state.get("trace_url")
        ticket.pending_action = (
            final_state.get("pending_action") if status.startswith("awaiting_") else None
        )
        if ticket.pending_action:
            # A new question needs a new answer: an earlier go-ahead doesn't carry over.
            ticket.authorized_by = ticket.authorized_at = None
        if not failed:
            note = _queue_extra_requests(db, ticket, final_state.get("extra_requests") or [])
            if note:
                # Tell the employee where the rest of their message went.
                if status in EMPLOYEE_VISIBLE_REPLY:
                    ticket.resolution = f"{ticket.resolution or ''} {note}".strip()
                else:
                    ticket.escalation_reason = f"{ticket.escalation_reason or ''} {note}".strip()
        refusal = final_state.get("refusal")
        if refusal and not failed:
            _record(db, ticket, AGENT, "executor.refused", reason=refusal["reason"],
                    data={"intent": refusal["intent"], "authorized": refusal["authorized"]})
        set_status(db, ticket, status, AGENT, category=ticket.category)
        if ticket.pending_action:
            _record(db, ticket, AGENT, "approval.requested", data={
                "kind": status.removeprefix("awaiting_"), "intent": ticket.pending_action["intent"],
                "resources": ticket.pending_action["resources"],
            })
        db.commit()
        lease.released = True
        log.info("ticket.processed", ticket_id=ticket_id, status=ticket.status)
        result = {
            "status": ticket.status,
            "resolution": ticket.resolution,
            "escalation_reason": ticket.escalation_reason,
            "assignee_group": ticket.assignee_group,
            "category": ticket.category,
            "trace_url": ticket.trace_url,
        }
        event = {**result, "ticket_id": ticket.id, "user_email": user_email or None, "priority": ticket.priority}
        org_id = ticket.org_id
        outbox.publish_soon(db)
    if org_id:
        admin_feed.publish(org_id, event)
    return result


def _requeue(lease: Lease) -> None:
    """Put a ticket back in the queue when the worker stops in the middle of its run."""
    with lease.lock, new_session() as db:
        ticket = db.get(TicketModel, lease.ticket_id, with_for_update=True)
        if ticket is None or ticket.status != "processing" or ticket.updated_at != lease.stamp:
            return
        set_status(db, ticket, "pending", WORKER, why="worker_stopped")
        outbox.add(db, RUNS_STREAM, RunCommand(command="start", ticket_id=ticket.id, org_id=ticket.org_id,
                                               reason="lease_expired"))
        db.commit()
        lease.released = True
        outbox.publish_soon(db)


async def process(ticket_id: str, lease: Lease, message_key: str | None = None) -> dict[str, Any]:
    """Run the agent graph for a claimed ticket, save the result and notify. Returns the outcome."""
    loaded = await asyncio.to_thread(_load, ticket_id)
    if loaded is None:
        return {"status": "failed"}
    initial_state, user_email = loaded
    final_state: dict[str, Any] = {}
    await asyncio.to_thread(timeline.start, ticket_id)

    async def _run() -> None:
        # LangGraph runs the nodes that block (LLM, models, search) in worker threads.
        async for chunk in graph.astream(
            initial_state,
            config={"configurable": {"thread_id": ticket_id}},
            stream_mode="updates",
        ):
            for node_name, node_output in chunk.items():
                final_state.update(node_output)
                await asyncio.to_thread(timeline.step, ticket_id, node_name, public_step_output(node_output))

    try:
        await asyncio.wait_for(_run(), timeout=get_settings().graph_execution_timeout)
    except TimeoutError:
        log.error("ticket.process_timeout", ticket_id=ticket_id)
        final_state["status"] = None
    except asyncio.CancelledError:
        # The worker is stopping. Idempotency keys make running it again safe.
        log.warning("ticket.requeued_on_shutdown", ticket_id=ticket_id)
        _requeue(lease)
        raise
    except Exception as exc:
        log.exception("ticket.process_error", ticket_id=ticket_id, error=str(exc))
        final_state["status"] = None
    result = await asyncio.to_thread(_save, lease, message_key, final_state, get_trace_url(), user_email)
    await asyncio.to_thread(timeline.end, ticket_id)

    # Owner email on resolution (escalations notify from escalation_node).
    if result["status"] == "resolved" and user_email:
        try:
            await asyncio.to_thread(
                send_ticket_notification, user_email, ticket_id, result["status"],
                result.get("resolution"), result.get("escalation_reason"),
            )
        except Exception as exc:
            log.warning("ticket.notify_failed", ticket_id=ticket_id, error=str(exc))
    return result
