# Usage measurement

`aidf metrics <exec>` aggregates usage deterministically (no AI reads the logs).
`aidf closeout` writes the result to `retention.metrics_dir/<exec>.json` before cleanup.

## Workflow statistics (always available)

From the execution state: tasks, accepted tasks, review cycles, fix attempts, escalations,
blocked tasks, first-pass review rate, integration reviews, duration.

## Token usage (when Codex logs are available)

Source: Codex rollout files under `$CODEX_HOME/sessions/` and `archived_sessions/`
(default `~/.codex`; override with `metrics.codex_home`). Included sessions: those recorded
with `aidf session`, plus sessions whose working directory is inside the project, limited to
the package time window (package creation to now; `--since` widens it, e.g. to include
planning that started earlier).

Counting rules:

- Per-response `token_usage_record` lines are summed and de-duplicated by `response_id`.
- Otherwise `token_count` events are used: `total_token_usage` is cumulative and is never
  summed; only per-response `last_token_usage` is summed, de-duplicated across files because
  forked/subagent sessions may copy parent lines.
- `output_tokens` already include `reasoning_output_tokens`; `input_tokens` already include
  `cached_input_tokens`. `uncached_input_tokens = input - cached`. Nothing is counted twice.

Reported: input, cached input, uncached input, output, reasoning output, total; per model;
session count; model call count; and estimated per-phase totals:
`planning_and_package_generation` (before `prepare`), `initial_implementation`,
`fix_implementation`, `initial_review`, `delta_review`, `full_rereview`,
`integration_review`, `orchestration`, `closeout`, plus `worker_other`/`reviewer_other`.
Phase attribution uses state history time windows and session roles and is always marked
`estimated`. Planning and package generation are not separable.

When logs are missing or unreadable the result says `unavailable` with a reason. Metrics are
never invented.

## Cost

`cost` is an API-price estimate only when `metrics.pricing` defines per-million-token
prices for the models used; otherwise `unavailable`. Subscription usage is reported
separately as the rate-limit percentages Codex logged (`subscription_usage`), never
converted into cost.

## Cross-checking

`ccusage codex session --json` (ccusage 20+, if installed) reads the same logs and can be used
to cross-check totals. The log format is not a stable public contract; if a Codex update
changes it, `aidf metrics` reports `unavailable` instead of wrong numbers.

## Interpreting results

Token savings of the framework must be confirmed by measuring real projects over several
increments (compare cost until accepted result and first-pass review rate). Fixture tests
only prove that counting is correct.
