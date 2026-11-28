---
name: review-task
description: Independently review an AIDF increment candidate or Standalone snapshot and record the verdict.
---

# Review task

Read the review brief and use its worktree, diff command and exact target. Report changes to the target or checkout to the orchestrator.

## Increment

Review the integrated candidate for requirements, cross-task contracts, error paths, regressions and required checks. Begin a delta with the last reviewed commit and every open blocker. Expand the range when a wider contract changed and tell the orchestrator why.

The orchestrator registers the independent session for the round. Use the registered brief and copy its `review_metadata` into the artifact front matter. Set `verdict` to `APPROVED` or `BLOCKED` and provide `findings` and `resolutions`. Use the Increment example in `.ai-framework/templates/review-result.md`.

Assign every finding to a task. Include its location, reproducible scenario, concrete consequence and required outcome. Give each new finding an ID of the form `<review_id>-Fnn` and preserve IDs for open blockers. A critical or major finding requires `BLOCKED`. Minor findings can accompany `APPROVED`. For each previous blocker omitted from the list or downgraded to minor, explain how the fix resolves it or why it no longer blocks.

Run only planned reviewer-owned validation, on the assigned candidate. Report the exact review ID, artifact, target commit and tree, and blocker IDs to the orchestrator.

## Standalone

Review the submitted snapshot and task specification against the acceptance criteria and required context. For a delta, address earlier blocking or disputed findings. Copy the round's metadata and set `verdict` to `PASS` or `FAIL`. Provide `blocking_finding_ids` with each blocking ID for `FAIL`.

Write only to `review_ref`. If the artifact cannot be written, return the complete Markdown document with its front matter for the orchestrator to save verbatim.
