# NeuraDesk — Development Guide

Everything you need to run, test, extend, and deploy NeuraDesk locally. For the
product overview and API reference, see [README.md](README.md).

---

## 1. Prerequisites

| Tool | Version | Notes |
|---|---|---|
| Python | **3.11** (`>=3.11,<3.12`) | pinned in `pyproject.toml` |
| Node.js | 20+ | frontend only |
| Docker + Docker Compose | recent | Postgres for the app and the tests |
| A Groq API key | — | default LLM provider; swappable to Anthropic/OpenAI |

First run downloads two sentence-transformers models (~120 MB total) into
`~/.cache/huggingface`: the embedder (`all-MiniLM-L6-v2`) and cross-encoder
(`ms-marco-MiniLM-L-6-v2`). After that, everything runs offline.

---

## 2. First-time setup

```bash
git clone https://github.com/Subh24ai/neuradesk.git
cd neuradesk

python3.11 -m venv .venv && source .venv/bin/activate
make install        # the versions in requirements/dev.lock, checked by hash

cp .env.example .env     # then fill in the required keys (see §6)
```

Optional LLM providers are extras:

```bash
pip install -e ".[anthropic]"     # langchain-anthropic + anthropic
pip install -e ".[openai]"        # langchain-openai + openai
```

---

## 3. Running the app

NeuraDesk is four processes: the **API** (8000), the **worker** that runs the agents,
the **mock enterprise API** (8001) and the **frontend** (3000). The API and the worker
share Postgres and Redis. The worker calls the enterprise API, so start that first.

### Option A — Docker (closest to production)

```bash
make dev    # Postgres, Redis, migrations, API (8000), worker, enterprise mock (8001), frontend (3000)
make down   # stop it; the database volume is kept
```

Host ports can be changed: see the top of `docker-compose.yml`.

### Option B — App on your machine, Postgres and Redis in Docker

```bash
docker compose up -d --wait db redis

# Terminal 1 — enterprise mock API (destructive-op stubs + audit log)
source .venv/bin/activate
uvicorn services.enterprise_api:app --port 8001

# Terminal 2 — API (migrate first; safe to run every time)
source .venv/bin/activate
python -m scripts.migrate_db && uvicorn api.main:app --reload --port 8000

# Terminal 3 — worker (runs the agents; without it tickets stay "pending")
source .venv/bin/activate
python -m worker

# Terminal 4 — frontend (Vite dev server, proxies /api, /auth, /ws … to :8000)
cd frontend && npm install && npm run dev
```

The app and Alembic refuse to start unless `DATABASE_URL` is a Postgres URL.
Run `python -m scripts.migrate_db` after pulling new code (see §7).

> **Single vs. multiple workers:** the admin SSE feed is now DB-backed, so you
> can run multiple uvicorn/gunicorn workers safely. (Before v1.3 it only worked
> on one worker.)

---

## 4. The agent workflow (what actually happens to a ticket)

```
POST /tickets                      → persists a "pending" ticket, returns 201
                                     and publishes it to the Redis stream nd:runs
python -m worker                   → takes it from the stream and runs the LangGraph graph
open  /ws/{ticket_id} (WebSocket)  → watches the ticket, streams per-node events
```

The graph runs **only** in the worker (`worker/runs.py`), at most `WORKER_CONCURRENCY`
tickets at a time and always fewer than `DB_POOL_SIZE`. The API has no agent code.
Messages go through the `outbox` table, so a Redis outage delays tickets but loses none.
If a worker dies, another takes the ticket over after about a minute; a ticket that fails
5 times is marked `failed` and listed at `GET /v2/dlq`, where an admin can retry it
(`docs/v2/ARCHITECTURE.md` §9). Requests queue work and return: confirming or approving an action sets
the ticket back to `pending`. No database connection is held while an agent waits for
an LLM.

The graph (`agents/graph.py`) is:

```
intake_node → knowledge_node → action_node → [escalation_node] → END
```

