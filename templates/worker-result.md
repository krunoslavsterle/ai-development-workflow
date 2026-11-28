---
execution_id: "<execution ID>"
plan_revision: "<plan revision from the brief, preserve its type>"
task_id: "<task ID>"
attempt_id: 0
worker_commit: "<final worker commit>"
---

# Worker result — <Task ID>

Write this summary to the brief's `result_ref`. For a reserved attempt, replace
all front matter values with the supplied identity and the actual committed SHA.
For a brief without an attempt, omit the front matter and follow the brief's
result instructions. Refer to the diff, tests or validation logs when the reviewer
needs details.

- Acceptance criteria — <outcome by criterion ID and any useful evidence references>
- Commit — <starting SHA, final SHA and changed paths>
- Checks — <commands, exit codes, test counts, skips and evidence references>
- Deviations — <what differs and why>
- Findings resolved — <finding ID and fix, when applicable>
- Blocker — <missing input or failed step reference and next action, when applicable>
