# NeuraDesk v2 — Tech Stack

> 2026-12-08. Versions for existing components are taken from `pyproject.toml`, `frontend/package.json`,
> `docker-compose.yml` and `infra/Dockerfile`. Planned components say **pin at adoption**: the exact
> version is recorded by the task that adds them, never guessed here. Check current free-tier limits
> (ServiceNow PDI, Neo4j Aura, LangSmith, Groq) on each vendor's pricing page before relying on them.

| Layer | Component | Version | Status | Why | Alternative rejected | ADR |
|---|---|---|---|---|---|---|
| Language | Python | 3.11 (`pyproject.toml` `requires-python >=3.11,<3.12`; image `python:3.11-slim`) | Exists | Team standard; all deps support it | 3.12 (not pinned yet across deps) | — |
| API | FastAPI | 0.115.5 | Exists | Async, Pydantic v2, OpenAPI | Django REST (heavier) | — |
| API | Uvicorn | 0.32.1 | Exists | ASGI server | Gunicorn-only | — |
| Validation | Pydantic / pydantic-settings | 2.10.4 / ≥2.7.0 | Exists | Typed config + schemas | attrs | — |
| Agents | LangGraph | ≥1.2.0 | Exists | Typed state graphs, interrupts, checkpointer | CrewAI, AutoGen (less control over state) | 0001 |
| Agents | LangGraph Postgres checkpointer | pin at adoption | Optional today (`agents/graph.py:47`) → required | Pause/resume across approval | In-memory saver (lost on restart) | 0001 |
| LLM SDKs | langchain-core / -groq / -anthropic / -openai | ≥1.4.0 / ≥1.0.0 / ≥0.3.0 / ≥0.3.0 | Exists | Provider switch (`core/llm.py`) | Direct SDK calls everywhere | 0004 |
| LLM gateway | LiteLLM | pin at adoption | Planned | Routing small/large model, fallback chain, cache, per-request cost | Hand-written fallback; Vercel/other hosted gateways (vendor lock, data leaves) | 0004 |
| Models | Groq `openai/gpt-oss-20b` (default), Claude (planned via gateway) | model ids in config | Exists (Groq) | Fast and low cost for triage; Claude for planning | Single provider (single point of failure) | 0004 |
| Prompt optimisation | DSPy | 2.5.17 | Exists | Offline-compiled triage classifier | Hand-tuned few-shot | — |
| Embeddings | sentence-transformers `all-MiniLM-L6-v2` | sentence-transformers 3.3.1 | Exists | Small, CPU, open | Hosted embeddings (cost, network) | 0003 |
| Reranker | `cross-encoder/ms-marco-MiniLM-L-6-v2` | (same package) | Exists | Calibrated relevance; thresholds tuned on it | LLM rerank (slow, costly) | 0003 |
| Vector store | FAISS | faiss-cpu 1.9.0 | Exists → fallback | Fast local index | — | 0003 |
| Vector store | pgvector on PostgreSQL 16 | pin at adoption | Planned | One DB for data + vectors, org filters in SQL, backups | Pinecone/Weaviate (another service); keep FAISS (no tenancy, in-process) | 0003 |
| Lexical search | rank-bm25 (default); Postgres full-text only if the P1-57 eval is not worse | rank-bm25 0.2.2 | Exists (switch conditional) | BM25 is proven on this corpus; FTS would avoid the in-memory rebuild | Elasticsearch/OpenSearch (heavy) | 0003 |
| Relational DB | PostgreSQL | 16 (`postgres:16-alpine`, `docker-compose.yml:14`) | Exists | Durable, JSONB, pgvector | MySQL | — |
| ORM / migrations | SQLAlchemy / Alembic / psycopg2 | 2.0.36 / 1.14.0 / 2.9.10 | Exists | `mapped_column` style; versioned schema | Raw SQL | — |
| Knowledge graph | Neo4j (AuraDB free tier or container) | pin at adoption | Planned (Phase 3) | Cypher for vendor → subprocessor concentration | Graph in Postgres (recursive CTEs), Memgraph | 0010 |
| Events / cache | Redis (Streams + cache) | pin at adoption | Planned | Consumer groups, ack, pending re-claim, also rate-limit store | Pub/Sub (no replay), Kafka (heavy), Celery (task queue, not event log) | 0006 |
| ITSM / CMDB | ServiceNow Personal Developer Instance | instance release at adoption | Planned | Real REST API: incidents, CMDB, change records | Keep mocks (not real); Jira SM (no CMDB) | 0007 |
| Monitoring source | Prometheus + Alertmanager | pin at adoption | Planned | Standard alert webhooks | Cloud Monitoring alerts (less portable) | 0008 |
| Observability | OpenTelemetry → Grafana, Loki, Tempo | pin at adoption | Planned | Metrics, logs, traces in one UI | Cloud Logging only | 0005 |
| LLM tracing | LangSmith | langsmith ≥0.8.0 | Exists | Trace per node already (`tracing/langsmith.py`) | Langfuse, Phoenix | 0005 |
| Logging | structlog | 24.4.0 | Exists | JSON logs | stdlib logging | — |
| Auth | PyJWT / bcrypt | 2.9.0 / 4.2.0 | Exists | JWT + revocation, OTP | python-jose, passlib (unmaintained) | — |
| Rate limiting | slowapi | 0.1.9 | Exists | Per-route limits, Redis-backed option | Custom middleware | — |
| Tools protocol | MCP Python SDK | `mcp>=1.12,<1.13` | Exists (one server) → 6 servers | Standard tool interface for agents | Bespoke tool APIs | 0001 |
| Agent interop | A2A endpoints | in-repo (`api/a2a.py`) | Exists | External orchestrators | — | — |
| Doc parsing | pypdf / python-docx | ≥4.0.0 / ≥1.1.0 | Exists | KB upload today; vendor docs later | Unstructured (heavy) | — |
| Object storage | Google Cloud Storage | google-cloud-storage ≥2.18.0 | Exists, optional | Screenshots, uploads | Local disk | 0008 |
| Frontend | React / TypeScript / Vite / Tailwind | 18.3.1 / 5.7.2 / 6.0.11 / 3.4.17 | Exists | Existing SPA, fast builds | Next.js rewrite | 0002 |
| Frontend UI kit | shadcn/ui | pin at adoption | Planned | Accessible primitives, copy-in components | MUI (heavier theme) | 0002 |
| Frontend tests | Vitest + Testing Library; Playwright e2e | pin at adoption | Planned | Vite-native; real-browser flows | Jest; Cypress | 0002 |
| Backend tests | pytest / pytest-asyncio / pytest-httpx | 8.3.4 / 0.24.0 / 0.35.0 | Exists | Existing suite (count: PROGRESS.md metrics snapshot) | — | — |
| RAG eval | RAGAS / datasets | 0.2.9 / ≥2.0.0 | Exists | Faithfulness, relevancy | DeepEval | — |
| Lint / types | ruff / mypy | 0.8.6 / 1.13.0 | Exists (mypy not runnable yet, G1) | Fast lint; typing | flake8, pyright | — |
| Containers | Docker multi-stage image | `node:20-alpine` → `python:3.11-slim` (`infra/Dockerfile`) | Exists | Single image API+SPA | — | — |
| Runtime | k3s on one GCP Compute Engine VM + Helm | pin at adoption | Planned (Phase 2) | Real Kubernetes at VM cost; Ansible has real work | GKE Autopilot (higher cost, less to automate; upgrade path); stay on Cloud Run (no k8s) | 0008 |
| Today's runtime | GCP Cloud Run | — | Exists (demo reported broken) | Simple deploy | — | 0008 |
| IaC | Terraform | pin at adoption | Planned | All GCP resources declarative | Pulumi, console clicks | 0008 |
| Config mgmt | Ansible | pin at adoption | Planned | VM bootstrap, hardening, remediation playbooks | Shell scripts | 0008 |
| Scripts | PowerShell 7 (pwsh) | pin at adoption | Planned | Runbook scripts executed by the powershell MCP server | Bash only | 0001 |
| Secrets | GCP Secret Manager + External Secrets Operator | pin at adoption | Planned | No secrets in git or images | Sealed Secrets, env files | 0008 |
| Audit | Hash-chained table in Postgres | — | Planned (JSON-lines today, `services/audit_log.py`) | Tamper-evident, queryable, in UI | Immudb, cloud audit logs | 0009 |
| CI/CD | GitHub Actions (+ Trivy, gitleaks) | — | Exists (pytest + ruff, `.github/workflows/ci.yml`) | Already used | — | — |
| Repo | Monorepo: `core/` + `packs/*` | — | Planned | Shared code, one CI, atomic refactors | Separate repos per pack | 0001 |
