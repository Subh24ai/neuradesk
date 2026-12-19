"""DSPy LM configuration — call configure_dspy() once at app startup."""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Any

import dspy

from core.config import get_settings
from core.llm import PROVIDER_KEYS, Model, primary_model
from core.usage import add_tokens

_cfg = get_settings()


def _from_cache(response: Any) -> bool:
    """True when DSPy reused an earlier answer, so the provider was not asked.

    Its disk cache marks the answer; its memory cache returns the same object again,
    so the first time we see an object we mark it ourselves.
    """
    notes = getattr(response, "_hidden_params", None)
    if not isinstance(notes, dict):
        return False
    if notes.get("cache_hit") or notes.get("neuradesk_seen"):
        return True
    notes["neuradesk_seen"] = True
    return False


class _History(list):  # type: ignore[type-arg]
    """DSPy's list of past calls: counts each call's tokens and stays short.

    DSPy appends on the thread that made the call, so the tokens reach the meter of
    the right ticket. Left alone, the list would also grow for as long as the app runs.
    """

    _KEEP = 20

    def append(self, entry: dict[str, Any]) -> None:
        """Store the call and report its tokens."""
        if not _from_cache(entry.get("response")):
            add_tokens((entry.get("usage") or {}).get("total_tokens"))
        super().append(entry)
        del self[: -self._KEEP]


@lru_cache(maxsize=16)
def _build(name: str, api_key: str) -> dspy.LM:
    """One DSPy model per name and key."""
    lm = dspy.LM(name, api_key=api_key, timeout=_cfg.llm_timeout)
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
        dspy.configure(lm=lm_for(primary_model()))
