"""DSPy LM configuration — call configure_dspy() once at app startup."""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Any

import dspy
from dspy.adapters.base import Adapter
from dspy.utils.exceptions import AdapterParseError

from core.config import get_settings
from core.llm import PROVIDER_KEYS, Model, primary_model
from core.logs import configure_logging
from core.usage import add_tokens

_cfg = get_settings()

# Older DSPy versions did this when imported; everything that runs the agents needs it.
configure_logging()

# DSPy keeps every question and answer in ~/.dspy_cache by default: the texts of all
# companies' tickets, for ever. Answers are reused from memory only.
dspy.configure_cache(enable_disk_cache=False, enable_memory_cache=True, memory_max_entries=1000)


class _Adapter(dspy.ChatAdapter):
    """DSPy's normal format, with provider errors passed on unchanged.

    DSPy would answer every error by asking again in JSON, and then hide the real error
    in a RuntimeError. Here only an unreadable answer is asked for again: a failing
    provider has to look like one, or the backup model never takes over.
    """

    def __call__(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        """Ask the model; ask once more in JSON if its answer can't be read."""
        try:
            return Adapter.__call__(self, *args, **kwargs)
        except AdapterParseError:
            try:
                return dspy.JSONAdapter()(*args, **kwargs)
            except RuntimeError as exc:
                raise (exc.__cause__ or exc) from None


class _History(list):  # type: ignore[type-arg]
    """DSPy's list of past calls: counts each call's tokens and stays short.

    DSPy appends on the thread that made the call, so the tokens reach the meter of
    the right ticket. Left alone, the list would also grow for as long as the app runs.
    """

    _KEEP = 20

    def append(self, entry: dict[str, Any]) -> None:
        """Store the call and report its tokens (a reused answer comes without any)."""
        add_tokens((entry.get("usage") or {}).get("total_tokens"))
        super().append(entry)
        del self[: -self._KEEP]


@lru_cache(maxsize=16)
def _build(name: str, api_key: str) -> dspy.LM:
    """One DSPy model per name and key."""
    # No retries here: with_fallback() waits or moves to the backup model.
    lm = dspy.LM(name, api_key=api_key, timeout=_cfg.llm_timeout, temperature=0.0, max_tokens=1000, num_retries=0)
    lm.history = _History()
    return lm


def lm_for(model: Model) -> dspy.LM:
    """The DSPy model for a provider and model name."""
    name = f"{model.provider}/{model.name}"
    if model.provider == "anthropic" and model.name == _cfg.claude_model:
        name = _cfg.dspy_model
    return _build(name, os.getenv(PROVIDER_KEYS[model.provider], ""))


def configure_dspy() -> None:
    """Make the main model (LLM_PROVIDER) DSPy's default.

    Idempotent: returns immediately if an LM is already configured, so it is
    safe to call from module level in submodules (e.g. triage.py) and again
    from the FastAPI lifespan without double-configuring.
    """
    if dspy.settings.lm is None:
        dspy.configure(lm=lm_for(primary_model()), adapter=_Adapter())
