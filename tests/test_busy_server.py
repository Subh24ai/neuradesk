"""A burst of requests must never freeze the server (more requests than database connections)."""

from __future__ import annotations

import asyncio

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import QueuePool

import api.models as models
from api.auth import create_access_token
from api.main import app
from api.models import Base, UserModel


@pytest.fixture()
def small_pool(monkeypatch, tmp_path):
    """Two connections, one of which requests may use."""
    engine = create_engine(
        f"sqlite:///{tmp_path}/busy.db", connect_args={"check_same_thread": False},
        poolclass=QueuePool, pool_size=2, max_overflow=0, pool_timeout=3,
    )
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    monkeypatch.setattr(models, "SessionLocal", session)
    monkeypatch.setattr(models, "_request_slots", 1)
    yield session
    engine.dispose()


@pytest.mark.asyncio
async def test_more_requests_than_threads_and_connections_all_get_an_answer(small_pool) -> None:
    """Every request waits its turn; none is lost and none times out."""
    with small_pool() as db:
        user = UserModel(email="busy@host.ai", hashed_password="x", is_active=True, is_verified=True)
        db.add(user)
        db.commit()
        token = create_access_token(user.id, user.email, "", "", "employee")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        answers = await asyncio.wait_for(
            asyncio.gather(*[
                client.get("/auth/me", headers={"Authorization": f"Bearer {token}"}) for _ in range(120)
            ]),
            timeout=30,
        )
    assert {a.status_code for a in answers} == {200}


@pytest.mark.asyncio
async def test_too_busy_says_so_and_giving_back_early_lets_the_next_in(small_pool, monkeypatch) -> None:
    """A request that waits too long gets a 503; release_db frees the turn exactly once."""
    monkeypatch.setattr(models, "_SLOT_WAIT_SECONDS", 0.05)
    first = models.get_db()
    db = await first.__anext__()
    with pytest.raises(HTTPException) as busy:
        await models.get_db().__anext__()
    assert busy.value.status_code == 503
    assert busy.value.detail["code"] == "BUSY"

    models.release_db(db)
    second = models.get_db()
    await second.__anext__()
    await first.aclose()  # must not free the second request's turn
    with pytest.raises(HTTPException):
        await models.get_db().__anext__()
    await second.aclose()
