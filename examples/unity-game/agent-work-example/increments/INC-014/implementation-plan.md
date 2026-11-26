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

- `TowerUpgradeState { towerId, level }` is owned by `UpgradeService`; nothing else mutates it.
- Save format version increments from 3 to 4; version 3 saves load with level 1.

## Task index

| Task | Title | Workstream | Depends on | Worker / reasoning | Review |
|---|---|---|---|---|---|
| T01 | Upgrade model and rules | gameplay | - | worker-strong / medium | full |
| T02 | Persist upgrade state | persistence | T01 | worker-strong / high | strict |
| T03 | Upgrade icons | assets | - | asset-generator / medium | asset-reviewer |

## Validation strategy

- Per task: `unity` profile (worker compile, orchestrator EditMode tests); T03 `visual-assets`.
- Package: player build (closeout step), integration review of the save/upgrade contract.
- Acceptance: manual play-test checklist.
