---
name: implement-task
description: Implement a task or fix a review finding from an AIDF brief.
---

# Implement task

**New increments:** follow `execute-increment` instead of the legacy protocol below. You own the entire approved implementation, including interdependent fixes. No AIDF receipt, task registration, result artifact or supervisor release is required; run the project's commands directly if convenient. Preserve security contracts, final validation and independent review. The remaining instructions apply only to Standalone or explicitly legacy packages.

**Lean takes precedence over the per-task handoff and validation instructions below.** After your initial registration implement the entire approved increment in one continuous session. For each ordinary task commit its changes, record the result, and submit the checkpoint yourself. Use the coordinating helper with `--root <coordinating-checkout>` from your assigned working directory; use `next` and `task <id> <next-task> start --reuse-session <your-registered-id>` to continue immediately. Do not wait for the orchestrator, run a test suite per task, or claim deferred checks passed. Run the combined checks on the final candidate; preserve independent review, acceptance and finding-specific repair proofs.

Use bound `aidf run-validation` from the coordinating checkout for Increment checks so
the results go to the canonical package. Write supplemental result attachments under
the assigned result's sibling `<attempt>-logs/` directory. Put temporary commands and
drafts under the package's `execution/scratch/` when they need to survive a turn. Confirm the brief matches the task
and worktree. Read the full installed `.agents/skills/ponytail/SKILL.md` in that
worktree. Read the specification, required context, and project skills assigned
by the brief. The assigned skills are not an allowlist: use another relevant installed skill if the implementation calls for it, without revising the plan or seeking approval. The approved requirements and project gates still apply. Resolve project references in that worktree. Open optional context
from the brief only to answer a concrete question. Follow project coding
standards and verify the relevant code before changing it.

For a reserved Increment attempt, confirm your actual session ID, cwd, model and effort using the native surface or report any unavailable field. Keep startup read-only and wait for the orchestrator's registration confirmation before writing in the assigned checkout.

Implement the acceptance criteria and required tests within the approved functional scope. The proposed steps and file list are guidance, not a write allowlist. Change any needed project source or test files and adapt the approach in the same assignment without asking for a revised plan. Record significant deviations in the normal result. Stop before changing requirements, explicit restrictions, security contracts or required gates. Respect read-only assignments and do not edit the installed framework or execution state. Report missing contracts and contradictions in the result.

For a fix in the same session, use the supplied finding IDs and review reference. For a replacement session, use the specification, relevant context and checkpoint in the brief. A validation finding can refer to a failed step or log. Report disputed findings with the violated or contradicted requirement.

Skip new end-to-end tests unless the brief sets `workflow.write_e2e_tests` to true.
Write integration tests only when the behavior depends on a real
boundary that a unit test cannot meaningfully exercise. Unit-test behavior through the
owning parent method or public entry point and let it cover the helpers it calls. Add a
separate helper test only for a distinct contract the parent cannot exercise. Reuse
existing coverage. Run existing checks assigned by the plan.

For a final Increment review finding without an approved `repair` in the brief, first commit the regression test alone and use
`aidf finding <exec> <finding> red --attempt <n> --command '<targeted test command>' --expect '<specific failing test/assertion text>'`.
Use an existing failing test when it reproduces the issue on the unmodified implementation.
Wait for the helper to record the expected failure on the committed attempt before applying the fix.
Then commit the fix and use `aidf finding <exec> <finding> green --attempt <n>` to run the same command.
Run relevant assigned regressions and report the red and green evidence. A reviewer-designated
`procedure` finding uses `green --attempt <n> --command '<verification procedure>'` for direct
evidence. If reproduction or repair stalls, request one consultation through the orchestrator
with your attempts, actual result and concrete question. Combine questions for the same task.

Run assigned checks as directed in the brief and coordinate recorded validation
with the orchestrator. Record actual checks, evidence, deviations, resolved
findings and blockers in `result_ref` using
`.ai-framework/templates/worker-result.md`. For a reserved attempt, copy the
brief's execution ID, plan revision and attempt ID with their original YAML
types. Record the task ID and the actual final worker commit when available.

Return a short YAML status:

```yaml
task: <task>
status: ready_for_review
result_ref: <result_ref>
```

Use `blocked` with a brief `blockers` list for a missing requirement, unavailable tool or unresolved issue.

If the brief contains `repair`, implement its approved responsibility. Suggested repair paths are advisory; the separate regression-only evidence boundary still applies. The first part records red for each reproducible finding in `repair.finding_ids` before applying fixes. Each part verifies its assigned checks.
After all parts integrate, the orchestrator records green separately for each finding ID.
