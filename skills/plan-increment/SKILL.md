---
name: plan-increment
description: Plan an approved increment (or a complex standalone task) and export a validated execution package. Use when asked to plan an increment, break work into tasks, or re-plan after a missing contract. Not for implementing code.
---

# Plan increment

`aidf` means `.ai-framework/scripts/aidf`. Templates: `.ai-framework/templates/`.
Details of every artifact: `.ai-framework/docs/PLANNING.md` (read the sections you need).

## 1. Inputs (knowledge first)

1. `aidf config validate` (stop on errors). Read `documentation`, `architecture` and
   `instructions` entries from `.ai-framework/project.yaml`.
2. Requirements: local provider -> the increment/task files under the configured paths;
   external provider -> follow `.ai-framework/docs/DOCUMENTATION_PROVIDERS.md` (approved
   records only; keep source IDs and revisions). Provider unavailable -> stop and report;
   never reconstruct requirements from memory.
3. Architecture: the system map, then only the system documents and ADRs the scope touches.
4. Code: verify only what the plan depends on (entry points, contracts, state owners,
   test patterns). No repository-wide exploration.

## 2. Package skeleton

`aidf init increment <increment-id> --title "<title>"` (add `--small` for a single
`context.md`). It records the verified Git baseline and creates the plan, context and
manifest from templates. A complex standalone task uses `aidf init standalone --title ...`
and only `task.md` (+ optional `context.md`).

## 3. Write the plan

- `implementation-plan.md` (template `implementation-overview.md`): objectives, scope,
  design preflight, ownership, shared contracts/invariants, task index, workstreams,
  model profiles, validation strategy, open decisions.
- Context (template `implementation-context.md`): your analysis, once. Split into
  `context/shared.md` + `context/<subsystem>.md` when tasks need different subsets.
- `tasks/<id>.md` (template `task-implementation-plan.md` or, for exported external plans,
  `local-task-specification.md`): one coherent, independently verifiable unit per task.
  Never one task per class/DTO/method/test. Split only for unrelated responsibilities,
  natural verifiable stages or unreviewable size.
- `manifest.yaml`: ids, `depends_on`, workstreams, worker + reasoning, reviewer, review
  policy, validation profile, `required_context` (must read) / `optional_context`
  (read when needed). Project files are referenced as `project:<path>`.
- Profiles: `.ai-framework/docs/MODEL_SELECTION.md`. Choose by whole-task complexity and
  cost of rework, not by code size. Project extension agents
  (`agents.extensions`) are valid workers/reviewers.

## 4. Validate and approve

1. `aidf validate <id>`; fix every error. Warnings need a decision.
2. Present the overview to the approver (short: scope, tasks, profiles, open decisions).
   Approval follows the project rules; never self-approve.
3. Record the approval in `manifest.yaml` `source.approval_ref` (who/where/when).
4. `aidf prepare <id>` creates the execution state. The package is derived working
   content; the approved sources stay authoritative.

## 5. Plan revisions

Change only affected files, increment `source.plan_revision`, obtain approval, then
`aidf prepare <id> --refresh`. The helper reopens tasks whose specification changed and
never resets retry budgets.

Return to the caller: execution id, package path, task count, open decisions. Nothing else.
