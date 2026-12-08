# 0005. Keep LangSmith for LLM traces; OpenTelemetry for the rest
- Status: Accepted
- Date: 2026-12-08

## Context
Every agent node is `@traceable` (`agents/intake_node.py:419`, `agents/knowledge_node.py:82`,
`agents/action_node.py:417`, `agents/escalation_node.py:21`), and the enterprise call is a tool span
(`agents/action_node.py:87`). The trace URL is saved on the ticket (`tickets.trace_url`). CLAUDE.md
requires tracing on every node. V2_DESIGN.md §5 adds OpenTelemetry → Grafana (metrics, Loki, Tempo).

## Decision
- LangSmith stays the system for LLM/agent traces (inputs, outputs, prompts, token use per node).
- OpenTelemetry instruments FastAPI, the worker, DB, Redis and MCP calls, and exports to Grafana Tempo/Loki/Prometheus.
- The two are joined by putting the LangSmith run id on the OTel span (attribute `langsmith.run_id`) and the OTel trace id in the event envelope's `trace_id`.
- Tracing never blocks: if LangSmith is down, runs continue (today's behaviour in `tracing/langsmith.py`).

## Consequences
- Two UIs. The approval card and incident view link to both.
- The free-tier trace limit must be checked before the public demo, and sampling may be needed.

## Alternatives considered
- **Langfuse (self-hosted).** Rejected for now: a migration with no new capability; revisit if LangSmith limits bite.
- **OTel GenAI semantic conventions only.** Rejected: weaker LLM-specific UI today.
