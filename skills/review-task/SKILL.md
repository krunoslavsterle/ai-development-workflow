---
name: review-task
description: Independent review procedure - full, delta, batch or integration review of a task against a fixed snapshot range, with stable finding IDs and a PASS/FAIL decision. Use when a review brief (review_id, review_ref, snapshots) is assigned.
---

# Review task

`aidf` = `.ai-framework/scripts/aidf`. The brief gives: task, review_id, review_type,
review_policy, specification, baseline_snapshot, reviewed_snapshot, diff_command,
changed_files, result_ref, review_ref, and for delta reviews previous_review_ref,
previous_blocking_findings and possibly disputed_findings.

## Scope

- Diff: run the brief's `diff_command` (add `-- <path>` to narrow). It covers modified,
  new and deleted files between the two snapshots without commits. Review nothing else
  unless a concrete finding requires reading surrounding code.
- Requirements: the task specification (acceptance criteria, contracts, scope boundaries)
  and its required context. The worker result explains intent; it is not evidence.
- If `aidf snapshot <exec> <task>` shows `changed_since_submit: true`, stop: return
  `status: failed` with blocker `snapshot changed`; do not review a moving target.

## Full review (first review, policy full)

Check: acceptance criteria one by one; technical contracts and invariants; architecture
boundaries and state ownership; correctness incl. error paths; required tests exist and
test the behaviour; regressions in callers of changed code.
`strict` policy: additionally check concurrency/lifecycle, failure and recovery paths,
security-relevant input handling and backward compatibility; read callers of every
changed public contract.

## Delta review

Check that each previous blocking finding is resolved, that the delta introduces no
regression, and nothing more. Expand to a full review only for a concrete reason (fix
touched other contracts, architecture changed, delta baseline unreliable) and record the
reason. Unresolved earlier findings keep their ids; new ones get `<review_id>-Fnn`.
Disputed findings: justify with a concrete consequence or withdraw them.

## Batch / integration review

Batch: one review over several small tasks; findings name their task. Integration: check
cross-task contracts and invariants listed in the plan/focus files only; do not repeat
task reviews.

## Findings

Blocking (FAIL): functional bug, security problem, violated requirement or contract,
missing mandatory test, relevant regression. Each needs: id, severity, path, symbol or
location, violated requirement/contract, actual consequence, required outcome.
Nonblocking: preferences, alternatives, speculative edge cases, unrelated existing
problems, optional improvements. Never escalate nonblocking items in later rounds.

## Output

1. Write the review to `review_ref` using `.ai-framework/templates/review-result.md`. Do
   not modify any other file. If writing is impossible, return the full review text.
2. Run build/tests only if the brief lists `reviewer_validation_steps`
   (`aidf run-validation <exec> <task> --step <name>`).
3. Return only:

```yaml
task: <task>
status: passed            # or failed
review_ref: <review_ref>
reviewed_snapshot: <reviewed_snapshot>
blocking_finding_ids: []
```
