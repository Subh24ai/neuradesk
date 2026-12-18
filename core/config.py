"""Central configuration — every tuneable value in one place.

Each field maps to an environment variable of the same name (uppercase).
Settings are validated on first access and cached for the process lifetime.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

import core.logging  # noqa: F401 — every process that reads settings logs without secrets


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # ── LLM models ────────────────────────────────────────────────────────
    claude_model: str = "claude-sonnet-4-20250514"
    # Groq retired Llama-4 Scout (404 "model does not exist"); Qwen reads screenshots
    # and is available on the free tier. Override with GROQ_VISION_MODEL.
    groq_vision_model: str = "qwen/qwen3.8-27b"
    dspy_model: str = "anthropic/claude-sonnet-4-20250514"
    # Used for both triage (DSPy) and replies when LLM_PROVIDER=openai.
    openai_model: str = "gpt-4o-mini"

    # ── Timeouts (seconds) ────────────────────────────────────────────────
    enterprise_api_timeout: float = 10.0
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

    # ── Retry ─────────────────────────────────────────────────────────────
    action_retry_delays: list[float] = [1.0, 2.0, 4.0]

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
    # Bundled demo policies in rag/data/. Organisations upload their own policies;
    # the samples are only used for orgs that have uploaded nothing (demo mode).
    include_sample_kb: bool = True
    # When an org HAS uploaded docs but none match a ticket, answer from the
    # bundled sample policies anyway? Default False: escalate to a human rather
    # than answer an employee from a fictional policy.
    kb_sample_fallback: bool = False
    rag_stage_candidates: int = 10
    embed_model: str = "all-MiniLM-L6-v2"
    cross_encoder_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"

    # ── Agent routing ─────────────────────────────────────────────────────
    # Tickets whose triage/retrieval confidence falls below this never reach an
    # enterprise API — the action node escalates them to a human instead. Kept
    # in sync with the graph's post-action escalation router.
    escalation_confidence_threshold: float = 0.6
    # Leave requests longer than this many working days are routed to a person
    # instead of being recorded automatically (company leave allowances vary).
    max_auto_leave_days: int = 10

    # Systems a ticket may name: canonical name → other names for it. An action only
    # ever targets one of these. Override with RESOURCE_CATALOG (JSON).
    resource_catalog: dict[str, list[str]] = {
        "Adobe": ["Adobe Creative Cloud"], "Confluence": [], "Docker": [], "Excel": [], "Figma": [],
        "GitHub": [], "GitLab": [], "IntelliJ": [], "Jira": [], "Notion": [], "Outlook": [],
        "Postman": [], "Salesforce": [], "Slack": [], "Tableau": [],
        "Teams": ["Microsoft Teams", "MS Teams"], "VS Code": ["VSCode", "Visual Studio Code"],
        "Word": [], "Zoom": [], "VPN": ["corporate VPN", "company VPN"],
        "Finance shared drive": ["Finance drive", "Finance share"],
        "HR shared drive": ["HR drive"], "Marketing shared drive": ["Marketing drive"],
        "Production": ["prod", "production database", "prod database", "prod db"],
        "HR salary database": ["HR salary DB", "salary database", "HR database"],
        "AWS billing": ["AWS billing account", "AWS billing console"],
        "AWS": ["Amazon Web Services"], "Payroll": [],
    }

    # Access is default-deny: only these low-risk systems (catalogue names) are granted
    # without an administrator's approval. Override with AUTO_GRANT_RESOURCES (JSON).
    auto_grant_resources: list[str] = [
        "Confluence", "Excel", "Figma", "Jira", "Notion", "Outlook", "Postman", "Slack",
        "Teams", "Word", "Zoom",
    ]

    # ── Auth ──────────────────────────────────────────────────────────────
    token_expire_minutes: int = 480

    # ── Redis (queue, live timeline, shared rate limits) ──────────────────
    # May hold a password: never log it or return it from an endpoint.
    redis_url: str = "redis://localhost:6379/0"
    # Put in front of every key, for a Redis shared by several environments.
    redis_key_prefix: str = ""

    # ── Rate limits (off in development; /auth and ticket creation have stricter ones) ──
    rate_limit_per_ip: str = "600/minute"
    rate_limit_per_org: str = "3000/minute"

    # ── Health ────────────────────────────────────────────────────────────
    # Lets monitoring read /health/deep without an admin's session. Empty = admins only.
    internal_health_token: str = ""
    # Where the worker answers GET /health. Cloud Run sets PORT.
    worker_port: int = Field(default=8080, validation_alias=AliasChoices("WORKER_PORT", "PORT"))

    # ── Admin SSE ─────────────────────────────────────────────────────────
    admin_sse_queue_size: int = 64

    # ── Background jobs (also readable as env vars independently) ─────────
    # Tickets each server process runs at once. Always kept below the DB pool size
    # (DB_POOL_SIZE), so the API keeps connections for itself.
    worker_concurrency: int = 4
    # A ticket still queued ('pending') after this long means no worker has been
    # alive to run it; only then is it failed. Queued tickets are otherwise left
    # for the worker, however long a burst takes to drain.
    pending_ticket_max_age_seconds: int = 3600
    faiss_reload_poll_seconds: int = 30


@lru_cache
def get_settings() -> Settings:
    """Return the cached Settings singleton."""
    return Settings()
