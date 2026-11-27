---
name: execute-increment
description: Coordinate the execution, review, validation and acceptance of a prepared AIDF package.
---

# Execute increment

The main session is the orchestrator. Use the CLI action and brief to route work. Read referenced evidence as needed.

Use `.ai-framework/scripts/aidf` as `aidf`. Start with `aidf resume <id>`, address preflight issues, then follow `aidf next <id>`. Start a prepared package with `aidf package <id> start`, or use `resume` for a paused or unblocked package. The helper supplies routing and gate evidence.

## Task loop

- **start / fix-start** — run the matching `aidf task <id> <task> <action>` and delegate the brief or fix message. A ready result goes to `submit`. Confirm snapshot changes before using `resubmit`.
- **review-start** — run `aidf task <id> <task> review-start` and delegate the review brief. Use the live reviewer returned by the helper for an eligible follow-up. Otherwise register a fresh independent reviewer before recording the verdict. Save a returned Markdown artifact verbatim if the reviewer could not write it. Use `review-pass` or `review-fail --cause <cause>`. For a batch, pass the comma-separated tasks to both review commands and register the reviewer against one member.
- **run-validation** — route each listed step to its owner with `aidf run-validation <id> <task> --step <name>`. On failure, classify the cause and use `aidf task <id> <task> fail --cause <cause> --evidence <step>`. Use `complete` when returned by `next`.
- **blocked** — record the reason and next action with `aidf task <id> <task> block --reason ... --next-action ...`. Use `unblock` after resolution. Track project-required sync with `aidf sync <id> add --item ...`.

## Delegation and failures

Use the supported runtime parameters for the brief's role, model, reasoning and fresh context. Register a new session with `aidf session <id> --task <task> --role <worker-or-reviewer> --id <id>`. Supply reported worker model and reasoning when available. Check `reuse_session` is live before following up. Send references and finding IDs.

For a lost worker, close its registration with `aidf session <id> --close <session-id>` and request a replacement via `aidf checkpoint <id> <task>`. For a lost reviewer, resubmit and start a replacement round. See `.ai-framework/docs/SESSION_MANAGEMENT.md` for runtime differences.

Return implementation defects to the worker. Clarify misunderstood requirements. Escalate capability failures with `aidf task <id> <task> escalate --worker <role> --reason "<observed capability gap>"`. A profile change selects its initial reasoning. Pass `--reasoning` explicitly for the configured higher escalation level. Route missing or contradictory contracts to the planner or user. Send disputed findings to the reviewer via `dispute --findings <ids>`. Resolve environment blockers before retrying. Honor the fix budget and `stop_recommended`.

## Package actions

| Action | Command or decision |
|---|---|
| `integration-validation` | `aidf run-validation <id> --integration` with the listed `--step` filters |
| `integration-review-start` / `integration-review-verdict` | `aidf integration <id> start`, register with `aidf session <id> --role integration-reviewer --id <session-id>`, then record the artifact with `aidf integration <id> pass\|fail` |
| `reopen-package` / `reopen-task` | Reopen the package if awaiting acceptance, then reopen affected tasks with the reason and any finding IDs |
| `await-acceptance` | `aidf package <id> await-acceptance` |
| `accept` | Present the snapshot and applicable manual checks. Record the user's decision with `aidf package <id> accept --ref "<who/where>"` |
| `sync` / `closeout` / `cleanup` | Use `close-increment` or `close-standalone` for the package mode |

Pause with `aidf package <id> pause`. Leave unrelated working-tree changes and Git history to the user.
