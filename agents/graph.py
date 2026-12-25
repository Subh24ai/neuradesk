"""LangGraph ticket-resolution workflow.

Topology:
    intake_node → knowledge_node → action_node → [escalation_node] → END

The conditional edge after action_node routes to escalation_node when:
  - status == "escalated"           (destructive action, unhandled exception)
  - confidence < 0.6                (low-confidence triage)
  - category == "unknown"
"""

import os
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

import structlog
from langgraph.graph import END, StateGraph

from agents.action_node import action_node
from agents.escalation_node import escalation_node
from agents.intake_node import intake_node
from agents.knowledge_node import knowledge_node
from agents.state import TicketState
from core.threads import slow_node
from tracing.langsmith import get_trace_url, print_trace_url

log = structlog.get_logger(__name__)


def _should_escalate(state: TicketState) -> Literal["escalation_node", "__end__"]:
    """Routing function executed after action_node."""
    if state.get("status") in ("awaiting_confirmation", "awaiting_approval", "awaiting_details"):
        return "__end__"  # a person must answer first; then the ticket runs again
    if state.get("status") == "escalated":
        return "escalation_node"
    if state.get("status") == "resolved":
        # action_node only resolves after its own confidence/authorization gates
        # (including informational answers to "unknown" tickets the KB covered).
        return "__end__"
    if (state.get("confidence") or 1.0) < 0.6:
        return "escalation_node"
    if state.get("category") == "unknown":
        return "escalation_node"
    return "__end__"


def get_checkpointer() -> Any | None:
    """Return an AsyncPostgresSaver context manager for DATABASE_URL, or None.

    Requires: pip install langgraph-checkpoint-postgres psycopg[binary]
    Returns None when the package is absent or DATABASE_URL targets SQLite.
    Caller must use the return value as an async context manager and call
    await checkpointer.setup() before compiling the graph with it.
    """
    db_url = os.environ.get("DATABASE_URL", "")
    # Strip SQLAlchemy driver suffixes so psycopg3 accepts the connection string.
    db_url = db_url.replace("postgresql+psycopg2://", "postgresql://").replace(
        "postgresql+psycopg://", "postgresql://"
    )
    if not db_url or db_url.startswith("sqlite"):
        return None
    try:
        from langgraph.checkpoint.postgres.aio import (
            AsyncPostgresSaver,  # type: ignore[import-untyped]
        )

        return AsyncPostgresSaver.from_conn_string(db_url)
    except ImportError:
        # Optional extra, not an error: unfinished tickets are already recovered
        # from the database by the background worker after a restart.
        log.info(
            "graph.checkpointer_disabled",
            note="optional — install langgraph-checkpoint-postgres psycopg[binary] to enable",
        )
        return None
    except Exception as exc:
        log.warning("graph.checkpointer_init_failed", error=str(exc))
        return None


def build_graph(checkpointer: Any | None = None) -> StateGraph:
    """Construct and compile the NeuraDesk LangGraph workflow."""
    builder: StateGraph = StateGraph(TicketState)

    # These wait for an AI model, a search or a mail server: never in the shared threads.
    builder.add_node("intake_node", slow_node(intake_node))
    builder.add_node("knowledge_node", slow_node(knowledge_node))
    builder.add_node("action_node", action_node)
    builder.add_node("escalation_node", slow_node(escalation_node))

    builder.set_entry_point("intake_node")
    builder.add_edge("intake_node", "knowledge_node")
    builder.add_edge("knowledge_node", "action_node")
    builder.add_conditional_edges(
        "action_node",
        _should_escalate,
        {
            "escalation_node": "escalation_node",
            "__end__": END,
        },
    )
    builder.add_edge("escalation_node", END)

    return builder.compile(checkpointer=checkpointer)


# Module-level compiled graph — import this in FastAPI and tests.
graph = build_graph()


def build_initial_state(
    raw_text: str,
    user_id: str = "anonymous",
    channel: str = "text",
    org_id: str | None = None,
    org_name: str | None = None,
    org_kb_docs: list[str] | None = None,
    org_has_kb: bool = False,
    org_api_url: str | None = None,
    org_api_secret: str | None = None,
    raw_image_b64: str | None = None,
    support_email: str | None = None,
    hr_support_email: str | None = None,
    user_email: str | None = None,
    slack_webhook_url: str | None = None,
    ticket_id: str | None = None,
    approval: dict[str, Any] | None = None,
) -> TicketState:
    """Construct a blank TicketState ready to be fed into the graph.

    Pass the stored ticket's ID: the IDs of its actions are built from it, so they
    must be the same each time the ticket is run.
    """
    return {  # type: ignore[return-value]
        "ticket_id": ticket_id or str(uuid.uuid4()),
        "user_id": user_id,
        "created_at": datetime.now(UTC),
        "trace_id": str(uuid.uuid4()),
        "channel": channel,  # type: ignore[arg-type]
        "raw_text": raw_text,
        "raw_image_b64": raw_image_b64,
        "extracted_text": None,
        "category": None,
        "intent": None,
        "priority": None,
        "confidence": None,
        "entities": None,
        "extra_requests": None,
        "retrieved_chunks": None,
        "resolution_template": None,
        "kb_grounded": None,
        "kb_gap": None,
        "action_taken": None,
        "action_result": None,
        "action_confirmed": None,
        "action_failed": None,
        "resolution": None,
        "escalated": None,
        "escalation_reason": None,
        "assignee_group": None,
        "org_id": org_id,
        "org_name": org_name,
        "org_kb_docs": org_kb_docs or [],
        "org_has_kb": org_has_kb,
        "org_api_url": org_api_url,
        "org_api_secret": org_api_secret,
        "support_email": support_email,
        "hr_support_email": hr_support_email,
        "user_email": user_email,
        "slack_webhook_url": slack_webhook_url,
        "approval": approval,
        "details_asked": None,
        "retry": None,
        "status": "triaging",
        "error": None,
        "trace_url": None,
    }


async def run_ticket(raw_text: str, user_id: str = "anonymous", channel: str = "text") -> TicketState:
    """Submit a ticket through the full graph and return the final state.

    Used by smoke tests and any non-streaming callers.
    """
    initial = build_initial_state(raw_text, user_id, channel)

    log.info("graph.run_ticket.start", ticket_id=initial["ticket_id"], user_id=user_id)
    result: TicketState = await graph.ainvoke(initial)

    # Surface the LangSmith trace URL in the returned state and on stdout.
    trace_url = get_trace_url()
    if trace_url:
        result = {**result, "trace_url": trace_url}  # type: ignore[assignment]
    print_trace_url()

    log.info("graph.run_ticket.done", ticket_id=result["ticket_id"], status=result["status"])
    return result