| Node | File | Responsibility |
|---|---|---|
| `intake_node` | `agents/intake_node.py` | Vision OCR (image tickets) → DSPy triage → category, intent, priority, confidence, entities |
| `knowledge_node` | `agents/knowledge_node.py` | Hybrid FAISS + BM25 + cross-encoder retrieval → grounded resolution (top-3 chunks) |
| `action_node` | `agents/action_node.py` | Safety gates, then the enterprise API call |
| `escalation_node` | `agents/escalation_node.py` | Human handoff + email/Slack notifications |

Routing after `action_node` is decided by `_should_escalate` in `agents/graph.py`.

### 4.1 Safety model — read this before touching `action_node`

`action_node` applies gates **in this order**, and only reaches an enterprise API
if all pass:

1. **`unknown` category** (no enterprise action exists, e.g. a policy question) →
   if the org's knowledge base answered it (`kb_grounded`) and confidence is above
   the threshold, reply with that grounded answer — **no API call**. Otherwise escalate.
2. **Low confidence** (`< escalation_confidence_threshold`, default 0.6) → escalate.
   This is the *triage* confidence; the prompt-injection guard caps it to 0.3, so
   suspicious input funnels through here *before* any action runs. Knowledge-base
   coverage deliberately does **not** lower it — `knowledge_node` reports
   `kb_grounded` instead, so a missing article never blocks a well-understood
   action (the reply then uses a standard per-action message).
3. **Elevated access** ("admin", "every system") → escalate.
4. **Whose account** (`agents/targets.py`) → the action target is **always the
   authenticated submitter** (`state["user_id"]`, from the JWT). A ticket that names
   anyone else escalates, and so does one where that can't be ruled out.
5. **Which system** → names must match `RESOURCE_CATALOG`. Nothing is guessed: without
   a clear system the ticket escalates and asks which one.
6. **No real system** → unless `APP_ENV` is exactly `development`, the ticket goes to a
   person. v1 only has mock enterprise APIs, so nothing could really be done [T13]. This
   holds for confirmed and approved actions too, and for orgs with their own `itsm_url`.
7. **Access is default-deny** → unless every requested system is in
   `AUTO_GRANT_RESOURCES`, the ticket halts at `awaiting_approval` until another org
   admin calls `POST /admin/tickets/{id}/approve` (or `/reject`).
8. **Destructive intent** (`access_revoke`, `account_lock`, `account_delete`)
   not yet confirmed → `awaiting_confirmation` (halts the graph).
9. Otherwise → call the mapped enterprise endpoint. Each call carries an
   `Idempotency-Key` (ticket id + action) and is recorded in `action_executions`, so a
   re-run never repeats an action that worked. Only `"success": true` counts as done.

> ⚠️ **Never** set the enterprise `user_id` from `entities` / ticket text. That
> was the critical authorization bug fixed in v1.3 — regressing it lets any user
> act on another account.

### 4.2 Destructive confirmation flow

1. Destructive ticket halts at `awaiting_confirmation`; the WS emits the status.
2. UI shows Confirm / Cancel.
3. `POST /tickets/{id}/confirm-action` atomically queues the ticket
   (`awaiting_confirmation → pending`, so a double-click can never execute the action
   twice). The worker then runs exactly the calls stored in `tickets.pending_action`
   when the prompt was shown; the ticket text is not read again.
   `POST /tickets/{id}/cancel` closes the ticket instead.

---

## 5. Testing

```bash
make test                             # full suite; starts the test database first
pytest tests/ -v                      # the same, once `make db-test` has run
pytest tests/test_action_node.py -v   # one file
pytest tests/ -k "confirm or otp"     # by keyword
```

**Useful flags / env:**

- `HF_HUB_OFFLINE=1 pytest …` — force offline; fails fast instead of hitting the
  HuggingFace hub if a model isn't cached. Recommended once models are downloaded.
- The `conftest.py` sets test-safe env vars (`API_SECRET_KEY`,
  `ENTERPRISE_API_SECRET`, `A2A_API_KEY=test-key`, tracing off) before any import,
  and an **autouse fixture mocks `_post_enterprise`** so no test makes a real
  enterprise HTTP call.
