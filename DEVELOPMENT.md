# NeuraDesk — Development Guide

Everything you need to run, test, extend, and deploy NeuraDesk locally. For the
product overview and API reference, see [README.md](README.md); for diagrams and design decisions, [ARCHITECTURE.md](ARCHITECTURE.md).

---

## 1. Prerequisites

| Tool | Version | Notes |
|---|---|---|
| Python | **3.11** (`>=3.11,<3.12`) | pinned in `pyproject.toml` |
| Node.js | 20+ | frontend only |
| Docker + Docker Compose | recent | optional — SQLite works without it |
| A Groq API key | — | default LLM provider; swappable to Anthropic/OpenAI |

First run downloads two sentence-transformers models (~530 MB total) into
`~/.cache/huggingface`: the embedder (`all-mpnet-base-v2`) and cross-encoder
(`ms-marco-MiniLM-L-6-v2`). After that, everything runs offline.

---

## 2. First-time setup

```bash
git clone https://github.com/Subh24ai/neuradesk.git
cd neuradesk

python3.11 -m venv .venv && source .venv/bin/activate
pip install --upgrade pip && pip install -e ".[dev]"

cp .env.example .env     # then fill in the required keys (see §6)
```

Optional LLM providers are extras:

```bash
pip install -e ".[dev,anthropic]"   # langchain-anthropic + anthropic
pip install -e ".[dev,openai]"      # langchain-openai + openai
```

---

## 3. Running the app

NeuraDesk is two processes and a database: the **backend** (8000) and, during
development, the **web app** (3000), which passes its calls on to the backend. The **mock
IT/HR system** (8001) is a third one for demo mode only.

