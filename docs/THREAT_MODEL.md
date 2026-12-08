# NeuraDesk v2 — Threat Model

> 2026-12-08, Phase 0-A. Scope: core, Ops pack (tickets + incidents), Vendor pack, public sandbox.
> Existing controls cite code; **(planned)** controls cite the roadmap task area. Review at each phase gate.

## 1. Assets

| Asset | Why it matters |
|---|---|
| Ability to execute actions (IAM changes today; kubectl/Ansible/pwsh in v2) | Highest impact: misuse = outage or unauthorised access |
| Credentials: JWT signing key, enterprise secret, LLM keys, ServiceNow creds, SMTP passwords, Slack webhook URLs, the field-encryption key (`NEURADESK_ENCRYPTION_KEY`) | Takeover / spend / spam to org channels |
| Tenant data: tickets, KB documents, vendor documents (possibly confidential SOC 2 reports) | Confidentiality, cross-tenant leak |
| Audit trail | Accountability; must be tamper-evident |
| LLM budget | Denial-of-wallet via public demo |
| Availability of the public demo | Reputation |

## 2. Trust boundaries

```mermaid
flowchart LR
  subgraph Internet["Untrusted"]
    U[Browser / visitor]
    AM[Alert payloads]
    DOC[Uploaded documents]
  end
  subgraph App["Trusted app (validated input only)"]
    API[API] --> W[Worker / agents]
  end
  subgraph LLM["Semi-trusted: model output"]
    M[LLM responses]
  end
  subgraph Exec["High-privilege"]
    X[Executor + MCP tools<br/>sandbox namespace only]
  end
  subgraph Ext["External services"]
    SN[ServiceNow] 
    LS[LangSmith]
  end
  U -->|TB1: auth, rate limit, schema| API
  AM -->|TB2: webhook secret, in-cluster| API
  DOC -->|TB3: type/size limits, parsing| W
  W <-->|TB4: model output is untrusted data| M
  W -->|TB5: policy + approval + allow-list| X
  W -->|TB6: scoped creds, egress allow-list| SN & LS
```

Retrieved text (KB, runbooks, vendor documents) is **untrusted** even though it's stored in our database.

## 3. OWASP Top 10 for LLM Applications (2025) → controls

| ID | Risk | NeuraDesk exposure | Existing control | Planned control |
|---|---|---|---|---|
| LLM01 | Prompt injection (direct + indirect) | Ticket text, screenshots (OCR), uploaded KB/vendor docs, alert annotations | Regex guard, 10 patterns (`core/security.py:17-29`); confidence capped so the ticket escalates before any action (`core/security.py:61`, `agents/action_node.py:474`); multi-request split skipped for flagged text (`agents/intake_node.py:486`) | Guard applied to retrieved chunks and alert text; injection eval set; tool calls only via policy + allow-list, so injected text can't widen privileges |
| LLM02 | Sensitive information disclosure | Tickets with PII, org docs, vendor reports | Org-scoped queries; ticket owner check (`api/main.py:562`); audit PII redaction (`services/audit_log.py:28`); escalated tickets never show an AI draft to employees (`api/main.py:402`) | Retention jobs; no prompt text in `llm_calls`; LangSmith sampling/redaction for the demo org; tenant filter tests for pgvector + Neo4j |
| LLM03 | Supply chain | Python/npm deps, HF models, DSPy compiled JSON, Helm charts | Pinned versions for core deps (`pyproject.toml`) | Trivy image scan, `pip-audit`/`npm audit` in CI, model SHA pinning, Dependabot |
| LLM04 | Data and model poisoning | Admin-uploaded KB, vendor docs, reviewer overrides fed to evals, episodic memory | KB upload is admin-only (`api/admin.py:405`) | Episodic memory written only after validation/human close; overrides reviewed before joining eval sets; document provenance + versioning |
| LLM05 | Improper output handling | LLM output → API payloads, tool args, UI | Action payloads built from typed entities, with the target always the JWT user (`agents/action_node.py:335`); public node output filtered (`api/main.py:407`); React escapes by default | JSON-schema validation of every plan step and tool arg; no shell string interpolation in executors (args as lists) |
| LLM06 | Excessive agency | v2 executor can change infrastructure | Destructive intents need explicit confirmation (`agents/action_node.py:532`); cross-user requests escalate (`:490`) | Risk tiers (GOVERNANCE.md §2); approver role; sandbox-only RoleBinding (INFRA.md §5); per-step timeout + rollback; deny tier for prod namespaces |
| LLM07 | System prompt leakage | Prompts contain policy text and tool names | No secrets in prompts | Prompts treated as public; secrets never placed in context |
| LLM08 | Vector and embedding weaknesses | Shared FAISS today; pgvector multi-tenant | Org docs searched per ticket and never merged into the shared index (`rag/retriever.py:126`) | `org_id` filter in every SQL vector query + tests; row-level security (optional) |
| LLM09 | Misinformation | Wrong policy answers, wrong vendor findings | Relevance threshold + `NOT_COVERED` (`agents/knowledge_node.py:23`, `:43`); grounding prompt forbids invention (`agents/knowledge_node.py:28`) | Claim verifier (Vendor); citations required; validation step (Ops); reviewer gate |
| LLM10 | Unbounded consumption | Public demo, uploads, A2A | Rate limits on ticket/auth routes in production (`api/main.py:518`, `api/auth.py:375`); input size limits (`api/models.py:450-452`); upload 10 MB (`api/admin.py:354`); A2A concurrency semaphore (`core/config.py` `a2a_max_concurrent_subscriptions`) | LiteLLM token caps per org/day, response cache, chaos cooldown per visitor, budget alerts (INFRA.md §8) |