- **The suite is hermetic.** `conftest.py` points `DATABASE_URL` at a throwaway
  Postgres database and blanks every LLM API key before the app is imported, so tests
  never read/write your real database and never spend API quota. Each test that needs
  data gets its own copy of a migrated template (`tests/pg.py`), dropped afterwards.
  The server is docker-compose `db-test` (port 5433, in memory); set `TEST_POSTGRES_URL`
  to use another one. Its database name must end in `_test`. Redis is `redis-test`
  (port 6380), or `TEST_REDIS_URL`. (Live-model quality checks live in
  `tests/eval_rag.py`, not pytest.)

**Knowledge coverage (labelled, live LLM)** — 20 questions the sample policies
answer and 15 they don't; fails if any unanswerable one is answered:

```bash
python tests/eval_kb_coverage.py
```

**RAG evaluation (RAGAS)** — needs a real `GROQ_API_KEY`:

```bash
python tests/eval_rag.py              # faithfulness / answer-relevancy thresholds
```

**Load test** — start both backends first:

```bash
python tests/load_test.py             # concurrency + latency percentiles
```

**Lint / type-check:**

```bash
make lint             # ruff (CI gate)
ruff check --fix .    # auto-fix the safe ones
make typecheck        # strict mypy, one package at a time (CI gate)
make check            # lint, types, tests and frontend build
```

Errors that v1 code already had are listed in `mypy-baseline.txt`. The list only shrinks:
a new error fails, and after fixing one run `python -m scripts.mypy_check --shrink`.
`tests/test_layering.py` holds the import rule and v1's known exceptions, which also
only shrink.

CI (`.github/workflows/ci.yml`) runs ruff, mypy and `pytest` on Postgres, and a frontend build;
RAGAS runs only when a `GROQ_API_KEY` secret is present.

### Manual check: live timeline after a dropped connection

The frontend has no test runner, so check this by hand after changing
`AgentTimeline.tsx`. The timeline may only show an outcome the server reported.

1. Submit "I forgot my password". While it is processing, set the browser's network
   tab to **Offline** for a few seconds, then back to **No throttling**.
2. Expected: "Reconnecting…" and never "Resolved" until `GET /tickets/{id}` returns
   `resolved`. The outcome then appears without a reload.
3. Repeat with "Lock my account": the confirm prompt must appear after the reconnect.
   Confirm it: the timeline goes back to "Processing" until the action has run.
4. Repeat with "I need access to prod": it must end in "Waiting for approval".
5. Stop the knowledge base from loading (or make a node raise): the ticket must end in
   "Not completed", in red.

---

## 6. Environment variables

