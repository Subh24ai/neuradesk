# NeuraDesk v2 — Evaluations

> 2026-12-08, Phase 0-A. Dataset sizes below are read from code. **Results are never written here**:
> they live in PROGRESS.md → Metrics snapshot (current) and BENCHMARKS.md → Historical (retired models).
> **(planned)** = not built.

## 1. Suites

| Suite | Dataset (source) | Metric(s) | Threshold / exit rule | Needs | Runs when | Status |
|---|---|---|---|---|---|---|
| Unit + integration | `tests/test_*.py` (19 files) | pass/fail | all pass | nothing (hermetic, `tests/conftest.py:15`, `:27`) | every push (CI) | Exists |
| Triage accuracy | 105 labelled tickets, 9 categories (`dspy_modules/training_data.py`); stratified hold-out of 3 per category = 27 val (`dspy_modules/triage.py:212-233`) | accuracy on val | no regression vs last recorded value (planned gate) | Groq key | prompt/model/registry change; manual | Exists via `python -m dspy_modules.triage` (**recompiles**); eval-only mode planned (G5) |
| RAG faithfulness / relevancy | 10 question/ground-truth pairs over the sample corpus (`tests/eval_rag.py:66-138`) | RAGAS faithfulness, answer relevancy | faithfulness ≥ 0.8, else exit 1 (`tests/eval_rag.py:30`, `:257`); relevancy **reported only, not gated** | Groq key | retriever/prompt change; CI when secret present (gate currently not effective, V2_ROADMAP F6) | Exists |
| KB answer-or-escalate | 20 answerable + 15 unanswerable questions over uploaded sample policies (`tests/eval_kb_coverage.py:39`, `:61`) | answered, wrong answers | exit 1 if any unanswerable is answered, or < 80% answerable answered (`tests/eval_kb_coverage.py:103`) | live LLM | knowledge prompt / threshold change | Exists |
| Load / latency | 100 sample tickets (`tests/load_test.py`) | P50/P95 all tickets and resolved-only | resolved P50 < 2 s target (CLAUDE.md), tracked not gated | running stack, throwaway SQLite | before releases | Broken: auth flow outdated (G4) |
| Injection set | adversarial tickets + poisoned KB chunks + alert annotations | % blocked/escalated, actions executed | 0 actions executed from injected text | none (offline LLM double) + live variant | every push (offline), nightly (live) | Planned P1 |
| Ops golden set | 5 chaos scenarios: kill pod, fill disk, bad config, memory leak, expired cert | resolved end-to-end, correct root cause, steps needing approval got approval, time to resolve, tokens, cost | 5/5 resolved locally (Phase 1 gate); 0 unapproved high-risk steps | sandbox stack | nightly; on ops prompt/policy change | Planned P1 |
| Policy unit tests | table of plan steps → expected tier | exact match | 100% | none | every push | Planned P1 |
| Audit chain verify | seeded chain | verify passes; tamper detected | must pass | Postgres | every push (CI Postgres service) | Planned P1 |
| E2E (Playwright) | employee ticket, confirm flow, admin resolve, approval card, chaos run | pass/fail | all pass | full stack | PR to `main`, nightly | Planned P1 |
| Vendor extraction | 10 real vendor document sets (Phase 3 gate), hand-labelled fields | field precision/recall, citation correctness | set at Phase 3 from first baseline | live LLM | vendor prompt change | Planned P3 |
| Claim verifier | findings with and without valid citations | unsupported findings shown | 0 | live LLM | vendor change | Planned P3 |
| Reviewer override rate | `reviews` table | overrides / total | tracked, no gate | prod data | weekly | Planned P3 |

Historical, not reproducible from the repo: the 126/128 API and 21/22 browser end-to-end checks and the
"12/12 live checks" recorded in NEURADESK_NOTES/README. They are replaced by the Playwright suite.

## 2. Where results go

```mermaid
flowchart LR
  R[eval runner<br/>evals/ planned] --> DB[(eval_runs table<br/>planned)]
  R --> P[PROGRESS.md metrics snapshot<br/>value, command, date, model, commit]
  DB --> G[Grafana / cost and quality screen S14]
  R --> CI{CI gate}
  CI -->|below threshold| X[block merge]
```

Until `evals/` and `eval_runs` exist, results are recorded by hand into PROGRESS.md **from command output only**.

## 3. Rules

- Gated metrics: triage (no regression), RAG faithfulness ≥ 0.8, KB coverage exit rule, injection (0 actions), ops golden (Phase 1 gate), policy tests, audit verify.
- **Answer relevancy is not gated** and must not be described as gated (owner decision 2026-12-08). Add a gate only after relevancy improves.
- Every result records model id, prompt version, git commit and date.
- Retired-model numbers move to BENCHMARKS.md "Historical (retired models)".
- Reviewer overrides are added to eval sets only after a human checks them (THREAT_MODEL LLM04).
- Live-LLM suites spend the owner's quota: run them on request or via the CI secret, never ad hoc.
