---
name: review-task
description: Independently review an AIDF increment candidate or Standalone snapshot and record the verdict.
---

# Review task

Read the review brief and use its worktree, diff command and exact target. Report changes to the target or checkout to the orchestrator.

## New increments

Independently inspect the actual combined diff and final candidate SHA against the approved requirements, security constraints and validation evidence. Report concrete findings and needed proof in the project's chosen format. No registered attempt, artifact schema, session receipt or AIDF verdict is required. Do not write implementation changes. Verify repairs on the resulting candidate. Return the review directly to the coordinator.

## Legacy managed increment

Review the full integrated candidate once. Cover requirements, cross-task contracts, error
paths, regressions and required checks. Report all concrete findings you identify in that pass.

Copy the registered `review_metadata` into the artifact and use the Increment example in
`.ai-framework/templates/review-result.md`. Assign each finding to a task, with ID
`<review_id>-Fnn`, location, reproducible scenario, consequence and expected outcome.
Major and critical repair findings require `BLOCKED`. Minor findings can accompany `APPROVED`.
Use `verification: procedure` for a finding best verified by executing a procedure. Use
`verification: evidence` with named required integration checks for missing command results.
Those checks remain pending in the same round. They do not consume a worker repair.

Report the review ID, artifact and candidate. If the orchestrator relays a task's one
consultation, clarify the scenario or repair, or explicitly withdraw a finding the evidence
disproves. Keep the original artifact intact after the verdict.

## Standalone

Review the submitted snapshot and task specification against the acceptance criteria and required context. For a delta, address earlier blocking or disputed findings. Copy the round's metadata and set `verdict` to `PASS` or `FAIL`. Provide `blocking_finding_ids` with each blocking ID for `FAIL`.

Write only to `review_ref`. If the artifact cannot be written, return the complete Markdown document with its front matter for the orchestrator to save verbatim.
