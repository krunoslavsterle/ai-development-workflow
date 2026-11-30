---
execution_id: "<execution_id>"
plan_revision: "<plan_revision>"
review_id: "<review_id>"
base_commit: "<base_commit>"
base_tree: "<base_tree>"
target_commit: "<target_commit>"
target_tree: "<target_tree>"
session_id: "<registered_session_id>"
verdict: "<APPROVED or BLOCKED>"
findings: []
resolutions: {}
---
# Review <review_id>

Copy the front matter identity from the registered review brief. The orchestrator saves the decision against this exact candidate.

For each finding use the following fields in `findings`.

```yaml
- id: "IR01-F01"
  severity: major
  task_id: A
  location: "src/a.txt"
  scenario: "Retry the operation after saving the first result."
  consequence: "The retry discards the saved result."
  expected: "Both results remain available after the retry."
  verification: test
  checks: [test]
  evidence: []
```

Use `verification: procedure` for direct procedural proof or `verification: evidence` for missing results from named required integration checks. Keep `resolutions` empty for the single review. The orchestrator records verified repairs and withdrawals separately.

## Standalone front matter

Use this front matter for a Standalone artifact.

```yaml
---
execution_id: "<execution_id>"
review_id: "<review_id>"
tasks: ["<task_id>"]
reviewed_snapshot: "<reviewed_snapshot>"
verdict: "<PASS or FAIL>"
blocking_finding_ids: []
---
```

Describe the location, violated contract, concrete consequence and expected outcome for each blocking finding. Record the delta expansion reason when applicable.
