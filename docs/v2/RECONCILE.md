# NeuraDesk v2: reconciling the earlier design with FEATURES.md

Dec 15, 2026. Input for ARCHITECTURE.md, DATA_MODEL.md, API.md and ROADMAP.md in this folder.

Under FEATURES.md Decision 7, FEATURES.md wins a conflict unless this file argues otherwise and Subhash agrees. Each row below gives a recommendation. Rows marked **ASK** can't be settled without you, and are repeated as questions in section 4.

## 1. Sources compared

| Short name | What it is | Where |
|---|---|---|
| **SPEC** | v2 feature spec and Decisions 1–9 | `docs/v2/FEATURES.md` |
| **PR1** | V2_DESIGN.md, ADR-0001…0010, V2_ROADMAP.md, PRD, DATA_MODEL, API, INFRA, GOVERNANCE, EVALS, THREAT_MODEL, USER_WORKFLOWS, CLAUDE.md, written 2026-12-08 and reverted the same day | git `a8f1ded:docs/` (also in `~/neuradesk-backups/2026-12-14/undone-work/v2-branches.bundle`) |
| **ZIP** | Later rewrite of PR1 into three packs (helpdesk, ops, vendor), with DECISIONS ZIP-D1…ZIP-D14 | `~/Downloads/neuradesk-v2-docs.zip` → `docs/v2/*.md` |
| **STATUS** | Pre-v2 status audit of 2026-12-14 (private, kept out of git) | Subhash's local copy only |
| **AUDIT** | Technical audit (untracked, kept out of git) | `docs/audit/NEURADESK_AUDIT.md` |
| **CODE** | Branch `fix/phase0-hardening` at `4cc3337`: 522 tests, Phase 0 fixes for audit problems 1–6, 8 and 10 | repo |

## 2. Conflicts and recommended resolutions

### 2.1 Product scope and structure

| # | Earlier design says | SPEC says | Recommendation |
|---|---|---|---|
| RC-01 | Vendor-risk pack with Neo4j graph, specialist agents and reviewer flow (PR1 V2_DESIGN §1, §4; ADR-0010; ZIP-D13) | Vendor risk is out of scope; it belongs to the separate Praharee product (SPEC Scope) | **SPEC wins.** Drop the Vendor pack, Neo4j and `packs/vendor/`. ADR-0010 is superseded. K7 (dependency graph, v2.1) uses recursive SQL over CMDB data, not a graph database |
| RC-02 | Shared core plus domain **packs** with a `Pack` protocol and registry (PR1 ADR-0001; ZIP ARCHITECTURE §5) | A supervisor plus domain **agents** (A1–A4) built from shared tools, policies and agents, configured per org (Principle 5) | **SPEC wins on the shape; keep the layering rule.** There are no packs. Each domain agent is an `AgentSpec` (prompts, model route, tool allow-list, limits) that runs on one shared loop (A5). Keep PR1's import rule ("core knows no domain") and its AST layering test. See ARCHITECTURE §4 |
| RC-03 | Helpdesk pack migrated first with **no behaviour change** (ZIP-D2) | The fixed pipeline is replaced by the supervisor and domain agents (Agents section intro) | **SPEC wins.** v1 behaviour is not frozen. The Phase 0 safety guarantees are frozen instead: target from identity, default-deny, run exactly what was approved, idempotent actions, no "resolved" without a successful result. Their 522 tests become regression tests the new agents must pass (ROADMAP M13–M14) |
| RC-04 | Ops pack chaos scenarios: kill pod, disk fill, bad config, memory leak, expired certificate (PR1 V2_DESIGN §3) | D2: kill pod, bad deploy, memory leak, full disk, failing dependency | **SPEC wins.** Write the runbooks and eval cases for the D2 list |

### 2.2 Runtime and infrastructure

