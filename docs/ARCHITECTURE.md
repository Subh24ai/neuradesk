# NeuraDesk — Architecture (v1 today, v2 target)

> Rewritten 2026-12-08 for v2 (Phase 0-A). Target design: [V2_DESIGN.md](V2_DESIGN.md).
> **(planned)** = not built yet. Everything else is cited as `path:line` against commit `1bcb516`.
> Decisions referenced as ADR-000N live in [adr/](adr/README.md).

Contents: 1 System context · 2 Containers · 3 Components · 4 Core vs pack boundary and Protocols ·
5 Layering rules · 6 Flows (1, 1b, 2) · 7 Event model · 8 Memory · 9 Errors and escalation ·
10 v1 decisions carried forward.

---

## 1. System context (C4 level 1)

```mermaid
flowchart LR
  emp([IT employee<br/>member]):::person
  appr([Ops engineer / approver<br/>operator, approver]):::person
  rev([Vendor-risk reviewer<br/>approver]):::person
  adm([Org admin<br/>admin]):::person
  vis([Public demo visitor<br/>anonymous / viewer]):::person

  ND[NeuraDesk<br/>shared core + Ops pack + Vendor pack]:::system

  SN[("ServiceNow PDI<br/>incidents, CMDB, changes<br/>planned")]:::ext
  PROM[("Prometheus + Alertmanager<br/>sandbox monitoring<br/>planned")]:::ext
  LLM[("LLM providers<br/>Groq today, Claude via LiteLLM planned")]:::ext
  LS[(LangSmith<br/>LLM traces)]:::ext
  MAIL[(SMTP / Slack<br/>notifications)]:::ext
  A2A[(External agents<br/>A2A, MCP clients)]:::ext
  K8S[(Sandbox k3s namespace<br/>planned)]:::ext

  emp -->|tickets, confirmations| ND
  appr -->|approve / edit / reject| ND
  rev -->|vendor docs, review| ND
  adm -->|members, KB, config| ND
  vis -->|chaos buttons| ND
  PROM -->|alert webhook| ND
  ND -->|incident, change record| SN
  ND -->|prompts| LLM
  ND -->|traces| LS
  ND -->|alerts| MAIL
  A2A -->|knowledge queries| ND
  ND -->|approved fixes| K8S
  K8S -->|metrics| PROM

  classDef person fill:#dbeafe,stroke:#1e40af
  classDef system fill:#1e40af,color:#fff
  classDef ext fill:#f1f5f9,stroke:#64748b
```

Today only employee, admin, LLM (Groq), LangSmith, SMTP/Slack and A2A/MCP exist. The mocked
ITSM/HR/IAM service (`services/enterprise_api.py`) stands in for ServiceNow.

## 2. Containers (C4 level 2)

```mermaid
flowchart TB
  subgraph Browser
    SPA[React SPA<br/>Vite + TS + Tailwind<br/>frontend/src/App.tsx]
  end
  subgraph App["Application (one image today: infra/Dockerfile)"]
    API[FastAPI API<br/>api/main.py]
    WRK[Ticket worker<br/>in-process today api/main.py:192<br/>separate worker/ planned]
    MCPK[MCP knowledge server<br/>mcp_server.py → mcp_servers/knowledge planned]
    MCPX[MCP servers planned<br/>servicenow, kubernetes, ansible,<br/>powershell, observability]
  end
  subgraph Data
    PG[(PostgreSQL 16<br/>docker-compose.yml:14<br/>+ pgvector planned)]
    RD[(Redis<br/>Streams + cache<br/>planned)]
    NEO[(Neo4j<br/>vendor graph<br/>planned)]
    FAISS[(FAISS index in-process<br/>rag/retriever.py:42<br/>fallback after pgvector)]
  end
  GW[LiteLLM gateway<br/>planned]
  MOCK[Mock enterprise API :8001<br/>services/enterprise_api.py<br/>tests only after ServiceNow]
  SBX[Sandbox app + chaos endpoints<br/>planned]

  SPA -->|REST, WebSocket /ws, SSE /admin/stream| API
  API --> PG
  API -->|enqueue| RD
  RD -->|consume| WRK
  WRK --> PG
  WRK --> GW
  WRK --> MCPK & MCPX
  WRK --> FAISS
  MCPX --> SBX
  WRK -.today.-> MOCK
  WRK --> NEO
```

