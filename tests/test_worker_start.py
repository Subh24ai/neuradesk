"""The worker doesn't start without its compiled classifier, except in development [P1, O8]."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from dspy_modules.triage import ClassifierNotLoadedError
from events import heartbeat
from worker import app


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, redis_prefix: str) -> list[str]:
    """A worker whose compiled classifier is missing. Returns the loops that were started."""
    loops: list[str] = []

    async def consume() -> None:
        """Stand in for the loop that takes tickets."""
        loops.append("tickets")
        await asyncio.sleep(60)

    monkeypatch.setattr("worker.consumers.consume_tickets", consume)
    monkeypatch.setattr("dspy_modules.triage._classifier", None)
    monkeypatch.setattr("dspy_modules.triage._compiled", False)
    monkeypatch.setattr("dspy_modules.triage._COMPILED_PATH", tmp_path / "gone.json")
    return loops


async def _run_briefly() -> None:
    """Start the worker, and stop it after a moment."""
    stop = asyncio.Event()
    asyncio.get_running_loop().call_later(0.5, stop.set)
    await app.serve(stop)


async def test_worker_refuses_to_start_without_the_compiled_classifier(
    started: list[str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It takes no ticket, and the reason is there for /health/deep."""
    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(ClassifierNotLoadedError):
        await _run_briefly()
    assert started == [] and heartbeat.age_seconds() is None
    assert heartbeat.classifier() == "not_loaded"


async def test_worker_refuses_even_when_redis_is_down(started: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """Not being able to report it changes nothing."""
    from core.config import get_settings

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setattr(get_settings(), "redis_url", "redis://127.0.0.1:1/0")
    with pytest.raises(ClassifierNotLoadedError):
        await _run_briefly()
    assert started == []


async def test_worker_starts_in_development_and_reports_the_fallback(started: list[str]) -> None:
    """A developer isn't stopped, but /health/deep shows it."""
    await _run_briefly()
    assert started == ["tickets"]
    assert heartbeat.classifier() == "not_loaded"