| Var | Default | Purpose |
|---|---|---|
| `APP_ENV` | production | Only the exact value `development` turns on developer mode: no rate limits, personal emails allowed, API docs on, sign-in codes returned as `dev_otp` when SMTP is unset, and v1 actions run against the mock APIs instead of going to a person. Unset or anything else is production and needs `API_SECRET_KEY` |
| `API_SECRET_KEY` | — | **Required in prod** — JWT signing secret |
| `DATABASE_URL` | — | **Required.** Postgres only (`postgresql://…`) |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | 10 / 20 | Postgres pool tuning |
| `WORKER_CONCURRENCY` | 4 | Tickets each worker runs at once; capped at `DB_POOL_SIZE` − 1 |
| `WORKER_PORT` | 8080 | Port of the worker's own `GET /health`. Cloud Run's `PORT` also works |
| `REDIS_URL` | `redis://localhost:6379/0` | Queue, live timeline and rate limits |
| `REDIS_KEY_PREFIX` | — | Put before every key, for installations that share one Redis |
| `INTERNAL_HEALTH_TOKEN` | — | Lets a monitor read `/health/deep` as a Bearer token; unset → admins only |
| `LOG_FORMAT` | — | `json` or `console`. Unset: console in development, JSON elsewhere |
| `RESOURCE_CATALOG` | see `core/config.py` | JSON: systems a ticket may name, with their other names |
| `AUTO_GRANT_RESOURCES` | see `core/config.py` | JSON list: low-risk systems granted without approval. Everything else waits for an admin |
| `LLM_PROVIDER` | `groq` | `groq` \| `anthropic` \| `openai` |
| `GROQ_API_KEY` / `GROQ_MODEL` | — / `openai/gpt-oss-20b` | Groq LLM (Groq retires models — check `GET /openai/v1/models` if calls 404) |
| `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` | — | alternate providers |
| `ENTERPRISE_API_BASE_URL` | `http://localhost:8001` | mock enterprise API base; used only with `APP_ENV=development` |
| `ENTERPRISE_API_SECRET` | — | bearer secret shared with the mock API |
| `A2A_API_KEY` | — | **optional** — required only to use the A2A endpoints |
| `SMTP_HOST` / `SMTP_USER` / `SMTP_PASS` / `SMTP_PORT` / `SMTP_FROM` | — / — / — / 587 / — | OTP + notification email; unset → OTP returned inline as `dev_otp`, only with `APP_ENV=development` |
| `SUPPORT_EMAIL` | — | escalation alert recipient |
| `ALLOWED_ORIGINS` | `localhost:5173,4173` | CORS allowlist (comma-separated) |
| `GCS_BUCKET` | — | screenshot upload target; unset → uploads skipped |
| `ORG_CREATION_SECRET` | — | if set, creating a new org requires this token |
| `INCLUDE_SAMPLE_KB` | `true` | serve the bundled demo policies to orgs that uploaded none |
| `KB_SAMPLE_FALLBACK` | `false` | if an org's own docs don't match, answer from the samples instead of escalating |
| `LANGCHAIN_TRACING_V2` / `LANGCHAIN_API_KEY` / `LANGCHAIN_PROJECT` | `false` / — / `neuradesk-dev` | LangSmith tracing |
| `TRUSTED_PROXY_HOPS` | `0` | Proxies in front of the app that append to `X-Forwarded-For`; rate limits key on the real client IP. **Set `1` on Cloud Run** |
| `RATE_LIMIT_PER_IP` / `RATE_LIMIT_PER_ORG` | `600/minute` / `3000/minute` | General request limits. Counted in Redis, or per process while Redis is down |
| `ENABLE_API_DOCS` | `false` | `/docs` and `/openapi.json` are off in production unless `true` |
| `MAX_AUTO_LEAVE_DAYS` | `10` | Leave longer than this (working days) goes to a person |
| `GROQ_VISION_MODEL` | `qwen/qwen3.8-27b` | Screenshot reading model |
| `RAG_VERIFY_FLOOR` | `-9.0` | Passages between this and `RAG_SCORE_THRESHOLD` are checked by the LLM instead of discarded (see `tests/eval_kb_coverage.py`) |

All tunable constants (timeouts, retry delays, RAG thresholds,
`escalation_confidence_threshold`) live in `core/config.py` and are overridable
via same-named uppercase env vars.

---

## 7. Database & migrations

**Run this after every pull and before first start — it is safe for any database state:**

```bash
python -m scripts.migrate_db
```

It handles all three cases (see `scripts/migrate_db.py`): an **empty** database
is built by the migrations; an **Alembic-versioned** database is upgraded
(`alembic upgrade head`); an **unversioned** database that an older version of the
app created is stamped if it matches the models, or the script stops and lists
missing columns instead of guessing. On Postgres it holds an advisory lock, so
several instances starting together migrate one after the other.

Plain `alembic upgrade head` also builds an empty database.
`DATABASE_URL` may contain URL-encoded characters such as `%40`.

The app never creates tables. At startup it compares the database with the newest
migration and refuses to start if they differ, naming the command above.
Lower-level Alembic commands (they read `DATABASE_URL` from the env):

