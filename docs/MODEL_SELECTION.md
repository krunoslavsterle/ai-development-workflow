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

| Profile | Use |
|---|---|
| weak / low | orchestration and administrative work |
| weak / medium | predictable implementation with known patterns |
| weak / high | well-defined but demanding work, when justified |
| strong / medium | default for substantial implementation |
| strong / high | complex systems and integration (state, lifecycle, persistence, cross-system) |
| strong / xhigh | exceptional escalation, if the model supports it |
| reviewer / medium | standard review |
| reviewer / high | complex or critical systems; default for `strict` |

The planner uses a capable model with reasoning matched to the increment's complexity.
Explain non-default assignments in the overview when they need an approval decision.

## Mapping logical profiles to real models

Generic agent files deliberately lock no model (a `model` in a Codex agent file cannot be
overridden at spawn). The project maps agents to models:

```yaml
models:
  default_worker: worker-strong
  default_reasoning: medium
  default_reviewer_reasoning: medium
  fallback: escalate            # escalate | block | parent
  profiles:
    worker-weak:   { model: <smaller-model>, reasoning: [low, medium, high] }
    worker-strong: { model: <capable-model>, reasoning: [medium, high, xhigh] }
    reviewer:      { model: <capable-model>, reasoning: [medium, high] }
```

`aidf model <agent> --reasoning <level>` shows the resolved role, model, reasoning
and fresh-context request. Translate those fields to the parameters your spawn
tool actually exposes. If a project agent file locks the model or reasoning to
a value that conflicts with the assignment, resolve the reported conflict before
spawning. The generic agent files leave both settings open.

- No `model` for an agent: the runtime default subagent/parent model is used and `aidf`
  says so in `notes`. Projects that want separate models must map them.
- `reasoning` lists supported levels. A requested level that is not listed triggers
  `fallback`: `escalate` uses the next higher supported level, `parent` inherits the
  runtime default, `block` refuses (re-plan or change the mapping).
- Record the runtime-reported model and reasoning with `aidf session ... --model`
  and `--reasoning`. The requested assignment is stored separately. When a
  runtime field is unavailable, leave it unset.

The main session orchestrates planning and execution through the two increment skills. Older projects may remove the obsolete models.profiles.orchestrator entry. The updater preserves project-owned configuration. Set its startup model and effort in the trusted project’s .codex/config.toml or when starting Codex,
e.g. `codex -m <model> -c model_reasoning_effort="low"` for an economical orchestrator.

## Escalation

`aidf task <exec> <task> escalate --worker worker-strong [--reasoning high] --reason ...`
switches the assignment for the remaining attempts, clears the worker session and writes a
checkpoint. Retry budget and attempt counters are kept.
