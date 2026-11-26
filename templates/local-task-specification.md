# <Task ID> — <Title>

<!-- Execution-ready task specification exported into the package (tasks/<id>.md) after
approval. It is the worker's primary input: complete, exact and short. It is derived
from approved sources and is not itself a new source of requirements. -->

## Task identity

- Task: <T01> · Workstream: <core>
- Execution: <execution id> · Plan revision: <n> · Base commit: <sha>
- Source references: <external task id/revision, requirement IDs/revisions>

## Approved requirements

- <REQ-ID>: <exact approved statement relevant to this task>

## Acceptance criteria

- [ ] AC1: <exact, observable criterion>

## Required context

- <context/shared.md> — <what to take from it>

## Optional context

- <context/other.md> — load only if <condition>

## Code entry points

- `<path>` `<symbol>` — <start here because ...>

## Implementation instructions

1. <Step with the contract it must satisfy>

## Scope boundaries

- In scope: <...>
- Out of scope: <...> (report, do not change)

## Validation

- Worker runs: <steps from the task's validation profile, e.g. build>
- Others run: <orchestrator/reviewer/closeout steps>
- Required tests: <...>

## Expected result

- Result file: execution/results/<T01>.md (template: worker-result.md)
- Return to orchestrator: the short YAML status block only.
