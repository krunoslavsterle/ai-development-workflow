# `aidf` helper reference

For new increments all commands are optional. `aidf init increment ID --title TITLE` opens a local Git-checkout notebook without modifying the index or creating a package. `aidf note ID TEXT` appends an observation; `aidf notes ID` reads it. Use ordinary Git for history, and native build/test commands or `aidf run-validation --profile NAME` without a package id. No notes are synchronized or used as validation evidence. Repeated init preserves notes. They live in the checkout's Git metadata and are not a durable shared plan. Helper failures describe failed operations, not permission to work.

`aidf run -- <executable> [args...]` runs the exact command without a shell or a package in the current directory (or global `--root`). Output streams to stderr; the summary includes its actual exit code. This is a convenience for builds and tests, not a workflow transition. A failure never locks a task.

## Managed-package compatibility reference

For the historical increment skeleton use `init increment --legacy-package`; lifecycle commands below operate on managed packages only. Never run them as prerequisites for a new increment.

`.ai-framework/scripts/aidf` performs every deterministic operation. Output is compact YAML
(`--json` for JSON); exit code 0 = ok, 1 = refused/failed (`ok: false`, `error`, details),
2 = usage error. Project root: `--root`, `$AIDF_PROJECT_ROOT`, or auto-detected.
Requires Python 3.11+ and PyYAML. Wrapper scripts: `prepare-execution.sh`,
`validate-execution.sh`, `cleanup-execution.sh`.

## Commands

| Command | Purpose |
|---|---|
| `doctor` | environment, harness availability, configuration, generated agents, shared skills and Git-ignore check |
| `config validate` | validate `project.yaml` |
| `init increment [<id>] [--title] [--small]` | package skeleton (plan, context, manifest) with verified Git baseline |
| `init standalone --title <t> [--slug]` | standalone package with generated id `S-<date>-<hex>` |
| `new-id increment\|standalone` | unique id |
| `validate <exec> --draft` | read-only pre-approval check with resolved assignments and final validation commands; missing approval is reported as a warning |
| `validate <exec>` | manifest, references, dependencies, cycles, approval, state |
| `prepare <exec> [--refresh]` | create execution state / apply an approved plan revision |
| `status [<exec>]` | all packages (minimal metadata, writer) or one package |
| `next <exec> [--all]` | next task or package action, with missing checks and owners |
| `info <exec> [<task>]` | resolved task configuration and state |
| `task <exec> [<task>[,<task>]] <event>` | task transition (below) |
| `session <exec> --task T --role worker\|reviewer --id ID [--model --reasoning]` / `--close ID` | session mapping |
| `package <exec> start\|pause\|resume\|block\|await-acceptance\|accept\|reopen` | package lifecycle |
| `integration <exec> start\|pass\|fail\|reconcile [--findings]` | integration review |
| `sync <exec> add\|done\|list` | documentation sync records |
| `snapshot [<exec> [<task>]]` | current snapshot; drift since submission |
| `diff <exec> [<task>] [--from --to] [--patch]` | task-scoped changed files / patch file |
| `run-validation [<exec> [<task>]] [--attempt --candidate --profile --step --owner --integration --keep-going --timeout]` | run validation, record evidence |
| `checkpoint <exec> [<task>]` | minimal checkpoint for a fresh session |
| `resume <exec>` | resume preflight |
| `closeout <exec> --architecture updated\|unchanged` | gates, evidence + metrics retention, completed |
| `cleanup <exec> [--abandon --confirm <exec>]` | remove a closed-out package (or an explicitly abandoned one) |
| `metrics <exec> [--since]` or `metrics --session ID --since ISO --until ISO` | usage metrics |
| `model <agent> [--reasoning]` | resolved spawn parameters |

After prepare, execution uses the approved manifest, task specifications and context. Edits require a new revision and `aidf prepare <exec> --refresh`. Increment handoffs verify project references against approved Git blobs, and package inputs against SHA-256. Reconcile active attempts and pending integration before changing the plan revision.