```bash
alembic current               # revision the database is at
alembic heads                 # show the current head (should be a single revision)
alembic history               # full chain
alembic revision -m "add X"   # scaffold a new migration
alembic downgrade -1          # roll back one
```

**Writing a migration:** set `down_revision` to the current `alembic heads`
output so the chain stays linear (single head). Models live in `api/models.py`;
keep the ORM model and the migration in sync. `tests/test_migrations.py` fails when
they differ, and when any revision can't be downgraded and upgraded again.

---

## 8. Extending the system

### Add a new ticket category

1. `agents/state.py` — add the literal to `TicketState.category`.
2. `dspy_modules/triage.py` — add to `VALID_CATEGORIES` and describe it in
   `TriageSignature`'s docstring.
3. `dspy_modules/training_data.py` — add labelled examples (≥ a few per category).
4. `agents/intake_node.py` — add a `_PRIORITY_MAP` entry.
5. `agents/action_node.py` — add an `_ENDPOINT_MAP` entry and a `_build_payload`
   branch; if it's destructive, add it to `_DESTRUCTIVE_INTENTS`.
6. `services/enterprise_api.py` (or `iam_api.py`) — add the endpoint.
7. Add tests alongside each change (project rule: every node change has a test).
8. Re-compile the classifier if you changed training data:
   `python -m dspy_modules.triage` (writes `triage_compiled.json`).

### Add a RAG knowledge document

Each organisation brings **its own** policies. Admins upload them with
`POST /admin/kb` (text) or `POST /admin/kb/upload` (PDF/TXT/MD/DOCX, ≤ 10 MB);
they are stored per org in `org_knowledge_docs` and loaded **per ticket** for that
org only — they are never added to the shared index, so one org's documents can
never answer another org's ticket.

How retrieval treats them (`HybridRetriever.search`):

1. Uploaded docs are split into one passage per paragraph (`rag.loader.chunk_text`;
   long PDF pages are sentence-split, ≤ 900 chars) so every section of a long
   handbook is searchable, then BM25-prefiltered and cross-encoder reranked.
2. **The org's documents are authoritative.** If the best org passage clears
   `RAG_SCORE_THRESHOLD`, only org passages are used — never blended with sample
   text that could contradict the org's policy.
3. Org has docs but none match → the ticket escalates to a human (set
   `KB_SAMPLE_FALLBACK=true` to answer from the bundled samples instead).
4. Org has uploaded nothing → the bundled demo policies in `rag/data/` are used
   (`INCLUDE_SAMPLE_KB=false` disables them entirely for production).

The `rag/data/*.md` files are **fictional sample policies** for demos and tests;
edit them only to change the demo corpus.

Always use the hybrid retriever (`rag/retriever.py`, `get_retriever()`) for any
new knowledge lookup — don't hand-roll a second retrieval path.

---

## 9. Common gotchas

- **Groq retires models.** If tickets suddenly all escalate as `unknown`, check the
  backend log for `404 … model … does not exist` and list what your key can use:
  `curl -H "Authorization: Bearer $GROQ_API_KEY" https://api.groq.com/openai/v1/models`.
  Groq's free tier is ~1,000 requests/day and 8,000 tokens/min (≈ 2–3 tickets/min);
  use a paid tier for real multi-user load. There is currently no Groq vision model
  on the free tier, so screenshot tickets fall back to their text.
- **The worker exits with `worker.refused_to_start`** — `dspy_modules/triage_compiled.json` is missing or
  doesn't load with the installed DSPy. With `APP_ENV=development` it starts anyway, without the worked examples.
- **Tickets stay "pending"** — the worker isn't running, or Redis is down. As an admin,
  `GET /health/deep` says which.
- **Model download on first run** — the worker builds
  the retriever and downloads the embedder/cross-encoder. Expect a slow first call.
- **`HF_HUB_OFFLINE=1`** avoids accidental network calls once models are cached.
- **A2A endpoints return 503** until `A2A_API_KEY` is set — this is expected; the
  rest of the app runs fine without it.
