---
name: close-increment
description: Merge an approved increment into local main, delete its branch, close it in Salt, and remove its local AIDF artifacts.
---

# Close increment

Run only when the user explicitly invokes this skill. Close the named, accepted increment. Use the existing `main` checkout and verify it has no uncommitted changes. Resolve the exact local increment branch and, for Salt projects, the Salt record from the request and project protocol. If the branch is still checked out, ask the user to release it; do not switch branches or remove worktrees yourself.

1. Merge the increment branch into local `main` using ordinary Git. Verify its tip is included in `main`. If there is a conflict, stop and report it; do not force, reset or overwrite unrelated work.
2. Delete only the merged local increment branch with `git branch -d`. Never force-delete a branch or delete its remote counterpart.
3. For Salt projects, mark the exact increment Done using the current project schema and workspace rules. Otherwise skip this operation. Preserve unrelated records and fields. Read back the update; if Salt is unavailable, report it as pending without undoing the Git operations.
4. Remove only local, untracked files that AIDF created specifically for this increment, such as its notebook at `aidf-notes/<increment-id>.jsonl` under the Git directory of the implementation checkout. Include any known temporary files for this increment only; never scan and delete arbitrary ignored files. Do not remove shared directories, retained review or validation evidence, project files or artifacts for other increments. Leave files whose ownership is unclear alone.

Report the result of these four operations. No tests, review, publication of Git refs, deployment or other cleanup. Record the increment tip and resulting `main` SHA in the result. On a retry, use the prior result or an unambiguous Git record to confirm an already merged and deleted branch, then continue remaining steps without recreating it.