The commands for real use, demo mode, Docker and a server are in the
[README](README.md#run-neuradesk). In short:

```bash
docker compose up -d db                      # PostgreSQL with pgvector

source .venv/bin/activate                    # Terminal 1
python -m scripts.migrate_db && uvicorn api.main:app --reload --port 8000 --timeout-graceful-shutdown 5

cd frontend && npm run dev                   # Terminal 2, open localhost:3000

source .venv/bin/activate                    # Terminal 3, only with DEMO_MODE=true
uvicorn services.enterprise_api:app --port 8001
```

| `DEMO_MODE` | The company connected its system | What happens to an action |
|---|---|---|
| `false` | yes | Its system is called |
| `false` | no | A person gets the ticket |
| `true` | yes | Its system is called: this is real, also in demo mode |
| `true` | no | The mock simulates it and the reply says so |

Without `DATABASE_URL` the backend uses `sqlite:///./neuradesk.db`, which is enough for a
first look. SQLite has no row-level security, so use PostgreSQL for real people. Run
`python -m scripts.migrate_db` after pulling new code (see §7).

If `frontend/dist` exists (`npm run build`), the backend also serves the web app on port
8000. The production image works this way. The `frontend` service in `docker-compose.yml`
can't be reached from outside its container at the moment: use `npm run dev`.

> **Single vs. multiple workers:** the admin SSE feed is now DB-backed, so you
> can run multiple uvicorn/gunicorn workers safely. (Before v1.3 it only worked
> on one worker.)

---

## 4. The agent workflow (what actually happens to a ticket)

```
POST /tickets                      → persists a "pending" ticket, returns 201
open  /ws/{ticket_id} (WebSocket)  → runs the LangGraph graph, streams per-node events
```

The graph (`agents/graph.py`) is:

```
intake_node → knowledge_node → action_node → [escalation_node] → END
```

| Node | File | Responsibility |
|---|---|---|
| `intake_node` | `agents/intake_node.py` | Vision OCR (image tickets) → DSPy triage (one AI call, which also finds further requests) → category, intent, priority, confidence, entities |
| `knowledge_node` | `agents/knowledge_node.py` | Search by meaning and by keywords + cross-encoder → grounded resolution (top-3 chunks; long tickets are searched in sections, top-5) |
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
3. **Cross-user request** → escalate. The action target is **always the
   authenticated submitter** (`state["user_id"]`, from the JWT). A different
   identity named in the ticket text is an untrusted hint, never the target.
   `_mentioned_other_user` detects this and routes to a human.
4. **Privileged access** (admin, production, "every system") → escalate.
5. **Missing details** — leave without readable dates, access or software without a name
   (unless policy answers the question) → `awaiting_details`: the employee is asked, at most
   twice, then a person takes over (`api/resume.py`). Leave dates in the past or in reverse order → escalate.
6. **Leave and access** (`NEEDS_APPROVAL`) → `awaiting_approval`, unless `state["approval"]`
   says that someone granted it or the organisation's rules let it through. A missing
   `approval` means nothing is approved. See 4.2b.
7. **No IT/HR system** (`available_actions()` in `agents/systems.py` says `none`) → escalate,
   before anybody is asked to confirm something that can't happen.
8. **Destructive intent** (`access_revoke`, `account_lock`, `account_delete`)
   without `action_confirmed=True` → `awaiting_confirmation` (halts the graph).
9. Otherwise → call the mapped enterprise endpoint with a payload whose
   `user_id` is the authenticated submitter. In demo mode that is the mock, and the
   reply ends with `DEMO_NOTE`. An answer with `success: false` escalates.

Replies may state only what the system's answer proves ("has accepted your password
reset"), never that an email arrived or that a manager agreed. Advice from the knowledge
base is introduced as what the documents say, and `_drop_claimed_events` removes
sentences that claim something else happened. The bundled sample policies are never used
for this: they aren't the organisation's documents.

> ⚠️ **Never** set the enterprise `user_id` from `entities` / ticket text. That
> was the critical authorization bug fixed in v1.3 — regressing it lets any user
> act on another account.

### 4.2 Destructive confirmation flow

1. Destructive ticket halts at `awaiting_confirmation`; the WS emits the status.
2. UI shows "Go ahead" / "Cancel request".
3. `POST /tickets/{id}/confirm-action` atomically claims the ticket
   (`awaiting_confirmation → processing`, so a double-click can never execute the
   action twice), then resumes through the same `_process_ticket` path as every
   other ticket with the **persisted triage** (`intake_node` short-circuits — no
   LLM re-classification) and `action_confirmed=True`. `POST /tickets/{id}/cancel`
   closes the ticket as `cancelled` instead; nothing is changed. Both use one conditional
   `UPDATE`, so when they arrive together only one of them wins.
4. After a confirmed `account_lock` or `account_delete` succeeds, `_end_sign_in`
   deactivates the NeuraDesk user and revokes their sessions. The row is kept, so an
   admin can reactivate it. An organisation's only admin gets `409 LAST_ADMIN`
   before anything runs.

### 4.2b Approvals (`api/approvals.py`)

1. The graph halts at `awaiting_approval`. `ask` stores an `approvals` row with a summary for
   the approver and a snapshot (entities, answer, priority), and emails the approver: the
   employee's manager, else HR support for leave, else the admins (`desks.deciders`).
2. `POST /approvals/{id}/decision`: a yes puts the ticket back to `pending`, and the
   background worker carries out the **snapshot** without asking the AI again. A no closes it
   as `rejected` with the reason. The requester can never decide, and admins can't close a
   waiting ticket from the dashboard.
3. `handle_timeouts` (background, every minute) passes what a manager left undecided for
   `approval_timeout_hours` to HR support or the admins, and then to the support team as `escalated`.

Deciding, cancelling and timing out all start with an `UPDATE … WHERE status =
'awaiting_approval'` on the ticket, so only one of them can win.

### 4.2c After the answer

- `api/conversation.py`: replies on open tickets, reopening, "Did this solve it?".
- `api/targets.py`: the clock starts when a ticket goes to a person and stops when someone of
  the team first writes to the employee. `alert_overdue` reports each overdue ticket once.
- `api/desks.py`: who handles IT and HR tickets. **Every new query on tickets for support staff
  must filter by `desks_of(...)`**, or HR tickets leak to admins. `core/desks.py` sorts them.
- `api/resume.py`: how a ticket goes on after an answer (`awaiting_details`) or "Try again".
  It starts at `action_node` with the stored triage; `close_unanswered` closes questions after
  `DETAILS_DAYS`.
- `ticket_comments.kind` is `message`, `question` (from NeuraDesk) or `internal`. **Never return
  `internal` to the employee**, in the API, an email or a live event.
- `tickets.kb_gap`: `true` for an open unanswered question, `false` when dealt with.
- `api/retention.py`: deletes screenshots and closed tickets after the organisation's own
  period (counted from closing), with messages, approvals and the graph's checkpoints. A
  ticket whose file in the bucket could not be deleted is kept and tried again.

---

### 4.3 Things that happen at the same moment

Several people, server processes and the agents work on the same rows. Reading a value,
deciding, then writing it lets two of them win. The rules that prevent this:

- **Status changes** go through one `UPDATE … WHERE status = …` (`_claim_ticket`, cancel)
  or a locked row (`resolve_ticket`, `_save_result`).
- **Limits** are counted before anything is checked (`_attempt_allowed` in `api/auth.py`).
- **A person's answer wins:** a finishing run keeps what an admin wrote meanwhile.
- **Run tickets with `_run_ticket`**, never `_process_ticket` directly: it lets the ticket
  outlive the browser connection and lets shutdown wait for it.
- **Work at startup** that every process repeats belongs inside `one_at_a_time(engine)`.

---

### 4.4 Per-company settings

`org_configs` holds each company's IT/HR address and password, Slack webhook and
support email; `GET/PATCH /orgs/settings` manages them. When you touch this code:

- Secrets are encrypted with `core/secretbox.py` and stay encrypted in `TicketState`.
  Decrypt only at the moment of the call.
- The shared `ENTERPRISE_API_SECRET` is never sent to an address a company entered.
- Company addresses pass `core/outbound.check_outbound_url` when saved **and** before
  every call, so they can't point at the hosting network in production.
- Every new query on company data needs an `org_id` filter. Add new endpoints to the
  two-company test in `tests/test_org_settings.py`.
- A new table with company data also needs a rule in `_RULES` (`api/row_security.py`).
- Admin changes call `audit.record(...)` before the commit. Never put ticket text,
  document text or secrets in an entry.
- Call the AI through `with_fallback` / `ask` (`core/llm.py`), so the backup model and
  the usage count work. Put text from people between markers with `fenced()`.

---

## 5. Testing

```bash
pytest tests/ -v                      # full unit + integration suite (971 tests; on SQLite 13 of them are skipped)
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
  SQLite file and blanks every LLM API key before the app is imported, so tests
  never read/write your real database, never spend API quota, and pass even when
  Postgres or the network is down. (Live-model quality checks live in
  `tests/eval_*.py`, not pytest.)

**Races (Postgres)** — simultaneous sign-ups, code guesses and server starts. SQLite
can't reproduce them, so these tests are skipped unless you point them at an **empty, throwaway** database (they
drop the tables at the end):

```bash
docker exec neuradesk-db-1 createdb -U neuradesk neuradesk_race
TEST_POSTGRES_URL=postgresql://neuradesk:neuradesk@localhost:5432/neuradesk_race \
  pytest tests/ -k postgres
docker exec neuradesk-db-1 dropdb -U neuradesk neuradesk_race
```

**Everything on Postgres with row-level security** — the same suite, with the
database keeping companies apart. Again, use an empty throwaway database:

```bash
TEST_ALL_ON_POSTGRES=1 TEST_POSTGRES_URL=postgresql://neuradesk:neuradesk@localhost:5432/neuradesk_race \
  pytest tests/ --ignore=tests/eval_rag.py
```

**AI quality (live LLM)** — sorting, answers, refusals and attacks, 34 requests.
Exit code 0: good, 1: worse than the limits, 2: the provider was unavailable, so
nothing was proved. `GROQ_MODEL=… python tests/eval_ai_quality.py` tests another model.

```bash
python tests/eval_ai_quality.py
```

**Knowledge coverage (labelled, live LLM)** — 20 questions the sample policies
answer and 15 they don't; fails if any unanswerable one is answered:

```bash
python tests/eval_kb_coverage.py
```

**RAG evaluation (RAGAS)** — needs a real `GROQ_API_KEY`:

```bash
python tests/eval_rag.py              # faithfulness / answer-relevancy thresholds
```

**Load test** — start the backend (and in demo mode the mock) first:

```bash
python tests/load_test.py             # concurrency + latency percentiles
```

**Lint / type-check:**

```bash
ruff check .          # style + bug lints (CI gate)
ruff check --fix .    # auto-fix the safe ones
mypy .                # strict type-check (config in pyproject)
```

CI (`.github/workflows/ci.yml`) runs `pytest`, the API tests again on Postgres with
row-level security, and `ruff`. `ai-quality.yml` runs the AI quality check on pull
requests that change the AI. It needs a `GROQ_API_KEY` secret in the repository
(Settings → Secrets and variables → Actions); without one it only shows a warning.

---

## 6. Environment variables

| Var | Default | Purpose |
|---|---|---|
| `APP_ENV` | `development` | `production` enables rate limiting per address and person, and work-email enforcement |
| `API_SECRET_KEY` | — | **Required in prod** — JWT signing secret |
| `DATABASE_URL` | `sqlite:///./neuradesk.db` | Postgres in prod (`postgresql://…`) |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | 10 / 20 | Postgres pool tuning |
| `LLM_PROVIDER` | `groq` | `groq` \| `anthropic` \| `openai` |
| `GROQ_API_KEY` / `GROQ_MODEL` | — / `openai/gpt-oss-20b` | Groq LLM (Groq retires models — check `GET /openai/v1/models` if calls 404) |
| `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` | — | alternate providers |
| `DEMO_MODE` | `false` | `true` simulates actions with the mock IT/HR system and labels them in the app. Off → requests go to a person until the company connects its own system. The server refuses to start with it when `APP_ENV=production` |
| `ENTERPRISE_API_BASE_URL` | `http://localhost:8001` | mock enterprise API base (demo mode only) |
| `ENTERPRISE_API_SECRET` | — | bearer secret shared with the mock API |
| `A2A_API_KEY` | — | **optional** — required only to use the A2A endpoints |
| `SMTP_HOST` / `SMTP_USER` / `SMTP_PASS` / `SMTP_PORT` / `SMTP_FROM` | — / — / — / 587 / — | OTP + notification email; unset → OTP returned inline as `dev_otp` |
| `SUPPORT_EMAIL` | — | Escalation alerts for tickets without an organisation only. Organisations use their own address (Run the helpdesk → Settings), else their longest-standing admin |
| `SETTINGS_ENCRYPTION_KEY` | `API_SECRET_KEY` | Encrypts the passwords and Slack addresses companies save. **Set it in production and keep it**: after a change, admins must re-enter them |
| `ALLOW_PRIVATE_ORG_URLS` | dev `true`, prod `false` | Let a company's IT/HR address be `http://` or on a private network. Only for self-hosting a single company |
| `ALLOWED_ORIGINS` | `localhost:5173,4173` | CORS allowlist (comma-separated) |
| `GCS_BUCKET` | — | screenshot upload target; unset → uploads skipped |
| `ORG_CREATION_SECRET` | — | if set, creating a new org requires this token |
| `INCLUDE_SAMPLE_KB` | `true` | serve the bundled made-up policies to orgs that uploaded none; only works together with `DEMO_MODE=true` |
| `KB_SAMPLE_FALLBACK` | `false` | if an org's own docs don't match, answer from the samples instead of escalating |
| `LANGCHAIN_TRACING_V2` / `LANGCHAIN_API_KEY` / `LANGCHAIN_PROJECT` | `false` / — / `neuradesk-dev` | LangSmith tracing. `tracing/private.py` lets only IDs, category, status, timings and token counts through |
| `TRACE_CONTENT` | `false` | `true` also sends ticket texts, screenshots, emails and documents to LangSmith. Only for debugging with invented data |
| `TRUSTED_PROXY_HOPS` | `0` | Proxies in front of the app that append to `X-Forwarded-For`; sign-in and sign-up limits key on the real client IP, ticket limits on the person. **Set `1` on Cloud Run** |
| `BACKGROUND_TICKET_CONCURRENCY` | `5` | Tickets one server process works on at once when no browser is watching them |
| `STALE_TICKET_POLL_SECONDS` | `60` | How often tickets left behind by a crashed process are looked for |
| `GRAPH_EXECUTION_TIMEOUT_SECONDS` | `120` | Longest time one ticket may take |
| `SHUTDOWN_GRACE_SECONDS` | `20` | How long running tickets may finish when the server stops. Keep it below the host's own limit (30 s on ECS) |
| `LOGIN_MAX_ATTEMPTS` / `LOGIN_LOCK_MINUTES` | `10` / `15` | Wrong passwords in a row for one email before sign-in pauses for it, and for how long. A password reset lifts the pause. The same numbers limit code guesses and code emails per address |
| `LLM_RATE_LIMIT_MAX_WAIT` | `25` | Longest total wait in seconds per AI call while the provider answers "too many requests" |
| `LLM_FALLBACK_MODELS` | one Groq backup when Groq is the provider | Backup models in order, as `provider:model`, comma-separated. Empty turns backups off. Each provider needs its own key |
| `LLM_FALLBACK_AFTER` / `LLM_TIMEOUT` | `4` / `30` | Seconds to wait for a busy model before trying the backup / longest time for one AI call |
| `ORG_DAILY_TOKEN_LIMIT` | `100000` | AI tokens each company may use per day (UTC); `0` is no limit. One company: `python -m scripts.set_usage_limit <slug> <number\|none\|default>` |
| `ORG_DAILY_REQUEST_LIMIT` | `0` | The same for AI requests, for providers that limit requests per day. A ticket uses about 2 |
| `DB_ROW_SECURITY` | `auto` | Row-level security on Postgres: `auto` (on when possible), `required` (don't start without it; use in production) or `off` |
| `ALERT_EMAIL` / `ALERT_SLACK_WEBHOOK_URL` | — | Where server errors are reported. Test with `python -m scripts.send_test_alert` |
| `ALERT_REPEAT_MINUTES` | `15` | The same error is reported at most once in this time |
| `AUDIT_RETENTION_DAYS` | `365` | Activity log entries older than this are deleted |
| `RATE_LIMIT_STORAGE_URI` | `memory://` | Shared limit store (e.g. `redis://…`) so limits hold across instances |
| `ENABLE_API_DOCS` | `false` | `/docs` and `/openapi.json` are off in production unless `true` |
| `MAX_AUTO_LEAVE_DAYS` | `10` | The most working days of leave an admin can let through without approval |
| `REOPEN_DAYS` | `30` | How long after closing an employee can reopen a ticket |
| `DETAILS_DAYS` | `7` | A request whose question isn't answered in this time is closed; nothing is changed |
| `GROQ_VISION_MODEL` | `qwen/qwen3.8-27b` | Screenshot reading model |
| `RAG_VERIFY_FLOOR` | `-9.0` | Passages between this and `RAG_SCORE_THRESHOLD` are checked by the LLM instead of discarded (see `tests/eval_kb_coverage.py`) |
| `AUDIT_LOG_PATH` | `services/audit.jsonl` | Where the mock enterprise API writes its audit log |
| `AUDIT_LOG_MAX_BYTES` / `AUDIT_LOG_BACKUP_COUNT` | `10485760` (10 MB) / `5` | Size at which the audit log rotates / how many old files are kept |
| `MAX_TICKETS_AT_ONCE` | `10` | Tickets one server process works on at once; more wait as "pending" |
| `EMBED_MODEL` | `all-mpnet-base-v2` | Finds passages by meaning. After a change, run `python -m scripts.migrate_db` |

All tunable constants (timeouts, retry delays, RAG thresholds,
`escalation_confidence_threshold`) live in `core/config.py` and are overridable
via same-named uppercase env vars.

---

## 7. Database & migrations

**Run this after every pull and before first start — it is safe for any database state:**

```bash
python -m scripts.migrate_db
```

It also prepares documents for search that were uploaded before that existed.
It handles all three cases (see `scripts/migrate_db.py`): an **empty** database
gets the full schema created from the models and is stamped at head; an
**Alembic-versioned** database is upgraded (`alembic upgrade head`); an
**unversioned** database that the app already created is stamped if it matches
the models, or the script stops and lists missing columns instead of guessing.

> Why not plain `alembic upgrade head`? The first revision in the chain only adds
> indexes (it was generated against tables `create_all` had already built), so
> Alembic alone cannot build a schema from an empty database.

App startup still runs `Base.metadata.create_all`, which adds missing *tables*
but never missing *columns* — so skipping the migrate step after pulling new
code can leave the app failing with errors like `column users.otp_attempts does
not exist`. Lower-level Alembic commands (they read `DATABASE_URL` from the env):

```bash
alembic current               # revision the database is at
alembic heads                 # show the current head (should be a single revision)
alembic history               # full chain
alembic revision -m "add X"   # scaffold a new migration
alembic downgrade -1          # roll back one
```

**Writing a migration:** set `down_revision` to the current `alembic heads`
output so the chain stays linear (single head). Models live in `api/models.py`;
keep the ORM model and the migration in sync.

### PostgreSQL needs pgvector

The document search stores its vectors in PostgreSQL with the pgvector extension.
`docker/postgres/Dockerfile` adds it to the `postgres:16-alpine` image this project has
always used, so an existing database keeps working. Managed databases such as Amazon RDS
offer the extension already. To update an existing installation:

```bash
# 1. Backup
docker compose exec -T db pg_dump -U neuradesk -Fc neuradesk > neuradesk-backup.dump
# 2. Same data, database image with pgvector (the app is offline for some seconds)
docker compose up -d --build db
# 3. New table and indexes; prepares the documents
python -m scripts.migrate_db
```

To go back, with the new code still in place, and then start the old code:

```bash
alembic downgrade s9m0n1o2p3q4      # to t0n1o2p3q4r5 to undo only approvals, targets and retention,
                                    # to u1o2p3q4r5s6 to undo only teams, private notes and questions
docker compose exec db psql -U neuradesk -c "DROP EXTENSION vector"
```

Undoing the teams deletes private notes, because the older app would show them to the
employee, and makes IT and HR support ordinary members.

Don't use the ready-made `pgvector/pgvector` image with an existing data folder: it is
based on Debian, which sorts text in another order than Alpine, so indexes would be wrong.
(For a new, empty database, as in the GitHub checks, it is fine.)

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
they are stored per org in `org_knowledge_docs`. Right after the upload each document is
split into passages and embedded once (`api/kb_search.py`, table `kb_passages`). Both
tables have `org_id` and row-level security, and a search only looks in the documents
this person may read.

How retrieval treats them (`HybridRetriever.search`):

1. One passage per paragraph (`rag.loader.chunk_text`; long PDF pages are split at
   sentences, ≤ 900 chars). The database returns the 20 passages closest in meaning
   (pgvector) and the 20 best by keywords; a cross-encoder reranks them. On SQLite the
   same search runs in Python, which is meant for tests and small trials.
2. **The org's documents are authoritative.** If the best org passage clears
   `RAG_SCORE_THRESHOLD`, only org passages are used — never blended with sample
   text that could contradict the org's policy.
3. Org has docs but none match → the ticket escalates to a human (set
   `KB_SAMPLE_FALLBACK=true` to answer from the bundled samples instead).
4. Org has uploaded nothing → a person gets the ticket. With `DEMO_MODE=true` the
   made-up policies in `rag/data/` answer instead (`INCLUDE_SAMPLE_KB=false` turns
   that off too).

The `rag/data/*.md` files are **fictional sample policies** for demos and tests;
edit them only to change the demo corpus.

Always use the hybrid retriever (`rag/retriever.py`, `get_retriever()`) for any
new knowledge lookup — don't hand-roll a second retrieval path.

---

## 9. Common gotchas

- **Groq retires models.** If tickets suddenly all escalate as `unknown`, check the
  backend log for `404 … model … does not exist` and list what your key can use:
  `curl -H "Authorization: Bearer $GROQ_API_KEY" https://api.groq.com/openai/v1/models`.
  Groq's free tier allows 8,000 tokens/min (≈ 2–3 tickets/min) and a daily number of
  requests per model that depends on your account (we have seen 100; a ticket uses
  about 2). Use a paid tier for real multi-user load. There is currently no Groq vision model
  on the free tier, so screenshot tickets fall back to their text.
- **Model download on first run** — the first ticket (or `/health/deep`) builds
  the retriever and downloads the embedder/cross-encoder. Expect a slow first call.
- **`HF_HUB_OFFLINE=1`** avoids accidental network calls once models are cached.
- **A2A endpoints return 503** until `A2A_API_KEY` is set — this is expected; the
  rest of the app runs fine without it.
- **OTP in dev** — with no SMTP configured, `/auth/register` returns the OTP inline
  as `dev_otp`. Five wrong `/auth/verify-otp` guesses lock the code (request a new one); ten guesses
  or ten codes for one email within 15 minutes pause it.
- **Enterprise API 401** — the backend and the mock API must share the exact same
  `ENTERPRISE_API_SECRET`.
- **Postgres checkpointer (optional)** — `agents/graph.py` can use
  `AsyncPostgresSaver` for crash recovery if you install
  `langgraph-checkpoint-postgres` + `psycopg[binary]`; it's off by default.

---

## 10. Deployment

The image is built from `Dockerfile` (multi-stage, non-root user) and contains the API
and the web app; docker-compose uses the same file.
`.dockerignore` keeps secrets, the DB, PII backups, and the venv out of the image
— **keep it tracked**. The image runs on any container host; nothing is deployed at the
moment. (`.gcloudignore` does the same job for uploads to Google Cloud.)

```bash
docker build -t neuradesk .
docker run -p 8000:8000 --env-file .env neuradesk
```

The image is large (about 11 GB on Apple silicon): PyTorch brings about 4.4 GB of
graphics-card libraries that the app doesn't use. Installing the CPU build of PyTorch
would remove them.

Before shipping an image, confirm no secret is in it:

```bash
docker run --rm neuradesk sh -c 'ls -la /app/.env 2>/dev/null || echo "no .env in image ✓"'
```

**Updates.** Keep `--timeout-graceful-shutdown 5` if you override the start command:
without it an open admin dashboard keeps the old server waiting until the host kills it.
After those 5 seconds running tickets get `SHUTDOWN_GRACE_SECONDS` (20) to finish, so the
host must allow at least 30 seconds before it kills a stopping container (the ECS default;
`docker stop -t 30` locally, because Docker's own default is 10).

**Several copies.** Any number of processes or containers may start at once. Set
`RATE_LIMIT_STORAGE_URI` to a shared Redis, or each process counts its limits separately.
The limits per email address are in the database and always shared.

---

## 11. Project structure

```
neuradesk/
├── agents/          # LangGraph nodes + typed TicketState (the agent workflow)
├── api/             # FastAPI app: auth, tickets, WebSocket, IT and HR desks, approvals, helpdesk, A2A, models
├── core/            # config, LLM factory, DSPy config, injection guard, secret encryption, outbound address checks
├── services/        # mock ITSM/HR/IAM enterprise APIs + audit log
├── rag/             # embeddings, reranking, text splitting + data/
├── dspy_modules/    # DSPy triage signature + compiled classifier + training data
├── notifications/   # Slack webhook alerts
├── storage/         # GCS image upload
├── tracing/         # LangSmith helpers, and the client that keeps content private
├── alembic/         # DB migrations
├── frontend/        # React + TypeScript + Vite SPA
├── tests/           # pytest suite + RAGAS eval + load test
├── ARCHITECTURE.md  # diagrams and design decisions
├── mcp_server.py    # MCP stdio tool server (Claude Desktop, etc.)
├── Dockerfile       # production image
└── docker-compose.yml
```
