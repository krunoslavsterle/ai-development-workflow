---
name: execute-increment
description: Coordinate execution, integration, review, validation and acceptance of an AIDF increment.
---

# Execute increment

The main session orchestrates. Use `.ai-framework/scripts/aidf` as `aidf` from the coordinating checkout. Begin with `aidf resume <id>`. Start a prepared increment with `aidf package <id> start`, or resume a paused or unblocked increment with `aidf package <id> resume`. Use `aidf next <id> --all` to find eligible tasks and package actions.

When the provider protocol requires an increment start update, the orchestrator records and confirms it before dispatching the first worker. Record task start and finish as required by the same protocol and track outstanding external updates with `aidf sync`.

Follow the prepared package strategy. For Lean (the default for new increments), go directly to **Lean increment**: one writer, one checkout and the same attempt on recovery. Only task-oriented packages (including legacy manifests with no strategy field) use parallel dispatch and the isolated-attempt procedure below. For routine tracking, use the framework's next actions, concise native session status, and artifact references. Open only the relevant log or transcript excerpt when a discrepancy, failure, or decision needs investigation.

Use `resume` after an interruption and follow its next action. Only in task-oriented mode use `next --all` to fill multiple dispatch slots. Use `info <id> <task>` for one task and
`sync <id> list` for pending provider records. Keep transcripts, artifact bodies and logs
out of routine progress output. Read only the cited section or failure excerpt when
diagnosing a concrete discrepancy. Ask the documentation provider for selected fields
or sections when supported, rather than loading complete documents or revision histories.

## Isolated task attempts (task-oriented packages only)

1. Reserve with `aidf task <id> <task> start` or `fix-start`. Provide `--runtime-limit` and `--open-sessions` from the runtime when available. Read the assigned branch, cwd, attempt, inputs, result path, and effective spawn profile. Dispatch only a new reservation with verified capacity and a runtime that can use the assigned cwd. A repeated reservation requires checking runtime session identity before dispatch.
2. Give the approved brief to the worker with a read-only startup handoff. Confirm the actual session ID, cwd and profile, then run `aidf session <id> --task <task> --attempt <n> --id <session> --cwd <cwd> --model <model> --reasoning <effort>`. Release the worker to write after registration succeeds. If the receipt is unavailable or mismatched, reconcile the reservation before allowing writes. To reuse a session, confirm it is idle and can adopt the assigned checkout, request `--reuse-session <session>` during reservation, and apply the same handoff.
3. Wait for the worker to commit and finish writing. Use the recorded evidence for the submitted commit and run missing or stale assigned checks with `aidf run-validation <id> <task> --attempt <n>` and step options where needed. Check the assigned result artifact and call `aidf task <id> <task> submit --attempt <n>`.
4. Integrate using `aidf task <id> <task> integrate --attempt <n>`. Its checkpoint authorizes dependent tasks. For a pending merge intent, `aidf resume <id>` reconciles the saved exact candidate.
5. For interrupted or conflicted work, record `task … block --attempt <n> --reason … --next-action …`. Use `--writer-stopped` only after verifying the runtime writer stopped or never spawned. Unblock the old attempt and reserve a fresh attempt on the current integration base. Preserve its previous refs and local changes. A paused package retains all attempts.

