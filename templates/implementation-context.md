# {{TITLE}} — Implementation Context

<!-- Planner's reusable analysis so workers and reviewers do not repeat it. Reference code,
do not copy it. Mark clearly what EXISTS versus what is PLANNED. Workers still verify
current code before changing it. Split into context/<subsystem>.md for larger increments. -->

## Git baseline

- Base commit: {{BASE_COMMIT}}
- Source references: <requirement/task IDs and revisions; architecture docs read>

## Existing architecture

<2-6 bullets: relevant systems, state ownership, lifecycle.>

## Relevant code map

| Path / symbol | Responsibility | Why relevant |
|---|---|---|
| `<src/path/File.ext>` `<Type.Method>` | <what it does> | <how the tasks touch or depend on it> |

## Integration points

- <caller -> callee / event / persistence boundary>

## Existing patterns

- Implementation: <pattern to follow, with one example path>
- Testing: <test location, framework, naming, fixture pattern>

## Known constraints

- <approved constraint or ADR, with reference>

## Risks

- <risk -> what the worker must check>
