# NeuraDesk — Architecture

How NeuraDesk is built, what happens to a ticket, and why it was done this way. To run it, see [README.md](README.md#run-neuradesk); to change it, see [DEVELOPMENT.md](DEVELOPMENT.md).

**Diagrams:** [the whole system](#the-whole-system) · [a ticket's way through the agents](#a-tickets-way-through-the-agents) · [the safety checks](#the-safety-checks-in-order) · [the life of a ticket](#the-life-of-a-ticket) · [an approved request, step by step](#an-approved-request-step-by-step) · [answering from documents](#answering-from-documents) · [who sees and decides what](#who-sees-and-decides-what) · [the data](#the-data) · [real, demo and production](#real-demo-and-production)

---

## The whole system

One server process holds the web app, the API and the background jobs. Several can run side by side: everything they share is in the database.

```mermaid
flowchart LR
    subgraph People
        EMP([Employee])
        MAN([Manager])
        STAFF([IT support · HR support<br/>Admin])
    end

    subgraph Server["NeuraDesk server (FastAPI)"]
        WEB[Web app<br/>React]
        API[API<br/>sign-in · tickets · approvals<br/>helpdesk · settings]
        LIVE[Live updates<br/>WebSocket for employees<br/>event stream for staff]
        AG[[Four agents<br/>LangGraph]]
        BG[Background jobs<br/>waiting tickets · approvals not decided<br/>unanswered questions · overdue alerts<br/>deleting old data]
    end

    DB[(PostgreSQL<br/>tickets · people · documents<br/>search vectors · activity log<br/>row-level security)]

    EMP & MAN & STAFF --> WEB --> API
    WEB <--> LIVE
    API --> DB
    LIVE --> DB
    LIVE -->|claims a watched ticket| AG
    BG -->|claims the others| AG
    BG --> DB
    AG --> DB

    AG -->|sorting and answers| LLM[AI model at Groq<br/>and a backup model]
    AG -->|actions, with a repeat-safe key| SYS[The company's own<br/>IT/HR system]
    AG -->|IDs, timings, tokens only| LS[LangSmith<br/>optional]
    AG & API & BG -->|alerts, codes| MAIL[Email server]
    AG & BG -->|alerts| SLACK[Slack<br/>optional]

    OTHER([Another AI agent]) -->|A2A: questions only| API
    CLAUDE([Claude Desktop]) -->|MCP: read-only, local| MCP[mcp_server.py] --> DB
```

| Part | Code |
|---|---|
| Agents | `agents/` — `intake_node`, `knowledge_node`, `action_node`, `escalation_node`, wired in `graph.py` |
| API and live updates | `api/main.py`, `auth.py`, `org.py`, `admin.py`, `approvals.py`, `conversation.py` |
| Rules about people | `api/desks.py` (IT and HR teams), `kb_access.py` (documents), `row_security.py` (companies) |
| Background jobs | started in `api/main.py`: `_pending_ticket_worker` and `_stale_ticket_recovery_loop` |
| Document search | `api/kb_search.py` (database), `rag/retriever.py` (ranking) |
| AI models and limits | `core/llm.py`, `core/usage.py`, `api/usage.py` |
| Web app | `frontend/src/` |

---

## A ticket's way through the agents

```mermaid
flowchart TD
    U([Employee<br/>text or screenshot]) --> API[API saves the ticket as pending]
    API -->|claimed once, by the open browser page<br/>or the background worker| LIMIT{Daily AI limit<br/>used up?}
    LIMIT -->|yes| ES
    LIMIT -->|no| IN

    subgraph G["LangGraph: one shared TicketState"]
        IN[1 · intake_node<br/>reads the screenshot · sorts with DSPy<br/>category · priority · confidence · dates and names]
        KN[2 · knowledge_node<br/>searches the documents this person may use<br/>writes an answer only if they cover it]
        AC[3 · action_node<br/>safety checks, then the IT/HR system]
        ES[4 · escalation_node<br/>reason · IT or HR team · alerts]
        IN --> KN --> AC
        AC -->|a check stopped it,<br/>or the system failed| ES
    end

    IN -.->|several requests in one message:<br/>the others become tickets of their own| API
    AC -->|done, or answered| DONE([resolved])
    AC -->|a detail is missing| Q([awaiting_details])
    AC -->|leave or access| AP([awaiting_approval])
    AC -->|removes access or an account| CO([awaiting_confirmation])
    ES --> P([escalated<br/>IT team or HR team])

    Q -->|the employee answers| IN
    AP -->|approved| IN
    CO -->|the employee confirms| IN
    P -->|Try again| IN
    P -->|a person replies| DONE
```

A ticket that goes on runs through the same graph, but what was decided stays decided: `intake_node` hands the stored sorting through without asking the AI. After an approval or "Try again" `knowledge_node` is skipped too, so no AI is involved at all.

---

## The safety checks, in order

`action_node` calls an IT/HR system only when every check has passed. The AI never decides here: the checks use the signed-in user, stored decisions and fixed rules.

```mermaid
flowchart TD
    S([Sorted ticket]) --> A{Is there an action<br/>for it?}
    A -->|no, a question| K{Answered from the company's<br/>documents, and sure enough?}
    K -->|yes| OK([resolved<br/>no system called])
    K -->|no| H
    A -->|yes| B{Confidence at least 0.6?<br/>An attack phrase lowers it to 0.3}
    B -->|no| H([A person])
    B -->|yes| C{About the signed-in<br/>employee only?}
    C -->|no| H
    C -->|yes| D{Admin, production or<br/>'every system' access?}
    D -->|yes| H
    D -->|no| E{Dates or the system's<br/>name missing?}
    E -->|yes| Q([Ask the employee<br/>at most twice])
    E -->|leave in the past<br/>or in reverse order| H
    E -->|no| F{Leave or access, and<br/>not approved yet?}
    F -->|yes| AP([Wait for approval])
    F -->|no, or the company's<br/>rules allow it| I{IT/HR system connected,<br/>or demo mode?}
    I -->|no| H
    I -->|yes| J{Removes access or an account,<br/>and not confirmed?}
    J -->|yes| CO([Wait for the employee])
    J -->|no| CALL[Call the system for the signed-in user<br/>up to 4 tries, always with the same key]
    CALL -->|success| DONE([resolved])
    CALL -->|failed or refused| T([A person, with 'Try again'])
```

---

## The life of a ticket

```mermaid
stateDiagram-v2
    direction LR
    [*] --> pending: sent
    pending --> processing: claimed once
    processing --> resolved: answered or done
    processing --> escalated: needs a person
    processing --> awaiting_details: detail missing
    processing --> awaiting_approval: leave or access
    processing --> awaiting_confirmation: removes something
    processing --> failed: crash or time limit (2 min)

    awaiting_details --> pending: answered
    awaiting_details --> cancelled: cancelled, or no answer in 7 days
    awaiting_approval --> pending: approved
    awaiting_approval --> rejected: rejected with a reason
    awaiting_approval --> escalated: nobody decided in time
    awaiting_approval --> cancelled: cancelled
    awaiting_confirmation --> processing: confirmed
    awaiting_confirmation --> cancelled: cancelled

    escalated --> resolved: a person replies
    escalated --> pending: Try again
    resolved --> escalated: reopened within 30 days
    failed --> escalated: reopened within 30 days
```

While it is processed a ticket also passes through `triaging`, `retrieving` and `acting`, which the live timeline shows. Every change of status is one conditional `UPDATE`, so two people or two servers can't both win.

---

## An approved request, step by step

```mermaid
sequenceDiagram
    actor E as Employee
    participant N as NeuraDesk
    participant AI as AI model
    actor M as Manager or HR
    participant S as Company's IT/HR system

    E->>N: "I need annual leave"
    N->>AI: What kind of request is this?
    AI-->>N: leave, 99% sure
    N-->>E: Which dates do you need?
    E->>N: 4 to 6 January 2027
    Note over N: Stores exactly what would be done
    N-->>M: Email: a request is waiting
    M->>N: Approve
    Note over N: Uses the stored request, asks no AI
    N->>S: approve-leave, with an Idempotency-Key
    alt the system accepts it
        S-->>N: success
        N-->>E: Approved by …, your leave is recorded
    else it fails
        N-->>E: A person is taking over
        Note over N: The HR team can press "Try again".<br/>With the same key the system can skip a repeat
    end
```

---

## Answering from documents

```mermaid
flowchart TD
    subgraph Upload
        F[Policy file or text,<br/>or a saved reply] --> W[Warn about sentences<br/>addressed to the AI] --> SP[Split into passages] --> EM[Embed once] --> V[(kb_passages<br/>pgvector)]
    end
    subgraph Question
        Q([Question]) --> AU[Only documents this<br/>person may use] --> M[20 closest in meaning] & KW[20 best by keywords]
        V --> M & KW
        M & KW --> CE[Cross-encoder<br/>ranks them] --> TOP[Best 3]
        TOP --> L[AI writes an answer,<br/>or says 'not covered'] --> CK[Check: no unknown links,<br/>no request for passwords]
    end
    CK -->|covered| R([Answer])
    L -->|not covered| G([A person answers]) --> GAP[Unanswered questions] -->|save as article| F
```

---

## Who sees and decides what

```mermaid
flowchart TD
    T([New ticket]) --> D{Leave, or a question about pay, leave,<br/>health, contracts or a conflict?}
    D -->|no| IT[IT desk<br/>IT support and admins]
    D -->|yes| HR{Does anyone have<br/>the HR support role?}
    HR -->|yes| HRT[HR desk<br/>HR support only]
    HR -->|no| ADM[HR desk<br/>admins]
    IT <-->|staff can move a ticket| HRT

    R([Leave or access<br/>needs approval]) --> MG{Has the employee<br/>an active manager?}
    MG -->|yes| MAN[Manager decides]
    MAN -->|not in time| POOL
    MG -->|no| POOL{Leave?}
    POOL -->|yes| H2[HR support, or admins<br/>if there is nobody else]
    POOL -->|no| A2[Admins]
    H2 & A2 -->|not in time| SUP([Support team])
```

Nobody can approve their own request. The full table of roles is in [section 15](#15-an-it-team-and-an-hr-team).

---

## The data

```mermaid
erDiagram
    organizations ||--o{ users : has
    organizations ||--o| org_configs : "settings, encrypted passwords"
    organizations ||--o{ org_usage : "AI use per day"
    organizations ||--o{ invites : "single-use codes"
    organizations ||--o{ tickets : has
    organizations ||--o{ org_knowledge_docs : has
    organizations ||--o{ audit_events : "activity log"
    organizations ||--o{ admin_events : "live feed"
    users ||--o{ tickets : sends
    users |o--o{ users : manages
    users ||--o{ user_sessions : "signed-in devices"
    tickets ||--o{ ticket_comments : "messages, questions, private notes"
    tickets ||--o{ approvals : "may wait for"
    org_knowledge_docs ||--o{ kb_passages : "split into"

    tickets {
        string status
        string desk "it or hr"
        string category
        string assigned_to
        datetime due_at
        bool kb_gap "unanswered question"
        json resume "what the next run starts from"
    }
    approvals {
        string approver_id "empty: HR or admins"
        json snapshot "exactly what will be done"
        string status
    }
    users {
        string role "member, it_support, hr_support, admin"
        string team
        string manager_id
    }
```

`login_attempts` (pauses after wrong passwords) and `token_blocklist` (signed-out sessions) belong to no company. The tables are defined in `api/models.py`, the changes to them in `alembic/versions/`.

---

## Real, demo and production

| | Real, on your computer | Demo | Production server |
|---|---|---|---|
| Settings | `DEMO_MODE=false` | `DEMO_MODE=true` | `APP_ENV=production`, `DEMO_MODE=false` |
| Who carries out actions | The company's own system; without one, a person | The mock (`services/enterprise_api.py`); every reply says it was simulated | As on the left; the server refuses to start in demo mode |
| Company without documents | A person answers | Made-up sample policies answer | A person answers |
| Address of the company's system | `http://` and private networks allowed | — | Public `https://` only |
| Sign-up codes without an email server | Shown on the screen | Shown on the screen | Refused: email is required |
| Work email needed to sign up | No | No | Yes |
| Rate limits per address and person | Off | Off | On |

```mermaid
flowchart LR
    B([Browser]) -->|HTTPS| PX[Load balancer or proxy<br/>certificate]
    PX --> C1[NeuraDesk container]
    PX --> C2[NeuraDesk container]
    C1 & C2 --> PG[(PostgreSQL 16<br/>with pgvector, backups)]
    C1 & C2 --> RD[(Redis<br/>shared rate limits,<br/>for several containers)]
    C1 & C2 --> OUT[Groq · email server · Slack<br/>companies' IT/HR systems]
```

NeuraDesk isn't deployed anywhere at the moment. The picture shows what the image needs around it.

---

## Guardrail Specification

Every destructive operation is gated by an explicit confirmation flag in `TicketState`.
The action node checks this before dispatching — it never auto-executes.

| Guard | Trigger | Behaviour |
|---|---|---|
| **Destructive action gate** | `intent` ∈ `{access_revoke, account_lock, account_delete}` | Requires `action_confirmed=True` in state; otherwise stops at `status="awaiting_confirmation"` until the employee confirms or cancels |
| **Account removal** | Confirmed `account_lock` / `account_delete` | Deactivates the NeuraDesk sign-in and revokes its sessions; refused for an organisation's only admin |
| **Leave dates** | No dates, or past or reversed dates | Escalates instead of recording leave (a question without dates is answered from policy) |
| **Approval gate** | `intent` ∈ `{leave_approval, access_request}` | Stops at `status="awaiting_approval"` until the employee's manager, HR support (leave) or another admin approves, unless the company's own rules allow it. Nobody can approve their own request; if nobody else can, it escalates |
| **Missing detail** | Leave without readable dates, access or software without a name | Asks the employee (`status="awaiting_details"`), at most twice, then a person takes over. Closed after `DETAILS_DAYS` without an answer |
| **Cross-user and privileged requests** | Names another person, or asks for admin/production access | Escalates; the action target is always the signed-in submitter |
| **No IT/HR system connected** | An action is needed, but the company has connected no system and `DEMO_MODE` is off | Escalates and says that nothing was changed; no confirmation is asked for |
| **Demo mode** | `DEMO_MODE=true` | Actions are simulated by the mock. The app shows a banner and every reply ends with a note. The server refuses to start with it in production |
| **Several requests** | The AI finds further requests in a ticket | Only text the employee typed can become a ticket of its own. A rephrased, unclear or longer list goes to a person whole |
| **Company separation** | Any request for another company's ticket, member, policy or invite | `404`, as if it did not exist |
| **Company-entered addresses** | Saving an IT/HR address, and again before every call | In production only public `https://` addresses are called; otherwise the ticket escalates |
| **Two people, one ticket** | Two admins answer, an admin answers while the agents work, or "Cancel" meets "Go ahead" | The first one counts. A second admin is told (`409 TICKET_CHANGED`); the agents never replace a person's answer |
| **Guessing emailed codes** | More than 5 guesses of a code, or 10 for one email in 15 minutes | Refused, also when the guesses arrive together or a new code is requested |
| **Repeated calls** | A timeout, a retry or a restarted worker | The call carries the same `Idempotency-Key`, so the IT/HR system returns the first result instead of acting again |
| **Attack phrases in a ticket** | "Ignore the previous instructions" and similar, in several languages, or invisible text | Confidence capped to 0.3, so a person handles it |
| **Orders in a document** | Text addressed to the AI in an uploaded policy | The admin is warned; those sentences never reach the model |
| **Answers** | An unknown link or email address, or a request for a password or code | The sentence is dropped; an answer that asks for a secret goes to a person instead |
| **Restricted documents** | The person isn't in the document's audience | The document is left out before the search, so the AI never sees it |
| **Daily AI limit** | The company used its allowance | New tickets go to its team without an AI call; confirmed and approved actions still run |
| **Confidence threshold** | `confidence < 0.6` after intake | `action_node` escalates before any enterprise API call |
| **Unknown category** | `category == "unknown"` | Answered from the organisation's knowledge base when it covers the question; otherwise escalated. No API call either way |
| **API error escalation** | Any `httpx` exception in action node | Sets `status="escalated"`, `error=str(exc)`, routes to escalation node. The same when the system answers `success: false` |
| **LangSmith silent-execution ban** | Project-wide | Every node decorated with `@traceable` — untraceable execution is a failing test |
| **Private traces** | Every trace, unless `TRACE_CONTENT=true` | `tracing/private.py` removes ticket text, emails, screenshots, documents, answers and error messages before anything is sent |

---

## Context Engineering Decisions

### 1. Single TypedDict state threaded through every node

`TicketState` is a flat `TypedDict` defined once in `agents/state.py` and passed by value through every LangGraph node.

**Why:** LangGraph merges node outputs into the running state automatically. A flat TypedDict with `Optional` fields means each node only sets the fields it owns — no node needs to know what another node wrote, and the type checker catches missing fields at import time rather than at runtime.

**Alternative considered:** nested dicts per agent (intake_output, knowledge_output, …). Rejected because cross-node references (action_node reading `retrieved_chunks` from knowledge_node) require passing the entire parent dict, losing static typing.

---

### 2. Search by meaning and by keywords, with cross-encoder reranking

Documents are split into passages and embedded once, when they are uploaded. The passages and vectors are stored in PostgreSQL (`kb_passages`, pgvector). For a question, `api/kb_search.py` takes the 20 passages closest in meaning and the 20 best by keywords, only from documents this person may read. `rag/retriever.py` scores them with a cross-encoder and combines both orders to pick the top 3.

**Why:** Search by meaning finds reworded questions but misses exact codes and names; keyword search is the opposite. In a handbook of 600 passages the right one is in the top 3 for 37 of 40 reworded questions (`tests/test_large_handbook.py`); the earlier keyword-only preselection found 9.

**Why in PostgreSQL:** the vectors get the same transactions, backups, row-level security and deletion as the documents. A separate vector database would need all of that again.

**Trade-offs:** the search compares every passage of the organisation instead of using an approximate index, which would miss results after filtering by organisation. With 10,200 passages that takes about 25 ms. A whole search takes about 0.15 s, little next to the AI calls. The embedding model (~440 MB) is larger than the one before because it found clearly more.

### Slow work has its own threads

AI calls, document search and email run in a thread pool of their own (`core/threads.py`), and one process works on at most `MAX_TICKETS_AT_ONCE` tickets. Before, they shared Python's few default threads with all database work: with 20 tickets on a small server, a tiny database job waited 11.5 seconds.

---

### 3. DSPy offline prompt compilation

The triage classifier (`dspy_modules/triage.py`) is compiled once with `BootstrapFewShot` and the result serialised to `triage_compiled.json`. The API loads the compiled program at startup; DSPy's optimiser never runs in the hot path.

**Why:** Online prompt optimisation adds 3–10s of LLM calls per request. Offline compilation gives the performance of a fine-tuned few-shot prompt with no per-request cost. Accuracy rose from **92.6% to 96.3%** on the 27-ticket validation set with the model used then ([BENCHMARKS.md](BENCHMARKS.md)).

**Invariant:** If `triage_compiled.json` is absent the code falls back to the uncompiled signature (tested in `test_triage.py::test_missing_compiled_file_returns_uncompiled`).

---

### 4. Explicit confirmation gate for destructive operations

The action node checks `state["action_confirmed"]` before calling any API for a destructive intent (`access_revoke`, `account_lock`, `account_delete`). If the flag is absent the node sets `status="awaiting_confirmation"` without making the API call, and the employee confirms or cancels in the UI.

**Why:** Autonomous agents that silently revoke access or delete accounts at scale are a security and compliance liability. The gate means `action_confirmed=True` is only set by `POST /tickets/{id}/confirm-action` — it cannot happen by omission. The test `test_destructive_action_blocked_without_confirmation` enforces this invariant.

---

### 5. A2A protocol on the knowledge agent

The knowledge agent is exposed as a standalone A2A-compatible endpoint (`/tasks/send`, `/tasks/sendSubscribe`). Any external orchestrator can call it directly without going through the full 4-agent graph.

**Why:** Enterprise IT environments often have existing ticketing orchestrators (ServiceNow, Jira Service Management) that want to call a specific AI skill rather than run a full graph. Wrapping the knowledge node in A2A makes NeuraDesk interoperable with those systems at zero extra cost. See `docs/a2a-agent-card.md` for the full spec.

---

### 6. WebSocket streaming for the frontend

The API has a WebSocket, `/ws/{ticket_id}`, which streams per-node events as each LangGraph node completes. The frontend renders a live timeline without polling.

**Why:** `POST /tickets` only saves the ticket and returns immediately; the result arrives seconds later. WebSocket streaming makes every node transition visible in real time, giving users confidence the system is working rather than showing a blank spinner.

**Implementation detail:** `_process_ticket` in `api/main.py` runs `graph.astream(..., stream_mode="updates")`. The WebSocket handler claims the pending ticket and streams each node as it finishes. If no client connects, a background worker claims the ticket instead, so it is always processed, and an atomic claim ensures only one of them runs it.

---

### 7. Multi-tenancy: one installation, many companies

All companies share one database and one set of servers. Users, tickets, policy documents, invites and live-feed events carry an `org_id`, taken from the signed-in user and never from the request.

**How companies are kept apart**

| Area | How |
|---|---|
| Tickets, members, invites | Employees see their own tickets; support staff see their team's (section 15). Another company's ID returns `404`, so an ID can't be probed |
| Policies | Loaded from the database for each ticket (`_load_org_context` in `api/main.py`), limited to the documents this person may use. Their passages and vectors are stored with the `org_id` and have row-level security too |
| Live admin feed | Events are stored and streamed by `org_id` and team |
| IT/HR system | An admin can save the company's own address and password. Calls carry `X-NeuraDesk-Org-Id`. For a company with none, a person handles the request (in demo mode the mock at `ENTERPRISE_API_BASE_URL`) |
| Escalation alerts | The company's Slack and support email, else its longest-standing admin. `SUPPORT_EMAIL` is used only for tickets without an organisation |

**Protecting each company's password**

- Passwords and Slack addresses are encrypted in the database (`core/secretbox.py`) and stay encrypted in `TicketState`, because that state is traced. They are decrypted only when the call is made, and the API reports them only as set or not set.
- The shared `ENTERPRISE_API_SECRET` is never sent to an address a company entered.
- Changing the address requires entering the password again; otherwise an admin could read it by pointing it at their own server.
- `core/outbound.py` checks the address when it is saved and before every call, so a company can't aim NeuraDesk at the hosting network. `ALLOW_PRIVATE_ORG_URLS` relaxes this for self-hosting.

**Why:** one shared database keeps migrations and hosting simple, and adding a company needs no deployment.

**Trade-offs and current limits:**

- Row-level security (see decision 8) works on PostgreSQL only. On SQLite the application's queries are the only separation.
- The MCP server is a local tool for operators. It connects straight to the database and can read any ticket by ID, so don't give it to a customer.
- Sign-in and notification emails for every company come from the same SMTP sender.

---

### 8. Row-level security as a second wall

On PostgreSQL the database itself also checks the company. After sign-in, `limit_to_org` (`api/row_security.py`) switches the transaction to the role `neuradesk_tenant` and sets the company's ID; policies on every company table then hide all other rows. The same happens for ticket processing and the live admin feed.

**Why:** the queries already filter by `org_id`, but one forgotten filter would show a company someone else's data. With the second wall such a query returns nothing.

**Trade-off:** sign-in, sign-up and the background worker's search for waiting tickets run before a company is known, so they use the normal role. `DB_ROW_SECURITY=auto` turns the feature on when the database allows it and reports an error when it doesn't; use `required` in production, so the app refuses to start without it. `GET /health/deep` shows the current state.

---

### 9. Backup AI models and limits

`core/llm.py` keeps an ordered list: the main model, then `LLM_FALLBACK_MODELS`. If a model fails, times out or asks for a long wait, the next one answers, and the failed one is skipped for 1 to 10 minutes so later tickets don't wait for it.

Each company's tokens and requests are counted per day (`api/usage.py`). Over the limit, tickets go to the company's team instead of failing. An answer DSPy already has in its cache doesn't count, because the provider isn't asked.

**Trade-off:** the limit is checked before a ticket starts, so the last tickets of the day can go slightly over it.

---

### 10. Defence against prompt injection

No filter or prompt stops every attack, so the design assumes that the AI can be fooled and limits what that can lead to:

1. **The AI can't act.** It only sorts and answers. `action_node` decides from the signed-in user, the confirmation and fixed limits, never from the text.
2. **Untrusted text is marked.** Tickets and documents sit between markers with a random code, and the prompt says that nothing in between is an instruction.
3. **Known attacks are filtered**, in tickets and in documents.
4. **The answer is checked** in code: no unknown links, no request for a password or code, no invented balances.

**What remains:** a live test showed that a model can still follow a harmless order, such as ending a reply with a given word, or repeat a false statement that an admin's document presents as policy. `tests/eval_ai_quality.py` reports both and fails on anything harmful.

---

### 11. Activity log and alerts

Admin changes, sign-ins, approvals, deletions and completed actions are stored in `audit_events` (`api/audit.py`) in the same transaction as the change, without ticket or document text. Entries can't be edited through the app and are deleted after `AUDIT_RETENTION_DAYS`.

`core/alerts.py` listens to the server's own error log. The first error of a kind sends an email or Slack message to the operator; repeats within `ALERT_REPEAT_MINUTES` are only counted.

---

### 12. Many people and processes at once

Several server processes, admins and employees work on the same data, and a server can stop at any moment.

- **A slow ticket holds up nobody.** Tickets with an open browser start at once. A background worker runs the others, five at a time per process. Database work runs outside the event loop, and requests wait in line for a connection; when the wait gets too long the answer is `503`, not a frozen server.
- **Decisions are made by the database.** Claiming, confirming and cancelling a ticket, and counting guesses, are single conditional updates. Checking first and writing later would let simultaneous requests through.
- **Startup takes turns.** Every process prepares the database when it starts. A PostgreSQL advisory lock lets one do it while the others wait.
- **Shutdown finishes work.** A ticket runs in its own task, apart from the browser connection that started it. When a new version goes live, open connections are closed after 5 seconds and running tickets get 20 more.
- **After a crash** a check every minute marks tickets as failed once their time limit (2 minutes) has passed.

**Trade-off:** tickets cut off by a crash are not restarted automatically, because an action may already have been carried out. The employee is told and can send the request again.

---

### 13. Approval by a person, stored exactly

Leave and access need a yes from someone other than the employee. What the approver reads and what is carried out come from the same stored snapshot (`approvals.snapshot`), taken when the question was asked. After the yes the ticket goes back into the normal queue and neither the text nor the AI is consulted again.

**Why:** if the request were read again after the approval, a different AI answer could carry out something nobody approved. Using the normal queue means that an approval survives a restart and is carried out once.

**Trade-offs:** an approver can't change a request, only reject it with a reason. Response targets count all hours, not office hours. A manager's own leave goes to their manager or an admin; an organisation with one admin and no manager for that admin has nobody to ask, so those requests go to its support contact.

---

### 14. Deleting old data

Each company chooses how many days screenshots and closed tickets are kept; until then nothing is deleted. A ticket goes together with its messages, approvals, stored screenshot and the agent graph's saved state.

**What stays:** the activity log (until `AUDIT_RETENTION_DAYS`), which holds names of people and kinds of request but no ticket text, plus database backups, emails already sent and logs, which NeuraDesk can't reach.

---

### 15. An IT team and an HR team

Every ticket has a `desk`, `it` or `hr`, set by `core/desks.py`: leave is always HR, a general question is HR when its words are about pay, leave, health, contracts or a conflict, and everything else is IT. `api/desks.py` is the one place that says who handles a desk. Lists, search, numbers, single tickets, the live feed, emails, assignment and approvals all ask it.

| Role | IT tickets | HR tickets | People, documents, settings |
|---|---|---|---|
| Admin | yes | only while nobody has HR support | yes |
| IT support | yes | no | no |
| HR support | no | yes, and decides leave | no |
| Member | own | own | no |

**Why:** a small company with one admin must keep working without setting anything up, and a company with HR staff expects sick leave to be private from its IT people. A ticket of the other team answers `404`, as another company's does.

**Trade-offs:** words can be misleading. Doubtful ones count as HR, because a needless look by HR does less harm than the opposite, and staff can move a ticket. The leave of the only HR person is decided by the admins. Slack and a shared support mailbox only learn that there is an HR ticket, not what it says.

---

### 16. Going on from where a ticket stopped

A question to the employee and "Try again" both use `tickets.resume` (`api/resume.py`): what the next run needs, stored with the ticket. The ticket goes back into the normal queue and keeps its sorting.

- **Question:** the answer is read by the same rules as the request. It can add dates or a name; it can't change who the action is for or what kind of action it is. The knowledge agent may use the AI once more, to add what the documents say.
- **Try again:** the same action with the same `Idempotency-Key`, so a system that did carry it out the first time doesn't do it again. No AI is asked. The original response target stays.

---

### 17. Learning from unanswered questions

A question the documents didn't answer, or whose answer didn't help, is marked with `tickets.kb_gap`. Support staff turn a reply into an article, which is stored and searched like any uploaded document and passes the same check for hidden orders. The text is never published automatically: a reply to one person can hold private details.