## Increment attempts

| Operation | Outcome |
|---|---|
| `next <exec> --all` | Reads routing, reporting dependencies that have yet to integrate. |
| `task <exec> T start` or `fix-start` | Reserves a slot and returns an attempt, cwd, branch, base commit, approved inputs and result path. |
| `session <exec> --task T --attempt N --id ID --cwd PATH --model MODEL --reasoning EFFORT` | Registers the worker's confirmed runtime checkout and profile. |
| `run-validation <exec> T --attempt N` | Runs assigned steps in the attempt's checkout and records evidence for the selected commit. |
| `task <exec> T submit --attempt N` | Requires a clean checkout, committed changes respecting protected paths and read-only assignments, matching result front matter and passing assigned checks. Suggested paths do not gate submission. |
| `task <exec> T integrate --attempt N` | Saves merge intent and then checkpoints the exact branch commit and tree. |
| `task <exec> T block --attempt N --reason … --next-action …` | Preserves the worktree and records the blocker. Supply `--writer-stopped` when the runtime confirms the writer stopped. |
| `task <exec> T unblock --attempt N` | Reconciles a blocked attempt for replacement. If the writer was unconfirmed, supply `--writer-stopped` after runtime verification. |
| `task <exec> T reopen --attempt N --reason …` | Opens an integrated task for a new fix attempt while the package is running. |

Supply `--runtime-limit N --open-sessions M` together when the runtime reports its limit and current count. Use `--reuse-session ID` when a verified idle session can adopt the new checkout. A repeated reservation requires runtime reconciliation before dispatch.

The worker result begins with YAML fields `execution_id`, `plan_revision` as a string, `task_id`, `attempt_id` as an integer, and `worker_commit` as the full commit ID. Use a distinct empty worker commit for a no-change result.

Submit and integrate require the latest passing result for each assigned required worker or orchestrator check. If `workflow.reviewer_runs_validation` is enabled, they also require assigned reviewer checks. Run them against the committed attempt with `run-validation <exec> T --attempt N --owner reviewer`. The prepared plan records the reviewer-check policy for tasks with assigned required reviewer steps. Changing the policy requires a newly approved plan revision. A later failure on the same attempt blocks integration even after successful submit.

For a verified unapplied merge intent, `task <exec> T block --attempt N --cancel-intent --reason REASON --next-action ACTION` releases the integration branch for other tasks and retains the candidate and prior evidence. Use `unblock` to allow a replacement attempt. If the exact candidate already advanced, use `resume` to checkpoint it before resolving the failed gate.

Start one full review with `integration <exec> start` after all tasks integrate. Register
the reviewer with `session <exec> --role integration-reviewer --id ID --review-id REVIEW`.
Run `run-validation <exec> --integration --candidate SHA` to execute missing or affected
required steps. Use `--step NAME` for a specific rerun. Keep the existing review open
while collecting missing evidence.

| Operation | Outcome |
|---|---|
| `finding <exec> F red --attempt N --command COMMAND --expect TEXT` | Records the expected regression failure on the committed worker baseline or test-only commit. |
| `finding <exec> F green --attempt N` | Runs the same command against the worker fix. Use `--command` only for a reviewer-designated procedure finding. |
| `finding <exec> F green` | Replays passing worker verification on the integrated candidate if its tree differs. |
| `finding <exec> F consult --session ID --reference REF` | Records the original reviewer's one consultation per affected task. |
| `finding <exec> F withdraw --session ID --reference REF` | Records the original reviewer's explicit withdrawal with the reply reference. |

Closeout requires the completed review, verified resolutions for its blockers, passing
applicable evidence and any required acceptance of the integrated candidate, plus sync.

For an interrupted Increment review, confirm any bound reviewer has stopped. Run `integration <exec> reconcile --review-id REVIEW --reviewer-stopped --reason REASON` with `--session ID` when the round has a bound reviewer. Then start a new round for the current candidate.

### Approved repair scope

