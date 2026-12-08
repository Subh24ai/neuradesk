---
description: Start the next roadmap task (sync, branch, plan, checkpoint)
argument-hint: "[optional task ID or notes]"
---
Start the next task. Owner notes (may be empty): $ARGUMENTS

1. Sync: `git checkout main && git pull && git fetch --prune`.
   - If the working tree is dirty, or the previous task's branch is not merged into origin/main, STOP
     and tell me exactly what to do (usually: merge the open PR). Never stack branches.
2. Pick the task: the ID in the notes above if given, else the first item of PROGRESS.md
   "Next 3 tasks". Read its entry in docs/V2_ROADMAP.md (goal, files, tests, done-when, depends-on).
   If a dependency isn't done, STOP and say which.
3. Branch: `feat/<task-id-lowercase>-<short-slug>` from main.
4. Investigate the code needed, then present a PLAN: findings, approach, files, tests to write first,
   risks, how done-when will be proven, and any decisions I must make (with your recommendation).
5. STOP at the plan and wait for /go, unless the task is docs-only or under ~1 hour with no
   migration/security/infra/dependency changes. Then proceed straight through to /wrap's checks
   and stop before committing.
