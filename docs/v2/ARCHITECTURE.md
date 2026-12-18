# NeuraDesk v2: architecture

Dec 15, 2026. Target design for v2. It covers all 94 features of Decision 1. Decision 10 (option D) narrows v2.0 to 61 features. Option D changes the build order and what ships in v2.0, not the design: everything here still holds, and the v2.1 parts are built later.

> **What v2.0 (option D) builds from this document**
> - **Runtime, executor and safety:** §5 (only `mcp-okta`, `mcp-servicenow`, `mcp-kubernetes`, `mcp-observability` and the mocks), §7, §8, §9, §10 (without plan editing), §11 and §15.
> - **Agents:** §6.2. Two domain agents from §6.3, service desk (Okta group grant and removal only) and incident, using the two incident categories in §6.4.
> - **No supervisor (A1):** the worker routes by source and category. Alerts go to the incident agent, `access.grant` and `access.revoke` go to the service-desk agent, and everything else goes to the hardened v1 pipeline. In production, v1 actions with no real target hand off (T13).
> - **Knowledge (§13) and memory beyond A12 (§12)** are v2.1. Runbooks are files read through the v1 retriever (`rag/retriever.py`).
> - **Demo (§16):** leased seats in one shared demo org instead of per-visitor orgs (D1 is v2.1). See ROADMAP B11.

 Conflicts with the earlier design are settled in [RECONCILE.md](RECONCILE.md) and cited here as RC-nn. Tables are in [DATA_MODEL.md](DATA_MODEL.md), endpoints and events in [API.md](API.md), and build order in [ROADMAP.md](ROADMAP.md).

Feature IDs are cited in brackets, for example [S1]. A **v2.1** tag marks a feature this design leaves room for but does not build.

## 1. Principles in code

The six principles in FEATURES.md become checks that fail automatically:

| Principle | Where it is enforced |
|---|---|
| 1. The executor enforces safety, never the prompt | The executor (§8) is the only code that calls a tool. It checks policy decision, approval, plan hash, scope, schema and kill switch on every call. MCP servers accept only calls carrying a grant the executor signed (§5.3) |
| 2. Fail closed | Every unknown → `deny` or a clarifying question. Covers an unknown tool, target, category, policy input, tool error class, an unparseable LLM output and an exhausted budget (§7, §8, §9) |
| 3. Identity from session or verified integration | `requester` comes from the JWT or API key principal. External accounts come only from `external_identities` (DATA_MODEL §3.1). Ticket text can *name* a person, but the name is resolved against the org directory, never trusted |
| 4. Reversible or explicitly approved; always audited | Tool specs declare `rollback` or `irreversible: true` [T1]. Irreversible tools always need approval [S1]. Every state change writes an audit event in the same transaction [S10] |
| 5. Build once, reuse | One agent loop [A5], one executor, one policy engine and one tool registry. Domain agents are configuration (`AgentSpec`, §6.3), not separate code paths |
| 6. Numbers from reproducible runs | Eval suites and the load test live in `evals/` [L7, L11]. CI blocks regressions [L8]. BENCHMARKS.md is written only by those commands |

## 2. Services

```mermaid
flowchart LR
  subgraph Clients
    WEB[Web app<br/>React + Vite]
    APIC[API clients<br/>API keys R6]
    A2A[A2A and MCP clients<br/>R6]
  end
  subgraph Sources
    AM[Alertmanager / Grafana<br/>C2]
  end
  subgraph CR["Cloud Run (Decision 4)"]
    FE[frontend<br/>static]
    API[api<br/>REST, WS, SSE, webhooks]
    WK[worker<br/>min 1, CPU always on]
    MSN[mcp-servicenow]
    MOK[mcp-okta]
    MNT[mcp-notify]
    MKN[mcp-knowledge]
  end
  subgraph DATA[Private network]
    PG[(Cloud SQL Postgres<br/>pgvector, checkpoints, audit)]
    SM[Secret Manager]
    GCS[(GCS<br/>attachments, KB originals)]
  end
  subgraph K3S["k3s VM (sandbox only)"]
    MK8[mcp-kubernetes]
    MAN[mcp-ansible]
    MPS[mcp-powershell]
    MOB[mcp-observability]
    SBX[sandbox app<br/>chaos D2]
    MON[Prometheus, Alertmanager<br/>sandbox only]
    RD[(Redis on the VM<br/>streams, cache, limits<br/>single point of failure)]
  end
  subgraph EXT[External]
    OKTA[Okta Integrator org]
    SN[ServiceNow PDI]
    LLM[LLM providers<br/>TO FILL]
    LS[LangSmith]
    GC[Grafana Cloud free tier<br/>OTLP traces, metrics, logs]
  end
  WEB --> FE
  WEB --> API
  APIC --> API
  A2A --> API
  A2A --> MKN
  AM --> API
  MON --> AM
  API --> PG
  API --> RD
  API --> GCS
  WK --> RD
  WK --> PG
  WK --> GCS
  WK --> LLM
  WK --> LS
  API -.->|OTLP| GC
  WK -.->|OTLP| GC
  WK --> MSN & MOK & MNT & MKN
  WK --> MK8 & MAN & MPS & MOB
  MSN --> SN
  MOK --> OKTA
  MK8 --> SBX
  MAN --> SBX
  MPS --> SBX
  MOB --> MON
  MSN & MOK & MNT --> SM
  WK --> SM
```

| Service | Runs | Does | Never does |
|---|---|---|---|
| `frontend` | Cloud Run, static files [P1] | Serves the SPA | — |
| `api` | Cloud Run [P1] | Auth, REST, WebSocket and SSE fan-out, webhook intake [C2, C4, C8], approvals and confirmations (writes decisions, enqueues resume) | Run an agent, call an LLM, call a tool, load ML models |
| `worker` | Cloud Run, min 1 instance, CPU always allocated (Decision 4) [P1] | Consumes queues [P2]; runs the supervisor and agents [A1–A5]; executor; ingestion [K3]; reconciler; scheduler (SLA timers [C12], approval expiry [S4], demo clean-up [D3]) | Accept user HTTP traffic (only `/health`) |
| `mcp-servicenow` | Cloud Run | T3 tools against the ServiceNow PDI | Act without a grant (§5.3) |
| `mcp-okta` | Cloud Run | T4 tools against the Okta Integrator org (Decision 3) | Act without a grant |
| `mcp-notify` | Cloud Run | T10: Slack and email | — |
| `mcp-knowledge` | Cloud Run | Read-only knowledge search for external MCP clients [R6]; today's `mcp_server.py` | Write anything |
| `mcp-kubernetes`, `mcp-ansible`, `mcp-powershell`, `mcp-observability` | k3s, namespace `runners` | T5, T6, T7, T8 against the sandbox only [S3, D3] | Reach any namespace except `sandbox` (Kubernetes RBAC) |
| sandbox app + monitoring | k3s, namespaces `sandbox` and `monitoring` [P5, D2] | Demo target; raises real alerts | — |
| mock connectors | docker-compose and the offline demo only [T13] | Stand-ins with the same MCP interface, labelled `is_mock` | Run in staging or production (the worker refuses `is_mock` connectors when `APP_ENV=production`) |

