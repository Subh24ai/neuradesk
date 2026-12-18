"""Audit problem 6: a burst of tickets must not freeze the API.

Starts the real API server and the real worker, each on its own event loop, with one small
database pool and an LLM that blocks its thread like a slow provider, and watches from outside.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import uvicorn
import websockets
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import QueuePool

import api.main as main_mod
from api.auth import create_access_token
from api.models import OrganizationModel, TicketModel, UserModel, get_db
from core.config import get_settings
from worker import consumers
from worker.app import serve

_TICKETS = 20
_LLM_SECONDS = 0.4
_POOL_SIZE = 5


class SlowLlm:
    """Stands in for the triage LLM: blocks, and records how many run and what the pool holds."""

    def __init__(self, engine: Any) -> None:
        self.engine = engine
        self.running = 0
        self.most_running = 0
        self.held: list[int] = []  # fewest connections in use during each call
        self.lock = threading.Lock()

    def __call__(self, text: str) -> tuple[str, float]:
        with self.lock:
            self.running += 1
            self.most_running = max(self.most_running, self.running)
        samples = []
        for _ in range(20):
            time.sleep(_LLM_SECONDS / 20)
            samples.append(self.engine.pool.checkedout())
        with self.lock:
            self.running -= 1
            self.held.append(min(samples))
        return "password_reset", 0.95


@pytest.fixture()
def server(monkeypatch: pytest.MonkeyPatch, make_engine: Any) -> Iterator[tuple[str, dict[str, str], SlowLlm, sessionmaker]]:
    """The running app: base URL, a member's auth header, the fake LLM and a session factory."""
    engine = make_engine(poolclass=QueuePool, pool_size=_POOL_SIZE, max_overflow=0, pool_timeout=3)
    factory = sessionmaker(bind=engine, autoflush=False)
    monkeypatch.setattr("core.db.session.SessionLocal", factory)
    with factory() as db:
        org = OrganizationModel(name="Burst", slug="burst", invite_code="burst-invite-1")
        db.add(org)
        db.flush()
        user = UserModel(email="ada@corp.com", hashed_password="x", is_verified=True, org_id=org.id, role="member")
        db.add(user)
        db.commit()
        headers = {"Authorization": f"Bearer {create_access_token(user.id, user.email, org.id, 'Burst', 'member')}"}

    def _db() -> Iterator[Any]:
        with factory() as session:
            yield session

    main_mod.app.dependency_overrides[get_db] = _db
    llm = SlowLlm(engine)
    retriever = MagicMock()
    retriever.search.return_value = []
    srv = uvicorn.Server(uvicorn.Config(main_mod.app, host="127.0.0.1", port=0, log_level="warning"))
    thread = threading.Thread(target=srv.run, daemon=True)
    monkeypatch.setattr(get_settings(), "worker_port", 0)
    monkeypatch.setattr(consumers, "engine", engine)
    stop = asyncio.Event()
    worker_loop = asyncio.new_event_loop()
    worker = threading.Thread(target=worker_loop.run_until_complete, args=(serve(stop),), daemon=True)
    with patch("agents.intake_node.classify", side_effect=llm), \
         patch("agents.knowledge_node.get_retriever", return_value=retriever), \
         patch("agents.action_node._post_enterprise", new=AsyncMock(return_value={"success": True})):
        thread.start()
        worker.start()
        while not srv.started:
            time.sleep(0.02)
            assert thread.is_alive(), "server did not start"
        port = srv.servers[0].sockets[0].getsockname()[1]
        yield f"http://127.0.0.1:{port}", headers, llm, factory
        srv.should_exit = True
        worker_loop.call_soon_threadsafe(stop.set)
        thread.join(timeout=15)
        worker.join(timeout=15)
        assert not worker.is_alive()
        worker_loop.close()
    main_mod.app.dependency_overrides.pop(get_db, None)


