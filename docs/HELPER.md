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
| `validate <exec>` | manifest, references, dependencies, cycles, approval, state |
| `prepare <exec> [--refresh]` | create execution state / apply an approved plan revision |
| `status [<exec>]` | all packages (minimal metadata, writer) or one package |
| `next <exec> [--all]` | next actionable step(s), including session reuse |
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
| `metrics <exec> [--since]` | usage metrics |
| `model <agent> [--reasoning]` | resolved spawn parameters |

## Task events

| Event | From | To | Notes |
|---|---|---|---|
| `start` | pending | implementing | package running, writer held, dependencies completed; returns the worker brief |
| `submit` | implementing, fixing | awaiting_review (validating if policy `none`) | requires result file; binds snapshot; reports out-of-scope files |
| `resubmit` | awaiting_review, reviewing, validating | awaiting_review / validating | code changed after submission; aborts a running review |
| `review-start` | awaiting_review | reviewing | snapshot must match; full or delta; returns review brief |
| `review-pass` | reviewing | validating | review file must exist; tree unchanged |
| `review-fail --findings --cause` | reviewing | changes_requested or blocked | repeated findings -> `stop_recommended` |
| `fix-start` | changes_requested | fixing | consumes one fix attempt; refused when exhausted |
| `dispute --findings` | changes_requested | awaiting_review | once per review round |
| `fail --cause [--evidence step]` | validating | changes_requested or blocked | validation failure |
| `complete` | validating | completed | review + evidence gates at current snapshot |
| `block --reason --next-action [--cause --attempted]` | any active | blocked | writes checkpoint |
| `unblock` | blocked | previous phase | |
| `escalate --worker [--reasoning]` | implementing, changes_requested, fixing, blocked | same (fixing -> changes_requested) | budget kept; checkpoint; new spawn parameters |
| `extend-budget --by N --reason` | changes_requested, blocked | same | explicit user decision only |
| `reopen --reason [--findings]` | completed | changes_requested | package running (after `package reopen`) |

## Package statuses

`prepared -> running <-> paused`, `running/paused/prepared -> blocked -> running`,
`running -> awaiting_acceptance -> (accept) -> completed via closeout`,
`awaiting_acceptance -> running` (reopen). Without required acceptance, `closeout` completes
a running package whose gates pass. Writer ownership (`.agent-work/.writer.lock`) is
acquired by start/resume and released by pause/block/closeout/cleanup.

## Files

| Path | Content |
|---|---|
| `execution/state.json` | state (schema: `.ai-framework/schemas/execution-state.schema.json`) |
| `execution/results/<task>.md` / `execution/result.md` | worker results |
| `execution/reviews/<task>-R<nn>.md`, `R<nn>.md`, `batch-<name>-R<nn>.md`, `integration-R<nn>.md` | reviews |
| `execution/logs/` | validation logs, patches |
| `execution/checkpoints/<task>.yaml` | checkpoints |
| `execution/init.json` | package creation time (metrics window) |
