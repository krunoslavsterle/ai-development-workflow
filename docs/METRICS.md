# Usage measurement

`aidf metrics <exec>` reports package usage from recorded Codex sessions.
`aidf closeout` retains the report in `retention.metrics_dir/<exec>.json`.

## Package measurement window

Record the start before planning or implementation. Pass an ISO timestamp with a
timezone to `aidf init increment ... --metrics-since <timestamp>` or
`aidf init standalone ... --metrics-since <timestamp>`. Register the main and any
planner sessions with `aidf session <exec> --role main|planner --id <session-id>`.
Continue registering workers and reviewers through the same CLI. Use stable
runtime session or thread IDs from the logs. Replaced and closed workers remain
in the package's registration history.

The saved start is reused at closeout. Without it the report starts at package
creation and flags the potential omission of earlier planning. A one-off
`aidf metrics <exec> --since <timestamp>` overrides the start for that report.

When acceptance identifies the current Increment commit, tree and revision or the
Standalone completion snapshot, the report shows usage through acceptance and after it. For a package that finishes without manual acceptance, the
technical boundary is the closeout measurement. An in-flight package without
a final boundary reports usage through collection without an acceptance split.
Cumulative intervals spanning acceptance are reported separately if their
allocation cannot be determined.

## Increment activity

- `elapsed_to_acceptance_seconds` runs from the measurement start to the recorded
  acceptance boundary. It remains unavailable until that boundary exists.
- `worker_activity` uses confirmed registration and submission or stop timestamps for
  implementation and fix attempts. `active_worker_seconds` sums active session time.
  `active_wall_seconds` covers intervals with any active worker, and `overlap_seconds`
  covers intervals with at least two. `peak_workers` is the highest simultaneous count.
- `reservation_wait_seconds` sums recorded reservation-to-registration time. It does
  not enter worker activity. Idle sessions, review reservations and dependency waiting
  are outside worker activity.
- Activity is `partial` when some attempts lack a confirmed interval and `unavailable`
  when none can be measured. Usage has its own independent coverage status.
- `first_pass_approved` reports the first final integration decision across the
  increment's history. A preliminary round is excluded. Before a final decision, the
  value is unavailable.

## Direct mode

Use an explicit window and the same rollout accounting without creating an
execution package. Capture both timestamps from the work being compared.

```bash
aidf metrics --session <session-id> --since <start-iso> --until <accepted-iso>
```

Repeat `--session` for each contributing session. A long-lived session belongs in
the comparison only for the requested time window.

## Counting and coverage

- The helper reads matching session IDs from local Codex rollout files under
  `$CODEX_HOME/sessions/` and `archived_sessions/`. Use `metrics.codex_home` to
  override the location. Paths, agent nicknames and the project working directory
  do not establish ownership.
- Stable response IDs deduplicate copied answers. In a cumulative-only rollout,
  each numeric field is the increment from the previous sample. An identical
  counter contributes zero. If the session began before the requested window,
  counting starts with a known prior sample.
- A counter reset, ambiguous copied parent history, malformed record, or mixed
  format can leave gaps. The report retains attributable usage and marks coverage
  `partial`. With no attributable records the report is `unavailable`. Rate-limit
  events do not count as responses.
- Output includes reasoning tokens. Input includes cached tokens. Uncached input
  equals input minus cached input. The report distinguishes registered sessions,
  sessions with usage evidence, identifiable responses and cumulative intervals.
  A cumulative interval can contain more than one response.
- Workflow counts come from state and include review cycles, fix attempts,
  escalations and first-pass review rate. Phase attribution is an estimate from
  state history. Planning and package generation share one bucket. Events with
  ambiguous phase attribution appear as `unattributed`.

## Cost and comparisons

`cost` estimates API charges when `metrics.pricing` covers the models recorded
in the logs. Input is priced by its cached and uncached portions. Output is priced
once, including reasoning. Read coverage alongside all cost estimates.
Subscription limit samples are reported separately.

Compare the same acceptance criteria, validation scope, and measurement boundary
for both workflows. Include failed and abandoned attempts where their sessions
and times are known. Test fixtures verify accounting against synthetic data.
They do not measure savings from a real Codex pilot.
