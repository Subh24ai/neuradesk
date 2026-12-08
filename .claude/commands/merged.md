---
description: PR was merged; sync main, clean up, start the next task
argument-hint: "[optional notes for the next task]"
---
The PR for the current task is merged. Notes for the next task (may be empty): $ARGUMENTS

1. If `gh` is available and the PR is still open with green checks, merge it with a merge commit
   and delete the branch. If checks are not green, STOP and report.
2. `git checkout main && git pull && git fetch --prune`; delete the local task branch.
3. Verify the task's commit is in `git log origin/main`. If not, STOP and tell me.
4. Note the merge commit hash; record it in PROGRESS.md as part of the NEXT task's commit
   (don't make a commit just for this).
5. Then run the /next workflow (with the notes above).
