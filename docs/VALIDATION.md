# Validation protocol

The framework assumes no technology. Projects define build/test/validation procedures and
their order in `project.yaml` (`CONFIGURATION.md`); the framework runs them and keeps the
evidence.

## Writing tests

Skip new end-to-end tests by default. Projects can enable them with
`workflow.write_e2e_tests: true` in `.ai-framework/project.yaml`. Add integration tests
only when the behavior genuinely requires a real process, database, or other integration
boundary. Prefer an existing test if it already covers the outcome. Unit-test behavior
through the owning parent method or public entry point. Give a helper its own test only
for a distinct contract the parent cannot exercise. The policy governs test authoring.
Existing end-to-end suites still run when the plan assigns them.

## Running

```bash
aidf run-validation <exec> <task> --attempt 1 --owner worker
aidf run-validation <exec> --integration --candidate <commit>
aidf run-validation <standalone> --step test
aidf run-validation --profile default
```

Steps run in order and stop at the first failure (`--keep-going` runs all). Commands come
from the project configuration. In an Increment, the command, project root variable and
JUnit discovery all use the assigned worktree. Standalone and Direct commands use the
project checkout.

| Variable | Value |
|---|---|
| `AIDF_RESULT_FILE` | path where the procedure may write structured results (JSON) |
| `AIDF_PROJECT_ROOT` | assigned checkout directory |
| `AIDF_COMMIT`, `AIDF_PLAN_REVISION` | Increment commit and prepared plan revision |
| `AIDF_ATTEMPT_ID` | current Increment task attempt when applicable |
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
  `{"tests_total": 152, "tests_failed": 2, "tests_skipped": 0, "errors": [{"test": "...", "message": "..."}]}`, or
- through a JUnit XML report configured as `report: {format: junit, path: <glob>}`.

Counts are never guessed. Invalid result data is ignored with a warning. When a step fails
without structured errors, the summary includes `log_excerpt` (error-like lines, otherwise
the last lines) so relevant errors are never hidden. Read the full log only when the summary
is insufficient.

| Status | Meaning |
|---|---|
| `passed` | successful exit and complete configured test evidence |
| `failed` | unsuccessful exit or incomplete required report |
| `stale` | Increment target, configured procedure or plan identity changed during the run |
| `timeout` | exceeded `timeout_seconds`; the process group was terminated |
| `interrupted` | killed by a signal or interrupted |
| `not_executed` | skipped because an earlier step failed |
| `unavailable` | command not found or not executable |

## Evidence

Package evidence records the profile, step fingerprint and Git snapshot. Increment
evidence also records the commit, plan revision and applicable attempt. The assigned task
checks come from the prepared manifest. Integration uses the resolved integration or
closeout checks. Direct mode can select any configured profile.

A configured JUnit report in an Increment must be produced or refreshed by the current
step. Counts for executed, skipped and failed tests come from the report or the structured
result. A zero-test, skipped or failed report prevents the recorded step from passing.

The fingerprint includes the command, owner, required flag, timeout and report
configuration. A run with a different `--timeout` produces diagnostic evidence for
that effective timeout. Gates require the configured timeout. Rerun old evidence
entries without a profile and fingerprint before relying on them for a gate.
For matching evidence, the latest result determines whether the step passes.

Increment validation preserves stale logs with their original identity. A stale record
cannot satisfy a gate. Keep generated outputs Git-ignored so assigned checkouts remain
clean. Standalone keeps its snapshot exclusion setting and retains logs for a run that changes
the snapshot.

At closeout an evidence summary (`retention.evidence_dir/<exec>.json`) and logs according
to `retention.keep_logs` are retained before the package is removed.

## Examples of ordering

Ordering is project policy, not a framework rule.

Assign the smallest task checks that demonstrate the task's acceptance criteria.
Put the complete executable final checklist in the selected integration profile. Reference
those step names in the plan and list manual acceptance separately. The orchestrator can
start the single code review while final checks run.

Task proofs remain tied to the assigned attempt and commit. Integration runs without
`--step` reuse the latest compatible recorded result in the current plan revision.
A normal step can reuse evidence on an identical Git tree. For selective reuse across
changed trees, declare `inputs` as repository-relative Git pathspecs for **all** tracked inputs
including scripts, configuration, locks and source dependencies. With no `inputs`, a
changed tree requires a fresh run. Use `exact_commit: true` where the check depends on
the actual revision identity or another commit-dependent input. Explicit `--step` forces
that step to run. The latest compatible failure blocks the gate until corrected.
Store the original source identity and log of reused evidence.

Increment validation serializes runs in the same checkout and allows separate worktrees
to validate concurrently. For a procedure that uses a shared physical resource, configure its
stable ID under `validation.resources.<profile>.<step>`. For example, two Unity steps using the
same Editor can both specify `unity-editor:local` as their resource ID. Matching IDs share
one advisory lock across co-located checkouts for the same OS user.

Standalone validation shares the package lock with completion, acceptance and closeout.
Those transitions wait for an active Standalone run before evaluating its evidence.
