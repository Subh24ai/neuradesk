"""Central configuration — every tuneable value in one place.

Each field maps to an environment variable of the same name (uppercase).
Settings are validated on first access and cached for the process lifetime.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # development or production. Production refuses unsafe settings (see _safe_for_production).
    app_env: str = "development"
    # Pretend to carry out actions with the mock IT/HR system (services/enterprise_api.py), for
    # demos and tests. Off → an organisation without its own system gets a person instead.
    demo_mode: bool = False

    # ── LLM models ────────────────────────────────────────────────────────
    claude_model: str = "claude-sonnet-4-20250514"
    # Groq retired Llama-4 Scout (404 "model does not exist"); Qwen reads screenshots
    # and is available on the free tier. Override with GROQ_VISION_MODEL.
    groq_vision_model: str = "qwen/qwen3.8-27b"
    dspy_model: str = "anthropic/claude-sonnet-4-20250514"
    # Used for both triage (DSPy) and replies when LLM_PROVIDER=openai.
    openai_model: str = "gpt-4o-mini"
    # Backup models, tried in order when the main one fails: "provider:model" separated
    # by commas, e.g. "groq:openai/gpt-oss-120b,openai:gpt-4o-mini". Unset → a second
    # Groq model when LLM_PROVIDER=groq. Empty → no backup. Entries without an API key
    # are ignored.
    llm_fallback_models: str | None = None

    # ── AI usage per organisation ─────────────────────────────────────────
    # Tokens one organisation may use per day (UTC); after that its tickets go to a
    # person. 0 → no limit. One ticket uses roughly 2,000 to 4,000 tokens. Change it
    # for a single organisation with scripts/set_usage_limit.py.
    org_daily_token_limit: int = 100_000
    # The same for AI requests (a ticket makes about 2). 0 → no limit. Worth setting when the
    # provider limits requests: Groq's free plan allows about 100 per day and model.
    org_daily_request_limit: int = 0

    # ── Timeouts (seconds) ────────────────────────────────────────────────
    enterprise_api_timeout: float = 10.0
    # One AI call. A model that doesn't answer in time counts as failed.
    llm_timeout: float = 30.0
    email_smtp_timeout: int = 15
    slack_webhook_timeout: float = 5.0
    # Preserve the historical env var name the code read directly before the
    # Settings consolidation (field name alone would map to A2A_QUERY_TIMEOUT).
    a2a_query_timeout: int = Field(
        default=30, validation_alias="A2A_QUERY_TIMEOUT_SECONDS"
    )
    a2a_max_concurrent_subscriptions: int = 10
    # Preserve historical env var name (field name alone → GRAPH_EXECUTION_TIMEOUT).
    graph_execution_timeout: int = Field(
        default=120, validation_alias="GRAPH_EXECUTION_TIMEOUT_SECONDS"
    )

    # How many tickets one server process works on at once when no browser is watching
    # them (API clients, closed tabs). Watched tickets go first.
    background_ticket_concurrency: int = Field(default=5, ge=1)
    # All tickets one server process works on at once; more wait their turn as "pending".
    max_tickets_at_once: int = Field(default=10, ge=1)
    # On shutdown, how long tickets in work may take to finish. Keep it plus uvicorn's
    # --timeout-graceful-shutdown below what the host allows (30 seconds on ECS).
    shutdown_grace_seconds: float = 20.0

    # ── Retry ─────────────────────────────────────────────────────────────
    action_retry_delays: list[float] = [1.0, 2.0, 4.0]
    # Longest total wait (seconds) per LLM call while the provider answers "too many
    # requests". A ticket makes a few calls, so keep it well below the graph timeout.
    llm_rate_limit_max_wait: float = 25.0
    # The same, while a backup model is available.
    llm_fallback_after: float = 4.0

    # ── RAG ───────────────────────────────────────────────────────────────
    # Minimum cross-encoder score for "the KB has a real answer". Note: the
    # ms-marco cross-encoder returns raw logits (roughly -10..+10), not 0–1
    # probabilities — on-topic passages typically score > 1.
    rag_score_threshold: float = 0.35
    # Passages scoring between this floor and rag_score_threshold are not thrown
    # away: the reranker scores conversational questions ("I'm sick today, what do
    # I do?") low even when the passage answers them. The LLM checks those and
    # answers NOT_COVERED when they don't. On the labelled sample set, every
    # unanswerable question scored at or below -8.55 and 19/20 answerable ones
    # above -9 (tests/eval_kb_coverage.py).
    rag_verify_floor: float = -9.0
    # Bundled made-up policies in rag/data/. Only with DEMO_MODE, and only for orgs that
    # have uploaded nothing: real employees must never get an answer from them.
    include_sample_kb: bool = True
    # When an org HAS uploaded docs but none match a ticket, answer from the
    # bundled sample policies anyway? Default False: escalate to a human rather
    # than answer an employee from a fictional policy.
    kb_sample_fallback: bool = False
    rag_stage_candidates: int = 10
    # Finds passages by meaning. Chosen by measuring (tests/test_large_handbook.py): it found
    # clearly more reworded questions than all-MiniLM-L6-v2 and bge. After a change, documents
    # are embedded again by scripts/migrate_db.py or when they are next needed.
    embed_model: str = "all-mpnet-base-v2"
    cross_encoder_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"

    # ── Agent routing ─────────────────────────────────────────────────────
    # Tickets whose triage/retrieval confidence falls below this never reach an
    # enterprise API — the action node escalates them to a human instead. Kept
    # in sync with the graph's post-action escalation router.
    escalation_confidence_threshold: float = 0.6
    # The most working days of leave an admin may let through without approval.
    max_auto_leave_days: int = 10

    # ── Auth ──────────────────────────────────────────────────────────────
    token_expire_minutes: int = 480
    # Wrong passwords in a row for one email address before sign-in pauses for it.
    login_max_attempts: int = 10
    login_lock_minutes: int = 15

    # ── Per-organisation IT/HR systems ────────────────────────────────────
    # May an organisation's own API address be http:// or on a private network?
    # None → allowed in development, refused when APP_ENV=production.
    allow_private_org_urls: bool | None = None

    # ── Database ──────────────────────────────────────────────────────────
    # PostgreSQL row-level security: auto (on when possible), required (refuse to start
    # without it) or off. See api/row_security.py.
    db_row_security: Literal["auto", "required", "off"] = "auto"

    # ── Audit log and error alerts ────────────────────────────────────────
    # Days to keep audit log entries (0 → forever).
    audit_retention_days: int = 365
    # Where errors are reported to whoever runs NeuraDesk (empty → nowhere).
    alert_email: str = ""
    alert_slack_webhook_url: str = ""
    # The same error is reported at most once in this many minutes.
    alert_repeat_minutes: int = 15

    # ── Tracing ───────────────────────────────────────────────────────────
    # LangSmith gets IDs, category, status, timings and token counts only. True also sends
    # ticket texts, screenshots, emails and documents: for debugging with invented data.
    trace_content: bool = False

    # ── Admin SSE ─────────────────────────────────────────────────────────
    admin_sse_queue_size: int = 64

    # ── WebSocket ticket poll ─────────────────────────────────────────────
    ticket_poll_attempts: int = 10
    ticket_poll_interval: float = 0.2

    # ── Background jobs (also readable as env vars independently) ─────────
    stale_ticket_poll_seconds: int = 60
    # A ticket still queued ('pending') after this long means no worker has been
    # alive to run it; only then is it failed. Queued tickets are otherwise left
    # for the worker, however long a burst takes to drain.
    pending_ticket_max_age_seconds: int = 3600
    # How long after it was closed an employee can reopen a ticket.
    reopen_days: int = Field(default=30, ge=0)
    # A ticket is closed when the employee doesn't answer NeuraDesk's question for this long.
    details_days: int = Field(default=7, ge=1)

    @property
    def samples_allowed(self) -> bool:
        """May the made-up sample policies answer?"""
        return self.include_sample_kb and self.demo_mode

    @model_validator(mode="after")
    def _safe_for_production(self) -> Settings:
        """Refuse to start when real people would be told that pretended actions happened."""
        if self.app_env == "production" and self.demo_mode:
            raise ValueError("DEMO_MODE only pretends to carry out actions, so it can't be used with "
                             "APP_ENV=production. Remove it and connect a real IT/HR system in Settings.")
        return self


@lru_cache
def get_settings() -> Settings:
    """Return the cached Settings singleton."""
    return Settings()
