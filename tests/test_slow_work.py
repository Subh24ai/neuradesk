"""Slow AI calls must not keep anything else waiting."""

from __future__ import annotations

import asyncio
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock, patch

import pytest

import api.main as main_mod
from agents.graph import build_initial_state, graph
from core.config import get_settings
from dspy_modules.triage import Triage


@pytest.mark.asyncio
async def test_database_work_does_not_wait_for_ai_calls() -> None:
    """20 tickets, and the 6 shared threads of a server with 2 CPUs. It waited 11.5 s with 4 s calls."""
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(6))

    def slow_ai(_text: str) -> Triage:
        time.sleep(1)
        return Triage("unknown", 0.9)

    retriever = MagicMock()
    retriever.search.return_value = []
    with patch("agents.intake_node.classify", side_effect=slow_ai), \
         patch("agents.knowledge_node.get_retriever", return_value=retriever), \
         patch("agents.escalation_node._send_escalation_notifications"):
        tickets = [asyncio.create_task(graph.ainvoke(build_initial_state("hello there"))) for _ in range(20)]
        await asyncio.sleep(0.2)
        waits = []
        for _ in range(5):
            start = time.perf_counter()
            await asyncio.to_thread(lambda: None)
            waits.append(time.perf_counter() - start)
        assert not any(t.done() for t in tickets)
        assert max(waits) < 0.2
        done = await asyncio.gather(*tickets)
    assert all(t["status"] == "escalated" for t in done)


@pytest.mark.asyncio
async def test_only_so_many_tickets_run_at_once(monkeypatch) -> None:
    """The others aren't claimed yet: their time limit must not run while they wait."""
    claimed: list[str] = []
    running, most = 0, 0

    async def process(ticket_id: str, **_) -> dict:
        nonlocal running, most
        running += 1
        most = max(most, running)
        assert len(claimed) - done <= limit
        await asyncio.sleep(0.02)
        running -= 1
        return {"status": "resolved"}

    done, limit = 0, get_settings().max_tickets_at_once
    monkeypatch.setattr(main_mod, "_claim_ticket", lambda t: claimed.append(t) or True)
    monkeypatch.setattr(main_mod, "_process_ticket", process)

    async def run(i: int) -> dict | None:
        nonlocal done
        result = await main_mod._claim_and_run(f"t{i}")
        done += 1
        return result

    results = await asyncio.gather(*(run(i) for i in range(3 * limit)))
    assert most == limit and len(claimed) == 3 * limit
    assert all(r == {"status": "resolved"} for r in results)


@pytest.mark.asyncio
async def test_a_ticket_claimed_by_someone_else_is_left_alone(monkeypatch) -> None:
    monkeypatch.setattr(main_mod, "_claim_ticket", lambda _t: False)
    with patch.object(main_mod, "_process_ticket") as process:
        assert await main_mod._claim_and_run("t") is None
    process.assert_not_called()
