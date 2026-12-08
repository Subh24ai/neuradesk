---
description: Final checks, update tracking, commit, push, open PR
argument-hint: "[optional commit message override]"
---
Ship the current task. Optional commit message: $ARGUMENTS

1. Checks: `pytest tests/ -q`, `ruff check .`, and mypy where configured. Frontend: `npx tsc --noEmit`
   if frontend changed. All must pass; if not, fix or STOP and report.
2. Secret check on the diff: no keys, tokens, passwords, real emails, private URLs, or .env contents.
3. Tracking:
   - docs/V2_ROADMAP.md: tick the task.
   - PROGRESS.md: Status, task log row (date, ID, what changed, pytest count, commit = "this commit"),
     Metrics (only values you measured, with command and date), Decisions, Blockers (close/open),
     Next 3 tasks.
   - Update any doc the change made stale.
4. Commit with a conventional message (`type(scope): summary (TASK-ID)`), no co-author trailer.
   Push: `git push -u origin <branch>`.
5. PR: if `gh` is installed and authenticated, run `gh pr create --base main --fill-first` with a
   title + bullet description + test counts. Otherwise print the PR URL, title and description
   ready to paste.
6. STOP. Tell me: "Merge the PR, then type /merged."
