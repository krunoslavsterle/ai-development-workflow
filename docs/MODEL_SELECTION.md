# Model selection

How the planner chooses worker/reviewer profiles and how logical profiles map to real
models. Readers: planner (selection), orchestrator (fallback). Workers do not need this.

## Choose by whole-task complexity

Assess the task as a unit, not per class or by lines of code:

- architectural complexity
- implementation complexity
- integration complexity
- clarity of the specification
- consequences of failure
- expected rework

Optimize the total cost until an accepted result, including failed attempts and review
cycles. A cheaper model that needs two fix rounds is usually more expensive than a capable
model that passes the first review. Do not force weak models because of unit price.

New project configurations give both built-in workers the same model. Pick a profile for each workstream or standalone task. The project sets its initial reasoning:

| Worker | Initial assignment | Execution escalation |
|---|---|---|
| worker-weak | gpt-6.2-sol, low | hand over to worker-strong |
| worker-strong | gpt-6.2-sol, medium | high with a recorded reason |

The planner uses a capable model with reasoning matched to the increment's complexity.
Explain non-default assignments in the overview when they need an approval decision.

## Mapping logical profiles to real models

The stock definitions leave model and effort unset so the project can select them
at dispatch through its profile mapping:

```yaml
models:
  default_worker: worker-strong
  default_reasoning: medium
  default_reviewer_reasoning: high
  fallback: escalate            # escalate | block | parent
  profiles:
    worker-weak:   { model: gpt-6.2-sol, plan_reasoning: low }
    worker-strong: { model: gpt-6.2-sol, plan_reasoning: high }
    reviewer:      { model: gpt-6.2-sol, reasoning: [high] }
```

`aidf model <agent> --reasoning <level>` shows the resolved role, model, reasoning
and fresh-context request. Map those fields to the parameters your harness exposes.
Codex agent files can lock a model or effort, and the helper reports conflicts with
the assignment for existing Codex profiles. Pi resolves its native defaults and
overrides in `pi-subagents`. Confirm the effective assignment when registering the session.
If a project defines the same extension role in both harnesses, use compatible
settings with the shared AIDF profile. The helper still checks any Codex file lock
for that role, and an Increment receipt rejects an actual model or effort that
differs from an explicit reserved assignment.

- No `model` for an agent: the runtime default subagent/parent model is used and `aidf`
  says so in `notes`. Projects that want separate models must map them.
- A fixed worker uses `plan_reasoning` and optionally one higher `escalation_reasoning`. The draft validator and preparation reject a conflicting plan assignment. Reviewers and legacy profiles can use `reasoning` to list supported levels.
- Updates preserve existing project configuration. To adopt fixed workers, replace the worker profiles as shown above and remove conflicting worker reasoning overrides when revising drafts. Existing projects using the legacy syntax retain their routing behavior.
- For legacy profiles, a requested level that is not listed triggers
  `fallback`: `escalate` uses the next higher supported level, `parent` inherits the
  runtime default, `block` refuses (re-plan or change the mapping).
- Record the runtime-reported model and reasoning with `aidf session ... --model`
  and `--reasoning`. The requested assignment is stored separately. When a
  runtime field is unavailable, leave it unset.

The main session orchestrates planning and execution. Set its startup model and effort
in the harness's project settings or at startup. Older projects may remove the obsolete
`models.profiles.orchestrator` entry.

## Escalation

`aidf task <exec> <task> escalate --worker worker-strong [--reasoning high] --reason ...`
switches the assignment for the remaining attempts, clears the worker session and writes a
checkpoint. Retry budget and attempt counters are kept.


For Increment execution, the reservation records the effective worker profile.
Supply the confirmed model and reasoning with the worker's session registration.
The helper rejects receipts that differ from an explicit profile. Request
an idle session only when the runtime can confirm its identity, accept the
assigned checkout, and preserve the compatible context.