## 3. Components (C4 level 3)

### 3a. Shared core (target `core/`)

```mermaid
flowchart LR
  subgraph core
    RT[runtime<br/>graph runner, CoreState]
    REG[registry<br/>PackRegistry loader]
    POL[policy<br/>risk score, scope, deny-list]
    APR[approval<br/>pause / resume / edit]
    MEM[memory<br/>checkpointer, episodic, semantic]
    AUD[audit<br/>hash chain]
    RAG[rag<br/>HybridRetriever interface]
    KG[kg<br/>graph client]
    LLMC[llm<br/>gateway client, cost]
    EVT[events<br/>Redis Streams, DLQ]
    SEC[security<br/>injection guard]
    CFG[config]
  end
  RT --> REG & POL & APR & MEM & AUD & LLMC
  POL --> REG
  RAG --> LLMC
```

Exists today in `core/`: `config.py` (Settings), `llm.py` (provider switch), `dspy_config.py`,
`security.py` (injection guard, `core/security.py:17`), `ratelimit.py`. Everything else in this
diagram is (planned), and moves in from `rag/`, `tracing/`, `services/audit_log.py` or is new.

### 3b. Ops pack (target `packs/ops/`)

```mermaid
flowchart LR
  subgraph packs/ops
    TG[ticket graph<br/>today agents/graph.py]
    IG[incident graph<br/>observe→reason→act→validate<br/>planned]
    REGO[registry entries<br/>9 ticket categories + incident intents]
    PR[prompts/ops/*<br/>planned]
    TOOLS[tool wiring<br/>servicenow, kubectl, ansible, pwsh]
  end
  TG --> REGO
  IG --> REGO & TOOLS
```

Today's nodes: intake `agents/intake_node.py:420`, knowledge `agents/knowledge_node.py:83`,
action `agents/action_node.py:418`, escalation `agents/escalation_node.py:22`.

### 3c. Vendor pack (target `packs/vendor/`, all planned)
Ingestion → extraction agent → graph writer → supervisor with 3 specialists
(security controls, data privacy, contract terms) → claim verifier → reviewer gate → report export
→ expiry scheduler.

## 4. Core vs pack boundary

Rules from V2_DESIGN.md §2: packs hold only domain logic; every pack calls the same core services;
**nothing in the core knows which pack is calling**; packs never import each other.

| Belongs in core | Belongs in a pack |
|---|---|
| Graph runner, state base, checkpointer | Graph topology and node functions |
| Policy engine mechanics (scoring, scope check) | Policy *rules*: which intents are high risk |
| Approval state machine, approval API | What the approval card shows (plan rendering) |
| Hybrid retriever, chunking, embeddings | Which corpora to search, query templates |
| LLM gateway client, cost accounting | Prompts (in `prompts/<pack>/`) |
| Audit chain, event bus, memory stores | Domain tables (incidents vs vendors) |
| Injection guard, output schema validation | Domain schemas (incident plan, vendor finding) |
| MCP client and allow-list enforcement | Which tools a pack may use |

### Protocols packs implement (planned: `core/registry.py`, `core/types.py`)

Proposed interfaces; names may change via ADR. All state stays `TypedDict` (CLAUDE.md rule).

