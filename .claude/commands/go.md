---
description: Approve the plan (with optional answers) and implement
argument-hint: "[answers to your questions / changes to the plan]"
---
Plan approved. Owner answers or changes (apply them; if empty, use your recommendations): $ARGUMENTS

Implement the current task:
- Tests first, then code. Keep the change scoped to the task; log anything else you find in
  PROGRESS.md (Blockers or a new roadmap task) instead of fixing it here, unless it is a security
  leak in code you are touching. Then fix it and say so.
- If you need Postgres, STOP and ask me to run /pg (do not point tests at port 5432).
- If you hit a decision with real trade-offs that the plan didn't cover, STOP and ask.
- When done-when is met, run everything /wrap checks, then STOP and show the summary + `git diff --stat`.
  Do not commit until I say /wrap.
