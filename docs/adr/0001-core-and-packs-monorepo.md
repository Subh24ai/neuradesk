# 0001. Shared core + domain packs in one monorepo
- Status: Accepted
- Date: 2026-12-08
- Deciders: owner

## Context
V2_DESIGN.md §1–2 asks for one governed agent platform (the shared core) reused by an Ops pack and a
Vendor-risk pack. Today the IT/HR domain is hardcoded across the agent layer: the category Literal in
`agents/state.py:33`, `VALID_CATEGORIES` in `dspy_modules/triage.py:33`, the intent tables in
`agents/action_node.py:23-80`, the priority map in `agents/intake_node.py:31`, assignee groups in
`agents/escalation_node.py:13`. There are also layering inversions (`rag/retriever.py:18` → `agents`,
`agents/escalation_node.py:6` → `api`).

## Decision
- One repository with `core/` (pack-agnostic services) and `packs/<name>/` (domain logic only), plus `api/`, `worker/` and `mcp_servers/`.
- Packs implement the Protocols in ARCHITECTURE.md §4 (`PackRegistry`, `PackGraphFactory`, `ToolProvider`, `PolicyRules`, `PromptSet`) and get `CoreServices` by injection.
- Import rules (ARCHITECTURE.md §5) are enforced by an AST test. Packs never import each other; core never imports packs or `api`.
- Folders move one at a time, keeping re-export shims at old paths until all imports move (V2_DESIGN.md §8).

## Consequences
- Adding a pack becomes registry + graph + prompts + tools, with no core edits.
- Refactor cost first: Phase 0 G8–G12 must land before `agents/` moves to `packs/ops/`.
- One CI pipeline; a core change runs every pack's tests.

## Alternatives considered
- **Separate repos per pack + a published core package.** Rejected: version skew and release overhead for a one-owner project.
- **Plugin entry points (setuptools).** Deferred: useful only once packs ship outside this repo.

## Follow-up tasks
G9–G12, P1-01 (core types + Protocols), P1-02 (ops registry), P1-03 (move agents with shims).