When a decision changes approved functional scope, requirements, restrictions, security contracts or required gates, hold affected writes and follow the approved [revision procedure](../../../.ai-framework/docs/PLANNING.md#plan-revisions). Do not pause, re-plan, refresh, reassign or restart a session merely because it needs other files or a different implementation approach. If parallel workers discover actual shared edits, coordinate their order using the existing integration workflow.

## Lean increment (`execution_strategy: lean`)

Commit coordinator setup (including validation profiles) before pinning the plan baseline. Start from that exact clean HEAD. If an `increment/<id>` or `increment/<id>-<slug>` checkout already exists, run the helper there; it adopts the branch and checkout without creating another. Otherwise start from the approved base and let the helper create the single increment branch; do not create a coordinating branch afterwards. Never cherry-pick setup into a reserved worker checkout.

New increment templates select this strategy: one increment branch and one checkout for implementation, repairs, formatting, review and CI. `integrate` records the verified commit already on the increment branch; it does not merge or create a branch. If final CI fails after findings have passed, reopen the responsible task with the failed check as the reason and fix it here, not on a side branch. Explicitly requested publication is a Git operation on the verified SHA, not another implementation attempt.

Dispatch the full approved increment once. Register the actual writer, checkout and profile at the initial handoff. Give the worker its registered session ID and the absolute coordinating helper and `--root` path. Do not recall it, dispatch individual tasks, request progress confirmations or schedule validation between ordinary task commits. Publish queued provider updates independently. Review, required CI and acceptance remain final candidate gates.

- The same worker records its own result and `submit`, selects the next ready task with `next`, then runs `task <id> <task> start --reuse-session <its-registered-id>` from its assigned cwd using the coordinating helper and root. This continues its registered session without a supervisor round trip. Continue until the last checkpoint. Do not fork, wait for Salt, or run suites at ordinary task boundaries. Stop for a real blocker, a scope/security decision or final independent review. Finding-specific regression proofs still apply to repairs.
- Treat `submit` as the Git checkpoint. An `Implemented` dependency is available locally; take the next task without integration. Integrate the last checkpoint when `next` routes to it. Route fixes to the same worker, using the existing finding IDs, evidence rules, consultation limit and scope approvals. After the final review is blocked, an intermediate repair checkpoint may be integrated if needed for a separate approved scope decision.
- After interruption or native compaction, use `resume` and the checkpoint to verify the approved revision, HEAD, dirtiness, evidence and next task. If the task already committed and its result is present, validate and retry submit rather than implementing again. Resume the known session by ID; never spawn against an unreconciled reservation. If the session is lost, block the attempt and unblock only after confirming the old writer stopped. Continue the **same attempt** in the preserved checkout with the same model/effort; see [Lean recovery](../../../.ai-framework/docs/LEAN_PILOT.md).
- For an external package, publish progress through the checked sync queue under the approved provider protocol. Implemented is not Done. Work can continue locally during an outage, but never claim sync or closeout while writes are pending. Once gates and required acceptance are satisfied, stop and close the worker with runtime confirmation. `closeout` can first return `sync` to publish Done; then retry `closeout`.

## Final candidate

1. Once all tasks are integrated, open **one** full independent code review with `aidf integration <id> start` and register its reviewer. Start the configured integration checks in parallel when they preserve the tracked checkout throughout and the runtime supports it. The manifest profile is the executable checklist. Keep the candidate frozen until the verdict is recorded.
2. Collect the reviewer's findings together. For missing evidence, keep the same review open, run only the missing configured steps, and record its verdict when ready. A retry of an interrupted check uses the same candidate and does not reopen a task.
3. For code or procedure blockers, record `aidf integration <id> fail` and assign the findings to their owners in one repair round. In the repair handoff, specify that the worker must record the targeted failing regression with `aidf finding … red` before changing the implementation. For a multi-task repair, assign red recording to its first part. Procedure findings use their designated verification. After fixes, use `aidf next <id>` to verify findings and run remaining integration checks. Run `aidf finding <id> <finding> green` when the passing worker evidence does not cover the integrated tree. Use `run-validation <id> --integration --candidate <commit>` for missing or affected steps. Passing compatible evidence is reused. Accept the candidate after all blockers have verified resolutions and the configured checks pass. The original code review remains the review of record.
4. If a worker cannot reproduce or fix a finding, send one bundled consultation per task to the original reviewer. Record it with `aidf finding <id> <finding> consult --session <original-reviewer> --reference <request>`. If the reviewer withdraws a finding, record `withdraw` with that session and the actual reply reference. If the task is still blocked after consultation, bring one concrete decision to the user. An additional fix assignment needs `fix-start --reason <user-decision-reference>`.
5. Use `aidf package <id> await-acceptance` and `aidf package <id> accept --ref <reference>` when required, then follow `close-increment`.

When a blocker needs a change to the approved functional contract or a new task responsibility, ask for that decision and the repair scope. Touching a file listed under another task is not enough by itself. Apply the approved package-relative YAML with `aidf finding <id> <finding>
amend --spec <path> --approval-ref <approval>`. Dispatch its ordered parts and verify the
combined candidate using the same finding. Keep the approved plan revision and review
unchanged. Explicitly carry forward a prior proof only when the approved repair does not
affect it. See [approved repair scope](../../../.ai-framework/docs/HELPER.md#approved-repair-scope).
