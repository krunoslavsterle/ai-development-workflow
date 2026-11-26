---
name: implement-task
description: Worker procedure for implementing an assigned framework task or resolving review findings - verify identity, load required context, inspect code narrowly, implement, test, validate, write the result. Use when a brief with execution id and task id is assigned.
---

# Implement task

`aidf` = `.ai-framework/scripts/aidf`. Inputs come from the brief you received
(execution id, task id, specification, required/optional context, result_ref,
worker_validation_steps, optional skill and scope).

## Initial implementation

1. Identity: the specification's task id and execution id match the brief. Otherwise stop
   (`status: blocked`).
2. Read the specification and every `required_context` file. Read `optional_context` only
   when a concrete question needs it. If the brief names a project skill, use it.
   Do not open other tasks, other packages or the rest of `.agent-work/`.
3. Inspect only the code named in the specification/context plus what a change directly
   touches. Verify that the current code matches the context before relying on it.
4. Implement within scope. Follow the project's coding standards and existing patterns.
   Problems outside scope: note them in the result; do not fix them.
5. Write or update the tests the specification requires.
6. Run each `worker_validation_steps` step: `aidf run-validation <exec> <task> --step <name>`.
   Fix failures you caused. Read the full log only if the summary is insufficient.
   An environment failure is a blocker, not something to work around.
7. Write the result file (`result_ref`) using `.ai-framework/templates/worker-result.md`.
8. Return only:

```yaml
task: <task>
status: ready_for_review   # or blocked
result_ref: <result_ref>
build: <passed|failed|not_run>
blockers: []               # short strings; details are in the result file
```

The orchestrator submits the task and binds it to a snapshot; do not run state
transitions yourself.

## Fix request

A fix message names finding ids and a review file. Read only those findings (and the
code they point to). Resolve each one; keep unrelated code unchanged. Re-run the worker
validation steps, update the result file (section "Findings resolved"), return the same
YAML block. If a finding is wrong or contradicts the specification, say so in the result
and in `blockers` instead of implementing something incorrect.

## Stop and report (status: blocked)

Ambiguous or contradictory specification, missing technical contract, required change
outside scope, unavailable tooling. State what is missing and the next action needed.
Never invent requirements, results or validation output.
