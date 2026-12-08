# 0004. LiteLLM gateway for Groq + Claude
- Status: Accepted
- Date: 2026-12-08

## Context
`core/llm.py` and `core/dspy_config.py` pick one provider from `LLM_PROVIDER` with no fallback. The
README lists "Groq single point of failure" as a known limit. When Groq retired a model, every
ticket escalated as `unknown`. There's no per-request token or cost record. V2_DESIGN.md §5 asks for
routing (small model for triage, large for planning), caching, a fallback chain and per-request cost.

## Decision
Use LiteLLM, as a library first and as a proxy if several services need it, behind a core
`llm` client:
- Named routes such as `triage`, `answer`, `plan`, `extract`, `judge`, each with an ordered model list (Groq first where suitable, Claude as fallback or for planning). The model ids live in config, not code.
- Response cache in Redis for deterministic calls (temperature 0).
- Every call writes an `llm_calls` row: tokens, cost from the gateway's price table, latency, cache hit, `prompt_version_id`.
- A daily token cap per org (Redis counter); when it's exceeded, the call degrades to escalation instead of failing open.
- DSPy uses the same route names through `dspy.LM` pointed at the gateway.

## Consequences
- A provider outage becomes a fallback, not an escalation storm.
- Cost per incident or ticket becomes measurable (a PRD metric).
- One more moving part. If the proxy is used, it needs a health check and its own secrets.

## Alternatives considered
- **Hand-written fallback in `core/llm.py`.** Rejected: re-implements routing, retries and price tables.
- **Hosted third-party gateways.** Rejected: prompts leave our infra, and vendor lock-in.

## Follow-up tasks
P1 LLM gateway tasks (client + routes, `llm_calls` table, token cap).
