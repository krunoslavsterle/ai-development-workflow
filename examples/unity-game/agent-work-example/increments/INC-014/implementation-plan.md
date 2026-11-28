# Tower upgrade system — Implementation Overview (illustrative)

## Identity and approval

| Field | Value |
|---|---|
| Execution ID | INC-014 |
| Source increment | INC-014 (salt.md), REQ-31@r4, REQ-32@r1 |
| Plan revision | 2 |
| Approval | product owner, plan review comment (r2) |

## Objectives

- Players upgrade towers up to level 3 (REQ-31); upgrades survive save/load (REQ-32).

## Scope

- In: upgrade rules, persistence, icons. Out: balancing values (owned by design data).

## Shared contracts and invariants

- Shared upgrade contract in [context/shared.md](context/shared.md).
- Save compatibility in [context/persistence.md](context/persistence.md).

## Task index

- [T01](tasks/T01.md) — Upgrade model and rules
- [T02](tasks/T02.md) — Persist upgrade state
- [T03](tasks/T03.md) — Upgrade icons

## Validation strategy

- T01 and T03 can run concurrently. Reserve T02 after T01 integrates so persistence uses the integrated upgrade contract.
- Compile and asset import checks run in their worker checkouts. The candidate runs EditMode tests and the player build before integration review.
- The independent asset reviewer applies the art rules and reviews the combined save/upgrade contract.
- Acceptance: manual play-test checklist.