```python
from typing import Protocol, Literal, Any, Mapping, Sequence
from typing_extensions import TypedDict

RiskLevel = Literal["auto", "low", "high", "deny"]

class CoreState(TypedDict):
    """Fields every pack state carries; packs extend this TypedDict."""
    run_id: str
    org_id: str | None
    actor_id: str
    pack: str
    trace_id: str
    status: str
    error: str | None

class IntentSpec(TypedDict):
    """One action a pack can take (today scattered across agents/action_node.py:23-80)."""
    name: str
    description: str
    destructive: bool
    default_priority: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    tool: str | None            # MCP tool name, None = informational only
    confirm_prompt: str | None
    standard_reply: str

class PackRegistry(Protocol):
    """Static description of a pack: its intents, categories and tools."""
    name: str
    def intents(self) -> Mapping[str, IntentSpec]: ...
    def categories(self) -> Sequence[str]: ...
    def tool_allow_list(self) -> frozenset[str]: ...

class PackGraphFactory(Protocol):
    """Builds the pack's compiled LangGraph against core services."""
    def build(self, services: "CoreServices", checkpointer: Any | None) -> Any: ...
    def initial_state(self, event: "EventEnvelope") -> CoreState: ...

class ToolSpec(TypedDict):
    name: str                   # e.g. "kubernetes.rollout_restart"
    server: str                 # MCP server id
    read_only: bool
    timeout_s: float
    rollback_tool: str | None

class ToolProvider(Protocol):
    def tools(self) -> Sequence[ToolSpec]: ...

class PolicyRules(Protocol):
    """Pack-specific risk rules; core.policy applies them and enforces scope."""
    def risk(self, step: Mapping[str, Any], state: CoreState) -> RiskLevel: ...
    def deny(self, step: Mapping[str, Any], state: CoreState) -> str | None: ...

class PromptSet(Protocol):
    """Versioned prompt ids, resolved from prompts/<pack>/<id>@<version>."""
    def get(self, prompt_id: str) -> tuple[str, str]: ...   # (version, text)
```

`CoreServices` (planned) bundles: `retriever`, `llm`, `policy`, `approvals`, `audit`, `memory`,
`events`, `mcp`. Packs receive it by injection; they never import `api/`.

## 5. Layering rules

```mermaid
flowchart BT
  core[core/]
  packs_ops[packs/ops/]
  packs_vendor[packs/vendor/]
  mcp[mcp_servers/*]
  api[api/]
  worker[worker/]
  packs_ops --> core
  packs_vendor --> core
  mcp --> core
  api --> core
  api --> packs_ops & packs_vendor
  worker --> core
  worker --> packs_ops & packs_vendor
```

