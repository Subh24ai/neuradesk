---
description: Record an owner decision everywhere it applies
argument-hint: "<the decision>"
---
Owner decision: $ARGUMENTS

Record it in PROGRESS.md > Decisions (date, decision, reason if given). Update every doc it changes
(V2_DESIGN.md, V2_ROADMAP.md, an ADR — new ADR if it reverses or adds an architectural choice,
CLAUDE.md if it changes a rule). Close any blocker it resolves. Show me the diff --stat.
Include these edits in the current task's commit; don't commit separately unless no task is open.
