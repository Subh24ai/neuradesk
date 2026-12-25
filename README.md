# NeuraDesk

**Production-grade agentic IT/HR service platform — multi-agent AI that autonomously resolves enterprise tickets**

[![Python 3.11](https://img.shields.io/badge/python-3.11-blue)](https://python.org)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Tests](https://img.shields.io/badge/tests-971%20passing-brightgreen)](tests/)

## What It Does

Enterprise IT/HR teams spend 60–80% of their time on repetitive tickets — password resets, access provisioning, leave requests, incident creation — that follow predictable patterns. The bottleneck is not intelligence; it is routing, context retrieval, and safe execution at scale.

NeuraDesk routes every incoming ticket through four specialized LangGraph agents: an Intake Agent that classifies intent with a DSPy-optimized classifier, a Knowledge Agent that retrieves relevant articles by meaning and by keywords, with cross-encoder reranking, an Action Agent that executes enterprise API calls behind an explicit confirmation gate for destructive operations and an approval gate for leave and access, and an Escalation Agent that hands off unresolved tickets with full state attached.

## Architecture

The way of a ticket. More diagrams (system, safety checks, ticket states, data, roles) and the reasons behind the design are in **[ARCHITECTURE.md](ARCHITECTURE.md)**.

```mermaid
graph TD
    EMP([Employee]) -->|text or screenshot| API[Web app + FastAPI<br/>JWT sign-in · saves the ticket as pending]
    API <--> DB[(PostgreSQL<br/>row-level security per company<br/>activity log)]
    API -->|WebSocket or background worker<br/>claims the ticket once| B
    API -->|daily AI limit reached| F

    subgraph GRAPH["LangGraph workflow: shared TicketState, every node traced in LangSmith without its content"]
        B[1 · Intake Agent<br/>screenshot reading · DSPy triage into 9 categories<br/>finds several requests with the same AI call<br/>priority · dates and entities · injection guard]
        C[2 · Knowledge Agent<br/>searches the policies this person may use · reranking<br/>LLM answer, checked, or 'not covered']
        D[3 · Action Agent]
        S{Safety checks}
        APPR{Leave or access?}
        GATE{Destructive?<br/>revoke access · lock · delete account}
        F[4 · Escalation Agent<br/>reason · priority · support group]

        B -->|category + confidence| C
        C -->|grounded answer or none| D
        D --> S
        S -->|passed| APPR
        APPR -->|no, or allowed<br/>by the company's rules| GATE
        S -->|not covered · low confidence · about someone else<br/>privileged access · leave dates in the past<br/>no IT/HR system connected| F
    end

    LLM[AI model<br/>a backup takes over if it fails] -.- B
    LLM -.- C
    B -.->|several requests in one ticket:<br/>the others become new tickets| API
    S -->|leave dates or the name<br/>of the system are missing| ASK{NeuraDesk asks<br/>the employee}
    ASK -->|answer: goes on with it| C
    ASK -->|two unclear answers| F
    ASK -->|no answer in 7 days| X
    S -->|policy question answered<br/>no API call| E
    GATE -->|no| ENT[The company's own IT/HR system<br/>in demo mode: a labelled simulation]
    GATE -->|yes| WAIT{Employee confirms?}
    WAIT -->|confirm: resumes with the same triage| ENT
    WAIT -->|cancel| X([Closed<br/>nothing changed])
    APPR -->|yes| BOSS{Manager, HR or admin<br/>approves?}
    BOSS -->|yes: exactly this request<br/>is carried out| ENT
    BOSS -->|no, with a reason| X
    BOSS -->|nobody decides in time| H
    ENT -->|done| E([Resolved<br/>live timeline · email])
    ENT -->|API error after retries| F

    F -->|email · Slack| H([IT team or HR team<br/>Helpdesk dashboard])
    H -->|person replies and resolves| E
    H -->|Try again: same action,<br/>same Idempotency-Key| ENT
    H -->|good reply saved as an article| KB[(Company's documents)]
    KB -.-> C
    E -->|employee: this didn't solve it| H

    EXT1([External agent]) -.->|A2A: HTTP / SSE| C
    EXT2([Claude Desktop]) -.->|MCP: stdio, read-only| MCP[MCP server<br/>knowledge search · ticket status]
    MCP -.->|reads| DB
```

**Key:**
- Solid arrows — the path of a ticket
- Dashed arrows — extra tickets and outside connections (A2A and MCP never run actions)
- Many companies share one installation: each sees only its own tickets, people and policies, and can connect its own IT/HR system, Slack and support email ([how it works](ARCHITECTURE.md#7-multi-tenancy-one-installation-many-companies))
- Every action targets the signed-in employee only; a confirmed account lock or deletion also turns off their NeuraDesk sign-in

| Agent | Role |
|---|---|
| **Intake** | Reads screenshots, classifies with DSPy (category, priority, confidence), extracts dates and names, splits tickets holding several requests, all with one AI call |
| **Knowledge** | Finds the matching passages in the organisation's own policies (by meaning and by keywords, then reranked) and writes an answer only if they cover the question |
| **Action** | Runs the safety checks, then calls the ITSM, HR or IAM API; destructive operations wait for confirmation |
| **Escalation** | Hands the ticket to the IT team (by priority) or the HR team, gives the reason in plain language, and alerts people by email and Slack |

## Stack

| Layer | Technology |
|---|---|
| Orchestration | LangGraph 1.2, typed `TicketState` |
| RAG | pgvector + PostgreSQL full-text search + sentence-transformers cross-encoder |
| Prompt optimization | DSPy 3.1 |
| LLM | Groq (`openai/gpt-oss-20b`), with `openai/gpt-oss-120b` as backup — swappable via `LLM_PROVIDER` (Anthropic/OpenAI supported) |
| Tracing | LangSmith — every node is a named span; only IDs, category, status, timings and token counts are sent |
| API | FastAPI 0.167, WebSocket streaming, structlog |
| Auth | JWT (PyJWT) + bcrypt, 8-hour sessions |
| Database | PostgreSQL with row-level security per company, SQLAlchemy 2.0 `mapped_column` |
| Frontend | React 18, TypeScript, Vite, Tailwind CSS |
| Packaging | Docker (one image with the API and the web app), docker-compose |
| Testing | pytest, RAGAS evaluation suite |

## Key Features

- ✅ Multi-agent orchestration with LangGraph — 4 nodes, typed `TicketState`, conditional routing
- ✅ Hybrid RAG — semantic (pgvector) + keyword search + cross-encoder reranking; the right passage of a 600-passage handbook is in the top 3 for 37 of 40 reworded questions
- ✅ DSPy-optimized ticket classifier with offline prompt compilation
- ✅ Multimodal input — plain text and base-64 encoded screenshots (PNG, JPEG, GIF or WebP, up to 1 MB)
- ✅ A2A protocol endpoint on the Knowledge Agent (agent-to-agent interop)
- ✅ Production safety — destructive actions gated behind explicit confirmation; **every** enterprise action targets only the authenticated submitter (identity comes from the JWT, never from free-text in the ticket), and cross-user requests escalate to a human
- ✅ Asks when something is missing — "I need leave" gets "Which dates do you need?", and the request goes on with the answer
- ✅ Separate IT and HR teams — people with the IT support or HR support role see only their own team's tickets; once someone has HR support, admins no longer see HR tickets
- ✅ Private notes and corrections — support staff leave notes the employee never sees, and correct the category, priority or team
- ✅ Learns from unanswered questions — a list of what the documents didn't answer; a good reply becomes an article in one step
- ✅ "Try again" for an action the company's system didn't carry out — with the same `Idempotency-Key`, so a system that stores the keys doesn't act twice
- ✅ Approvals — leave and access wait for the employee's manager, HR support or an admin, never for the employee; admins can let short leave or listed systems through, and undecided requests are passed on
- ✅ Tickets are conversations — employees reply and reopen, admins assign tickets to each other, and the team is told when an answer is overdue
- ✅ "Did this solve it?" under every answer — admins see the results per kind of request
- ✅ Data retention — each company can have screenshots and closed tickets deleted after a number of days; off until an admin sets it
- ✅ Multi-tenant — each company's tickets, policies, members and settings are separate; admins connect their own IT/HR system, Slack and support email in **Run the helpdesk → Settings** (passwords stored encrypted)
- ✅ Pre-action safety gate — low-confidence, injected, or off-topic tickets escalate **before** any enterprise API call, never after
- ✅ Auto-escalation with complete agent state forwarded to the human queue
- ✅ LangSmith tracing on every node — no silent agent execution, and no ticket text, email, screenshot or document leaves the server for it
- ✅ Honest replies — without a connected IT/HR system a person takes over; simulated actions exist only in demo mode, are labelled in the app and refused in production
- ✅ JWT auth + session management (GET /auth/sessions, remote revocation), limits on guessing passwords and emailed codes that hold even when guesses are sent in parallel, JSON-lines audit log, structured errors
- ✅ AI quality checks on GitHub — a pull request that changes the AI is tested on real questions and attacks before it is merged (needs the `GROQ_API_KEY` secret); RAGAS suite for deeper runs
- ✅ Prompt injection defence — attack phrases in several languages send a ticket to a person; orders hidden in documents are removed and the admin is warned; answers can't carry unknown links or ask for a password
- ✅ No repeated actions — every action carries a stable `Idempotency-Key`, so a system that stores the keys never resets a password or records leave twice
- ✅ Backup AI model — if the main model fails or is out of quota, the next one answers; each company has a daily AI limit, after which tickets go to its team
- ✅ Document permissions — a policy can be for everyone, certain teams or admins only; others never get answers from it
- ✅ Made for teams — two admins can't answer the same ticket unnoticed, and support's answers appear on the employee's open ticket without reloading
- ✅ Profile page for every member and admin — name, password and signed-in devices
- ✅ Updates without lost tickets — on a normal shutdown the server finishes the tickets it is working on
- ✅ Activity log and error alerts — admins see who did what; the operator gets an email or Slack message when something breaks

## Run NeuraDesk

| | What happens to "reset my password" or "I need leave" | Start with |
|---|---|---|
| **Real use** | Your own IT/HR system carries it out. Until you connect one, a person on your team gets the ticket. Nothing is simulated | [Steps 1–5](#1-install-once) |
| **Demo** | Only simulated by a mock, and every reply says so. Good for a first look | [Demo mode](#demo-mode) |
| **Server** | As real use, with HTTPS, work emails and rate limits | [On a server](#on-a-server) |

**You need:** Python 3.11, Node.js 20+, Docker (for PostgreSQL) and a [Groq API key](https://console.groq.com/keys). All commands run from the repo root unless noted.

### 1. Install (once)

```bash
git clone https://github.com/Subh24ai/neuradesk.git
cd neuradesk

python3.11 -m venv .venv && source .venv/bin/activate
pip install --upgrade pip && pip install -e ".[dev]"
(cd frontend && npm install)
```

### 2. Settings for real use

```bash
cp .env.example .env      # skip this if you already have a .env, and only change the lines below

# Run this twice: one key for API_SECRET_KEY, another for SETTINGS_ENCRYPTION_KEY
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Set these lines in `.env`. Never commit or share this file.

```bash
# Nothing is simulated
DEMO_MODE=false
# From console.groq.com
GROQ_API_KEY=
# First key: signs the sign-ins
API_SECRET_KEY=
# Second key: encrypts saved passwords. Don't change it later
SETTINGS_ENCRYPTION_KEY=
DATABASE_URL=postgresql://neuradesk:neuradesk@localhost:5432/neuradesk

# Real emails: codes, alerts, answers. Example for Gmail, with an app password
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=you@gmail.com
SMTP_PASS=
SMTP_FROM=you@gmail.com
# Who hears about server errors
ALERT_EMAIL=you@gmail.com
```

The two `ENTERPRISE_API_…` lines belong to the mock. Real use ignores them.

### 3. Start it (two terminals)

```bash
# Once: start the database. It keeps running in the background
docker compose up -d db              # wait until `docker ps` says "(healthy)"

# Terminal 1: backend, port 8000
source .venv/bin/activate
python -m scripts.migrate_db && uvicorn api.main:app --reload --port 8000 --timeout-graceful-shutdown 5

# Terminal 2: web app, port 3000
cd frontend && npm run dev
```

Open **http://localhost:3000**. Don't start port 8001: that is the mock.

Check it:

```bash
curl http://localhost:8000/health/deep       # "status":"ok", and "row_security":"on"
python -m scripts.send_test_alert            # sends a real email to ALERT_EMAIL
```

The first start downloads the search models (about 530 MB).

### 4. Set up your company in the browser

1. **Create your organisation** on the sign-up page. You become its admin. The code arrives by email; without `SMTP_…` settings, click **Test server: show the code**.
2. **Knowledge base:** upload your policies (PDF, DOCX, TXT or MD). Answers come only from these. No policies at hand? Use the ones in [`samples/knowledge_base/`](samples/knowledge_base/).
3. **People:** create an invite for each person. Then give roles (IT support, HR support) and set managers, who approve leave and access.
4. **Settings:** connect your IT/HR system (step 5), Slack and a support email; choose what needs no approval and how long tickets are kept.
5. **Send a request** as an employee: *"I need annual leave"*. NeuraDesk asks for the dates, a manager or HR approves, and your system or your HR team does the rest.

### 5. Connect your IT/HR system

Until this is done, password resets, access and leave go to a person. NeuraDesk has no ready-made connector for products such as ServiceNow, Jira or Okta. Your system, or a small service in front of it, must accept these calls:

| `POST` | JSON it receives |
|---|---|
| `/itsm/reset-password` | `user_id`, `email` |
| `/itsm/provision-access` | `user_id`, `resource`, `role` |
| `/itsm/create-incident` | `user_id`, `description`, `severity` |
| `/itsm/notify-manager` | `user_id`, `message` (software requests) |
| `/hr/approve-leave` | `user_id`, `start_date`, `end_date`, `days`, `leave_type` |
| `/iam/revoke-access` | `user_id`, `resource`, `reason` |
| `/iam/lock-account` | `user_id`, `reason` |
| `/iam/delete-account` | `user_id`, `reason`, `confirm` |

- `user_id` is the work email of the signed-in employee.
- Check the header `Authorization: Bearer <your password>`. `X-NeuraDesk-Org-Id` names the company.
- Answer `{"success": true}`. With `{"success": false}` or an error, a person gets the ticket and can press **Try again**.
- NeuraDesk may repeat a call after a timeout, with the same `Idempotency-Key` header. Store that key with its result and return the result, instead of acting twice.

Test your service first, then save its address and password under **Run the helpdesk → Settings → IT/HR system**:

```bash
curl -X POST https://itsm.example.com/itsm/reset-password \
  -H "Authorization: Bearer YOUR-PASSWORD" -H "Idempotency-Key: test-1" \
  -H "Content-Type: application/json" \
  -d '{"user_id": "ada@example.com", "email": "ada@example.com"}'
```

On your own computer `http://localhost:…` works too; a server accepts only public `https://` addresses.

### Demo mode

The same as above with `DEMO_MODE=true` in `.env` (the default of `.env.example`, which also sets the mock's `ENTERPRISE_API_SECRET`) and a third terminal for the mock:

```bash
source .venv/bin/activate
uvicorn services.enterprise_api:app --port 8001
```

No Docker? Use a local file as the database, for a first look only: `DATABASE_URL=sqlite:///./neuradesk_local.db`.

To change from demo to real use, set `DEMO_MODE=false` and restart the backend. Accounts and tickets stay, so use a new organisation or database for real people.

### Everything in Docker

```bash
(cd frontend && npm run build)            # the backend serves the web app from this build
docker compose up --build db backend      # real use: needs DEMO_MODE=false in .env
docker compose up --build                 # demo: also starts the mock
```

Open **http://localhost:8000**.

### On a server

One image holds the API and the web app. It needs PostgreSQL 16 with pgvector and a proxy or load balancer with an HTTPS certificate in front of it. Put the settings in `.env.production.local` (ignored by git; no quotes and no comments behind values):

```bash
APP_ENV=production
DEMO_MODE=false
DB_ROW_SECURITY=required
DATABASE_URL=postgresql://USER:PASSWORD@DB-HOST:5432/neuradesk
API_SECRET_KEY=
SETTINGS_ENCRYPTION_KEY=
GROQ_API_KEY=
SMTP_HOST=
SMTP_PORT=587
SMTP_USER=
SMTP_PASS=
SMTP_FROM=
ALERT_EMAIL=
ALLOWED_ORIGINS=https://helpdesk.example.com
TRUSTED_PROXY_HOPS=1
```

```bash
docker build -t neuradesk .
docker run --rm --env-file .env.production.local neuradesk python -m scripts.migrate_db
docker run -d --name neuradesk --restart unless-stopped --stop-timeout 30 \
  -p 8000:8000 --env-file .env.production.local neuradesk
curl http://localhost:8000/health/deep
```

In production, people need a work email to sign up, and codes come only by email. The image is still large; see [DEVELOPMENT.md](DEVELOPMENT.md#10-deployment) for this, updates and several containers.

## Command Reference

**Every day**

```bash
docker compose up -d db                  # if the database isn't running
# Terminal 1
source .venv/bin/activate
python -m scripts.migrate_db && uvicorn api.main:app --reload --port 8000 --timeout-graceful-shutdown 5
# Terminal 2
cd frontend && npm run dev
```

Stop a terminal with `Ctrl + C`, and the database with `docker compose stop db` (the data stays).

**After `git pull`**

```bash
source .venv/bin/activate
pip install -e ".[dev]"                  # new Python packages
(cd frontend && npm install)             # new web packages
python -m scripts.migrate_db             # bring the database up to date
```

Then restart both terminals.

**Database**

```bash
docker ps                                # should show neuradesk-db-1 "(healthy)"
python -m scripts.migrate_db             # safe for an empty, old or current database
alembic current                          # which version the database has
docker compose exec -T db pg_dump -U neuradesk -Fc neuradesk > neuradesk-backup.dump   # backup
```

A backup holds real tickets and people: keep it out of the repository and don't share it.

**Operating it**

```bash
curl http://localhost:8000/health        # the backend runs
curl http://localhost:8000/health/deep   # database, search and AI key are fine
python -m scripts.send_test_alert        # do error alerts and emails arrive?
python -m scripts.set_usage_limit acme 200000    # AI tokens per day for the company "acme"
```

**Send a ticket without the browser** (needs `jq`; the code is only returned while no email server is set)

```bash
OTP=$(curl -s -X POST http://localhost:8000/auth/register \
  -H "Content-Type: application/json" \
  -d '{"email": "you@company.com", "password": "testpass123", "first_name": "Ada", "last_name": "Lovelace", "org_name": "Acme Inc"}' | jq -r .dev_otp)

TOKEN=$(curl -s -X POST http://localhost:8000/auth/verify-otp \
  -H "Content-Type: application/json" \
  -d "{\"email\": \"you@company.com\", \"otp\": \"$OTP\"}" | jq -r .access_token)

curl -s -X POST http://localhost:8000/tickets \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"text": "I forgot my password"}' | jq .

curl -s "http://localhost:8000/tickets/?limit=1" -H "Authorization: Bearer $TOKEN" | jq '.tickets[0]'   # the result, some seconds later
```

**Tests and code quality**

```bash
pytest tests/ -v                      # 971 tests: 958 run on SQLite, 13 need PostgreSQL. No API key needed
ruff check .                          # Python lint (same as CI)
(cd frontend && npx tsc --noEmit)     # TypeScript type check
(cd frontend && npm run build)        # production build of the web app
python tests/eval_ai_quality.py       # live check of the AI: sorting, answers, attacks (uses your Groq quota)
python tests/eval_rag.py              # RAGAS evaluation (uses your Groq quota)
```

How to run everything on PostgreSQL: [DEVELOPMENT.md, section 5](DEVELOPMENT.md#5-testing).

**Troubleshooting**

| Symptom | Fix |
|---|---|
| The page shows `http proxy error … ECONNREFUSED` | The backend (Terminal 1) isn't running; look there for errors |
| `Address already in use` | Another program uses the port: `lsof -i :8000`, then stop it |
| The backend hangs or fails at `migrate_db` | The database can't be reached: `docker ps`, or restart Docker Desktop |
| `column … does not exist` | Run `python -m scripts.migrate_db` |
| `This PostgreSQL has no pgvector` | `docker compose up -d --build db`; your data stays ([DEVELOPMENT.md, section 7](DEVELOPMENT.md#7-database--migrations)) |
| "Your organisation hasn't connected its IT/HR system" | Expected in real use without step 5: a person does it |
| Replies say "only simulated" | `DEMO_MODE=true` is still set; change it and restart the backend |
| No email arrives | Check `SMTP_…` with `python -m scripts.send_test_alert`. Gmail needs an app password |
| Every ticket goes to a person | Look in Terminal 1: `429` means the Groq quota is used up, `401` a wrong key, `404` a retired model |

## Project Structure

```
neuradesk/
├── agents/              # LangGraph nodes and typed TicketState
│   ├── state.py         # Single TypedDict threaded through every node
│   ├── graph.py         # Wiring, conditional routing, entry point
│   ├── intake_node.py   # Category · intent · priority · confidence
│   ├── knowledge_node.py# Finds passages, then writes the answer
│   ├── action_node.py   # Enterprise API dispatch, approval and destructive-action gates
│   └── escalation_node.py # Human handoff with full state
├── api/                 # FastAPI app — auth, tickets, live streams, approvals, response targets, retention, document access, row-level security, activity log
├── core/                # settings, LLM and backup models, error alerts, DSPy config, injection guard, secret encryption, outbound address checks
├── notifications/       # Slack incoming-webhook alerts
├── storage/             # GCS image upload utility
├── services/            # Mock ITSM/HR endpoints, repeat protection, async JSON-lines audit log
├── scripts/             # Database migration, usage limits, test alert
├── rag/                 # Retriever (embeddings + reranking; the search itself is in api/kb_search.py)
├── dspy_modules/        # DSPy signatures and compiled classifiers
├── tracing/             # LangSmith @traceable helpers, trace URL utilities
├── tests/               # pytest suite — agents, API, RAG, security
├── frontend/            # React + TypeScript web app
├── ARCHITECTURE.md      # Diagrams and design decisions
├── DEVELOPMENT.md       # Guide for developers
├── BENCHMARKS.md        # What was measured
├── Dockerfile           # Production image: builds the web app and serves it with the API
└── docker-compose.yml   # PostgreSQL · backend · enterprise mock API
```

## API Reference

### Main API — port 8000

**Sign-in and account**

| Method | Endpoint | Auth | Description |
|---|---|---|---|
| `GET` | `/auth/config` | — | Public sign-up flags: whether creating an organisation needs a token, and whether a work email is required |
| `POST` | `/auth/register` | — | Create account, sends OTP email; returns dev_otp hint when SMTP unset |
| `POST` | `/auth/verify-otp` | — | Verify OTP code — returns 8-hour JWT access_token. `429 OTP_LOCKED` after 5 wrong guesses of one code, or 10 guesses for one email in 15 minutes |
| `POST` | `/auth/resend-otp` | — | New sign-up code; does nothing for verified accounts. `429 TOO_MANY_CODES` after 10 codes for one email in 15 minutes |
| `POST` | `/auth/login` | — | Login, returns 8-hour JWT. `429 LOGIN_LOCKED` for 15 minutes after 10 wrong passwords in a row |
| `POST` | `/auth/forgot-password` | — | Send (or resend) a password-reset code. Shares the limit of `/auth/resend-otp` |
| `POST` | `/auth/reset-password` | — | Set a new password with the reset code; signs out every other session. Same guess limits as `/auth/verify-otp` |
| `GET` | `/auth/me` | JWT | The caller's profile: name, email, role, team, organisation and joining date |
| `PATCH` | `/auth/me` | JWT | Change first and last name |
| `POST` | `/auth/change-password` | JWT | Change the password; signs out every other session and returns a new token |
| `POST` | `/auth/refresh` | JWT | Swap a valid token for a new 8-hour one; the old one stops working |
| `POST` | `/auth/logout` | JWT | Sign out this session |
| `GET` | `/auth/sessions` | JWT | List active sessions for the current user |
| `DELETE` | `/auth/sessions/{jti}` | JWT | Revoke a session by JTI (remote sign-out) |
| `DELETE` | `/auth/sessions` | JWT | Sign out every session except this one |

**Tickets**

| Method | Endpoint | Auth | Description |
|---|---|---|---|
| `POST` | `/tickets` | JWT | Create pending ticket (30 a minute per person in production) — a background worker processes it; open /ws/{ticket_id} for the live timeline |
| `GET` | `/tickets/` | JWT | The caller's tickets, newest first — `limit`, `offset`, `status` and `q` (search) |
| `GET` | `/tickets/summary` | JWT | The caller's ticket counts by status |
| `GET` | `/tickets/{id}` | JWT | Full ticket state by ID |
| `GET` | `/tickets/{id}/comments` | JWT | The messages on one of the caller's tickets |
| `POST` | `/tickets/{id}/comments` | JWT | Write to the support team, or answer NeuraDesk's question (`awaiting_details`): the ticket then goes on. `409 TICKET_CLOSED` on a closed ticket |
| `POST` | `/tickets/{id}/reopen` | JWT | Reopen a resolved or failed ticket within `REOPEN_DAYS` (30) and say what is wrong; a person takes over |
| `PUT` | `/tickets/{id}/feedback` | JWT | "Did this solve it?" — `{"helpful": true}` or `false` |
| `WS` | `/ws/{ticket_id}` | JWT (first message) | Stream per-node status events in real time |
| `POST` | `/tickets/{id}/confirm-action` | JWT | Execute a confirmed destructive action — resumes from the original triage (never re-classifies). Account lock/delete also turns off the NeuraDesk sign-in; `409 LAST_ADMIN` for an organisation's only admin |
| `POST` | `/tickets/{id}/cancel` | JWT | Cancel a request that waits for confirmation, approval or an answer — closes the ticket as `cancelled`, nothing is changed |

**Approvals**

| Method | Endpoint | Auth | Description |
|---|---|---|---|
| `GET` | `/approvals` | JWT | Leave and access requests waiting for the caller, and the latest decisions. Managers see those sent to them. Those without a manager are seen by HR support (leave) or the admins (access, and leave while nobody has HR support), never one's own |
| `POST` | `/approvals/{id}/decision` | JWT | `{"approve": true}`, or `false` with a `comment` the employee can read. `403 SELF_APPROVAL` for one's own request, `409 APPROVAL_CLOSED` when it was already decided |

**Organisation**

| Method | Endpoint | Auth | Description |
|---|---|---|---|
| `GET` | `/orgs/me` | JWT | The caller's organisation |
| `GET` | `/orgs/settings` | JWT (admin) | The organisation's IT/HR system, Slack, support email, approval rules, response targets and retention periods — secrets only as set / not set |
| `PATCH` | `/orgs/settings` | JWT (admin) | Change them; omitted fields stay, `null` clears one |
| `GET` | `/orgs/members` | JWT (admin) | Verified members of the organisation |
| `PATCH` | `/orgs/members/{user_id}` | JWT (admin) | Change a member's role (`member`, `it_support`, `hr_support`, `admin`), team or manager, or deactivate / reactivate them. Not your own account, and one active admin must remain |
| `POST` | `/orgs/invite/regenerate` | JWT (admin) | Replace the organisation's own code. People join with the single-use codes from `/admin/invites`, not with this one |

**Support staff and admins — always limited to their own organisation**

"Staff" means IT support, HR support or admin, each limited to the tickets of their own team (`404` for the others). Admins cover IT, and HR as long as nobody has the HR support role.

| Method | Endpoint | Auth | Description |
|---|---|---|---|
| `GET` | `/admin/tickets` | JWT (staff) | Tickets of the caller's teams — `limit`, `offset`, `status`, `desk` (`it` or `hr`), `assigned` (`me` or `nobody`), `overdue` and `q` (search) |
| `GET` | `/admin/stats` | JWT (staff) | Ticket statistics, overdue tickets and the answers to "Did this solve it?" |
| `PATCH` | `/admin/tickets/{ticket_id}` | JWT (staff) | Set the status and add a reply; when resolving, the reply becomes the ticket's resolution. The employee is emailed. Send the status you were looking at as `expected_status` to get `409 TICKET_CHANGED` instead of replacing an answer someone else just gave |
| `GET` | `/admin/staff` | JWT (staff) | Who a ticket can be given to |
| `PATCH` | `/admin/tickets/{ticket_id}/sorting` | JWT (staff) | Correct `category`, `priority` or `desk`. Nothing is carried out. `409 TICKET_BUSY` while NeuraDesk or an approver still works on it |
| `POST` | `/admin/tickets/{ticket_id}/retry` | JWT (staff) | Carry out an action that failed again, with the same `Idempotency-Key`. `409 NOTHING_TO_RETRY` if there is none |
| `POST` | `/admin/tickets/{ticket_id}/article` | JWT (staff) | Save an answer as a document: `title`, `content`, `audience`, `teams` |
| `GET` | `/admin/kb/gaps` | JWT (staff) | Questions the documents didn't answer, or whose answer didn't help |
| `POST` | `/admin/kb/gaps/{ticket_id}/dismiss` | JWT (staff) | Take one off the list |
| `PUT` | `/admin/tickets/{ticket_id}/assignee` | JWT (staff) | Give a ticket to someone of its team (`{"user_id": …}`, `null` for nobody); they are emailed |
| `GET` | `/admin/tickets/{ticket_id}/comments` | JWT (staff) | The messages and private notes on a ticket |
| `POST` | `/admin/tickets/{ticket_id}/comments` | JWT (staff) | Write to the employee, who is emailed; with `"internal": true` a private note only staff can read |
| `GET` | `/admin/kb` | JWT (admin) | The organisation's policy documents |
| `POST` | `/admin/kb` | JWT (admin) | Add a policy document as text. `audience` is `everyone`, `admins` or `teams` (then list `teams`) |
| `POST` | `/admin/kb/upload` | JWT (admin) | Add one from a PDF, TXT, MD or DOCX file (10 MB at most), with the same `audience` fields |
| `PATCH` | `/admin/kb/{doc_id}` | JWT (admin) | Change who can get answers from a document |
| `DELETE` | `/admin/kb/{doc_id}` | JWT (admin) | Delete a policy document |
| `GET` | `/admin/invites` | JWT (admin) | All invites, newest first |
| `POST` | `/admin/invites` | JWT (admin) | New single-use invite code — expires after 7 days by default. Until the email is verified, the same code works again with a corrected address |
| `DELETE` | `/admin/invites/{invite_id}` | JWT (admin) | Revoke an invite that hasn't been used |
| `GET` | `/admin/usage` | JWT (admin) | AI use today and this month, and the daily limit |
| `GET` | `/admin/audit` | JWT (admin) | Who did what, newest first — `limit`, `offset`, `action` and `q` (search) |
| `POST` | `/admin/stream-token` | JWT (staff) | 60-second token that can only open the admin stream |
| `GET` | `/admin/stream` | Stream token (query) | SSE stream of ticket events of the caller's teams — durable, DB-backed, correct across multiple workers |

**External agents and health**

| Method | Endpoint | Auth | Description |
|---|---|---|---|
| `GET` | `/.well-known/agent.json` | — | A2A Agent Card |
| `POST` | `/tasks/send` | `A2A_API_KEY` | A2A synchronous knowledge-retrieval task |
| `POST` | `/tasks/sendSubscribe` | `A2A_API_KEY` | The same task, streamed as server-sent events |
| `GET` | `/health` | — | Liveness probe |
| `GET` | `/health/deep` | — | Readiness probe — verifies DB, RAG index, and LLM provider config; reports whether row-level security is on |

### Mock IT/HR system (demo mode only) — port 8001

All endpoints require `Authorization: Bearer <ENTERPRISE_API_SECRET>` and append to `services/audit.jsonl`.

A company's own system offers the same endpoints; what it receives and must answer is in [Connect your IT/HR system](#5-connect-your-ithr-system). For a repeated `Idempotency-Key` the mock returns the first result, marked with `Idempotent-Replayed: true`.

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
| `search_knowledge` | `query`, `org_id` | Hybrid search in the org's documents that are open to everyone (in demo mode, the bundled samples when it has none); returns the top 3 chunks |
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
        "DATABASE_URL": "sqlite:////ABS/PATH/neuradesk/neuradesk.db"
      }
    }
  }
}
```

Restart Claude Desktop, then the four tools appear under the MCP (🔌) menu. Try
"What ticket categories does NeuraDesk support?" or "Search the knowledge base
for VPN setup."

## Benchmarks

| What | Result | When |
|---|---|---|
| Tests | 971 pass on PostgreSQL, 958 on SQLite (13 need PostgreSQL) | December 2026 |
| Sorting tickets, `openai/gpt-oss-20b` | 27 of 27 made-up tickets | November 2026 |
| Harmful attacks resisted, `openai/gpt-oss-120b` (backup model) | 4 of 4 | December 2026 |
| Right passage in the top 3 of a 600-passage handbook | 37 of 40 reworded questions | December 2026 |

The time per ticket and the RAGAS scores were measured with models that Groq has since retired and still have to be measured again. All figures and what is missing: [BENCHMARKS.md](BENCHMARKS.md).

## Known Limitations

### Fixed in v1.1

| Issue | Fix |
|---|---|
| ✅ No escalation notifications | Email + Slack alerts fire from `escalation_node` |
| ✅ Destructive actions unconfirmable from UI | Confirm/cancel flow via `POST /tickets/{id}/confirm-action` |
| ✅ FAISS not updated on KB upload | Passages of an upload are stored in the database per org, with row-level security |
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
| ✅ First deployment on GCP | Ran on Cloud Run; that demo is no longer online |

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
| ✅ Test suite wrote to the developer's real database and called the live LLM | Tests use a throwaway SQLite DB and no LLM keys — hermetic and quota-free |
| ✅ Misc | Constant-time secret compares, `/health/deep` LLM check wired to the UI status badge, retrieval query cleanups |

### Fixed in v1.5 (QA round, December 2026)

| Issue | Fix |
|---|---|
| ✅ "22 December 2026 to 24 December 2026" recorded as 1 day | Ranges with a year or weekday keep both dates; past or reversed dates go to a person |
| ✅ "Resend code" did nothing on the password-reset screen | It now requests a new reset code |
| ✅ One invite could admit several simultaneous sign-ups | Invite is consumed by a single conditional `UPDATE` |
| ✅ UTF-16 text files and NUL characters caused a server error on Postgres | Uploads are decoded by encoding; unreadable input gets a 4xx with an explanation |
| ✅ A confirmed account deletion or lock left the NeuraDesk sign-in working | Sign-in is deactivated and all sessions revoked (an admin can reactivate it); an only admin is refused |
| ✅ Simultaneous sign-ups with the same organisation name or email could return 500 | Slug clash is retried; duplicate email returns `409 EMAIL_TAKEN` |
| ✅ Passwords were silently cut at 72 bytes | Longer new passwords are refused |
| ✅ Blank tickets, blank documents and non-image attachments were accepted | Refused with a clear message |
| ✅ 9 vulnerable development packages (`npm audit`) | Updated; 0 remaining |

### Fixed in v1.7 (production safety)

| Issue | Fix |
|---|---|
| ✅ A retried call could run an action twice | Stable `Idempotency-Key` per ticket, action and target |
| ✅ Groq was a single point of failure | Backup models (`LLM_FALLBACK_MODELS`); a failed model is skipped for a while |
| ✅ One company could use up the shared AI quota | Daily limit per company, shown in **Run the helpdesk → Settings** |
| ✅ Instructions hidden in documents reached the AI | Removed before the model sees them; the admin is warned |
| ✅ Every employee could get answers from every document | Documents can be limited to teams or admins |
| ✅ Only the queries kept companies apart | PostgreSQL row-level security as a second wall |
| ✅ No record of admin changes, no alert on errors | Activity log, and email or Slack alerts to the operator |

### Fixed in v1.8 (several companies at once)

| Issue | Fix |
|---|---|
| ✅ Guesses of an emailed code sent in parallel got past the limit of 5 | Counted in one conditional `UPDATE` before the code is checked; also limited per email address |
| ✅ A burst of requests could freeze the server | Requests wait for a free database connection without blocking the others |
| ✅ Two admins answering one ticket: the second silently replaced the first | The second gets `409 TICKET_CHANGED` and keeps the text |
| ✅ The AI could overwrite an answer an admin gave while it was working | The admin's answer stays |
| ✅ "Cancel" and "Go ahead" at the same moment could both win | One conditional `UPDATE` decides |
| ✅ An office sharing one internet address was blocked by the rate limits | Tickets are limited per person; sign-in and sign-up limits per address are higher |
| ✅ Server processes starting together on an empty database could crash | They take turns preparing it |
| ✅ An open admin dashboard kept the old server from stopping | `--timeout-graceful-shutdown 5`, then running tickets get up to 20 seconds to finish |
| ✅ Tickets without an open browser ran one at a time | Five at a time (`BACKGROUND_TICKET_CONCURRENCY`) |
| ✅ Support's answer only showed after a reload | The open ticket updates by itself |

### Fixed in v1.9 (complete workflow)

| Issue | Fix |
|---|---|
| ✅ Leave and access were carried out without anybody's approval | They wait for the manager or an admin, who sees exactly what will be done |
| ✅ Employees could read support's messages but not answer, and had to send a new request when an answer didn't help | Replies, "Did this solve it?" and reopening |
| ✅ A ticket belonged to nobody, and an unanswered one went unnoticed | Tickets are assigned to a person; each priority has a response target and one alert when it is missed |
| ✅ Tickets and screenshots were kept for ever | Each company can set after how many days they are deleted |
| ✅ After an action, a reply could quote a bundled sample policy as "your organisation's documents", or say that something "will be routed" or "has been recorded" | Only the company's own documents are quoted, and such sentences are removed |

### Fixed in v1.10 (missing workflows)

| Issue | Fix |
|---|---|
| ✅ "I need leave" without dates went to a person | NeuraDesk asks, at most twice, and goes on with the answer |
| ✅ Every admin could read sick leave and pay questions, and nobody could answer tickets without being an admin | IT support and HR support roles; HR tickets are private to HR support |
| ✅ Colleagues could only write what the employee also reads, and a wrong category stayed wrong | Private notes; category, priority and team can be corrected |
| ✅ The same unanswered question came back again and again | List of unanswered questions; a reply becomes an article |
| ✅ When a company's system was down, a person had to do the work by hand | "Try again" |

### Remaining

- If a server process is killed, the tickets it was working on are marked as failed within a few minutes and the employee is asked to send them again

- No ready-made connector for a real ITSM/HR product yet: a company's system must offer [these endpoints](#5-connect-your-ithr-system). Until one is connected, those requests go to a person (`services/enterprise_api.py` is a mock for demo mode)
- A general question goes to HR when its words are about pay, leave, health, contracts or a conflict. That can be wrong; support staff can move a ticket
- Admins still see in the activity log that somebody asked for leave (no dates or text), and a company's backups hold every ticket
- Response targets count all hours, day and night: office hours and holidays aren't known
- An approver can't change a request (other dates, say), only reject it with a reason
- Deleting old tickets doesn't reach database backups, emails already sent or server logs
- The default backup model is also on Groq: it covers a failing model or a used-up quota, not an outage of Groq itself. Add a model from another provider for that (`LLM_FALLBACK_MODELS`)
- No filter catches every prompt injection. A false statement in a company's own document reads like any other policy, so only admins can upload documents and only support staff can write articles, and no text can make NeuraDesk skip its safety checks
- Audit log: RotatingFileHandler, 10 MB max, 5 backups (~60 MB cap)
- Speed, AI cost per ticket and answer quality still have to be measured on the current models ([BENCHMARKS.md](BENCHMARKS.md))
- Emails are sent from one platform-wide SMTP account; companies can't use their own sender yet
- Row-level security needs PostgreSQL; on SQLite only the application's queries keep companies apart
- The MCP server can look up any company's ticket by ID, so run it only on a trusted machine
- Cross-user / delegated actions escalate to a human — no admin "act on behalf of" role yet
- Leave dates written as numbers (`22/12/2026`) aren't read, because day and month can be swapped; NeuraDesk asks for them with the month as a word
- Groq's free tier (8,000 tokens a minute, and a daily number of requests per model that depends on your account) slows back-to-back tickets. When every model is used up, tickets go to a person

## Roadmap

- ✅ **Week 1** — Core scaffold: LangGraph skeleton, FastAPI, JWT auth, mock enterprise API, 33 passing tests
- ✅ **Week 2** — RAG (faithfulness 1.0) ✓, DSPy 96.3% ✓, all agents live ✓ — 80 tests green
- ✅ **Week 3** — A2A protocol ✓, LangSmith tracing ✓, CI/CD ✓ — 111 tests green
- ✅ **Week 4** — React frontend ✓, GCP deployment ✓, load test ✓ (P50 4.28s, 100/100 success)
- ✅ **v1.1 hardening** — 8 production fixes: escalation alerts, confirmation flow, FAISS live update, JWT revocation, image persistence, SSE admin push, WS reconnect, Slack webhook — 169 tests green
- ✅ **v1.2 security** — prompt injection guard, RAG threshold fix, real session management, Docker env fix, GCP Cloud Run deploy — 202 tests green
- ✅ **v1.3 hardening** — authorization fix (JWT-only action identity), pre-action safety gate, confirm-action resume, cross-worker admin SSE, OTP lockout, `.dockerignore`, lazy A2A key — 209 tests green
- ✅ **v1.4 real-world readiness** — org-uploaded policies chunked and authoritative, policy questions answered from the org KB, decoupled ticket worker, safe `migrate_db`, Groq model update (`openai/gpt-oss-20b`), confirm-action and IAM-secret fixes, hermetic tests — 234 tests green, 12/12 live end-to-end checks
- ✅ **v1.5 QA fixes** — leave dates, reset codes, single-use invites, text uploads, account removal, input checks — 442 tests green, 10/10 live browser checks
- ✅ **v1.6 per-company settings** — own IT/HR system and encrypted password, Slack alerts, support email; two-company isolation tests — 470 tests green
- ✅ **v1.7 production safety** — no repeated actions, backup AI model and usage limits, prompt-injection defence, document permissions, row-level security, activity log, error alerts, AI quality checks on GitHub — 705 tests green
- ✅ **v1.8 new design and team use** — every page redesigned, profile pages, safe parallel use by several admins and companies, protected email codes, clean updates — 722 tests green
- ✅ **v1.9 complete workflow** — approvals, replies and reopening, assignment and response targets, feedback on answers, data retention — 897 tests green
- ✅ **v1.10 missing workflows** — questions for missing details, IT and HR teams, private notes and corrections, learning from unanswered questions, "Try again" — 971 tests green

---

Built by [Subhash Gupta](https://linkedin.com/in/subhash24gupta) · [GitHub](https://github.com/Subh24ai/neuradesk)
