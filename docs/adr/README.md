# Architecture Decision Records

One file per decision. Status values: Proposed, Accepted, Superseded by NNNN, Deprecated.
A decision changes only through a new ADR that supersedes the old one. V2_DESIGN.md §header:
"where they disagree on target design, [V2_DESIGN.md] wins until an ADR changes it".

| ADR | Title | Status | Date |
|---|---|---|---|
| [0001](0001-core-and-packs-monorepo.md) | Shared core + domain packs in one monorepo | Accepted | 2026-12-08 |
| [0002](0002-keep-react-vite.md) | Keep React + Vite (not Next.js) | Accepted | 2026-12-08 |
| [0003](0003-pgvector-over-faiss.md) | pgvector over FAISS; keyword search stays BM25 unless full-text is proven not worse | Accepted (keyword part conditional on P1-57) | 2026-12-08 |
| [0004](0004-litellm-gateway.md) | LiteLLM gateway for Groq + Claude | Accepted | 2026-12-08 |
| [0005](0005-keep-langsmith.md) | Keep LangSmith for LLM traces; OpenTelemetry for the rest | Accepted | 2026-12-08 |
| [0006](0006-redis-streams-events.md) | Redis Streams for the event bus | Accepted | 2026-12-08 |
| [0007](0007-servicenow-pdi.md) | ServiceNow Personal Developer Instance for ITSM/CMDB | Accepted | 2026-12-08 |
| [0008](0008-k3s-on-gcp-vm.md) | k3s on a GCP VM (not GKE Autopilot) | Accepted | 2026-12-08 |
| [0009](0009-hash-chained-audit-postgres.md) | Hash-chained audit table in Postgres | Accepted | 2026-12-08 |
| [0010](0010-neo4j-vendor-graph.md) | Neo4j for the vendor knowledge graph | Accepted | 2026-12-08 |

## Template

```markdown
# NNNN. Title
- Status: Proposed | Accepted | Superseded by NNNN
- Date: YYYY-MM-DD
- Deciders: owner
## Context
## Decision
## Consequences
## Alternatives considered
## Follow-up tasks
```