| # | Earlier design says | SPEC says | Recommendation |
|---|---|---|---|
| RC-05 | Everything on k3s on one GCP VM; Helm `--atomic` deploys; `staging` and `prod` namespaces (PR1 ADR-0008; ZIP-D12) | API and workers on Cloud Run; k3s only for the sandbox and runners (Decision 4) | **SPEC wins.** Deploy rollback (P9) uses Cloud Run revisions (traffic back to the previous revision), not Helm. Helm deploys only the sandbox namespace and the runners. ADR-0008 is superseded |
| RC-06 | Postgres runs in the cluster with a daily `pg_dump` to GCS (ZIP-D12; PR1 INFRA §4) | Cloud SQL with pgvector, automated backups and a tested restore (P3) | **SPEC wins.** ADR-0009's "app role has INSERT/SELECT only" on the audit table still applies on Cloud SQL |
| RC-07 | Redis Streams; Postgres is the source of truth; a reconciler re-enqueues stuck rows (PR1 ADR-0006) | Redis Streams with a dead-letter stream; Redis also serves caching and rate limits (Decision 5) | **Both agree; adopt ADR-0006's safety rule.** Writes go through a Postgres outbox, and a reconciler recovers anything Redis loses. This matters because a basic managed Redis instance may not persist data. Where Redis runs is **ASK** (Q3) |
| RC-08 | Telemetry: OpenTelemetry → Grafana, Loki and Tempo in the cluster (PR1 V2_DESIGN §5; ZIP ARCHITECTURE §10) | O1–O5 need traces, metrics, dashboards and alerts, but no backend is named; the platform runs on Cloud Run (Decision 4) | **ASK** (Q2). My recommendation: one self-hosted Grafana, Prometheus, Loki and Tempo stack on the k3s VM. It is needed there anyway for T8, C2 and D2. Cloud Run sends OTLP to it over the VPC. The VM must be larger; that cost is weighed in Q3 |
| RC-09 | SQLite or Postgres for local dev and tests (DEVELOPMENT.md; CODE) | pgvector, Postgres full-text and in-SQL org isolation (K1); a Postgres checkpointer (A10) | **Recommend Postgres-only from milestone M1.** None of these work on SQLite. Tests then run against a Postgres container (CI already runs Postgres tests). **ASK** to confirm (Q4) |
| RC-10 | Earlier PR #2 encrypted org SMTP and Slack secrets inside the database (STATUS A) | Credentials live in a secret manager (T2, P6) | **SPEC wins.** Store a secret reference in Postgres and the value in Secret Manager. Locally, a file-based backend under the gitignored `.secrets/` stands in. PR #2's encryption code may be reused for that local backend only |

### 2.3 Integrations

