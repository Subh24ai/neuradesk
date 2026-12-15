"""Answering knowledge questions from other agents [A2A]."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime

import structlog
from redis.exceptions import RedisError

from agents.knowledge_node import knowledge_node
from agents.state import TicketState
from events import questions
from events.questions import Answer, Question

log = structlog.get_logger(__name__)

_WAIT_SECONDS: float = 1.0
_AT_ONCE: int = 2


def search(query: str) -> Answer:
    """Run the knowledge node on a question that belongs to no ticket."""
    state: TicketState = {  # type: ignore[typeddict-item]
        "ticket_id": str(uuid.uuid4()),
        "user_id": "a2a-caller",
        "created_at": datetime.now(UTC),
        "trace_id": str(uuid.uuid4()),
        "channel": "text",
        "raw_text": query,
        "raw_image_b64": None,
        "extracted_text": None,
        "category": "unknown",
        "intent": None,
        "priority": "MEDIUM",
        "confidence": 0.9,
        "entities": {},
        "retrieved_chunks": None,
        "resolution_template": None,
        "action_taken": None,
        "action_result": None,
        "action_confirmed": None,
        "resolution": None,
        "escalated": None,
        "escalation_reason": None,
        "assignee_group": None,
        "status": "retrieving",
        "error": None,
        "trace_url": None,
    }
    result = knowledge_node(state)
    chunks = result.get("retrieved_chunks") or []
    return Answer(result.get("resolution") or "No answer found in the knowledge base.",
                  [c.get("source", "") for c in chunks])


def _answer(question: Question) -> None:
    """Search and reply. A failure is sent back too, so the caller doesn't wait for a timeout."""
    try:
        found = search(question.text)
    except Exception:
        log.exception("questions.search_failed", error_class="unknown")
        found = Answer(None, [])
    questions.answer(question, found)


async def _loop(consumer: str) -> None:
    """Take one question at a time."""
    while True:
        try:
            question = await asyncio.to_thread(questions.take, consumer, _WAIT_SECONDS)
            if question is not None:
                await asyncio.to_thread(_answer, question)
        except RedisError as exc:
            log.warning("questions.unavailable", error_class="transient", exc_type=type(exc).__name__)
            await asyncio.sleep(_WAIT_SECONDS)
        except Exception:
            log.exception("questions.loop_error", error_class="unknown")
            await asyncio.sleep(_WAIT_SECONDS)


async def answer_questions() -> None:
    """Answer a few questions at once, apart from the tickets."""
    await asyncio.gather(*(_loop(f"{uuid.uuid4().hex[:8]}") for _ in range(_AT_ONCE)))
