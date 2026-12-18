"""Start-up, shutdown and the list of background loops."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Coroutine
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import structlog
from dotenv import load_dotenv
from redis.exceptions import RedisError

from agents.graph import build_graph, get_checkpointer
from core.config import get_settings
from core.db.session import engine
from core.db_schema import assert_schema_at_head
from core.dspy_config import configure_dspy
from core.logging import json_format, use_json_for_standard_logs
from dspy_modules.triage import ClassifierNotLoadedError, load_classifier
from events import heartbeat
from worker import consumers, health, questions, reconciler, runs

load_dotenv()
log = structlog.get_logger(__name__)

_ALEMBIC_DIR: Path = Path(__file__).resolve().parent.parent / "alembic"


async def serve(stop: asyncio.Event) -> None:
    """Run every loop until ``stop`` is set.

    The loops handle their own errors, so one that ends has a bug: the process then exits with that
    error and the platform restarts it, instead of living on without doing its work.
    """
    if json_format():
        use_json_for_standard_logs()
    assert_schema_at_head(engine, _ALEMBIC_DIR)
    configure_dspy()
    classifier_loaded = await asyncio.to_thread(_load_classifier)

    checkpointer_cm = get_checkpointer()
    async with (checkpointer_cm if checkpointer_cm is not None else nullcontext()) as checkpointer:
        if checkpointer is not None:
            await checkpointer.setup()
            runs.graph = build_graph(checkpointer)
        loops: tuple[Coroutine[Any, Any, None], ...] = (
            consumers.consume_tickets(), questions.answer_questions(), reconciler.relay_outbox(),
            reconciler.reconcile(), _reload_index(), health.serve(classifier_loaded=classifier_loaded),
        )
        tasks = [asyncio.create_task(loop) for loop in loops]
        stopping = asyncio.create_task(stop.wait())
        log.info("worker.started", checkpointer="postgres" if checkpointer is not None else "none")
        try:
            done, _ = await asyncio.wait({stopping, *tasks}, return_when=asyncio.FIRST_COMPLETED)
            for task in done - {stopping}:
                task.result()
                raise RuntimeError("a worker loop ended")
        finally:
            log.info("worker.stopping")
            for task in (stopping, *tasks):
                task.cancel()
            await asyncio.gather(stopping, *tasks, return_exceptions=True)


def _load_classifier() -> bool:
    """Load the classifier, and leave word of the outcome for ``/health/deep``.

    Anywhere but in development an error ends the worker: it would classify with a prompt nobody measured.
    """
    note = heartbeat.refused_to_start
    try:
        loaded = load_classifier()
        note = heartbeat.started
        return loaded
    except ClassifierNotLoadedError as exc:
        log.critical("worker.refused_to_start", reason="classifier_not_loaded", error=str(exc))
        raise
    finally:
        try:
            note()
        except RedisError as exc:
            log.warning("worker.start_not_reported", error_class="transient", exc_type=type(exc).__name__)


async def _reload_index() -> None:
    """Reload the search index when another worker has saved a newer one (a timestamp in a file)."""
    sentinel = Path(os.environ.get("FAISS_RELOAD_SENTINEL", "faiss_reload.sentinel"))
    last = 0.0
    while True:
        await asyncio.sleep(get_settings().faiss_reload_poll_seconds)
        try:
            if sentinel.exists() and (saved := float(sentinel.read_text().strip())) > last:
                from rag.retriever import get_retriever

                await asyncio.to_thread(lambda: get_retriever().reload())
                last = saved
                log.info("faiss_reload.triggered", sentinel_ts=saved)
        except Exception:
            log.exception("faiss_reload.loop_error")
