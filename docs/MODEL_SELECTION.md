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
Record the justification for non-default profiles in the task plan.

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

`aidf` resolves each assignment to spawn parameters (`agent_type`, `model`,
`reasoning_effort`, `fork_turns: none`); `aidf model <agent> --reasoning <level>` shows the
result. The orchestrator passes them to `spawn_agent`, which makes the selection effective
(precedence in Codex: agent file model > spawn parameters > `agents.default_subagent_*` >
parent model).

- No `model` for an agent: the runtime default subagent/parent model is used and `aidf`
  says so in `notes`. Projects that want separate models must map them.
- `reasoning` lists supported levels. A requested level that is not listed triggers
  `fallback`: `escalate` uses the next higher supported level, `parent` inherits the
  runtime default, `block` refuses (re-plan or change the mapping).
- Record the actual model with `aidf session ... --model`. `aidf metrics` compares it with
  the model seen in Codex logs and reports mismatches.

The main session (planner or orchestrator) runs on the model the user starts Codex with,
e.g. `codex -m <model> -c model_reasoning_effort="low"` for an economical orchestrator.

## Escalation

`aidf task <exec> <task> escalate --worker worker-strong [--reasoning high] --reason ...`
switches the assignment for the remaining attempts, clears the worker session and writes a
checkpoint. Retry budget and attempt counters are kept.
