---
execution_id: "<execution_id>"
review_id: "<review_id>"
tasks: ["<task_id>"]  # list every batch member, or use the scalar "integration"
reviewed_snapshot: "<reviewed_snapshot>"
verdict: "<PASS or FAIL>"
blocking_finding_ids: []  # empty for PASS, at least one ID for FAIL
---
# Review <review_id> — <scope>

<!-- Written by the reviewer to the review_ref given by `aidf task ... review-start`.
Blocking findings need every field. Unresolved earlier findings keep their original IDs. -->

- Review type — <full, delta, batch or integration>
- Baseline snapshot: <base>
- Scope expansion reason: <only for a delta review that looked beyond the delta, else omit>

## Blocking findings

### <R01-F01> — <short title>

- Severity: <critical | major>
- Location: `<path>` `<symbol or line>`
- Violates: <AC / requirement / contract / invariant>
- Consequence: <actual, concrete effect>
- Required outcome: <what must be true after the fix (not how to code it)>

## Resolved findings

- <R00-F00>: resolved at <snapshot> — <one line>

## Nonblocking findings

- <N1>: <optional improvement; no action required>

## Acceptance criteria

- AC1: <met | not met (finding id)>
