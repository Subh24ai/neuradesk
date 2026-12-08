# 0010. Neo4j for the vendor knowledge graph
- Status: Accepted
- Date: 2026-12-08

## Context
The Vendor-risk pack (V2_DESIGN.md §4 step 4) stores Vendor → Service → DataType, Vendor → Subprocessor
and Vendor → Certification facts, and must surface shared subprocessors as concentration risk. These are
multi-hop relationship queries, which a graph database expresses directly.

## Decision
- Use Neo4j (AuraDB free tier or a container in k3s; check current Aura limits at adoption). The schema is in DATA_MODEL.md §2.
- Postgres stays the system of record (`vendors`, `documents`, `chunks`, `findings`); the graph is a projection, rebuildable by a job.
- Every node and edge carries `org_id` and provenance (`source_chunk_id`, `page`). Queries always filter by org.
- Access goes through a core `kg` client so a pack never talks to the driver directly.

## Consequences
- One more datastore to secure and back up. If Aura's free tier pauses idle databases, the copilot degrades to Postgres-only answers.

## Alternatives considered
- **Graph in Postgres (recursive CTEs / Apache AGE).** Simpler ops, but a weaker demonstration and Cypher tooling is lost. Kept as the fallback if Aura is unavailable.
- **Memgraph.** Rejected: smaller ecosystem.