## 4. Other (non-LLM) threats

| Threat | Existing control | Gap / planned |
|---|---|---|
| Account takeover | bcrypt (`api/auth.py:93`); OTP lockout after 5 tries; JWT revocation (`token_blocklist`); session list + revoke | OTP stored in plaintext in `users.otp` → hash it (P1) |
| Dev-only OTP exposure | OTP returned and logged only when `APP_ENV != production` and SMTP is unset (`api/auth.py:510-512`) | A misconfigured `APP_ENV` in a deployed env would leak OTPs → startup check that refuses dev mode on a public host (P0/P1) |
| Plaintext integration secrets | P0-S1: `org_configs.smtp_user`, `smtp_pass`, `slack_webhook_url` are Fernet-encrypted at rest (`EncryptedString`, `core/db_types.py`; migration `o5i6j7k8l9m0` encrypts existing values). Key `NEURADESK_ENCRYPTION_KEY` from env, never logged; startup fails closed on a missing/wrong key (`api/main.py:237`); encrypted columns are write-only (`tests/test_secrets_not_exposed.py`) | A DB dump alone no longer reveals them, but an attacker with the DB **and** the app env does. Key to Secret Manager (Phase 2, INFRA.md §6); rotation script (later) |
| Token in URL | SSE uses a 60 s stream-scoped token, not the session JWT (`api/admin.py:650`) | Keep; same pattern for incident SSE |
| CSRF / CORS | Bearer tokens (not cookies); CORS allow-list from `ALLOWED_ORIGINS` (`api/main.py:280`) | Sandbox anonymous cookie must be `SameSite=Strict` |
| Credentials in traces / agent state | B20 (P0-S1 branch): no credential in `TicketState` (the Slack webhook is resolved from `org_id` at send time, `notifications/slack.py`); `_post_enterprise` reads the enterprise bearer secret itself instead of taking it as a traced argument; enterprise API results are redacted (`core/redact.py`) before they enter state and in the traced output; Slack failures log status/type only (httpx errors embed the URL). `tests/test_trace_secrets.py` runs the full graph with tracing captured | Key-name redaction is a heuristic: a credential under an innocuous key would pass. Free text (`raw_text`, `extracted_text`) can still contain what a user types, e.g. a password; LangSmith input redaction for PII is a later task. Credentials that were traced before B20 must be rotated (PROGRESS.md Ops notes) |
| Webhook spoofing | — | Alertmanager webhook in-cluster only + shared secret/HMAC (P1) |
| Audit tampering | Local file, mode 0600 | `audit_chain` + daily hash anchor (ADR-0009) |
| Malicious uploads | Extension allow-list (`api/admin.py:355`), size limit | Content-type sniffing, parser sandboxing/timeouts, malware scan (optional) |
| Lateral movement from sandbox | — | NetworkPolicies; separate namespace and SA (INFRA.md §5) |

## 5. Review checklist (each phase gate)

- [ ] Every new tool has a tier, an allow-list entry, a timeout and a rollback.
- [ ] Every new endpoint has auth, role, org scope and a rate limit decision in API.md.
- [ ] New stored data has a retention rule in DATA_MODEL.md §4.
- [ ] Injection eval set passes; no high-risk step executes in the eval run without an approval record.
