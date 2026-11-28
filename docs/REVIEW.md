# Review, retry and escalation

Contracts for independent review and failure handling. Procedures: `review-task` skill
(reviewer) and `execute-increment` skill (orchestrator).

## Increment candidate review

After task integration, run package validation for the exact integration commit, then open the independent review with `aidf integration <exec> start`. A configured `integration.review.early_gate` records the critical contract or mandatory project gate that warrants a preliminary review. Final acceptance requires review of the fully integrated candidate.

The review reservation uses a project slot. The orchestrator registers the independent reviewer against the round and candidate. Previous worker and fix sessions for every task in the package are ineligible. A runtime session already active in another package cannot bind to the review.

If the reviewer is lost or an early review becomes stale after integration advances, confirm that the old reviewer stopped and explicitly reconcile its round. Pass its registered session ID for a bound review.

```bash
aidf integration <exec> reconcile --review-id <round> --reviewer-stopped --session <session-id> --reason "<reason>"
aidf integration <exec> start
```

For a reservation where the runtime confirms a reviewer never started, omit `--session`. Reconciliation retains the old review artifact and records the round as `ABORTED` before releasing its slot. Start the replacement on the current candidate.

The returned brief identifies the integration checkout, approved baseline, target commit and tree, artifact path and diff. The reviewer copies the registered brief metadata to the artifact and records `APPROVED` or `BLOCKED`. The orchestrator records the matching decision through `aidf integration <exec> pass` or `fail`.

Major and critical findings carry a stable ID and owning task, location, scenario, consequence and expected outcome. Planned check names and evidence references can be included. Blockers put their owners into `fix-needed` while retaining the earlier attempt and its integration commit. The delta review compares the last reviewed commit to the new candidate after the fixes are integrated. Each removed or downgraded blocker requires an explanation in `resolutions`. Minor findings may remain open. Repeated findings without new evidence are returned for escalation.

## Standalone task phases

```text
pending -> implementing -> awaiting_review -> reviewing -> validating -> completed
                ^                                 |            |
                |                          review-fail       fail
                |                                 v            v
             fixing <------ fix-start ------ changes_requested
any active phase -> blocked -> (unblock) -> previous phase
```

`submit` captures the snapshot; with review policy `none` it goes straight to
`validating`. `resubmit` rebinds a task whose working tree changed after submission.
Transitions are only possible through `aidf task <exec> [<task>] <event>`.

## Standalone review snapshots

A snapshot is the Git tree object of the whole working tree (tracked changes, new files,
deletions; ignored files excluded; `execution.snapshot_exclude` removed). It is created
through a temporary index: no commit, no change to the user's index or branches.
Identical content gives an identical snapshot ID.

- `start` records the task baseline snapshot. Changes made before the task (unrelated user
  work) are therefore not part of the task diff.
- `submit` records the submitted snapshot and the files changed since the baseline;
  changes outside the optional task scope are reported.
- `review-start` refuses to start if the working tree differs from the submitted snapshot,
  and returns `git diff <baseline> <submitted>`.
- The reviewer copies `review_metadata` from the brief into the Markdown front
  matter and adds `verdict` and `blocking_finding_ids`.
- `review-pass`/`review-fail` require matching execution, round, task scope, verdict
  and snapshot. A mismatch leaves the round open for correction.
- `complete` requires the passing review to cover the current snapshot.

Snapshot objects are unreachable Git objects. `git gc --prune=now` can delete them; the
helper then treats the delta baseline as unreliable and the next review is a full review.

## Initial (full) review

Complete task-scoped diff against acceptance criteria, technical contracts, architecture
boundaries, correctness, required tests and regressions. Additional code is read only when
needed.

## Delta review

After a fix, the same reviewer session (when available and still useful) checks: changes
since the last reviewed snapshot, every previous blocking finding, regressions caused by the
fix. It is widened only when the fix touches other contracts, architecture changed, the
delta baseline is unreliable, or there is another concrete reason - recorded as
`scope_expansion_reason`. `--full` on `review-start` forces a full re-review; project
policy `workflow.rereview: full` makes it the default.

## Findings

Stable IDs: `<review id>-F<nn>` (e.g. `R01-F02`); an unresolved finding keeps its original
ID in later rounds. Integration review IDs use `IR<nn>-F<nn>`.

Blocking finding fields: id, severity, file/path, symbol or location, violated requirement
or contract, actual consequence, required outcome.

| Blocking | Nonblocking |
|---|---|
| functional bugs | formatting preferences |
| security problems | alternative implementations without a concrete problem |
| violated requirements | speculative edge cases |
| violated architecture contracts | unrelated pre-existing problems |
| missing mandatory validation/test coverage | optional improvements |
| relevant regressions | |

Reviewers must not create new subjective requirements in later rounds.

## Review policies

| Policy | Meaning |
|---|---|
| `none` | no independent review; only allowed when `workflow.require_independent_review` is false |
| `batch` | several small related tasks (same `review_batch`, same reviewer) reviewed together once all are submitted: `aidf task <exec> T04,T05 review-start` |
| `full` | standard task review (default) |
| `strict` | full review plus lifecycle/concurrency, failure/recovery, security input handling and compatibility; default reviewer reasoning `high` |

## Retry and escalation

Default fix budget: `workflow.max_fix_attempts: 2` per task (an upper bound, not a target).
`fix-start` consumes one attempt and is refused when the budget is exhausted. New agents,
new sessions or restarting the main session never reset the budget. Only an explicit user
decision extends it (`extend-budget --by N --reason ...`).

Classify the cause before any retry:

| Cause (`--cause`) | Handling | Phase |
|---|---|---|
| `implementation_defect` | return to the same worker | changes_requested |
| `misunderstood_requirement` | clarify the exact requirement in the fix message | changes_requested |
| `insufficient_capability` | `escalate --worker <stronger> --reason <cause> [--reasoning <level>]`, then fix | changes_requested |
| `missing_contract` | return to the planner (re-plan, `prepare --refresh`) | blocked |
| `contradictory_requirements` | planner or user | blocked |
| `unsupported_finding` | `dispute --findings ...`; the reviewer justifies or withdraws (once per round) | awaiting_review |
| `environment_failure` | orchestrator or user fixes tooling/environment | blocked |

Rules:

- Do not send plan or environment problems to the implementer.
- Escalate after the first failure when the cause is clear.
- Stop when the same findings fail again without new information (`stop_recommended`).
- An unresolved task is blocked with checkpoint, evidence, cause, attempted solutions and
  next action (`block --cause --reason --attempted --next-action`). Never mark it complete
  to respect a limit.

Register the implementation or fix worker before submitting a task that requires review. A new task’s full review starts at the latest task completion snapshot, or the prepared baseline for the first task. This includes edits made between tasks.
