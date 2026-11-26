# <Task ID> — <Title>

<!-- One coherent, independently verifiable unit. Do not split per class/DTO/method.
Do not repeat shared context; reference it. Routing (worker, reviewer, context lists,
validation profile) is authoritative in manifest.yaml; restate only the justification. -->

## Identity

- Task: <T01> · Execution: <execution id> · Plan revision: <n>
- Source: <external task id / requirement IDs, or "local">

## Objective

<One or two sentences: the verifiable outcome.>

## Relevant inputs

- Required context: <context/shared.md, ...>
- Requirements: <IDs + the exact approved statements that matter>

## Existing implementation

- `<path>` — <what exists and must be reused or preserved>

## Required changes

1. <Change, location, contract it must satisfy>

## Technical contracts

- <Signature / data shape / behavior other tasks rely on>

## Scope boundaries

- Do not: <out-of-scope areas, refactors, files owned by other tasks>

## Acceptance criteria

- [ ] AC1: <observable, testable statement>

## Tests

- <Required tests: type, location, cases>

## Dependencies

- <Task IDs and what they provide, or "none">

## Worker assignment

- Worker / reasoning: <worker-strong / medium> — <justification based on whole-task complexity and cost of rework>
