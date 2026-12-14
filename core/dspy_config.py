"""DSPy LM configuration — call configure_dspy() once at app startup."""

import os

import dspy

from core.config import get_settings
from core.logging import configure_logging

configure_logging()  # importing DSPy replaced the redacting log setup

_cfg = get_settings()


def configure_dspy() -> None:
    """Configure the global DSPy LM from environment variables.

    Idempotent: returns immediately if an LM is already configured, so it is
    safe to call from module level in submodules (e.g. triage.py) and again
    from the FastAPI lifespan without double-configuring.

    LLM_PROVIDER (default: "groq"):
        - "groq"      → dspy.LM("groq/<GROQ_MODEL>")
        - "anthropic" → dspy.LM("anthropic/claude-sonnet-4-20250514")
        - "openai"    → dspy.LM("openai/<OPENAI_MODEL>", default gpt-4o-mini)
    """
    if dspy.settings.lm is not None:
        return

    provider: str = os.getenv("LLM_PROVIDER", "groq").lower()

    if provider == "groq":
        model = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")
        lm = dspy.LM(
            f"groq/{model}",
            api_key=os.getenv("GROQ_API_KEY", ""),
        )
    elif provider == "anthropic":
        lm = dspy.LM(
            _cfg.dspy_model,
            api_key=os.getenv("ANTHROPIC_API_KEY", ""),
        )
    elif provider == "openai":
        # Same model as core.llm.get_llm(), so triage and replies use one provider.
        lm = dspy.LM(
            f"openai/{_cfg.openai_model}",
            api_key=os.getenv("OPENAI_API_KEY", ""),
        )
    else:
        # Fallback: let DSPy raise a clear error rather than silently misconfiguring.
        raise ValueError(
            f"configure_dspy: unsupported LLM_PROVIDER={provider!r}. "
            "Choose from: groq, anthropic, openai"
        )

    dspy.configure(lm=lm)