async def _watch(base: str, headers: dict[str, str], tid: str) -> list[dict[str, Any]]:
    """Follow one ticket over its WebSocket until it completes."""
    frames = []
    async with websockets.connect(f"{base.replace('http', 'ws')}/ws/{tid}") as ws:
        await ws.send(json.dumps({"token": headers["Authorization"].removeprefix("Bearer ")}))
        async for raw in ws:
            frames.append(json.loads(raw))
            if frames[-1].get("node") == "graph" or "error" in frames[-1]:
                break
    return frames


@pytest.mark.asyncio
async def test_health_answers_while_20_tickets_run(server: Any) -> None:
    """20 tickets with live timelines: /health and the ticket list stay fast, and every ticket finishes."""
    base, headers, llm, factory = server
    slowest = {"/health": 0.0, "/tickets/": 0.0}
    done = asyncio.Event()

    async with httpx.AsyncClient(base_url=base, headers=headers, timeout=30) as client:

        async def probe(path: str) -> None:
            while not done.is_set():
                start = time.monotonic()
                r = await client.get(path)
                slowest[path] = max(slowest[path], time.monotonic() - start)
                assert r.status_code == 200
                await asyncio.sleep(0.05)

        created = await asyncio.gather(*(
            client.post("/tickets", json={"text": "I forgot my password"}) for _ in range(_TICKETS)
        ))
        ids = [r.json()["ticket_id"] for r in created]
        probes = [asyncio.create_task(probe(p)) for p in slowest]
        try:
            streams = await asyncio.wait_for(asyncio.gather(*(_watch(base, headers, t) for t in ids)), timeout=60)
        finally:
            done.set()
        await asyncio.gather(*probes)

    assert slowest["/health"] < 1.0, slowest
    assert slowest["/tickets/"] < 1.0, slowest
    with factory() as db:
        assert {t.status for t in db.query(TicketModel).all()} == {"resolved"}
    assert all(s[-1].get("status") == "complete" for s in streams)
    # Bounded below the pool size, and no connection is held while the LLM thinks.
    assert 1 < llm.most_running < _POOL_SIZE
    assert max(llm.held) == 0, llm.held


@pytest.mark.asyncio
async def test_timeline_is_streamed_step_by_step(server: Any) -> None:
    """The socket only watches now, but still shows each step as it happens."""
    base, headers, _, _ = server
    async with httpx.AsyncClient(base_url=base, headers=headers) as client:
        tid = (await client.post("/tickets", json={"text": "I forgot my password"})).json()["ticket_id"]
    frames = await asyncio.wait_for(_watch(base, headers, tid), timeout=20)
    assert [f["node"] for f in frames] == ["intake_node", "knowledge_node", "action_node", "graph"]


@pytest.mark.asyncio
async def test_confirm_returns_before_the_action_runs(server: Any) -> None:
    """Confirming only queues the action; the worker runs it."""
    base, headers, _, factory = server
    async with httpx.AsyncClient(base_url=base, headers=headers) as client:
        with patch("agents.intake_node.classify", return_value=("account_lock", 0.95)):
            tid = (await client.post("/tickets", json={"text": "Lock my account"})).json()["ticket_id"]
            await asyncio.wait_for(_watch(base, headers, tid), timeout=20)
        r = await client.post(f"/tickets/{tid}/confirm-action")
        assert r.status_code == 200 and r.json()["status"] == "pending"
        assert (await client.post(f"/tickets/{tid}/confirm-action")).status_code == 409
        for _ in range(100):
            status = (await client.get(f"/tickets/{tid}")).json()["status"]
            if status not in ("pending", "processing"):
                break
            await asyncio.sleep(0.1)
    assert status == "resolved"


def test_worker_concurrency_stays_below_the_pool(monkeypatch: pytest.MonkeyPatch) -> None:
    """A large setting can't take every connection from the API."""
    monkeypatch.setattr(get_settings(), "worker_concurrency", 50)
    assert consumers.slots(QueuePool(lambda: None, pool_size=5)) == 4  # type: ignore[arg-type,return-value]
    assert consumers.slots(QueuePool(lambda: None, pool_size=1)) == 1  # type: ignore[arg-type,return-value]