For one approved scope change covering several related blockers, include `finding_ids: [IR01-F01, IR01-F02, IR01-F03]` in the repair YAML. Include the finding named on the command and each original owner in `tasks`. Omit `finding_ids` for a single finding. A different unresolved blocker on a participating task still prevents the amendment. `preserve_findings` is only for previously verified findings outside the group.

Each finding keeps its original proof type and ID. The first repair part records a separate `red` for each reproducible finding before submission; run `green` for **each** ID against the integrated candidate. For a procedure finding named on the command use `verification_command`; for additional procedure findings use `verification_commands: {IR01-F02: '<approved command>'}`. Approval is not evidence and one green does not close the group.

After a final review is recorded, an open blocker can have a user-approved repair
specification without changing the prepared plan or starting another review:

```bash
aidf finding INC-007 IR01-F01 amend   --spec execution/scratch/IR01-F01.yaml --approval-ref "<user approval>"
```

The spec path is relative to the increment package. Example:

```yaml
decision: "Expose bounded relationship pages and use them in the client."
tasks:
  - id: T04
    responsibility: "Write the shared regression and implement the bounded read."
    scope: ["src/reads/", "tests/relationship-regression/"]
    checks: [test]
  - id: T05
    responsibility: "Expose the approved public response."
    scope: ["src/api/"]
  - id: R01
    like: T05
    responsibility: "Consume the response from the web client."
    scope: ["src/web/"]
regression_scope: ["tests/relationship-regression/"]
preserve_findings: ["IR01-F02"]
```

Tasks execute in order. Include the original finding owner. An existing task borrows
its own worker and validation profile. A new task ID uses the profile and context of
the existing task named in `like`. Omit `checks` to use the template's assigned checks.
The amendment defines approved repair responsibilities for its listed attempts. Its `scope` entries are suggested paths. Approval may explicitly
carry forward other passing findings already present in the repair base. Omit a finding
if the repair could affect its proof. Intervening integrations outside the amendment
invalidate that carry-forward.

The first task records the shared red test before its repair. Only paths in
`regression_scope` may change before that red run. Omit it to use an existing
regression on the unchanged repair base. Each task must pass its assigned checks. After all parts integrate, run `aidf finding INC-007 IR01-F01 green`
on the combined candidate. For a procedure finding, supply `verification_command`
in the approved YAML instead of recording a red test. A blocked or paused increment
can record the amendment and then resume normally.

An explicit user decision can close an unfinished Increment with:

```bash
aidf closeout INC-007 --architecture unchanged --override --reason "User requested closure with release validation pending"
```

This records the reason, prior package status, unmet gates and available evidence. The
package becomes completed by override, with original task phases, review verdicts,
acceptance and pending sync preserved. Worktrees and running assignments remain in place.
Cleanup, merge and push are separate operations. Normal closeout still requires its gates.

The same command repairs a schema-2 Increment marked completed without a closeout
record. If an installed helper lacks the option, run this repository's `scripts/aidf`
with `--root /path/to/project` and the same closeout arguments. This can record
closure before an installer update.

### Increment cleanup and retention

Normally `closeout` retains evidence and metrics, then cleans up the package. Cleanup
removes registered worktrees through Git and keeps their branch refs. It can remove Git-ignored
npm dependency and output directories and .NET outputs where corresponding tracked project
files identify the toolchain. Configure additional ignored directories using exact paths under
`retention.generated_worktree_paths`. Disable automatic cleanup with
`retention.cleanup_after_closeout: false`.

Cleanup protects unknown ignored data, untracked source, tracked edits and active
assignments. In a partial cleanup it removes other safe worktrees and disposable outputs,
then reports the remaining paths. It leaves packages closed. Preview an already closed
package with `aidf cleanup <exec> --dry-run`. Manual closeout retains the workspace for a
separate cleanup decision. Directories outside the managed package are outside cleanup scope.

The retained evidence includes the result artifacts and their supplemental
`execution/results/<task>/<attempt>-logs/` directories, review decisions, finding
verification, configured retained logs and metrics. Keep bulk build output in the worktree.
Use the archive only for a specific historical question.

