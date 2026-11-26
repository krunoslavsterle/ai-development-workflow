# Validation protocol

The framework assumes no technology. Projects define build/test/validation procedures and
their order in `project.yaml` (`CONFIGURATION.md`); the framework runs them and keeps the
evidence.

## Running

```bash
aidf run-validation <exec> <task> --owner worker          # worker steps of the task profile
aidf run-validation <exec> <task> --step test             # one step
aidf run-validation <exec> --integration                  # package gate steps
aidf run-validation --profile default                     # Direct Mode (no package)
```

Steps run in order and stop at the first failure (`--keep-going` runs all). Commands come
only from the project configuration, never from task documents. Each step runs in the
project root with these variables:

| Variable | Value |
|---|---|
| `AIDF_RESULT_FILE` | path where the procedure may write structured results (JSON) |
| `AIDF_PROJECT_ROOT` | project root |
| `AIDF_SNAPSHOT` | snapshot being validated |
| `AIDF_EXECUTION_ID`, `AIDF_TASK_ID` | package/task (when applicable) |

## Structured results

The full combined stdout/stderr log is stored on disk
(`execution/logs/<task>-<step>-<n>.log`; Direct Mode: `.agent-work/logs/`). The agent gets a
summary:

```yaml
status: failed
target: T03
steps:
- step: test
  status: failed
  exit_code: 1
  duration_seconds: 38.2
  tests_total: 152
  tests_failed: 2
  errors:
  - test: ExampleTests.RestoresState
    message: Expected 3 items, received 2.
  log_ref: .agent-work/increments/INC-001/execution/logs/T03-test-1.log
  snapshot_ref: 4b825dc642cb6eb9a060e54bf8d69288fbee4904
```

Test counts and errors appear only when the procedure reports them, either

- as JSON written to `$AIDF_RESULT_FILE`:
  `{"tests_total": 152, "tests_failed": 2, "errors": [{"test": "...", "message": "..."}]}`, or
- through a JUnit XML report configured as `report: {format: junit, path: <glob>}`.

Counts are never guessed. Invalid result data is ignored with a warning. When a step fails
without structured errors, the summary includes `log_excerpt` (error-like lines, otherwise
the last lines) so relevant errors are never hidden. Read the full log only when the summary
is insufficient.

| Status | Meaning |
|---|---|
| `passed` | exit code 0 |
| `failed` | nonzero exit code |
| `timeout` | exceeded `timeout_seconds`; the process group was terminated |
| `interrupted` | killed by a signal or interrupted |
| `not_executed` | skipped because an earlier step failed |
| `unavailable` | command not found or not executable |

## Evidence

Package validation records the profile, configured step fingerprint and Git snapshot.
A task uses its assigned profile, and an integration run uses the resolved integration
or closeout profile. Direct mode can select any configured profile.

The fingerprint includes the command, owner, required flag, timeout and report
configuration. A run with a different `--timeout` produces diagnostic evidence for
that effective timeout. Gates require the configured timeout. Rerun old evidence
entries without a profile and fingerprint before relying on them for a gate.
For matching evidence, the latest result determines whether the step passes.

If a validation run changes non-ignored files, its logs and command results remain
available. Package validation fails without recording evidence for the run. Keep
generated outputs Git-ignored or list them in `execution.snapshot_exclude`.

At closeout an evidence summary (`retention.evidence_dir/<exec>.json`) and logs according
to `retention.keep_logs` are retained before the package is removed.

## Examples of ordering

Ordering is project policy, not a framework rule.

- Unity-style: worker compilation check (`worker`) -> independent review -> EditMode tests
  (`orchestrator`) -> player build (`closeout`) -> manual visual check (`manual`).
- Backend-style: build and unit tests (`worker`) -> independent review -> integration tests
  (integration profile).

Package validation runs share a lock with completion, acceptance and closeout. These transitions wait for an active run before evaluating its evidence. On tasks with review disabled, completion resolves validation findings when the matching configured step passes on the submitted snapshot.
