# NeuraDesk — Architecture

## Agent Communication Flow

```mermaid
flowchart TD
    U([Employee<br/>text or screenshot]) --> API[FastAPI<br/>saves a pending ticket]
    API -->|claimed once by the WebSocket<br/>or the background worker| IN

    subgraph LangGraph["LangGraph Workflow: TicketState"]
        IN[intake_node<br/>vision · DSPy classifier · injection guard<br/>category · intent · priority · confidence · entities]
        KN[knowledge_node<br/>BM25 + FAISS + cross-encoder, then LLM<br/>retrieved_chunks · kb_grounded · resolution_template]
        AC[action_node<br/>safety gates, then enterprise API call]
        ES[escalation_node<br/>escalation_reason · assignee_group]

        IN -->|always| KN
        KN -->|always| AC
        AC -->|status=escalated<br/>a safety gate stopped it, or the API failed| ES
    end

    AC -->|status=resolved| DONE([Ticket resolved<br/>resolution + trace_url])
    AC -->|status=awaiting_confirmation| WAIT([Graph ends<br/>employee confirms or cancels])
    WAIT -->|confirm-action<br/>graph reruns with the saved triage| IN
    WAIT -->|cancel| CAN([Cancelled])
    ES --> HQ([Human queue<br/>email · Slack · admin dashboard])
    HQ -->|admin resolves| DONE

    LangSmith[(LangSmith<br/>every node traced)]
    IN & KN & AC & ES -.-> LangSmith
```

---

## Guardrail Specification

Every destructive operation is gated by an explicit confirmation flag in `TicketState`.
The action node checks this before dispatching — it never auto-executes.

| Guard | Trigger | Behaviour |
|---|---|---|
| **Destructive action gate** | `intent` ∈ `{access_revoke, account_lock, account_delete}` | Requires `action_confirmed=True` in state; otherwise stops at `status="awaiting_confirmation"` until the employee confirms or cancels |
| **Account removal** | Confirmed `account_lock` / `account_delete` | Deactivates the NeuraDesk sign-in and revokes its sessions; refused for an organisation's only admin |
| **Leave dates** | No dates, past or reversed dates, or more than `MAX_AUTO_LEAVE_DAYS` | Escalates instead of recording leave (a question without dates is answered from policy) |
| **Cross-user and privileged requests** | Names another person, or asks for admin/production access | Escalates; the action target is always the signed-in submitter |
| **Confidence threshold** | `confidence < 0.6` after intake | `action_node` escalates before any enterprise API call |
| **Unknown category** | `category == "unknown"` | Answered from the organisation's knowledge base when it covers the question; otherwise escalated. No API call either way |
| **API error escalation** | Any `httpx` exception in action node | Sets `status="escalated"`, `error=str(exc)`, routes to escalation node |
| **LangSmith silent-execution ban** | Project-wide (CLAUDE.md) | Every node decorated with `@traceable` — untraceable execution is a failing test |

---

## Context Engineering Decisions

### 1. Single TypedDict state threaded through every node

`TicketState` is a flat `TypedDict` defined once in `agents/state.py` and passed by value through every LangGraph node.

**Why:** LangGraph merges node outputs into the running state automatically. A flat TypedDict with `Optional` fields means each node only sets the fields it owns — no node needs to know what another node wrote, and the type checker catches missing fields at import time rather than at runtime.

**Alternative considered:** nested dicts per agent (intake_output, knowledge_output, …). Rejected because cross-node references (action_node reading `retrieved_chunks` from knowledge_node) require passing the entire parent dict, losing static typing.

---

### 2. Hybrid FAISS + BM25 retrieval with cross-encoder reranking

The retriever (`rag/retriever.py`) runs FAISS and BM25 in parallel, merges results by rank, then re-scores the top-k with a cross-encoder.

**Why:** Dense retrieval (FAISS + sentence-transformers) excels at semantic similarity but misses exact keyword matches. Sparse retrieval (BM25) nails exact matches but is blind to paraphrase. Cross-encoder reranking corrects both: it sees the full query-chunk pair and produces calibrated relevance scores. RAGAS faithfulness reached **1.000** with this pipeline on the 10-document corpus.

**Trade-off:** The cross-encoder adds ~150ms latency per retrieval call. Acceptable given the 2s end-to-end target for resolved tickets.

---

### 3. DSPy offline prompt compilation

The triage classifier (`dspy_modules/triage.py`) is compiled once with `BootstrapFewShot` and the result serialised to `triage_compiled.json`. The API loads the compiled program at startup; DSPy's optimiser never runs in the hot path.

**Why:** Online prompt optimisation adds 3–10s of LLM calls per request. Offline compilation gives the performance of a fine-tuned few-shot prompt with no per-request cost. Accuracy jumped from **66.7% → 93.3%** on the held-out validation set.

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

The API exposes `GET /ws/{ticket_id}` which streams per-node events as each LangGraph node completes. The frontend renders a live timeline without polling.

**Why:** `POST /tickets` only saves the ticket and returns immediately; the result arrives seconds later. WebSocket streaming makes every node transition visible in real time, giving users confidence the system is working rather than showing a blank spinner.

**Implementation detail:** `_process_ticket` in `api/main.py` runs `graph.astream(..., stream_mode="updates")`. The WebSocket handler claims the pending ticket and streams each node as it finishes. If no client connects, a background worker claims the ticket instead, so it is always processed, and an atomic claim ensures only one of them runs it.