| From \ may import | core | packs/* | api | worker | mcp_servers |
|---|---|---|---|---|---|
| core | ✓ | ✗ | ✗ | ✗ | ✗ |
| packs/X | ✓ | only X | ✗ | ✗ | ✗ |
| mcp_servers | ✓ | ✗ | ✗ | ✗ | own only |
| api, worker | ✓ | ✓ | ✓ / ✗ | ✗ / ✓ | ✗ |

Enforced by an AST test (planned `tests/test_layering.py`, roadmap G9).
**Violations today** (to fix in Phase 0): `rag/retriever.py:18` imports `agents.state`;
`agents/escalation_node.py:6` imports `api.email`; `mcp_server.py:22` imports `api.models`.

## 6. Flows

### Flow 1 — Ops pack: alert to validated fix (planned)

```mermaid
sequenceDiagram
  autonumber
  participant V as Visitor
  participant S as Sandbox app
  participant P as Prometheus/Alertmanager
  participant A as API /alerts/webhook
  participant R as Redis nd:events:alerts
  participant W as Worker (Ops incident graph)
  participant SN as ServiceNow PDI
  participant C as Context builder (RAG, Loki, episodic)
  participant PE as Policy engine
  participant H as Approver (UI)
  participant X as Executor (MCP tools)
  participant AU as Audit chain

  V->>S: chaos button (rate-limited)
  S-->>P: metrics breach
  P->>A: webhook (alert payload)
  A->>R: XADD envelope (idempotency = alert fingerprint)
  A-->>P: 202
  R->>W: XREADGROUP
  W->>SN: create incident, read CI from CMDB
  W->>C: metrics, logs, runbooks, similar incidents
  W->>W: diagnose, propose plan (ordered tool calls)
  W->>PE: score each step
  alt any step high risk
    W->>SN: create change record
    W->>H: approval card (plan, risk, diff, rollback)
    H-->>W: approve / edit / reject (recorded)
  end
  W->>X: run approved steps (timeout + rollback each)
  X-->>W: results
  W->>W: validate (re-check firing metrics)
  alt not recovered
    W->>X: rollback steps
    W->>H: escalate with full state
  else recovered
    W->>SN: resolve incident + close change
  end
  W->>AU: append hash-chained entries
  W->>R: XACK
```

### Flow 1b — Ops pack: employee ticket (exists today)

```mermaid
sequenceDiagram
  autonumber
  participant E as Employee (SPA)
  participant API as FastAPI
  participant DB as Postgres
  participant WK as Worker loop
  participant G as LangGraph
  participant M as Mock enterprise API

  E->>API: POST /tickets (api/main.py:511, JWT, 30/min)
  API->>DB: insert ticket status=pending
  API-->>E: 201 ticket_id
  E->>API: WS /ws/{id} + {"token"} (api/main.py:974)
  alt WebSocket claims first
    API->>API: _claim_ticket (api/main.py:772)
  else no socket after grace period
    WK->>DB: _pending_ticket_worker claims (api/main.py:192)
  end
  API->>G: _process_ticket → astream updates (api/main.py:801, :844), timeout :855
  G->>G: intake (injection guard agents/intake_node.py:493)
  G->>G: knowledge (hybrid RAG, threshold agents/knowledge_node.py:23)
  G->>G: action gates (confidence :474, cross-user :490, destructive :532)
  alt destructive and not confirmed
    G-->>E: awaiting_confirmation
    E->>API: POST /tickets/{id}/confirm-action (api/main.py:596)
    API->>G: resume from saved triage
  end
  G->>M: _post_enterprise, retries 1/2/4 s (agents/action_node.py:88)
  alt resolved
    G-->>E: resolution
  else escalated
    G->>G: escalation_node → email + Slack (agents/escalation_node.py:22)
    G-->>E: plain-language reason
  end
  API->>DB: save final state, admin_events row (SSE feed)
```

In v2 the WebSocket stays as a *viewer*, ticket creation writes to `nd:events:tickets` (planned),
and the worker becomes a separate process (`worker/`, planned).

### Flow 2 — Vendor pack: documents to reviewed report (planned)

```mermaid
sequenceDiagram
  autonumber
  participant U as Reviewer
  participant API as API
  participant R as Redis nd:events:vendor
  participant W as Worker (Vendor graph)
  participant PG as Postgres + pgvector
  participant N as Neo4j
  participant SUP as Supervisor
  participant SP as 3 specialists
  participant CV as Claim verifier

  U->>API: create vendor, upload PDF/DOCX
  API->>PG: documents row (retention date set)
  API->>R: XADD document.uploaded
  R->>W: consume
  W->>PG: parse, chunk, embed (doc, page, version kept)
  W->>W: extraction agent → typed schema with page citations
  W->>N: MERGE Vendor/Service/DataType/Subprocessor/Certification
  W->>SUP: assess
  par security / privacy / contract
    SUP->>SP: run specialist
  end
  SP-->>CV: findings with cited chunks
  CV-->>SUP: drop findings without a source
  SUP->>PG: findings + draft report (status=awaiting_review)
  U->>API: accept / override (reason) / re-assess
  API->>PG: reviews row, overrides queued for eval set
  W->>PG: scheduled job flags expiring certifications
```

## 7. Event model (planned, ADR-0006)

| Stream | Producer | Consumer group | Event types |
|---|---|---|---|
| `nd:events:alerts` | `POST /alerts/webhook` | `ops-incident` | `alert.firing`, `alert.resolved` |
| `nd:events:tickets` | `POST /tickets` | `ops-ticket` | `ticket.created`, `ticket.confirmed`, `ticket.cancelled` |
| `nd:events:approvals` | approval API | `runtime-resume` | `approval.decided` |
| `nd:events:vendor` | vendor API, scheduler | `vendor-assess` | `document.uploaded`, `assessment.requested`, `cert.expiring` |
| `nd:events:audit` | core.audit | `audit-mirror` (optional) | `audit.appended` |
| `nd:dlq` | any consumer after max attempts | humans / admin UI | original envelope + `last_error` |

Envelope (JSON in a single `data` field):

```json
{
  "event_id": "uuid4",
  "type": "alert.firing",
  "version": 1,
  "org_id": "uuid | null",
  "pack": "ops",
  "idempotency_key": "alertmanager fingerprint | ticket_id | doc sha256",
  "payload": {},
  "attempt": 0,
  "trace_id": "langsmith/otel trace id",
  "created_at": "RFC 3339 UTC"
}
```

Delivery rules:
- At-least-once: consumers `XACK` only after the run's final state is saved in Postgres.
- Idempotency: a `processed_events(idempotency_key)` unique row (planned), checked before work starts.
- Retries: consumer re-claims pending entries older than the visibility timeout (`XAUTOCLAIM`);
  backoff 1 s, 2 s, 4 s, 8 s, 16 s (same shape as `core/config.py` `action_retry_delays`).
- Dead letter: after 5 attempts, `XADD nd:dlq` with `last_error` and `XACK` the original; admin UI shows DLQ (planned).
- Poison payloads (schema invalid) go straight to the DLQ, no retry.
- Today's equivalent: DB polling worker + stale-ticket recovery (`api/main.py:109`, `:150`, `:192`).

## 8. Memory strategy

| Kind | What | Store | Scope | Today |
|---|---|---|---|---|
| Short-term | Graph state between nodes and across an approval pause | LangGraph Postgres checkpointer | One run | Optional, off unless extra installed (`agents/graph.py:47`); default in v2 (planned) |
| Episodic | Past incidents: symptoms, diagnosis, plan, outcome | `incidents` + `chunks` (pgvector, `kind='episode'`) | Org | Missing (planned) |
| Semantic | Policies, runbooks, SOPs, vendor docs | `documents`/`chunks` (pgvector) + Neo4j for vendor facts | Org (+ bundled samples) | FAISS + per-ticket org docs (`rag/retriever.py:126`) |
| Procedural | Prompts, compiled DSPy programs | `prompts/` files, `prompt_versions` table | Global | `dspy_modules/triage_compiled.json` |

Writes to episodic memory happen only after validation passes or a human closes the incident, so failed guesses are not learned as fixes.

## 9. Error handling and escalation

| Failure | Behaviour today | v2 |
|---|---|---|
| Low triage confidence | Escalate before any API call (`agents/action_node.py:474`) | Same, threshold from config only (G8) |
| Injection pattern | Confidence capped to 0.3 → escalates (`core/security.py:61`, `agents/intake_node.py:493`) | Also applied to retrieved text (planned) |
| Request names another user | Escalate (`agents/action_node.py:490`) | Same |
| Destructive intent | Pause `awaiting_confirmation` (`agents/action_node.py:532`) | Policy `high` → approval by `approver` role |
| Enterprise API 5xx/timeout | Retry 1/2/4 s, then escalate (`agents/action_node.py:81`, `:88`) | Same per tool step + rollback |
| Graph exceeds timeout | Ticket failed (`api/main.py:855`) | Same; event retried then DLQ |
| Worker dies mid-run | Stale-ticket recovery (`api/main.py:109`) | Checkpointer resume + `XAUTOCLAIM` |
| Fix does not validate | n/a | Rollback, escalate with full state (planned) |
| Finding without citation | n/a | Claim verifier drops it (planned) |
| LLM provider down | Ticket escalates as unknown (README "Remaining") | LiteLLM fallback chain (planned, ADR-0004) |

Every escalation carries the full state and a LangSmith trace link (`tracing/langsmith.py`).

## 10. v1 decisions carried forward

These came from the previous version of this file and are still true. Two of its claims were stale and are corrected here.

1. **One flat TypedDict state** (`agents/state.py:19`). Each node sets only the fields it owns. v2 keeps this per pack, extending `CoreState`.
2. **Hybrid dense + BM25 + cross-encoder** (`rag/retriever.py:42`, rerank `:165`). v2 keeps the interface and changes the store (ADR-0003).
3. **Offline DSPy compilation**: the compiled program loads at startup, and if the file is missing it falls back to uncompiled (`tests/test_triage.py:170`). *Correction:* the accuracy figure in the old file (66.7% → 93.3%) came from an older 6-category set; current figures are in PROGRESS.md.
4. **Explicit confirmation for destructive intents.** *Correction:* the destructive set is `access_revoke`, `account_lock`, `account_delete` (`agents/action_node.py:23`), not password reset / provisioning. Tested in `tests/test_action_node.py:141` and `tests/test_graph.py:91`.
5. **A2A on the knowledge capability** (`api/a2a.py:188-277`). Kept; it becomes a core service endpoint.
6. **WebSocket timeline.** The graph runs via `astream(stream_mode="updates")` (`api/main.py:844`). *Correction:* `unknown` tickets do reach knowledge retrieval today, and are answered when the KB covers them.
