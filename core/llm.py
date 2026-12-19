"""Which AI models to use, in which order, and how to move on when one fails.

``LLM_PROVIDER`` picks the main model. ``LLM_FALLBACK_MODELS`` lists backups that are
tried in order when it is down, out of quota or refusing our key.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

import structlog
from langchain_core.language_models.chat_models import BaseChatModel

from core.config import get_settings
from core.llm_retry import is_rate_limit, retry_on_rate_limit, suggested_wait
from core.usage import add_tokens

_cfg = get_settings()

log = structlog.get_logger(__name__)

T = TypeVar("T")

PROVIDER_KEYS: dict[str, str] = {
    "groq": "GROQ_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
}

# Used when LLM_FALLBACK_MODELS is not set. Groq counts quota per model, so a second
# Groq model keeps tickets moving when the first one's daily limit is used up. It does
# not help when Groq itself is down: for that, add a model from another provider.
_DEFAULT_GROQ_FALLBACK: str = "groq:openai/gpt-oss-120b"


@dataclass(frozen=True)
class Model:
    """One model at one provider."""

    provider: str
    name: str

    def __str__(self) -> str:
        return f"{self.provider}:{self.name}"


def _default_name(provider: str) -> str:
    """The configured model of a provider."""
    names = {
        "groq": os.getenv("GROQ_MODEL", "openai/gpt-oss-20b"),
        "anthropic": _cfg.claude_model,
        "openai": _cfg.openai_model,
    }
    if provider not in names:
        raise ValueError(f"Unknown LLM_PROVIDER={provider!r}. Choose from: groq, anthropic, openai")
    return names[provider]


def primary_model() -> Model:
    """The main model (LLM_PROVIDER, default groq)."""
    provider = os.getenv("LLM_PROVIDER", "groq").lower()
    return Model(provider, _default_name(provider))


def has_key(model: Model) -> bool:
    """True when the model's provider has an API key."""
    return bool(os.getenv(PROVIDER_KEYS[model.provider], ""))


def models() -> list[Model]:
    """The main model, then each usable backup. Backups without an API key are left out."""
    main = primary_model()
    setting = _cfg.llm_fallback_models
    if setting is None:
        setting = _DEFAULT_GROQ_FALLBACK if main.provider == "groq" else ""
    chosen = [main]
    for item in filter(None, (part.strip() for part in setting.split(","))):
        provider, _, name = item.partition(":")
        try:
            model = Model(provider.lower(), name or _default_name(provider.lower()))
            usable = has_key(model)
        except (ValueError, KeyError):
            log.warning("llm.fallback_ignored", entry=item, reason="unknown provider")
            continue
        if usable and model not in chosen:
            chosen.append(model)
    return chosen


def get_llm(model: Model | None = None) -> BaseChatModel:
    """Return a LangChain chat model (the main one by default)."""
    model = model or primary_model()
    key = os.getenv(PROVIDER_KEYS[model.provider], "")
    # With a backup waiting, move to it instead of retrying inside the SDK.
    options = {"timeout": _cfg.llm_timeout, "max_retries": 0 if len(models()) > 1 else 2}

    if model.provider == "groq":
        from langchain_groq import ChatGroq  # type: ignore[import-untyped]

        return ChatGroq(model=model.name, api_key=key, **options)
    if model.provider == "anthropic":
        # Requires the optional extra: pip install -e ".[anthropic]"
        from langchain_anthropic import ChatAnthropic  # type: ignore[import-untyped]

        return ChatAnthropic(model=model.name, api_key=key, **options)
    # Requires the optional extra: pip install -e ".[openai]"
    from langchain_openai import ChatOpenAI  # type: ignore[import-untyped]

    return ChatOpenAI(model=model.name, api_key=key, **options)


def ask(model: Model, messages: list) -> str:
    """Send messages to one model and return its text, counting the tokens used."""
    response = get_llm(model).invoke(messages)
    usage = getattr(response, "usage_metadata", None)
    if isinstance(usage, dict):
        add_tokens(usage.get("total_tokens"))
    return str(response.content)


# ── Moving on when a model fails ──────────────────────────────────────────────

# After a failure, skip the model for this long so every ticket doesn't wait on it.
_PAUSE_SECONDS: float = 60.0
_MAX_PAUSE_SECONDS: float = 600.0
_paused_until: dict[Model, float] = {}

_CONNECTION_ERRORS: tuple[str, ...] = (
    "APIConnectionError", "APITimeoutError", "Timeout", "ConnectError", "ConnectTimeout",
    "ReadTimeout", "ServiceUnavailableError", "InternalServerError", "ModuleNotFoundError",
)


def _provider_failed(exc: BaseException) -> bool:
    """True when another model could still answer (not a mistake in our request)."""
    code = getattr(exc, "status_code", None)
    if is_rate_limit(exc) or type(exc).__name__ in _CONNECTION_ERRORS:
        return True
    if isinstance(code, int) and (code in (401, 403, 404, 408, 413) or code >= 500):
        return True
    return code == 400 and "decommissioned" in str(exc)


def with_fallback(call: Callable[[Model], T], candidates: list[Model] | None = None) -> T:
    """Run ``call`` with the first model that answers.

    With backups available each model only gets a short wait when it is rate limited.
    If every one of them fails, the one that will be free soonest gets the full wait;
    after that the error is raised and a person handles the ticket.
    """
    chosen = candidates or models()
    now = time.monotonic()
    ready = [m for m in chosen if _paused_until.get(m, 0.0) <= now] or chosen
    if len(chosen) == 1:
        return _last_try(call, chosen[0])

    limited: list[tuple[float, Model]] = []
    failure: Exception | None = None
    for model in ready:
        try:
            return retry_on_rate_limit(lambda m=model: call(m), budget=_cfg.llm_fallback_after)  # type: ignore[misc]
        except Exception as exc:
            if not _provider_failed(exc):
                raise
            failure = exc
            wait = _PAUSE_SECONDS
            if is_rate_limit(exc):
                wait = suggested_wait(exc) or 10.0
                limited.append((wait, model))
            _paused_until[model] = time.monotonic() + min(wait, _MAX_PAUSE_SECONDS)
            log.warning("llm.model_failed", model=str(model), exc_type=type(exc).__name__,
                        status=getattr(exc, "status_code", None))
    if limited:
        return _last_try(call, min(limited, key=lambda item: item[0])[1])
    log.error("llm.all_models_failed", models=[str(m) for m in ready])
    assert failure is not None
    raise failure


def _last_try(call: Callable[[Model], T], model: Model) -> T:
    """One model with the full waiting time; nothing is left after it."""
    try:
        return retry_on_rate_limit(lambda: call(model))
    except Exception as exc:
        if _provider_failed(exc):
            log.error("llm.all_models_failed", models=[str(model)], exc_type=type(exc).__name__)
        raise
