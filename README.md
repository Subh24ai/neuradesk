# NeuraDesk

**Production-grade agentic IT/HR service platform — multi-agent AI that autonomously resolves enterprise tickets**

[![Python 3.11](https://img.shields.io/badge/python-3.11-blue)](https://python.org)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Tests](https://img.shields.io/badge/tests-250%20passing-brightgreen)](tests/)

## Live Demo
Live demo: offline during the v2 rebuild

---

## What It Does

Enterprise IT/HR teams spend 60–80% of their time on repetitive tickets — password resets, access provisioning, leave approvals, incident creation — that follow predictable patterns. The bottleneck is not intelligence; it is routing, context retrieval, and safe execution at scale.

NeuraDesk routes every incoming ticket through four specialized LangGraph agents: an Intake Agent that classifies intent with a DSPy-optimized classifier, a Knowledge Agent that retrieves relevant articles via hybrid FAISS + BM25 retrieval with cross-encoder reranking, an Action Agent that executes enterprise API calls behind an explicit confirmation gate for destructive operations, and an Escalation Agent that hands off unresolved tickets with full state attached.

## Architecture

The system runs as two services. The **API** accepts requests and never runs an agent or an LLM. The **worker** runs the agents. They are joined by a Postgres outbox and Redis Streams, so a ticket is never lost if Redis or the worker goes down.

```mermaid
flowchart TD
    EMP([Employee<br/>role: member]) & ADM([Admin<br/>role: admin]) -->|HTTPS · JWT| WEB[Web app<br/>React · TypeScript · Vite]
    EXT([External agents]) -.->|A2A HTTP/SSE| API
    WEB -->|REST · rate-limited in Redis| API[API · FastAPI<br/>auth · tickets · admin · audit · DLQ · health]

    API -->|"one transaction:<br/>ticket + audit event + outbox"| PG[(PostgreSQL 16<br/>tenants by org_id · hash-chained audit)]
    PG -->|outbox relay| RS[(Redis Streams<br/>queue · dead letters)]
    RS -->|lease · ack after commit| WK

    subgraph WK[Worker · python -m worker]
        B[Intake<br/>DSPy triage · Groq vision] --> C[Knowledge<br/>FAISS + BM25 + cross-encoder]
        C --> D[Action<br/>confirmation gate for destructive actions]
        B & C & D -->|unsafe · unclear · someone else's account| F[Escalation]
    end

    WK -->|state, audit| PG
    WK -->|LLM calls| LLM[Groq · Anthropic · OpenAI]
    D -->|idempotency key| ENT[Enterprise APIs<br/>ITSM · HR · IAM]
    F -->|handoff| HUM([Human queue<br/>email · Slack])
    WK -.->|live events · Redis pub/sub| API
    API -.->|WebSocket timeline · SSE admin feed| WEB
    KB[[mcp_server.py]] -.->|MCP stdio| CD([Claude Desktop])
```

**Key:**
- Solid arrows — the path a ticket takes
- Dashed arrows — live updates and external protocol surfaces

A worker that crashes mid-ticket is recovered by the reconciler. Messages that keep failing go to the dead-letter queue, where an admin can retry them with their original idempotency key.

| Agent | Role |
|---|---|
| **Intake** | DSPy-optimized classifier — assigns category, intent, priority, and confidence score |
| **Knowledge** | Hybrid retrieval: FAISS semantic search + BM25 lexical search + cross-encoder reranking |
| **Action** | Executes ITSM/HR API calls; blocks destructive operations until explicitly confirmed |
| **Escalation** | Routes to the correct support tier with complete agent context attached |

## Stack

| Layer | Technology |
|---|---|
| Orchestration | LangGraph 1.2, typed `TicketState` |
| RAG | FAISS + rank-bm25 + sentence-transformers cross-encoder |
| Prompt optimization | DSPy 2.5 |
| LLM | Groq (`openai/gpt-oss-20b`) — swappable via `LLM_PROVIDER` env var (Anthropic/OpenAI supported) |
| Tracing | LangSmith — every node is a named span |
| API | FastAPI 0.115, WebSocket streaming, structlog |
| Auth | JWT (PyJWT) + bcrypt, 8-hour sessions |
| Database | PostgreSQL, SQLAlchemy 2.0 `mapped_column` |
| Queue | Postgres outbox → Redis Streams (consumer groups, leases, dead-letter queue) |
| Audit | Hash-chained `audit_events` (SHA-256), verify and CSV export at `/v2/audit` |
| Cloud | GCP Cloud Run, Docker, docker-compose |
| Testing | pytest, RAGAS evaluation suite |

## Key Features

- ✅ Multi-agent orchestration with LangGraph — 4 nodes, typed `TicketState`, conditional routing
- ✅ Hybrid RAG — FAISS semantic + BM25 lexical + cross-encoder reranking
- ✅ DSPy-optimized ticket classifier with offline prompt compilation
- ✅ Multimodal input — plain text and base-64 encoded screenshots
- ✅ A2A protocol endpoint on the Knowledge Agent (agent-to-agent interop)
- ✅ Production safety — destructive actions gated behind explicit confirmation; **every** enterprise action targets only the authenticated submitter (identity comes from the JWT, never from free-text in the ticket), and cross-user requests escalate to a human
- ✅ Pre-action safety gate — low-confidence, injected, or off-topic tickets escalate **before** any enterprise API call, never after
- ✅ Auto-escalation with complete agent state forwarded to the human queue
- ✅ LangSmith tracing on every node — no silent agent execution
- ✅ JWT auth + session management (GET /auth/sessions, remote revocation), OTP brute-force lockout, JSON-lines audit log, structured errors
- ✅ RAGAS evaluation suite with CI enforcement on faithfulness and answer relevance
- ✅ Prompt injection guard — detects `system:`, role-override, and jailbreak patterns; caps confidence to 0.3, which the pre-action gate converts into a safe escalation before any action runs

## Quickstart

**Prerequisites:** Python 3.11, Node.js 20+, Docker with Compose, and a [Groq API key](https://console.groq.com/keys) for real triage.

**1. One-time setup**
```bash
git clone https://github.com/Subh24ai/neuradesk.git
cd neuradesk

python3.11 -m venv .venv && source .venv/bin/activate
make install                          # locked versions, checked by hash
cd frontend && npm install && cd ..

cp .env.example .env
# Required: GROQ_API_KEY, ENTERPRISE_API_SECRET, API_SECRET_KEY
# Optional: A2A_API_KEY (only needed to expose the agent-to-agent endpoints)
```

> New to the codebase? See **[DEVELOPMENT.md](DEVELOPMENT.md)** for the full dev
> workflow, architecture internals, testing, and database migrations.

**2. Start Postgres and Redis** (keep the `DATABASE_URL` from `.env.example`; no other database is supported)
```bash
docker compose up -d --wait db redis
```

**3. Run it — four terminals, each from the repo root**
```bash
# Terminal 1 — mock enterprise APIs (port 8001)
source .venv/bin/activate
uvicorn services.enterprise_api:app --port 8001

# Terminal 2 — backend (port 8000). The migrate step is safe to run every time.
source .venv/bin/activate
python -m scripts.migrate_db && uvicorn api.main:app --reload --port 8000

# Terminal 3 — worker: runs the agents
source .venv/bin/activate
python -m worker

# Terminal 4 — frontend (port 3000)
cd frontend && npm run dev
```
Both Python services read `ENTERPRISE_API_SECRET` from `.env`, so they always match — don't override it on the command line.

**4. Use it:** open **http://localhost:3000** and create an organization (you become its admin). With no SMTP configured, no email is sent — on the "Check your email" screen click **"Dev mode — click to reveal OTP"** and type the 6-digit code. Then submit a ticket such as *"I forgot my password"*.

**Try every agent:** upload the four sample policies in [`samples/knowledge_base/`](samples/knowledge_base/) (Admin → Knowledge) and follow the ticket list in its [README](samples/knowledge_base/README.md).

**Everything in Docker instead** (Postgres, Redis, migrations, backend, worker, mock APIs and frontend):
```bash
make dev        # creates .env from .env.example if you have none; stop with: make down
```
Then open http://localhost:3000. If a port is taken, set another one, for example `API_PORT=8100 make dev` (see the top of `docker-compose.yml`).

**Troubleshooting:** `http proxy error … ECONNREFUSED` in the frontend terminal means the backend (Terminal 2) isn't running. Check Terminal 2 for errors — usually the database in `DATABASE_URL` isn't reachable.

**Submit your first ticket:**
```bash
# Step 1 — register. With no SMTP configured, the OTP is returned inline as
# "dev_otp" (dev convenience only). Capture it with jq:
OTP=$(curl -s -X POST http://localhost:8000/auth/register \
  -H "Content-Type: application/json" \
  -d '{"email": "you@company.com", "password": "testpass123", "first_name": "Ada", "last_name": "Lovelace", "org_name": "Acme Inc"}' | jq -r .dev_otp)

# Step 2 — verify the OTP to activate the account and get an 8-hour JWT:
TOKEN=$(curl -s -X POST http://localhost:8000/auth/verify-otp \
  -H "Content-Type: application/json" \
  -d "{\"email\": \"you@company.com\", \"otp\": \"$OTP\"}" | jq -r .access_token)

curl -s -X POST http://localhost:8000/tickets \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"text": "I forgot my password"}' | jq .
```

## Command Reference

All commands run from the repo root (`neuradesk/`) unless noted.

**Every day — start the app (4 terminals)**
```bash
# First, Postgres and Redis (they run in the background until you stop them)
docker compose up -d --wait db redis

# Terminal 1 — mock enterprise APIs (port 8001)
source .venv/bin/activate
uvicorn services.enterprise_api:app --port 8001

# Terminal 2 — backend (port 8000)
source .venv/bin/activate
python -m scripts.migrate_db && uvicorn api.main:app --reload --port 8000

# Terminal 3 — worker: runs the agents
source .venv/bin/activate
python -m worker

# Terminal 4 — frontend (port 3000)
cd frontend && npm run dev
```
Open **http://localhost:3000**.

**Stop the app**
```bash
# Ctrl + C in Terminals 1–4, then:
docker compose stop db redis          # stop Postgres and Redis; your data is kept
```

**Or everything in Docker (one command instead of the 4 terminals)**
```bash
make dev                              # Postgres, Redis, migrations, backend, worker, mock APIs, frontend
make down                             # stop it all; the database volume is kept
```
Stop Terminals 1–4 first, or their ports clash with the containers.

**After `git pull` (new code)**
```bash
source .venv/bin/activate
make install                          # new Python dependencies
(cd frontend && npm install)          # new frontend dependencies
python -m scripts.migrate_db          # bring the database schema up to date
```
Then restart Terminals 1–4.

**Database**
```bash
docker compose up -d --wait db redis  # start Postgres and Redis
docker ps                             # neuradesk-db-1 and neuradesk-redis-1 should be "(healthy)"
python -m scripts.migrate_db          # safe for empty, old or current databases
alembic current                       # which migration the database is at
```
**Check it's working**
```bash
curl http://localhost:8000/health        # backend is running
curl -H "Authorization: Bearer $TOKEN" http://localhost:8000/health/deep   # database, Redis, queue and worker (admin token)
curl http://localhost:8001/docs          # mock enterprise API is running
```

**Tests and code quality**
```bash
make check                            # everything CI runs: lint, types, tests, frontend
make test                             # backend tests on a throwaway Postgres (no API key needed)
make lint                             # ruff
make typecheck                        # mypy per package; fails on any new error
make frontend                         # TypeScript check and production build
python tests/eval_rag.py              # RAGAS quality eval (needs GROQ_API_KEY)
python tests/load_test.py             # load test (start Terminals 1–3 first)
```

**Troubleshooting**
| Symptom | Fix |
|---|---|
| Frontend shows `http proxy error … ECONNREFUSED` | Backend (Terminal 2) isn't running — check it for errors |
| Backend hangs or fails at `migrate_db` | Database unreachable: run `docker ps`; restart Docker Desktop |
| `DATABASE_URL must be a Postgres URL` | SQLite is no longer supported: copy `DATABASE_URL` from `.env.example` |
| `column … does not exist` errors | Run `python -m scripts.migrate_db` |
| Tickets stay "pending" | The worker (Terminal 3) or Redis isn't running |
| Worker exits with `worker.refused_to_start` | The compiled triage classifier didn't load. Set `APP_ENV=development` in `.env` to run without it locally |
| Every ticket escalates as "unknown" | Groq model retired or key invalid — check Terminal 3 logs for `404`/`401` |
| `Address already in use` | Another process uses the port: `lsof -i :8000` then stop it |

## Project Structure

```
neuradesk/
├── agents/              # LangGraph nodes and typed TicketState
│   ├── state.py         # Single TypedDict threaded through every node
│   ├── graph.py         # Wiring, conditional routing, entry point
│   ├── intake_node.py   # Category · intent · priority · confidence
│   ├── knowledge_node.py# FAISS + BM25 retrieval + cross-encoder reranking
│   ├── action_node.py   # Enterprise API dispatch + destructive-action gate
│   └── escalation_node.py # Human handoff with full state
├── api/                 # FastAPI app — auth, ticket routes, WebSocket stream, admin SSE
├── worker/              # Runs the agents from the queue (python -m worker)
├── events/              # Message formats, outbox, Redis Streams
├── audit/               # Hash-chained audit log
├── core/                # Database models, logging, rate limits, LLM factory, DSPy config, security (injection guard)
├── notifications/       # Slack incoming-webhook alerts
├── storage/             # GCS image upload utility
├── services/            # Mock ITSM/HR endpoints + async JSON-lines audit log
├── rag/                 # Retriever (FAISS + BM25 + cross-encoder)
├── dspy_modules/        # DSPy signatures and compiled classifiers
├── tracing/             # LangSmith @traceable helpers, trace URL utilities
├── tests/               # pytest suite — agents, API, RAG, security
├── infra/               # Dockerfiles for the API and the worker
├── Makefile             # dev, test, lint, typecheck, check, migrate
└── docker-compose.yml   # PostgreSQL · Redis · backend · worker · enterprise mock API
```

## API Reference

### Main API — port 8000

| Method | Endpoint | Auth | Description |
|---|---|---|---|
| `POST` | `/auth/register` | — | Create account, sends OTP email; returns dev_otp hint when SMTP unset |
| `POST` | `/auth/verify-otp` | — | Verify OTP code — returns 8-hour JWT access_token |
| `POST` | `/auth/login` | — | Login, returns 8-hour JWT |
| `POST` | `/tickets` | JWT | Create a pending ticket, which a worker picks up. Accepts an `Idempotency-Key` header |
| `GET` | `/tickets/` | JWT | Last 20 tickets for the authenticated user |
| `GET` | `/tickets/{id}` | JWT | Full ticket state by ID |
| `WS` | `/ws/{ticket_id}` | — | Stream per-node status events in real time |
| `POST` | `/tickets/{id}/confirm-action` | JWT | Execute a confirmed destructive action — resumes from the original triage (never re-classifies) |
| `POST` | `/tickets/{id}/cancel` | JWT | Cancel a destructive action (routes to escalation) |
| `GET` | `/auth/sessions` | JWT | List active sessions for the current user |
| `DELETE` | `/auth/sessions/{jti}` | JWT | Revoke a session by JTI (remote sign-out) |
| `GET` | `/admin/stream` | JWT (query) | SSE stream of ticket events (admin) — durable, DB-backed, correct across multiple workers |
| `GET` | `/health` | — | Liveness probe: `{"status": "ok"}` |
| `GET` | `/health/deep` | Admin JWT or internal token | Database, Redis, queue age and worker heartbeat; 503 if any isn't OK |
| `GET` | `/v2/audit/events`, `/v2/audit/verify`, `/v2/audit/export.csv` | Admin JWT | Your organisation's audit log, its integrity check and a CSV export |
| `GET` | `/v2/dlq` | Admin JWT | Tickets the worker gave up on |
| `POST` | `/v2/dlq/{id}/retry` | Admin JWT | Queue one of them again |
| `GET` | `/.well-known/agent.json` | — | A2A Agent Card |
| `POST` | `/tasks/send` | — | A2A synchronous knowledge-retrieval task |

### Enterprise Mock API — port 8001

All endpoints require `Authorization: Bearer <ENTERPRISE_API_SECRET>` and append to `services/audit.jsonl`.

| Method | Endpoint | Destructive | Description |
|---|---|---|---|
| `POST` | `/itsm/reset-password` | ✅ | Generate temporary password |
| `POST` | `/itsm/provision-access` | ✅ | Grant resource role |
| `POST` | `/hr/approve-leave` | — | Approve leave request |
| `POST` | `/itsm/create-incident` | — | Open incident record |
| `POST` | `/itsm/notify-manager` | — | Email reporting manager |
| `POST` | `/iam/revoke-access` | ✅ | Remove user's existing access to a resource |
| `POST` | `/iam/lock-account` | ✅ | Disable/suspend a user's account |
| `POST` | `/iam/delete-account` | ✅ | Permanently delete a user account (requires confirm=true) |

## MCP Interface

NeuraDesk ships an [MCP](https://modelcontextprotocol.io) tool server
(`mcp_server.py`) that exposes a read-only slice of the platform to MCP clients
such as Claude Desktop over **stdio**. It reuses the same hybrid retriever,
database, and category taxonomy as the agent graph. Being stdio (client-launched
and local), it carries no bearer auth — unlike the HTTP A2A and enterprise APIs.

| Tool | Parameters | Description |
|---|---|---|
| `search_knowledge` | `query`, `org_id` | Hybrid FAISS + BM25 + cross-encoder search over the global KB merged with an org's private docs; returns the top 3 chunks |
| `get_ticket_status` | `ticket_id` | Current status, category, resolution, and escalation details for a ticket |
| `resolve_ticket_info` | `category` | Top 3 knowledge-base resolution steps for a ticket category (retrieval-only) |
| `list_ticket_categories` | — | All supported ticket categories with descriptions |

**Run it (stdio):**
```bash
python mcp_server.py
```
The server reads `DATABASE_URL` from the environment — point it at the same
database the API uses.

**Use with Claude Desktop**

Add this to `claude_desktop_config.json` (macOS:
`~/Library/Application Support/Claude/claude_desktop_config.json`). The snippet
uses absolute paths — replace every `/ABS/PATH/` placeholder with your own
virtualenv Python and repo paths:

```json
{
  "mcpServers": {
    "neuradesk": {
      "command": "/ABS/PATH/neuradesk/.venv/bin/python",
      "args": ["/ABS/PATH/neuradesk/mcp_server.py"],
      "env": {
        "DATABASE_URL": "postgresql://neuradesk:neuradesk@localhost:5432/neuradesk"
      }
    }
  }
}
```

Restart Claude Desktop, then the four tools appear under the MCP (🔌) menu. Try
"What ticket categories does NeuraDesk support?" or "Search the knowledge base
for VPN setup."

## Benchmarks

| Metric | Value |
|---|---|
| Ticket resolution latency (P50) | 4.28s (Groq LLM) |
| Ticket resolution latency (P95) | 4.71s (Groq LLM) |
| Concurrent users tested | 10 (3 workers) |
| Success rate | 100/100 |
| RAG faithfulness score (RAGAS)        | 1.000 (10-question eval, llama-3.1-8b-instant judge) |
| RAG answer relevancy (RAGAS)          | 0.439 (10-question eval, llama-3.1-8b-instant judge) |
| DSPy classifier accuracy — zero-shot  | 92.6% (25/27) |
| DSPy classifier accuracy — compiled   | 96.3% (26/27) |

Figures above were measured with Groq `llama-3.3-70b-versatile` / `llama-3.1-8b-instant`, which Groq has since retired. The default is now `openai/gpt-oss-20b`, which scored **27/27 (100%)** on the same 27-ticket triage validation set (Nov 2026); latency and RAGAS figures still need re-measuring on the new model. See [BENCHMARKS.md](BENCHMARKS.md) for the original breakdown.

## Known Limitations

### Fixed in v1.1

| Issue | Fix |
|---|---|
| ✅ No escalation notifications | Email + Slack alerts fire from `escalation_node` |
| ✅ Destructive actions unconfirmable from UI | Confirm/cancel flow via `POST /tickets/{id}/confirm-action` |
| ✅ FAISS not updated on KB upload | Org docs are loaded per ticket from the DB (never added to the shared index — keeps orgs isolated) |
| ✅ JWT not revocable | `TokenBlocklist` table — every authenticated request checked |
| ✅ Images not persisted after upload | GCS upload utility; URL stored in `tickets.image_url` |
| ✅ No admin real-time push | SSE stream at `GET /admin/stream` with per-org queue |
| ✅ WebSocket no reconnect logic | Exponential backoff (1 s / 2 s / 4 s) + fetch on reconnect |
| ✅ No Slack notifications on escalation | Slack incoming-webhook via `notifications/slack.py` |

### Fixed in v1.2

| Issue | Fix |
|---|---|
| ✅ Hardcoded false `<2s` stat in UI | Updated to `~4s` to match BENCHMARKS.md P50 |
| ✅ No prompt injection filter | `core/security.py` — 7 patterns, confidence capped to 0.3, 13 tests |
| ✅ RAG threshold disabled (0.0) | Threshold set to 0.35; off-topic tickets now escalate instead of hallucinating |
| ✅ Mock sessions in Account panel | Real `GET /auth/sessions` + `DELETE /auth/sessions/{jti}` endpoints wired to UI |
| ✅ Docker inter-container env var mismatch | `ENTERPRISE_API_URL` → `ENTERPRISE_API_BASE_URL` across codebase |
| ✅ GCP deployment | v1 ran on Cloud Run; offline during the v2 rebuild |

### Fixed in v1.3 (security & correctness hardening)

| Issue | Fix |
|---|---|
| ✅ Action target set from free-text email (broken authorization) | Enterprise `user_id` always comes from the JWT; cross-user requests escalate to a human |
| ✅ Guardrails ran *after* the irreversible action | `action_node` escalates on low confidence / injection **before** any API call |
| ✅ `confirm-action` re-classified the ticket (could execute a different op) | Replays from the original triage — `intake_node` short-circuits, no LLM re-triage |
| ✅ Docker image baked in `.env`, DB, and PII backups | `.dockerignore` added (tracked), mirrors `.gcloudignore` |
| ✅ Admin SSE broke silently with >1 web worker | Durable `admin_events` table; every stream polls it — correct across all workers |
| ✅ OTP brute-forceable (no lockout) | Per-account attempt counter locks the code after 5 wrong guesses; constant-time compare |
| ✅ Software entity matched substrings (`word` inside `password`) | Word-boundary matching |
| ✅ App refused to boot without `A2A_API_KEY` | Key is now checked per-request; unconfigured A2A endpoints return 503 |
| ✅ Org-uploaded policies ignored past page 1 / overridden by sample policies | Uploads are chunked per paragraph; an org's own documents are authoritative over the bundled samples |
| ✅ Groq retired `llama-3.3-70b-versatile` (every ticket escalated as `unknown`) | Default model is now `openai/gpt-oss-20b` (27/27 on the triage validation set) |
| ✅ `alembic upgrade head` could not build or repair a database | `python -m scripts.migrate_db` handles empty, versioned and unversioned databases |
| ✅ Ticket processing coupled to the browser WebSocket | Background worker processes every ticket; the WebSocket only streams the live timeline |
| ✅ Confirming a destructive action crashed (`No synchronous function provided to "action_node"`) | Confirm runs the async graph through the shared processing path; atomic claim prevents double execution |
| ✅ IAM endpoints (revoke/lock/delete) returned 500 whenever the secret came from `.env` | Enterprise secret is read per request, not at import time |
| ✅ Policy questions escalated even when the org's handbook answered them | KB-grounded answers resolve `unknown` tickets without any API call; KB gaps no longer block well-understood actions |
| ✅ Test suite wrote to the developer's real database and called the live LLM | Tests use throwaway Postgres databases and no LLM keys — hermetic and quota-free |
| ✅ Misc | Constant-time secret compares, `/health/deep` LLM check wired to the UI status badge, retrieval query cleanups |

### Remaining

- Mock enterprise APIs — `services/enterprise_api.py` stubs only; no real ITSM/HR integration. Used only with `APP_ENV=development`; anywhere else these requests go to a person
- Groq single point of failure — no fallback LLM configured
- Audit log: RotatingFileHandler, 10 MB max, 5 backups (~60 MB cap)
- RAG answer relevancy 0.44 — corpus too small; improves with more KB documents
- `SUPPORT_EMAIL` / SMTP must be configured manually per org
- Cross-user / delegated actions escalate to a human — no admin "act on behalf of" role yet
- Admin SSE passes the JWT as a query param (EventSource protocol limitation)

## Roadmap

- ✅ **Week 1** — Core scaffold: LangGraph skeleton, FastAPI, JWT auth, mock enterprise API, 33 passing tests
- ✅ **Week 2** — RAG (faithfulness 1.0) ✓, DSPy 96.3% ✓, all agents live ✓ — 80 tests green
- ✅ **Week 3** — A2A protocol ✓, LangSmith tracing ✓, CI/CD ✓ — 111 tests green
- ✅ **Week 4** — React frontend ✓, GCP deployment ✓, load test ✓ (P50 4.28s, 100/100 success)
- ✅ **v1.1 hardening** — 8 production fixes: escalation alerts, confirmation flow, FAISS live update, JWT revocation, image persistence, SSE admin push, WS reconnect, Slack webhook — 169 tests green
- ✅ **v1.2 security** — prompt injection guard, RAG threshold fix, real session management, Docker env fix, GCP Cloud Run deploy — 202 tests green
- ✅ **v1.3 hardening** — authorization fix (JWT-only action identity), pre-action safety gate, confirm-action resume, cross-worker admin SSE, OTP lockout, `.dockerignore`, lazy A2A key — 209 tests green
- ✅ **v1.4 real-world readiness** — org-uploaded policies chunked and authoritative, policy questions answered from the org KB, decoupled ticket worker, safe `migrate_db`, Groq model update (`openai/gpt-oss-20b`), confirm-action and IAM-secret fixes, hermetic tests — 234 tests green, 12/12 live end-to-end checks

---

Built by [Subhash Gupta](https://linkedin.com/in/subhash24gupta) · [GitHub](https://github.com/Subh24ai/neuradesk)