Cloud Run "worker pools" may suit the worker better than a service with min-instances 1. Check whether they are GA in the chosen region at the first deployment (after v2.0); the code doesn't depend on which is used.

Embedding and reranking models run in the `worker` image, baked in at build time. The API image has no ML models. This closes audit finding 7.

## 3. How services communicate

| From → to | Transport | Auth | Notes |
|---|---|---|---|
| Browser → api | HTTPS REST; WebSocket for the timeline; SSE for the admin feed | JWT (existing). The WebSocket sends the token in its first message (Phase 0 #10) | Reconnect resumes from `after_seq` (API §5) [U2] |
| API client → api | HTTPS REST | API key with scopes [R6, C4] | `Idempotency-Key` header on POST |
| Alertmanager → api | HTTPS webhook | Per-source bearer secret or HMAC, held in Secret Manager [C8] | De-duplicated by `(source, external_id)` [C8] |
| api → worker | Postgres outbox → Redis Streams [P2] | Private network | At-least-once delivery; consumers are idempotent (§9) |
| worker → api (live events) | `run_events` row in Postgres + Redis pub/sub notify | Private network | Postgres is the record; pub/sub only wakes listeners [U2] |
| worker → MCP servers | MCP over Streamable HTTP | Cloud Run IAM (ID token) or the VPC-internal load balancer, **plus** a per-call grant JWT (§5.3) | Timeout per tool [T14] |
| worker → LLM providers | HTTPS via the `llm/` gateway [L1] | Provider keys from Secret Manager | Fallback chain, timeouts, cost record [L1, L3] |
| worker, api and MCP servers → telemetry | OTLP over HTTPS straight to Grafana Cloud [O1] | Grafana Cloud access token from Secret Manager | Vendor-neutral: only the OTLP endpoint and token are config, so moving off Grafana Cloud is a config change (Q2) |

### 3.1 Ticket lifecycle (request with approval)

```mermaid
sequenceDiagram
  autonumber
  participant U as Requester (R1)
  participant API as api
  participant PG as Postgres
  participant Q as Redis Streams
  participant W as worker (supervisor + agent)
  participant EX as executor
  participant AP as Approver (R3)
  participant T as mcp-okta
  U->>API: POST /v2/tickets (JWT)
  API->>PG: ticket + inbound_event + outbox + audit (1 transaction)
  API-->>U: 202 {ticket_id, status: queued}
  API->>Q: publish run.start (outbox relay)
  Q->>W: run.start
  W->>W: observe → reason → plan
  W->>PG: plan v1 (hash) + policy decisions
  Note over W: decision = approve (sensitive group)
  W->>PG: approval request + run status waiting_approval + checkpoint
  W-->>AP: notify via mcp-notify, U4 inbox
  AP->>API: POST /v2/approvals/{id}/approve {plan_hash}
  API->>PG: check SoD + hash + expiry, record decision + audit
  API->>Q: publish run.resume
  Q->>W: run.resume
  W->>EX: execute step 1 (decision id, approval id)
  EX->>EX: kill switch, allow-list, schema, hash, budget, idempotency
  EX->>T: okta.group.add_member (grant JWT, Idempotency-Key)
  T-->>EX: result
  EX->>T: validate: okta.group.list_members
  EX->>PG: tool_calls + audit
  W->>PG: ticket resolved + run_events
  API-->>U: WebSocket events (seq n…)
```

## 4. Code layout and layering

```text
neuradesk/
├── api/            FastAPI app: routers (tickets, approvals, analyst, admin, audit, webhooks, demo, a2a), auth, ws, sse
├── worker/         Queue consumers: runs, ingest, reconciler, scheduler. Entry: python -m worker
├── runtime/        The shared agent loop (A5): graph builder, RunState, nodes, limits, checkpointer
├── agents/         Supervisor and domain AgentSpecs (service_desk, incident, knowledge); taxonomy; target resolution
├── policy/         Policy engine (S1–S3), approvals service (S4), kill switch (S11)
├── executor/       Executor, MCP client pool, grant signer, error classes, rollback runner (T14, S9)
├── tools/          Tool registry loader + specs: tools/specs/*.yaml (T1)
├── llm/            Gateway (L1), routes (L2), cost and budget (L3), health (L5), prompt registry (L6)
├── knowledge/      Retriever (K1), ingestion (K3), chunker, versioning (K5), injection scan (K11), gaps (K8)
├── audit/          Hash-chained audit (S10): writer, verify, export
├── events/         Event schemas (C8), outbox, Redis Streams producer and consumer, DLQ
├── connectors/     Connector config, secret backends (Secret Manager, local file), health checks (T2, P6)
├── core/           Config, DB session and models, ids, errors, logging, redaction (S13, O2), telemetry (O1)
├── mcp_servers/    servicenow/, okta/, notify/, knowledge/, kubernetes/, ansible/, powershell/, observability/, mocks/
├── prompts/        Versioned prompt files (L6)
├── evals/          Datasets, runners, thresholds, results (L7, L8, L11, S16)
├── sandbox/        Sandbox app, chaos endpoints, alert rules, runbooks, playbooks, pwsh scripts (D2, T6, T7)
├── infra/          terraform/ (P4), ansible/ (P5), helm/ (sandbox + runners), docker/ (one Dockerfile per service)
├── frontend/       React SPA (U1–U13)
└── alembic/  tests/  scripts/  docs/
```

**Import rule** (AST test `tests/test_layering.py`, carried over from PR1 ADR-0001, RC-02). Each layer may import only layers to its right:

`api` → `policy`, `audit`, `events`, `connectors`, `knowledge` (read-only admin calls), `core`
`worker` → `runtime` → `agents` → `executor`, `policy`, `llm`, `knowledge`, `audit`, `events`, `tools`, `connectors` → `core`
`mcp_servers/*` → `core` only (schemas and logging), and never each other.

**Today (B2):** `worker` imports the v1 `agents`, `rag`, `dspy_modules`, `notifications` and `tracing`, plus `audit`, `events` and `core`. `api` imports `audit`, `events`, `notifications`, `storage` and `core`, and never the agents or an ML or LLM library. `events` and `audit` import only `core`. `tests/test_layering.py` holds the exact table.

`core/` holds no domain words: categories, intents, tool names and resources come from configuration or the registry.

## 5. Tool registry and MCP servers

### 5.1 Tool spec [T1]

Every tool is a YAML file in `tools/specs/`, reviewed in git. The registry is loaded at worker start, and an invalid spec stops start-up (fail closed).

```yaml
name: okta.group.add_member
version: 1
server: mcp-okta
description: Add a user to an Okta group.
input_schema:           # JSON Schema; the executor validates before calling
  type: object
  required: [user_ref, group_ref]
  properties:
    user_ref:  {type: string, pattern: "^ext:okta:user:[A-Za-z0-9]+$"}
    group_ref: {type: string, pattern: "^ext:okta:group:[A-Za-z0-9]+$"}
  additionalProperties: false
output_schema: {type: object, required: [success], properties: {success: {type: boolean}}}
risk_class: high                 # read | low | high | irreversible
target_kind: person+resource     # used by policy for sensitivity lookup
blast_radius: single             # single | multiple | service
owner: platform-team
rollback: {tool: okta.group.remove_member, args_from: input}
validate: {tool: okta.group.list_members, expect: "user_ref in result.members"}
idempotent: true                 # server honours Idempotency-Key
dry_run: false                   # true when the tool supports preview (T6 check mode)
timeout_s: 15
retry: {transient_max: 2, backoff_s: [1, 4]}
environments: [sandbox, demo, production]
```

`tool_versions` in Postgres mirror the loaded specs, so audit rows and the UI can join on `(name, version)`. Each org enables or disables tools and sets agent scopes in the database [T2, S3].

### 5.2 MCP servers in v2.0

| Server | Tools (risk class) | Feature |
|---|---|---|
| `mcp-servicenow` | `incident.create` (low), `incident.update` (low), `incident.resolve` (low), `request.create` (low), `comment.add` (low), `cmdb.ci.get` (read), `cmdb.ci.search` (read), `change_request.create` / `.update` / `.close` (low) | T3 (change records not mandatory until S7, RC-13) |
| `mcp-okta` | `user.get` (read), `user.reset_password` (high when the target isn't the requester, low otherwise; §7), `user.unlock` (low), `user.suspend` (high), `group.add_member` (high), `group.remove_member` (high), `group.list_members` (read) | T4 |
| `mcp-kubernetes` | `deployment.status`, `pod.logs`, `events.list` (read); `deployment.rollout_restart` (low); `deployment.scale` (high); `deployment.rollback` (high) | T5 |
| `mcp-ansible` | `playbook.list` (read); `playbook.check` (read, check mode); `playbook.run` (high). Only playbooks in `sandbox/playbooks/catalogue.yaml` | T6 |
| `mcp-powershell` | `script.list` (read); `script.run` (risk class from the script's catalogue entry). Only scripts in `sandbox/pwsh/catalogue.yaml`, parameters validated against each script's schema | T7 |
| `mcp-observability` | `prometheus.query_range`, `loki.query_range` (read), limited to the sandbox and a maximum window | T8 |
| `mcp-notify` | `slack.post`, `email.send` (low) | T10 |
| `mcp-knowledge` | `search_knowledge`, `get_ticket_status`, `list_categories` (read); today's tools from `mcp_server.py`, now with API-key auth | R6 |
| `mcp_servers/mocks/*` | The same tool names, labelled `is_mock` | T13 |

**Flag (T6, T7 underspecified).** The spec doesn't say which hosts Ansible manages or what the PowerShell scripts do. Design choice:

- **Ansible:** its "hosts" are SSH-enabled pods in the `sandbox` namespace, so a playbook can never touch the k3s node.
- **PowerShell:** the catalogue starts with three scripts: collect diagnostics (read), clear a full temp volume (high), and check certificate expiry (read).

Both catalogues are files in git, reviewed like code.

### 5.3 Call grants (defence in depth for Principle 1)

Before each call, the executor signs a short-lived grant JWT, valid for 60 s. It holds `org_id`, `run_id`, `plan_step_id`, `policy_decision_id`, `approval_id` (if any), `tool`, `tool_version`, `sha256(canonical args)` and a nonce.

Every MCP server verifies the signature and the args hash before acting. The signing key lives in Secret Manager. A caller who reaches an MCP server directly, without the executor, can't act. Read-only tools on `mcp-knowledge` are the exception and use API keys.

## 6. Agent graph

### 6.1 Supervisor [A1]

```mermaid
flowchart TD
  IN[Normalised event<br/>C8] --> G[Guard<br/>input filter S12, OCR C10, PII tags S13]
  G --> CL[Classify<br/>DSPy triage L12 → kind, category, priority C12]
  CL -->|several requests| SP[Split into child tickets]
  CL -->|confidence below floor or unknown| CQ{Can one question fix it?}
  CQ -->|yes| ASK[Clarify A7<br/>interrupt: waiting_for_requester]
  ASK --> CL
  CQ -->|no| ESC[Hand off to human<br/>analyst queue]
  CL -->|question / how-to| KA[Knowledge agent A4]
  CL -->|request| SD[Service-desk agent A2]
  CL -->|alert / incident| IA[Incident agent A3]
  KA & SD & IA --> RP[Report<br/>ticket status, reply, audit, notify]
  RP -->|agent returned need_knowledge| KA
```

The supervisor holds the overall plan as an ordered list of sub-goals. It may call the knowledge agent before or after a domain agent; for example, the service-desk agent asks for the access policy before planning a grant.

### 6.2 The standard loop [A5]

Every domain agent is the same compiled LangGraph subgraph, configured by an `AgentSpec`.

```mermaid
flowchart LR
  O[Observe<br/>ticket, messages A12,<br/>tool reads, KB] --> R[Reason<br/>diagnose / understand]
  R -->|missing detail| C[Clarify A7<br/>interrupt]
  C --> O
  R --> P[Plan A6<br/>structured steps + hash]
  P --> PC{Policy check S1<br/>per step}
  PC -->|deny| H[Hand off<br/>escalate with reason]
  PC -->|confirm| WC[Wait: requester confirms<br/>interrupt]
  PC -->|approve| WA[Wait: approver S4<br/>interrupt]
  PC -->|auto| A[Act<br/>executor only]
  WC -->|yes| A
  WA -->|approve| A
  WA -->|edit| P
  WC -->|no| H
  WA -->|decline or expired| H
  A --> V{Validate A8}
  V -->|ok, more steps| PC
  V -->|ok, done| RP[Report]
  V -->|failed| RB[Rollback S9] --> H
  A -->|permanent error or outcome unknown| H
```

Rules that apply at every node:

- **Limits [A9].** Before each node, the runtime checks `max_tool_calls`, `max_tokens`, `max_cost_usd` and `max_wall_s` for the run. Over a limit, the run stops cleanly with `stopped_limit` and hands off. The checks include the org budget [L3] and the kill switch [S11].
- **Checkpointing [A10].** The LangGraph Postgres checkpointer saves after every node. A worker that crashes or is redeployed is replaced: the reconciler sees the expired lease and re-enqueues `run.resume`, and the run continues from its last checkpoint. Paused runs (waiting for the requester, approver or analyst) hold no worker and survive restarts.
- **Plans [A6]** are typed objects (DATA_MODEL §3.4): ordered steps with `tool`, `args`, `target`, `expected_effect`, `validate` and `rollback`. The plan is hashed (SHA-256 of canonical JSON). Approval binds to `(plan_id, version, hash)`, and the executor refuses a step whose plan hash differs (RC-23).
- **Takeover [A11].** An analyst can set the run to `paused_by_analyst`, which is checked before every node. While paused, the analyst can edit the plan (this creates a new version, which goes back through policy) or resolve manually. **Resume** re-enqueues the run from its checkpoint, with the edited plan if there is one.
- **LLM output is never trusted.** A planned step naming an unknown tool, arguments that fail the schema, or a target that doesn't resolve makes that step `deny`. The agent may re-plan once and then hands off [S12].
- **Tracing [O1, O9].** Every node is a LangSmith span and an OTel span with the ticket's trace ID, and emits a `run_events` row [U2].

### 6.3 AgentSpec [A2–A4]

```python
class AgentSpec(TypedDict):
    name: Literal["service_desk", "incident", "knowledge"]
    prompt_ids: dict[str, str]          # node → prompt id; version pinned in prompts/ (L6)
    model_routes: dict[str, str]        # node → gateway route, e.g. {"plan": "plan"} (L2)
    tool_allow_list: list[str]          # S3 default; orgs may narrow, never widen
    scopes: dict[str, object]           # e.g. {"k8s_namespace": "sandbox"} (S3)
    limits: RunLimits                   # A9 defaults; orgs may lower
    categories: list[str]               # taxonomy entries this agent handles (§6.4)
```

| Agent | Tools (default allow-list) | Validation [A8] |
|---|---|---|
| Service desk [A2] | `okta.*`, `servicenow.request.*`, `servicenow.incident.*`, `servicenow.comment.add`, `notify.*`, `knowledge.search` | Re-read the Okta user or group state; the SN record exists |
| Incident [A3] | `observability.*`, `k8s.*`, `ansible.*`, `pwsh.*`, `servicenow.incident.*`, `servicenow.cmdb.*`, `servicenow.change_request.*`, `notify.*`, `knowledge.search`; scope: namespace `sandbox` | Re-query the alerting metric through `observability.prometheus.query_range`, and require Alertmanager to report the alert resolved, both within a window |
| Knowledge [A4] | `knowledge.search` only | Every sentence cites a chunk ID with a document version [K5, S15]. No citation → no answer, and a gap row is written [K8] (RC-21) |

### 6.4 Draft taxonomy (Decision 8: Subhash approves before M12)

**Requests and questions.** `kind` = `request` or `question`. Supervisor → A2 or A4.

| Category | Agent | Typical plan | Default decision (§7) |
|---|---|---|---|
| `howto.question` | A4 | KB answer with citations | auto |
| `policy.question` (IT, HR) | A4 | KB answer with citations | auto |
| `account.password_reset` | A2 | `okta.user.reset_password`. The target is the requester unless another member is named | requester confirms (self); approver (other person) |
| `account.unlock` | A2 | `okta.user.unlock` | requester confirms (self); approver (other) |
| `access.grant` | A2 | `okta.group.add_member` for a catalogue resource | auto if the resource is low-sensitivity and on the org's auto-grant list; else approver |
| `access.revoke` | A2 | `okta.group.remove_member` | requester confirms (own access); approver (someone else's) |
| `account.suspend` | A2 | `okta.user.suspend` | approver; never auto |
| `software.request` | A2 | `servicenow.request.create`, fulfilled by people | auto (creating a request is low risk) |
| `hardware.request` | A2 | `servicenow.request.create` | auto |
| `hr.request` (leave and similar) | A2 | `servicenow.request.create` to an HR group (RC-12, Q1) | auto (creates a request only) |
| `incident.user_reported` | A2 | `servicenow.incident.create`; route to a group | auto |
| `unknown` | — | Clarify once [A7], then hand off | — |

**Incidents** (`kind` = `incident`, from C2 alerts or a user report on a sandbox service). Supervisor → A3. One runbook per row is written in M18 [K2].

| Category | D2 chaos button | Diagnosis reads | Remediation (risk) |
|---|---|---|---|
| `availability.pod_crashloop` | kill pod | pod status, events, logs | `k8s.deployment.rollout_restart` (low) |
| `deploy.bad_rollout` | bad deploy | rollout history, error-rate metric | `k8s.deployment.rollback` (high) |
| `resource.memory_leak` | memory leak | memory metric trend, OOM events | `k8s.deployment.rollout_restart` (low), then `k8s.deployment.scale` (high) if it repeats |
| `resource.disk_full` | full disk | disk metric, `pwsh` diagnostics | `ansible.playbook.check` → `ansible.playbook.run` cleanup (high); or `pwsh.script.run` clear-temp (high) |
| `dependency.failing` | failing dependency | dependency error metric, logs | No auto-fix: diagnose, open an SN incident for the owning group, notify |
| `incident.unknown` | — | read-only diagnosis | Hand off with findings |

## 7. Policy engine [S1, S2, S3, S11]

The policy engine is deterministic code in `policy/`. It never calls an LLM. For each planned step it computes a decision from four inputs and records the rule that fired [S15].

| Input | Values | Source |
|---|---|---|
| Tool risk class | `read`, `low`, `high`, `irreversible` | Tool spec [T1] |
| Target sensitivity | `low`, `medium`, `high`, `restricted`; `unknown` if not catalogued | `resource_catalog` per org [S2]. People default to `medium`. A person who is an org admin counts as `high` |
| Blast radius | `single`, `multiple`, `service` | Tool spec, plus the number of targets in the step. K7 (v2.1) will compute it from CMDB dependencies |
| Relationship | `self` (target is the requester), `other_person`, `system` | Target resolution (identity Principle 3) |
| Environment | `sandbox`, `demo`, `production` | Connector config |

**Decision order:** `auto` < `confirm` (requester confirms) < `approve` (approver) < `deny`. The final decision is the **maximum** of these rule outputs:

| Rule id | Condition | Floor |
|---|---|---|
| `P-READ` | risk `read` | auto |
| `P-LOW-SELF` | risk `low`, relationship `self` | confirm |
| `P-LOW-SYS` | risk `low`, relationship `system` | auto |
| `P-LOW-OTHER` | risk `low`, relationship `other_person` | approve |
| `P-HIGH` | risk `high` | approve |
| `P-HIGH-SELF-REVOKE` | `access.revoke` of the requester's own access | confirm (overrides P-HIGH: removing your own access is safe) |
| `P-AUTOGRANT` | `access.grant`, resource sensitivity `low` and on the org auto-grant list | auto (overrides P-HIGH) |
| `P-IRREV` | risk `irreversible` | approve with a mandatory reason. Denied unless the org enabled that tool (S5 two-step approval is v2.1) |
| `P-SENS-HIGH` | sensitivity `high` | approve |
| `P-SENS-RESTRICTED` | sensitivity `restricted` | approve, and only by the named resource approver, not the group |
| `P-BLAST` | blast `multiple` or `service` | raise one level (auto → confirm → approve) |
| `P-SCOPE` | tool not on the agent's allow-list for this org, or args outside its scopes [S3] | deny |
| `P-ENV` | infrastructure tool and environment not `sandbox` | deny in v2.0 [D3] |
| `P-UNKNOWN` | any input `unknown` | deny (Principle 2) |
| `P-KILL` | org kill switch on [S11] | deny every non-read step; reads and drafting continue |
| `P-NO-REQUESTER` | step needs `confirm`, but the ticket has no human requester (alert, API key) | approve |

The overrides (`P-HIGH-SELF-REVOKE`, `P-AUTOGRANT`) are the only rules that lower a floor. They are scoped to named categories, and `P-SCOPE`, `P-UNKNOWN`, `P-KILL`, `P-SENS-*` and `P-BLAST` still apply after them.

The defaults ship in code. Each org's overrides are stored as a **versioned policy document** [S2] (DATA_MODEL §3.5), replacing `RESOURCE_CATALOG` and `AUTO_GRANT_RESOURCES` in `core/config.py`. Every decision row stores the policy version and rule IDs, so "why did this run?" has an exact answer [S15].

## 8. Executor [T14, S3, S9, S12]

The executor is the only caller of tools. For every step, in order:

1. Load the step and its current plan, and refuse if the plan hash differs from the hash in the decision or approval.
2. Re-check the kill switch [S11] and the org budget [L3]. These are re-checked at act time, not only at plan time.
3. Re-run the policy engine. If the decision is now stricter (for example, policy changed or the kill switch was set), stop and re-route.
4. Require a valid `confirm` or `approve` record when the decision needs one: not expired, not decided by the requester or the plan's author (separation of duties) [S4].
5. Check the tool is in the agent's allow-list and the args are inside its scopes [S3]. Validate the args against the input schema [S12].
6. Get or create the `tool_calls` row, keyed by `idempotency_key = sha256(run_id, plan_step_id, attempt_group)`. If an earlier try succeeded, return its stored result and don't call again (Phase 0 #5).
7. Sign the grant (§5.3), call with `timeout_s` and the `Idempotency-Key` header.
8. Classify the result:
   - `success` → validate.
   - `transient` (timeout before send, 429, 503) → retry up to `retry.transient_max`, with backoff.
   - `permanent` (4xx, schema-invalid output, `success: false`) → stop and hand off.
   - `unknown` (timeout after the request was sent, to a tool without idempotency support) → **never retry**. Hand off with "outcome unknown, check the target" [T14].
9. Validate [A8] with the spec's `validate` tool. On failure, run the `rollback` tool through this same path [S9]. Rollback has its own policy decision; a rollback that needs approval pauses for it. Then hand off.
10. Write the `tool_calls` row and the audit event [S10] in one transaction.

Tool outputs go back to the agent wrapped as untrusted data, `{"source": "tool:<name>", "data": …}`, never as instructions [S12].

## 9. Queue [P2, C8]

| Stream | Producer | Consumer group | Message |
|---|---|---|---|
| `nd:intake` | api (outbox) | `supervisor` | `IntakeEvent` [C8] (API §6.1) |
| `nd:runs` | api (outbox), worker, reconciler | `runs` | `RunCommand`: `start`, `resume`, `cancel` |
| `nd:ingest` | api (outbox) | `ingest` | `IngestCommand` [K3] |
| `nd:dlq` | any consumer | (inspected by U3 and admins) | The original message, error and delivery count |

- **Outbox:** the API writes the business row and an `outbox` row in one transaction. It publishes right after commit; a relay in the worker sweeps unpublished rows every 2 s. A Redis outage therefore delays work but never loses it.
- **Delivery:** consumers `XACK` after their own transaction commits. Unacked messages are reclaimed with `XAUTOCLAIM` after 60 s. After 5 deliveries a message goes to `nd:dlq`, and its ticket is marked `failed` and placed in the analyst queue (fail closed, Principle 2).
- **Idempotent consumers:** `processed_messages(consumer, message_id)` is inserted in the same transaction as the work. A run also holds a lease (`runs.lease_owner`, `lease_expires_at`, renewed every 15 s), so two workers never run the same run.
- **Reconciler** (every 30 s): re-enqueues runs whose lease expired, re-publishes old unpublished outbox rows, expires approvals [S4], and fires SLA timers [C12].
- **As built in B2,** until runs exist (B4):
  - **Streams:** `nd:runs`, `nd:dlq`, `nd:questions` (A2A questions and their answers) and `nd:live:<ticket>` (the live timeline, short-lived). `nd:ingest` comes with v2.1's ingestion. The portal's intake event is stored and leads straight to a `nd:runs` message.
  - **Lease:** the ticket's `updated_at`, changed only by compare-and-set. It is renewed every 15 s and expires after 45 s.
  - **Reconciler:** the relay runs every 2 s and the checks every 30 s. A run with no renewal for 120 s is queued again, at most 5 times. A message unanswered for 600 s is sent again. A ticket still waiting after `PENDING_TICKET_MAX_AGE_SECONDS` is marked `failed`. Audit chains are verified hourly.
  - **Dead letters** are written through the outbox, in the same transaction that marks the ticket `failed`.
  - **After a crash the ticket starts again from triage.** An action already sent is recognised by its idempotency key and re-sent with the same key, so the target must honour it. If the model classifies the ticket differently the second time, it can choose another action. Stored plans (B4) close that gap.
- **Concurrency:** worker concurrency stays below the database pool size (Phase 0 #6 rule). Queue-based autoscaling (P11) is v2.1.

### 9.1 Redis on the k3s VM: a single point of failure (Q3)

Redis runs as one instance on the k3s VM. It uses AOF persistence on the VM's persistent disk and is reachable only on the VPC's internal network. Memorystore was rejected on cost. What happens when the VM or Redis is down:

| Function | Behaviour while Redis is down | Recovery |
|---|---|---|
| Intake | Tickets and webhooks are still accepted. The outbox row is written in Postgres; publish fails quietly | The relay publishes the backlog when Redis returns |
| Running agents | Workers can't read the queue, so no new ticket starts. Until B4 a ticket that is already running finishes, because its lease is in Postgres | The reconciler re-enqueues expired leases |
| Approvals and confirmations | Decisions are recorded in Postgres; the `run.resume` publish waits in the outbox | Published on recovery |
| Live timeline | No step-by-step updates; the page still gets the final result from Postgres. From B4, clients poll `GET /v2/tickets/{id}/events` | Automatic |
| Rate limits | Counted in memory, per process. Demo endpoints (B11) **fail closed** (`503`) | Automatic, within 5 s |
| A2A questions, `GET /v2/dlq` and its retry | `503 QUEUE_UNAVAILABLE` | Automatic |
| LLM cache | Not used in v2.0 (L4 is v2.1) | — |

- **Same VM:** the VM also hosts the sandbox and runners, so one VM outage stops both incident remediation and the queue.
- **No data loss:** Postgres stays the source of truth (RC-07).
- **Alert:** O5's "queue backlog" alert fires on outbox age, which works even with Redis down.
- **Upgrade path:** Memorystore or a second VM with Redis replication. Both are a config change for the app.

## 10. Approval flow [S4, R3, U4]

```mermaid
stateDiagram-v2
  [*] --> pending: policy says approve
  pending --> approved: approver approves (hash matches, SoD ok, not expired)
  pending --> declined: approver declines (reason)
  pending --> superseded: approver or analyst edits plan → new version re-checked
  pending --> expired: expires_at passed
  expired --> escalated: reconciler notifies the R4 group and moves the ticket to the analyst queue
  approved --> [*]: run.resume enqueued
  declined --> [*]: hand off to analyst with reason
  superseded --> [*]
```

- **Who may approve:** the step's approver scope is the resource's named approver (from `resource_catalog`), else any org member with R3. The requester, the plan's author (an analyst who edited it), and anyone without R3 in that org are excluded. This is enforced by the API and by a check constraint (DATA_MODEL §3.6).
- **No eligible approver** (for example, a single-person org): the request is created as `pending` with `no_eligible_approver = true`, and the ticket goes to the analyst queue at once. Phase 0 limitation, carried over.
- **The card** [S4, U4] shows the plan steps, the policy rule and reason, the target, the preview when the tool produced one (RC-14), the rollback step, and the expiry.
- **Edit** creates plan version n+1 and supersedes the request. The new version goes back through the policy engine. An approver who edited a plan can't approve their own edit; another approver must.
- **Default expiry:** 24 h (an org setting). Slack approvals (S6) and multi-step approvals (S5) are v2.1.

## 11. LLM gateway [L1, L2, L3, L5, L6]

- `llm/` wraps LiteLLM as a library (RC-20). Callers ask for a **route** (`triage`, `extract`, `plan`, `diagnose`, `answer`, `judge`, `vision`), never a model [L2].
- Each route is an ordered list of `provider/model` entries in config. All values are TO FILL (Decision 6, RC-19).
- **Every call:** timeout; a structured output schema (Pydantic, so invalid output counts as a failure, not a guess); a retry on a transient error; then the next model in the route [L1].
- **Circuit breaker per provider:** 5 failures in 60 s opens it for 30 s. `/health/deep` reports `degraded` while the primary provider of any route is open, and `down` when every model of a required route is open [L5].
- **Cost [L3]:** every call writes `llm_calls` (tokens, cost from LiteLLM's price table with a config override, latency, route, model, prompt id and version, org, run).
  - **Soft limit** (for example 80 % of the monthly org budget): admin alert [O5], and plan and diagnose fall back to the cheaper models in their route.
  - **Hard limit:** no new LLM calls. Runs stop with `stopped_budget` and go to the analyst queue.
- **Prompts [L6]:** `prompts/<id>/v<n>.yaml` holds the template, input and output schema, and the eval suite IDs. The run and every `llm_calls` row record `prompt_id@version` and the model. Changing a prompt means a new version file, and the eval gate runs [L8].
- **Redaction [S13]:** prompts are built from redacted views. Secrets never enter state (Phase 0 #3), and PII that the task doesn't need is masked before the call. LangSmith receives only redacted payloads [O9].
- **DSPy triage [L12]** uses `dspy.LM` pointed at the `triage` route, recompiled on the taxonomy in §6.4.

## 12. Memory [A12, A13 v2.1]

| Kind | v2.0 | Store |
|---|---|---|
| Short-term [A12] | The whole ticket conversation and tool results for the run. If the run passes the route's context budget, older tool outputs are summarised (the summary is kept, the raw output stays in `tool_calls`) | `ticket_messages`, `tool_calls`, LangGraph checkpoint |
| Semantic | Knowledge base (§13) | `kb_documents`, `kb_chunks` |
| Episodic [A13, **v2.1**] | Design reserved: on resolution, write an `episodes` row (summary, embedding, outcome); the planner retrieves the top 3 similar ones. Not built in v2.0 | `episodes` (DATA_MODEL §6) |
| User and asset context [A14, **v2.1**] | Not built | — |

## 13. Knowledge layer [K1, K2, K3, K5, K8, K11]

```mermaid
flowchart LR
  UP[Upload or URL<br/>U8] --> ORIG[Store original<br/>GCS, checksum]
  ORIG --> PARSE[Parse<br/>PDF, DOCX, MD, HTML]
  PARSE --> SCAN{Injection scan K11}
  SCAN -->|flagged| QUAR[Quarantined<br/>admin reviews in U8]
  QUAR -->|admin releases| CH
  SCAN -->|clean| CH[Chunk by heading<br/>+ metadata K3]
  CH --> EMB[Embed in worker]
  EMB --> ACT[Activate version<br/>supersede previous K5]
```

- **Typed documents [K2]:** `policy`, `howto`, `runbook`, `sop`, `known_error`. Runbooks list the tools and playbooks they use (`kb_document_tools`), so the incident agent can tell a runbook step from a tool it may call.
- **Retrieval [K1]:** dense (pgvector, HNSW, cosine) top 40 and full-text (`tsvector`, `ts_rank_cd`) top 40, fused by reciprocal rank, then the cross-encoder reranks the top 20. The current thresholds (`rag_score_threshold`, `rag_verify_floor`) keep their answer-or-escalate meaning.
- **Org isolation:** `org_id` is in every query, and Postgres row-level security on `kb_documents` and `kb_chunks` uses `SET LOCAL app.org_id`. A missing org setting returns no rows.
- **pgvector version:** filtered HNSW queries need iterative index scans (pgvector 0.8 or later) to keep recall when one table holds many orgs. Check the Cloud SQL pgvector version at M11.
- **Acceptance:** the switch from FAISS+BM25 must pass the retrieval eval (RC-17).
- **Versioning [K5]:** a re-upload with the same `doc_key` creates version n+1 and supersedes n. Answers cite `document_id@version`.
- **Gaps [K8]:** a question whose best reranked score is below the floor, or whose answer had no citation, upserts a `kb_gaps` row (hashed and normalised question, a redacted sample, count).
- **Injection scan [K11]:** rules, plus an LLM classifier on the `judge` route, looking for instructions aimed at an agent ("ignore previous", tool names, role-play, hidden text). A flagged document is quarantined and never retrieved. Retrieved text reaches the agent tagged `{"source": "kb:<doc>@<v>", "data": …}` [S12].
- **URL ingestion (flag):** fetching URLs is an SSRF risk. URLs go only through an egress-restricted fetcher: HTTPS only, public IPs only (checked after DNS resolution), size and time limits, no redirects to private ranges.

## 14. Identity and roles [R1–R4, R6]

- **Roles** are a set per user per org (`user_roles`), not one column (RC-22).
- **Permission checks** use `require(permission)` dependencies built from a role → permission table in `core/`. UI hiding is never the control.
- **R6 integration identities:** API keys with scopes (`tickets:write`, `tickets:read`, `knowledge:read`, `a2a`) and webhook sources. Their tickets have a non-human requester, so `confirm` becomes `approve` (`P-NO-REQUESTER`).
- **Targets** (Principle 3): the requester comes from the session. A named person in the text ("reset Bob's password") is resolved by `agents/targets.py` (Phase 0 #1, kept) to an org member, then to that member's Okta account through `external_identities`. External identities are linked by an admin, or automatically when the Okta account's verified primary email equals the member's verified email. They are never created from ticket text.
- **Separation of duties:** no one approves a request they raised or a plan they edited [S4].

## 15. Observability [O1–O5, O8, O9]

- **OTel:** the SDK runs in api, worker and MCP servers [O1]. Trace context travels in queue messages (`traceparent`) and MCP calls, giving one trace per ticket. The LangSmith run ID is a span attribute, and the OTel trace ID is stored on the ticket (PR1 ADR-0005).
- **Logs:** structlog JSON with `trace_id`, `ticket_id`, `org_id`, redacted by `core/redaction.py` (Phase 0 #3) [O2].
- **Metrics [O3]:**

  | Metric | Feature |
  |---|---|
  | `http_server_duration` | O3 |
  | `queue_depth{stream}`, `queue_oldest_age_s` | O3 |
  | `worker_busy_ratio` | O3 |
  | `runs_total{agent,outcome}` | O3 |
  | `tool_calls_total{tool,outcome}` | O3 |
  | `llm_latency_s{provider,route}`, `llm_errors_total{provider}` | O3 |
  | `llm_cost_usd_total{org}` | L3 |
  | `approvals_pending`, `approval_wait_s` | S4 |
  | `audit_chain_verify_ok` | S10 |

- **Dashboards [O4]:** platform health, agent performance, cost; JSON files in `infra/grafana/`.
- **Alerts [O5]:** queue age > 2 min, 5xx rate > 2 %, provider circuit open, org budget > 80 %, chain verify failed (verified hourly). They route to Slack and email.
- **Incident log [O8]:** `docs/INCIDENTS.md`, in the format of ZIP DEV_WORKFLOW §11.
- **Telemetry backend (Q2):** Grafana Cloud free tier at deployment. API, worker and MCP servers export OTLP straight to it. **Until deployment (Decision 12)** they export to a local `grafana/otel-lgtm` container in docker-compose instead: no account, no data leaving the Mac, and the same OpenTelemetry code; only the exporter address changes.
  - **Free-tier limits** (grafana.com/pricing, checked Dec 15, 2026): 10k active metric series, 50 GB of logs and 50 GB of traces a month, 14-day retention, 3 active users.
  - **Staying inside them:** metrics carry no per-ticket or per-user labels. Traces are sampled at 100 % for errors and approvals and at 20 % otherwise once traffic grows.
  - **Retention:** at 14 days, telemetry is short-term only. The audit chain in Postgres is the long-term record.
  - **Sandbox monitoring:** Prometheus and Alertmanager stay on k3s for the sandbox, because T8 queries them and C2 alerts come from them.

## 16. Public demo [D1–D4, U13]

- **D1:** `POST /v2/demo/sessions` creates an org with `is_demo = true` and `demo_expires_at = now + 2 h` (a config value). It seeds synthetic users (requester, analyst, approver, admin), a catalogue, KB documents and policy defaults from `sandbox/demo_seed/`, and returns sign-in links for the requester and approver accounts. No real personal data [Decision 9].
- **Shared external systems:** demo orgs use platform-owned connectors that point at the shared Okta org, ServiceNow PDI and sandbox cluster. Each demo org **leases** what it needs from a pool (`sandbox_leases`): a set of synthetic Okta users and groups, and one sandbox namespace copy of the app. When the pool is empty, the visitor waits in a queue with a visible position (Q12).
- **D3 limits:**
  - Infrastructure tools are denied outside `sandbox` (`P-ENV`), and identity tools act only on leased synthetic users.
  - Per demo org: a ticket cap, a chaos-button cap and an LLM spend cap (config).
  - Demo sessions are rate-limited per IP [P10].
  - Expired demo orgs are deleted by the scheduler: leases released, Okta test users reset, audit chain closed (RC-25).
- **D2:** chaos buttons call the sandbox app's chaos endpoints through the API (capped). Prometheus rules raise the alerts, Alertmanager posts to `/v2/webhooks/alertmanager/{source}`, and C2 → A3 runs the flow.
- **D4:** three guided scenarios: password reset (confirm), sensitive access (approval with the approver account), and pod crash-loop auto-remediation with validation.

## 17. Existing modules: keep, refactor or replace

| Module | Verdict | v2 home and reason |
|---|---|---|
| `agents/state.py` | **Replace** | `runtime/state.py` `RunState` (typed, no secrets). `TicketState` stays only for migrated tests |
| `agents/graph.py` | **Replace** | `runtime/graph.py` (standard loop) + `agents/supervisor.py` [A1, A5] |
| `agents/intake_node.py` | **Refactor** | Guard, OCR and splitting move to the supervisor's `guard` and `classify` nodes. The injection guard moves to `core/guardrails.py` |
| `agents/knowledge_node.py` | **Refactor** | Knowledge agent [A4] on the new retriever, with citations |
| `agents/action_node.py` | **Replace** | Fixed endpoint map and gates are replaced by planning, policy and the executor. Its safety rules become policy rules and tests |
| `agents/escalation_node.py` | **Refactor** | `runtime/nodes/handoff.py`: assignee group, notify via `mcp-notify` |
| `agents/targets.py` | **Keep** | Target resolution (Principle 3); extended to `external_identities` |
| `agents/executions.py` | **Refactor** | Idempotency logic moves into `executor/` over `tool_calls` |
| `api/main.py` | **Refactor** | Split into routers. B2 moved the background loops to `worker/` and removed the graph imports |
| `api/auth.py` | **Keep** | Adds roles, API keys and `require(permission)` |
| `api/admin.py` | **Refactor** | Split into `admin_*` routers [U6–U9]; approve and reject move to `/v2/approvals` |
| `api/org.py` | **Keep** | Roles in member responses |
| `api/a2a.py` | **Refactor** | API-key auth with the `a2a` scope [R6]; enqueues like any channel [C8] |
| `api/email.py` | **Refactor** | Auth emails (OTP, invites) stay in the API. Ticket notifications go to `mcp-notify` [T10] |
| `api/models.py` | **Refactor** | Moves to `core/db/models.py`; re-export shim left in place until M14 |
| `core/config.py` | **Refactor** | Global catalogue and auto-grant lists move to per-org policy [S2]; model ids move to gateway routes [L1] |
| `core/llm.py`, `core/dspy_config.py` | **Replace** | `llm/` gateway [L1] |
| `core/security.py` | **Refactor** | `core/guardrails.py` input filter [S12] |
| `core/redaction.py`, `core/logging.py` | **Keep** | Extended for OTel trace IDs and prompts [S13, O2] |
| `core/ratelimit.py` | **Refactored in B2** | Redis storage; per IP and org. Per API key comes with keys (v2.1) [P10] |
| `core/db_schema.py`, `core/db_url.py`, `core/env.py` | **Keep** | — |
| `rag/retriever.py` | **Replace** | `knowledge/retriever.py` (pgvector + FTS + rerank) [K1]. The reranker and thresholds carry over. FAISS is kept only as an eval baseline until M11 exits |
| `rag/loader.py` | **Refactor** | `knowledge/ingest/` [K3] |
| `rag/data/*.md` | **Refactor** | Demo seed KB (`sandbox/demo_seed/kb/`) [D1] |
| `dspy_modules/triage.py` | **Refactor** | Recompiled on the §6.4 taxonomy [L12]. Since B2 the worker refuses to start if `triage_compiled.json` doesn't load, except in development |
| `dspy_modules/training_data.py` | **Replace** | Versioned datasets in `evals/datasets/triage/` with a held-out split [L7, L12] |
| `services/enterprise_api.py`, `services/iam_api.py` | **Refactor** | `mcp_servers/mocks/` with the real tool names; tests and offline demo only [T13] |
| `services/audit_log.py` | **Replace** | The platform uses the `audit/` hash chain since B2 [S10]. This file is only the mock server's own log |
| `mcp_server.py` | **Refactor** | `mcp_servers/knowledge/` (Streamable HTTP, API key) |
| `notifications/slack.py` | **Refactor** | `mcp_servers/notify/` [T10] |
| `tracing/langsmith.py` | **Refactor** | `core/telemetry.py`: OTel plus redacted LangSmith [O1, O9] |
| `storage/gcs.py` | **Keep** | Attachments and KB originals [C10, K3] |
| `scripts/migrate_db.py` | **Keep** | Runs the Alembic chain under a lock; used by docker-compose and the image entrypoint. `migrate_multi_tenant.py` and `migrate_otp_columns.py` were deleted in B1 |
| `Dockerfile` (root) | **Deleted in B1** | It was a copy of `infra/Dockerfile`. One Dockerfile per service since B2 |
| `infra/Dockerfile`, `infra/docker-entrypoint.sh` | **Refactor** | B2 split the Dockerfile into `infra/docker/api.Dockerfile` (no ML or LLM libraries, checked in CI; it also serves the built frontend) and `infra/docker/worker.Dockerfile`, both without dev dependencies and installed from `requirements/*.lock` with hash checks. The API's entrypoint still migrates; that becomes its own job [P8] |
| `docker-compose.yml` | **Refactor** | B1 added Redis and a throwaway test Postgres; B2 added the worker and a test Redis. Still to come: MCP servers and mocks; pgvector in v2.1 [P7] |
| `alembic/` | **Keep** | Expand/contract migrations (DATA_MODEL §5) |
| `.github/workflows/ci.yml` | **Refactor** | Full P8 pipeline |
| `frontend/src/components/TicketForm.tsx` | **Refactor** | U1 chat thread [C1] |
| `frontend/src/components/AgentTimeline.tsx` | **Refactor** | U2 typed events with resume (keeps Phase 0 #10 rules) |
| `frontend/src/components/AdminDashboard.tsx` | **Replace** | U3, U6–U9, U12 screens behind a router |
| `TicketHistory.tsx`, `HomePanels.tsx`, `LoginForm.tsx`, `AccountSettings.tsx`, `ErrorBoundary.tsx` | **Keep** | Restyled under the router. The inaccurate "Cancelled — passed to the support team" toast is fixed in M20 |
| `frontend/src/lib/*` | **Keep** | Typed v2 API client added |
| `tests/` (522) | **Keep** | Phase 0 regression tests become policy and executor tests in M9–M14. None are deleted without a replacement asserting the same guarantee |
| `memory/` (tracked notes) | **Replace** | Out of the repo (ZIP DECISIONS B7) |