The Increment `resume` response includes one next action. Use `next --all` when dispatching
multiple tasks and `sync <exec> list` to print the pending items. Sync writes return a
pending count.

## Standalone task events

| Event | From | To | Notes |
|---|---|---|---|
| `start` | pending | implementing | package running, writer held, dependencies completed; returns the worker brief |
| `submit` | implementing, fixing | awaiting_review (validating if policy `none`) | requires result file; binds snapshot; reports changes beyond suggested paths without blocking them |
| `resubmit` | awaiting_review, reviewing, validating | awaiting_review / validating | code changed after submission; aborts a running review |
| `review-start` | awaiting_review | reviewing | snapshot must match; full or delta; returns review brief |
| `review-pass` | reviewing | validating | matching PASS artifact and unchanged snapshot |
| `review-fail --cause [--findings]` | reviewing | changes_requested or blocked | matching FAIL artifact; repeated findings -> `stop_recommended` |
| `fix-start` | changes_requested | fixing | consumes one fix attempt; refused when exhausted |
| `dispute --findings` | changes_requested | awaiting_review | once per review round |
| `fail --cause [--evidence step]` | validating | changes_requested or blocked | validation failure |
| `complete` | validating | completed | review + evidence gates at current snapshot |
| `block --reason --next-action [--cause --attempted]` | any active | blocked | writes checkpoint |
| `unblock` | blocked | previous phase | |
| `escalate --worker <role> --reason <cause> [--reasoning <level>]` | implementing, changes_requested, fixing, blocked | same (fixing -> changes_requested) | budget kept; checkpoint; new spawn parameters |
| `extend-budget --by N --reason` | changes_requested, blocked | same | explicit user decision only |
| `reopen --reason [--findings]` | completed | changes_requested | package running (after `package reopen`) |

Before recording a verdict, bind the reviewer to the active round through
`session --role reviewer --id ID` or use the session returned or supplied at
`review-start`. Register an integration reviewer with
`session <exec> --role integration-reviewer --id ID`.

The review artifact begins with the brief's `review_metadata` and adds
`verdict` and `blocking_finding_ids`. The verdict command must match the active
round, review scope and working-tree snapshot. FAIL uses the artifact's finding
IDs. An explicit `--findings` list must match those IDs.

## Package statuses

`prepared -> running <-> paused`, `running/paused/prepared -> blocked -> running`,
`running -> awaiting_acceptance -> (accept) -> completed via closeout`,
`awaiting_acceptance -> running` (reopen). Without required acceptance, `closeout` completes
a running package whose gates pass. Writer ownership (`.agent-work/.writer.lock`) is
acquired by start/resume, retained while awaiting acceptance or reopening, and released
by pause/block/closeout/cleanup.

For Standalone, the completed task records the package's technical snapshot. Awaiting
acceptance, accepting, and closing out all require that snapshot. Acceptance
records the snapshot alongside the user reference. After any relevant edit,
reopen the package if it is awaiting acceptance, then reopen, review and validate
the affected task before accepting the new snapshot.
For custom retention directories, keep generated evidence, copied logs and
metrics in Git-ignored paths or include the output paths in
`execution.snapshot_exclude`. This keeps generated artifacts out of later
snapshots, including closeout retries.

## Files

| Path | Content |
|---|---|
| `execution/state.json` | state (schema: `.ai-framework/schemas/execution-state.schema.json`) |
| `execution/results/<task>/<attempt>.md` / `execution/result.md` | worker results |
| `execution/reviews/<task>-R<nn>.md`, `R<nn>.md`, `batch-<name>-R<nn>.md`, `integration-R<nn>.md` | reviews |
| `execution/logs/` | validation logs, patches |
| `execution/checkpoints/<task>/<attempt>.yaml` / `execution/checkpoints/<task>.yaml` | checkpoints |
| `execution/init.json` | package creation time (metrics window) |