- **OTP in dev** — with no SMTP configured, `/auth/register` returns the OTP inline
  as `dev_otp`. Five wrong `/auth/verify-otp` guesses lock the code (request a new one).
- **Enterprise API 401** — the backend and the mock API must share the exact same
  `ENTERPRISE_API_SECRET`.
- **Postgres checkpointer (optional)** — `agents/graph.py` can use
  `AsyncPostgresSaver` for crash recovery if you install
  `langgraph-checkpoint-postgres` + `psycopg[binary]`; it's off by default.

---

## 10. Deployment

**Dependencies are locked.** Images, CI and `make install` install from `requirements/*.lock`, and pip checks
every file's hash. After changing a dependency in `pyproject.toml`, run `make lock` (needs
[uv](https://docs.astral.sh/uv/)) and commit the result. `litellm` comes from `vendor/wheels/`; its README
says why. Don't use `pip install -e ".[dev]"`: that version of `litellm` isn't on PyPI.

There are two images, both multi-stage with a non-root user: `infra/docker/api.Dockerfile`
(the API and the built frontend, no ML or LLM libraries) and `infra/docker/worker.Dockerfile`
(the agents, with the search models included).
`.dockerignore` keeps secrets, the DB, PII backups, and the venv out of the image
— **keep it tracked**. The app is deployed on GCP Cloud Run; `.gcloudignore`
controls the source upload.

```bash
docker build -f infra/docker/api.Dockerfile -t neuradesk-api .
docker build -f infra/docker/worker.Dockerfile -t neuradesk-worker .
sh scripts/check_api_image.sh neuradesk-api         # fails if an ML or LLM library is in it
sh scripts/check_worker_image.sh neuradesk-worker   # its classifier loads and a Groq call works, offline
docker run -p 8000:8000 --env-file .env neuradesk-api
docker run --env-file .env neuradesk-worker
```

**Migrations run before the app serves traffic.** The API image's entrypoint
(`infra/docker-entrypoint.sh`) runs `python -m scripts.migrate_db` and starts the
server only if it succeeds, so a failed migration fails the new revision and
traffic stays on the old one. docker-compose uses a one-shot `migrate` service that
the backend waits for. If a separate release job migrates instead, set
`MIGRATE_ON_START=false` on the API: it still refuses to start on an outdated schema.
The worker never migrates, and also refuses to start on an outdated schema.

On Cloud Run the worker needs CPU always allocated and at least one instance. Keep migrations additive (add a column
first, remove the old one a release later), because old and new revisions overlap
during a rollout.

Before shipping an image, confirm no secret is in it:

```bash
docker run --rm neuradesk-api sh -c 'ls -la /app/.env 2>/dev/null || echo "no .env in image ✓"'
```

---

## 11. Project structure

```
neuradesk/
├── agents/          # LangGraph nodes + typed TicketState (the agent workflow)
├── api/             # FastAPI app: auth, tickets, WebSocket, admin, A2A, audit, DLQ, health
├── worker/          # python -m worker: runs the agents, recovers lost work
├── events/          # message formats, outbox, Redis Streams, live timeline
├── audit/           # hash-chained audit log; python -m audit verify
├── core/            # config, database models, Redis, logging, rate limits, LLM factory, DSPy config, security (injection guard)
├── services/        # mock ITSM/HR/IAM enterprise APIs + audit log
├── rag/             # hybrid retriever (FAISS + BM25 + cross-encoder) + loader + data/
├── dspy_modules/    # DSPy triage signature + compiled classifier + training data
├── notifications/   # Slack webhook alerts
├── storage/         # GCS image upload
├── tracing/         # LangSmith helpers
├── alembic/         # DB migrations
├── frontend/        # React + TypeScript + Vite SPA
├── infra/           # docker/ (API and worker images), API entrypoint
├── tests/           # pytest suite + RAGAS eval + load test
├── Makefile         # dev, test, lint, typecheck, check, migrate
├── mcp_server.py    # MCP stdio tool server (Claude Desktop, etc.)
└── docker-compose.yml
```
