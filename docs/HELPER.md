# `aidf` helper reference

`.ai-framework/scripts/aidf` performs every deterministic operation. Output is compact YAML
(`--json` for JSON); exit code 0 = ok, 1 = refused/failed (`ok: false`, `error`, details),
2 = usage error. Project root: `--root`, `$AIDF_PROJECT_ROOT`, or auto-detected.
Requires Python 3.11+ and PyYAML. Wrapper scripts: `prepare-execution.sh`,
`validate-execution.sh`, `cleanup-execution.sh`.

## Commands

| Command | Purpose |
|---|---|
| `doctor` | environment, Codex version, configuration, agents/skills, Git-ignore check |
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
| `integration <exec> start\|pass\|fail [--findings]` | integration review |
| `sync <exec> add\|done\|list` | documentation sync records |
| `snapshot [<exec> [<task>]]` | current snapshot; drift since submission |
| `diff <exec> [<task>] [--from --to] [--patch]` | task-scoped changed files / patch file |
| `run-validation [<exec> [<task>]] [--profile --step --owner --integration --keep-going --timeout]` | run validation, record evidence |
| `checkpoint <exec> [<task>]` | minimal checkpoint for a fresh session |
| `resume <exec>` | resume preflight |
| `closeout <exec> --architecture updated\|unchanged` | gates, evidence + metrics retention, completed |
| `cleanup <exec> [--abandon --confirm <exec>]` | remove a closed-out package (or an explicitly abandoned one) |
| `metrics <exec> [--since]` or `metrics --session ID --since ISO --until ISO` | usage metrics |
| `model <agent> [--reasoning]` | resolved spawn parameters |

After prepare, execution uses the manifest, task specifications and package-local
required context recorded for that revision. Edits require a new plan revision and
`aidf prepare <exec> --refresh`, with a new approval reference when approval is
required. Refresh preserves the retry budget and reopens affected tasks and their
dependents. Required `project:` references can evolve with the working tree.
Older active state without contract hashes requires an approved refresh for the
new helper, or can be finished using the earlier helper.

## Task events

| Event | From | To | Notes |
|---|---|---|---|
| `start` | pending | implementing | package running, writer held, dependencies completed; returns the worker brief |
| `submit` | implementing, fixing | awaiting_review (validating if policy `none`) | requires result file; binds snapshot; reports out-of-scope files |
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

The last completed task records the package's technical snapshot. Awaiting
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
| `execution/results/<task>.md` / `execution/result.md` | worker results |
| `execution/reviews/<task>-R<nn>.md`, `R<nn>.md`, `batch-<name>-R<nn>.md`, `integration-R<nn>.md` | reviews |
| `execution/logs/` | validation logs, patches |
| `execution/checkpoints/<task>.yaml` | checkpoints |
| `execution/init.json` | package creation time (metrics window) |