| # | Earlier design says | SPEC says | Recommendation |
|---|---|---|---|
| RC-11 | HR and IAM stay labelled mocks; real IAM is a non-goal (PR1 ADR-0007; ZIP-D10; ZIP PRD §5) | A real identity provider, Okta (T4, Decision 3). Mocks only for tests and the offline demo (T13) | **SPEC wins for IAM.** Password reset, unlock and group grant or revoke go to Okta. Every `resource_catalog` entry maps to an Okta group |
| RC-12 | Software and HR intents keep calling mocked endpoints (PR1 ADR-0007 follow-up) | A2 covers "software, HR requests" in v2.0, T13 bans mocks in production, and no HR system is listed | **Conflict inside SPEC.** Recommendation: software and hardware requests become ServiceNow requests (T3) fulfilled by people. HR requests (leave and similar) also become a ServiceNow request assigned to an HR group, with policy answers from the knowledge base (A4). Nothing is auto-approved. **ASK** (Q1) |
| RC-13 | Every high-risk Ops action opens a ServiceNow change record (PR1 V2_DESIGN §6; ZIP GOVERNANCE #9) | S7 moved to v2.1 (Decision 1), but T3 (v2.0) still lists "change requests" | **Follow Decision 1.** v2.0 builds the `servicenow.change_request.*` tools (T3), but the policy engine doesn't require a change record until S7 lands in v2.1 |
| RC-14 | The executor has a general dry-run mode (PR1 ARCHITECTURE §4) | S8 (generic dry run) moved to v2.1, but T6 (v2.0) says "check mode (dry run) first", and S4/U4 (v2.0) show a "dry-run diff" | **Conflict inside SPEC.** Recommendation: v2.0 keeps Ansible check mode because it is part of T6's own text. The approval card shows a preview when a tool produced one and says "no preview" otherwise. `kubectl diff` and the generic S8 contract wait for v2.1 |
| RC-15 | Alertmanager → incident (PR1 V2_DESIGN §3) | C9 (grouping of repeated alerts) moved to v2.1; C8 (v2.0) still de-duplicates by external ID | **Follow Decision 1.** The v2.0 key is the Alertmanager group key plus the alert fingerprint (C8), so a re-sent alert never opens a second incident. Grouping different alerts for one service waits for C9. This is enough for D2, because each chaos button fires one alert rule |
| RC-16 | CMDB-aware retrieval in the Ops flow (PR1 V2_DESIGN §3 step 4) | K6 moved to v2.1, but A3 (v2.0) "diagnoses alerts from … CMDB" | **Follow Decision 1.** In v2.0 the incident agent looks the CI up with a T3 tool and puts it into context. Runbooks are found by their `systems` metadata (K3), not by K6 ranking |

### 2.4 Knowledge and LLM

| # | Earlier design says | SPEC says | Recommendation |
|---|---|---|---|
| RC-17 | Keyword search stays BM25 unless an eval shows Postgres full-text is not worse (PR1 ADR-0003) | Hybrid = pgvector + Postgres full-text + rerank (K1) | **SPEC wins, with ADR-0003's eval as the acceptance check** (Principle 6). Milestone M11 runs the current FAISS+BM25 retriever and the new one on the same suite (L7). If full-text is worse, I report the numbers and ask before shipping; I won't keep BM25 silently |
| RC-18 | `CLAUDE.md`: "use FAISS + BM25 hybrid retrieval pattern from rag/retriever.py for any new knowledge lookup" | pgvector replaces FAISS (K1) | **SPEC wins.** The CLAUDE.md rule becomes "use the `Retriever` interface in `knowledge/`". FAISS stays only as the baseline in the eval harness and is then deleted |
| RC-19 | Groq default and Claude fallback; a daily token cap per org (PR1 ADR-0004; ZIP-D7) | Providers and budgets are TO FILL configuration values (Decision 6). Monthly per-org budget with soft and hard limits (L3) | **SPEC wins.** No provider or model id appears in code or docs as a default. Routes come from config. The monthly budget is the control; a daily cap exists only as a demo limit (D3). **Dec 18, 2026 (Decision 6):** Subhash chose Groq `openai/gpt-oss-20b` for triage, as a configuration value. It is set in config; code still has no default model or provider, and the gateway refuses to start with every model unset |
| RC-20 | LiteLLM as a library first, a proxy later (PR1 ADR-0004) | "LiteLLM or similar" (L1) | **Keep ADR-0004:** LiteLLM as a library inside `llm/`, no proxy service. DSPy already calls models through LiteLLM, so triage uses the same routes. Adding the package needs your approval (Q9) |
| RC-21 | Claim verifier blocks any answer without a source (PR1 V2_DESIGN §4–§6) | Explainability with sources (S15); the knowledge agent cites (A4) | **Keep a lightweight version inside A4.** Every sentence in an answer must cite a retrieved chunk ID. If the answer has no citation, it is not sent, and the question goes into the gap list (K8) |

### 2.5 Roles, safety and audit

| # | Earlier design says | SPEC says | Recommendation |
|---|---|---|---|
| RC-22 | Five roles: member, viewer, operator, approver, admin; **admin implies approver**; one role per user (PR1 USER_WORKFLOWS §1; ZIP-D8) | R1–R7. A person can hold several roles but never approves their own request | **SPEC wins.** Roles become a set per user. Mapping: member → R1, operator → R2, approver → R3, admin → R4. Viewer is dropped; demo visitors get R1 and R3 accounts (D1). **Admin does not imply approver.** The migration gives every current admin R1, R3 and R4, which keeps today's behaviour (admins approve access) |
| RC-23 | Approval is a role check plus a LangGraph interrupt (PR1 V2_DESIGN §3 step 7) | S4: approval card, expiry, separation of duties | **SPEC, plus AUDIT §13.3 point 2.** The executor runs only a plan whose hash matches the approved hash. That is the Phase 0 "run exactly what was shown" guarantee, carried into v2 |
| RC-24 | Hash-chained audit in Phase 1.5, after the first real actions (PR1 V2_DESIGN §9) | S10 in v2.0 | **SPEC wins, and it goes early.** The audit chain lands in M3, before any real connector (AUDIT §13.3 point 4) |
| RC-25 | One global audit chain serialised with an advisory lock (PR1 ADR-0009) | Demo orgs are deleted after a set time (D3); erasure requests (S14, v2.1) | **Change ADR-0009: one chain per org, plus a platform chain.** Deleting a demo org first appends its final head hash to the platform chain, then removes the org's chain. Audit rows hold user IDs, never names or emails, so S14 erasure won't break any chain. See DATA_MODEL §4 |
| RC-26 | Approver for an access request: "resource owner or manager" (SPEC R3) | Manager data comes from A14, which is v2.1 | **Conflict inside SPEC.** For v2.0, each catalogue resource names an approver (a user or the R3 group) (S2). Manager approval arrives with A14. **ASK** whether that is acceptable (Q7) |
| RC-27 | Requester confirms own destructive action (v1); Phase 0 made sensitive access default-deny with admin approval (CODE) | R1 confirms own **low-risk** actions; risky ones need R3 (S1, S4) | **SPEC wins, and it is consistent with Phase 0.** The policy matrix in ARCHITECTURE §7 encodes it |

### 2.6 Process and documents

| # | Earlier design says | SPEC says | Recommendation |
|---|---|---|---|
| RC-28 | Phases 0–4 with gates; Phase 1.5 defers pgvector, gateway, audit and prompts (PR1 V2_DESIGN §9; PR1 V2_ROADMAP) | 94 v2.0 features (Decision 1) | **Replace both with ROADMAP.md milestones.** The PR1 task IDs (G1…, P1-xx) are retired; milestones cite SPEC feature IDs |
| RC-29 | `PROGRESS.md` as the living status file; half-day tasks; one task = one PR (ZIP DEV_WORKFLOW §2) | Not covered. Your new rule: one roadmap milestone per session | **One milestone = one branch** (`v2/M07-run-engine`), with one or more sessions and one commit per finished task inside it. Status lives in the ROADMAP.md table, so there is no separate PROGRESS.md |
| RC-30 | `CLAUDE.md`: "sub-2s response time target for all resolved tickets" | Every number comes from an eval or load test (Principle 6); SLOs set after load tests (O6) | **SPEC wins.** Drop the 2 s rule. Targets are set from the L11 load test |
| RC-31 | `CLAUDE.md` lint command `ruff check . && mypy .` (`mypy .` doesn't run, STATUS D) | mypy per package (P8) | **SPEC wins.** New packages are strict from day one. Old packages keep a baseline of known errors that may only shrink (ROADMAP M1) |
| RC-32 | `CLAUDE.md` is expected in the repo (PR1 V2_DESIGN §8) | Not covered | `CLAUDE.md` is gitignored today (STATUS B). **ASK** whether v2 tracks it (Q10) |
| RC-33 | v2 work on a `mainV2` branch (STATUS open question 3) | Decision 2 deploys `fix/phase0-hardening` now | **ASK** (Q5): merge `fix/phase0-hardening` into `main`, deploy, then branch each milestone from `main`? |
| RC-34 | 6–10 weeks for 94 features (SPEC Release cut) | — | **Flag:** the roadmap needs 121 working days, about 24 weeks (ROADMAP §4). **ASK** (Q8) |

### 2.7 Earlier material carried forward unchanged

These don't conflict with SPEC and are reused:

- PR1 ADR-0005: keep LangSmith (O9) and add OpenTelemetry (O1), joined by trace ID.
- PR1 ADR-0006: stream naming, retries and DLQ.
- PR1 ADR-0009: hash rule, a trigger that blocks UPDATE and DELETE, and a `verify` command. Changed only by RC-25.
- PR1 THREAT_MODEL: the OWASP LLM Top 10 mapping, reused for S12 and S16.
- ZIP DEV_WORKFLOW §3: definition of done, now in CLAUDE.md.
- ZIP DEV_WORKFLOW §11: incident format, now O8.
- ZIP DEV_WORKFLOW §12: Claude Code must not run `terraform apply`, read `.env`, or deploy to production.
- PR1 ADR-0002: keep React, Vite and TypeScript; no Next.js.

## 3. Superseded earlier decisions

ADR-0001 (packs) → RC-02. ADR-0003 (BM25 conditional) → RC-17. ADR-0007 (IAM and HR mocked) → RC-11, RC-12. ADR-0008 (k3s for everything) → RC-05. ADR-0009 (one global chain) → RC-25. ADR-0010 (Neo4j) → RC-01. ZIP-D2, ZIP-D7, ZIP-D8, ZIP-D10, ZIP-D12, ZIP-D13 → RC-03, RC-19, RC-22, RC-11, RC-05/RC-06, RC-01.

## 4. Questions only you can answer (all answered on Dec 15, 2026; see §5)

Each question names the conflict it settles. Until you answer, the documents use the recommended default, and the milestone that depends on it lists the question in its entry check.

| Q | Question | My recommendation | Blocks |
|---|---|---|---|
| Q1 | HR requests have no real system in v2.0, and T13 bans mocks in production. Is "ServiceNow request assigned to an HR group, policy answers from the KB, no auto-approval" acceptable? (RC-12) | Yes | M14 |
| Q2 | Where do platform traces, metrics and logs go? (RC-08) | Self-hosted Grafana stack on the k3s VM | M6, M23 |
| Q3 | Redis: managed Memorystore, or Redis on the k3s VM? Memorystore costs more each month; Redis on the VM is another thing to run. Either way, Postgres stays the source of truth (RC-07) | Memorystore if the cloud cap (Decision 6, TO FILL) allows it; otherwise Redis on the VM | M23 |
| Q4 | Drop SQLite and require Postgres everywhere, including tests? (RC-09) | Yes | M1 |
| Q5 | Branching: merge `fix/phase0-hardening` into `main` before the Decision 2 deploy, then branch `v2/Mnn-*` from `main`? (RC-33) | Yes | M1 |
| Q6 | **Resolved 2026-12-15: v1 deleted, all secrets rotated.** Original question: Decision 2 deployed Phase 0 at once, while v1 kept a SQLite file inside its container, which splits users between instances when there is more than one. Will you attach a real Postgres (Cloud SQL) and rotate secrets before deploying, or deploy with max-instances 1 as a stopgap? | Cloud SQL now, because P3 needs it anyway | M0 |
| Q7 | Approver for access: is "approver named per catalogue resource, falling back to the org's approver group" enough for v2.0, with manager approval waiting for A14 (v2.1)? (RC-26) | Yes | M10 |
| Q8 | The roadmap comes to 121 working days (about 24 weeks), against your 6–10 week estimate. Accept it, or move more to v2.1? Options A–C are in ROADMAP §5 (RC-34) | Option A (trim, saves about 8 days) | All |
| Q9 | Approve these new dependencies when their milestone starts: `litellm`, `redis`, `pgvector` (Python), `langgraph-checkpoint-postgres` + `psycopg`, `opentelemetry-*`, `google-cloud-secret-manager`, `ansible-runner`, `kubernetes`; frontend `react-router`, `vitest` + Testing Library, `@playwright/test`. pydantic is pinned to 2.10.4 and `mcp` to <1.13, so some may need a pydantic and FastAPI upgrade first (checked in M5) | Approve per milestone, not all at once | M4, M5, M6, M8, M9, M11, M17, M20 |
| Q10 | Should `CLAUDE.md` be tracked in git? It's gitignored now (RC-32) | Track it, since it holds the project rules | — |
| Q11 | Approve the request and incident taxonomy in ARCHITECTURE §6 (Decision 8) | — | M13 |
| Q12 | The demo shares one Okta org, one ServiceNow instance and one sandbox cluster among all visitor orgs (D1). Accept a leased pool (for example 20 synthetic Okta users and 3 sandbox namespaces), with visitors queued when it's full? (ARCHITECTURE §12) | Yes | M25 |
| Q13 | In the definition of done, I read "audit entry" as: every new code path that acts or changes state writes an S10 audit event, with a test proving it. Is that what you meant? | — | CLAUDE.md |

## 5. Answers and their effect (Dec 15, 2026)

| Q | Answer | Effect on the design |
|---|---|---|
| Q1 | Yes: a ServiceNow request routed to an HR group, never auto-approved | RC-12 settled. Under option D, HR requests stay in the v1 pipeline and hand off; the ServiceNow request path comes with T3's request tools in v2.1 |
| Q2 | Grafana Cloud free tier instead of self-hosting; OpenTelemetry stays vendor-neutral | RC-08 settled. ARCHITECTURE §15. Free-tier limits checked on grafana.com/pricing (Dec 15, 2026): 10k active metric series, 50 GB each of logs and traces a month, 14-day retention, 3 active users, no card. Sandbox Prometheus and Alertmanager stay on k3s for T8 and C2 |
| Q3 | Redis on the k3s VM; document it as a single point of failure | RC-07 settled. ARCHITECTURE §9.1 |
| Q4 | Drop SQLite; Postgres in Docker for tests and CI | RC-09 settled. ROADMAP B1 |
| Q5 | **Changed Dec 15, 2026:** `main` is frozen v1 and is never touched (no commits, merges or pushes). The v2 base branch is `mainV2`. Milestone branches are cut from `mainV2` and merge back into `mainV2` via PR, one branch and one PR per milestone. `fix/phase0-hardening` therefore merges into `mainV2`, not `main` | RC-33 settled. ROADMAP §1 and M0, CLAUDE.md |
| Q6 | ~~Rotate every secret, put placeholders in `.env.example`, deploy Phase 0 with `--max-instances=1`~~ **Superseded by §6:** no Phase 0 deploy. **Resolved 2026-12-15: v1 deleted, all secrets rotated** | ROADMAP M0 became "take v1 offline and rotate secrets" |
| Q7 | Yes: a named approver per resource, falling back to the approver group | RC-26 settled. ROADMAP B5 |
| Q8 | Not 121 days. Option D, capped at 40 working days | RC-34 settled. ROADMAP §0 (B1–B11). FEATURES.md Decision 10 retags 33 features to v2.1. **Pulled back from v2.1: none**; the check is in FEATURES.md "Release changes under option D" |
| Q9 | Approve per milestone; each milestone PR lists new packages with reasons | ROADMAP §1, CLAUDE.md |
| Q10 | Track `CLAUDE.md` in git | Removed from `.gitignore` (not yet committed). A pattern scan found no keys, passwords, tokens, connection strings or email addresses |
| Q11 | Subhash reviews ARCHITECTURE §6.4 before M13 | Under option D only the `access.grant` / `access.revoke` routing and the two incident categories (`availability.pod_crashloop`, `deploy.bad_rollout`) are used. The full taxonomy is reviewed before v2.1's A1 work |
| Q12 | Yes, visitors queued with a visible wait time | ROADMAP B11 (seats in one shared demo org, since D1 moved to v2.1) |
| Q13 | Yes, and it also covers policy decisions, approvals and denials, and reads of sensitive data | CLAUDE.md definition of done; DATA_MODEL §4.1 lists the sensitive-read actions |

**Spec conflicts:** applied as recommended in §2 (RC-13, RC-14, RC-15, RC-16 and the rest). No v2.1 feature had to come back into v2.0.

## 6. Decision change: no deployment until v2.0 passes acceptance (Dec 15, 2026)

Recorded as FEATURES.md Decision 11, which replaces Decision 2.

| # | Change | Where it lands |
|---|---|---|
| 1 | M0 becomes "take v1 offline and rotate secrets" (Subhash runs it). No Phase 0 deploy. The hotfix-branch plan and the "live app frozen" risk are removed | ROADMAP M0, §0.4 |
| 2 | Development is local: Postgres and Redis in docker-compose; the sandbox on **k3d** on the Mac. k3d rather than kind, because it runs the same k3s as the planned VM. Okta, the ServiceNow PDI and Grafana Cloud stay real | ROADMAP §0.0 |
| 2a | **ServiceNow PDI:** it hibernates when idle and is reclaimed after 10 days of inactivity; waking it resets the countdown; reclaimed instances are reported unrecoverable; community posts mention a policy update from July 11, 2026. ServiceNow's pages didn't load, so this is **unverified**. Mitigation: manual sign-in at least every 7 days and on days that use it; health reports `hibernating`; `scripts/servicenow_seed.py` rebuilds a new PDI in under an hour; CI uses recorded fixtures | ROADMAP §0.0 |
| 3 | B10 = infrastructure as code written and validated: `terraform validate` and `plan` (Subhash runs plan), Helm and Ansible linted, CI on PRs, deploy jobs present but disabled. Nothing applied | ROADMAP B10 |
| 4 | B11 demo built and run locally end to end | ROADMAP B11 |
| 5 | New **B12 release gate (3 days)**: acceptance checklist covering both flows, 16 failure paths, audit verification, the eval gate, telemetry, and a clean-clone setup from README. v2.0 is done only when every item passes on one commit | ROADMAP B12, §0.3 |
| 5a | **Effect on the cap:** B12 adds 3 days. They come from work the no-deploy decision removes: B7 −1 (no VM or Ansible run), B10 −1 (nothing applied, no cloud drills), B11 −1 (no public-traffic hardening). **Total stays 40.** If B12 overruns, no item is dropped; the cap is exceeded and Subhash decides | ROADMAP §0.4 |
| 6 | `fix/phase0-hardening` is still merged as the baseline, into `mainV2` since the Q5 change (§5); Subhash runs the merge | ROADMAP M0, §1 |

**What moves to the first deployment** (after B12, planned later, outside the 40 days): `terraform apply`, the Cloud SQL restore drill, the live deploy-rollback drill, public-traffic hardening, and Cloud Run worker-pool versus service choice. The checklist will be `docs/v2/FIRST_DEPLOY.md`, written in B10. These are the deploy-time parts of P3, P4, P5, P6, P9, P10 and D3. In v2.0 they are written and validated but not exercised in the cloud.

