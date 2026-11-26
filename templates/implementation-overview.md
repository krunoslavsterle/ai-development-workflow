# {{TITLE}} — Implementation Overview

<!-- Global plan of one increment. Write facts and decisions, not prose. Omit sections that do
not apply, but never omit identity, approval, task index or validation strategy. Task-level
detail belongs in tasks/<id>.md; reusable analysis belongs in context files. -->

## Identity and approval

| Field | Value |
|---|---|
| Execution ID | {{EXECUTION_ID}} |
| Source increment | <provider id and revision> |
| Plan revision | 1 |
| Framework version | {{FRAMEWORK_VERSION}} |
| Git baseline | {{BASE_COMMIT}} |
| Approval | <pending / reference> |

## Objectives

- <Outcome the increment must deliver, traceable to an approved requirement ID>

## Scope

- In scope: <...>
- Out of scope: <...>

## Existing state

<What exists today and what is reused. Cite paths; details go to the context file.>

## Design preflight

- Assumptions verified in code: <...>
- Approved constraints: <...>
- Risks: <risk -> mitigation>

## Architecture and ownership

| Responsibility | Owner (system/component) | Notes |
|---|---|---|
| <state/lifecycle/data> | <component> | <new / existing> |

## Shared contracts and invariants

- Contract: <interface/data shape/event and its producer -> consumers>
- Invariant: <rule every task must preserve>

## Task index

| Task | Title | Workstream | Depends on | Worker / reasoning | Review |
|---|---|---|---|---|---|
| T01 | <title> | core | - | worker-strong / medium | full |

## Workstreams and model profiles

| Workstream | Shared context | Worker / reasoning | Justification |
|---|---|---|---|
| core | context/shared.md | worker-strong / medium | <why this profile minimizes total cost to an accepted result> |

## Validation strategy

- Per task: <profile and owners, from project configuration>
- Integration: <integration profile / focused integration review, if any>
- Manual verification and acceptance: <...>

## Open decisions and blockers

- <Decision needed, owner. Unapproved product decisions are not made by the planner.>

## Closeout

- Architecture documents expected to change: <paths or "none">
- Documentation synchronization: <provider records to update>
