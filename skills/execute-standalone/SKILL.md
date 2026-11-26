---
name: execute-standalone
description: Run a standalone task (refactor, complex bug fix, self-contained feature) that is not part of an increment - short local spec, one worker, independent review, validation, closeout. Use for "standalone task" requests or when a Direct Mode change grew too complex.
---

# Execute standalone task

`aidf` = `.ai-framework/scripts/aidf`. No increment manifest, no workstreams, no online task.
If you were not spawned as the `orchestrator` agent, read the `developer_instructions` in
`.codex/agents/orchestrator.toml` once and follow them.

## Create (skip if the user gave an existing id)

1. `aidf init standalone --title "<title>"` -> id and `task.md`.
2. Fill `task.md` (front matter = routing; body = objective, entry points, changes,
   acceptance criteria, tests). Add `context.md` only if the spec would otherwise get long;
   list it in `required_context`. Do targeted analysis only; for a complex task use the
   `planner` agent (plan-increment skill, standalone section) instead of planning yourself.
   Coming from Direct Mode: put what you already learned into `task.md`; do not repeat it.
3. Approval only if `workflow.standalone_requires_approval` (set `approval_ref`).
4. `aidf validate <id>` then `aidf prepare <id>` and `aidf package <id> start`.

## Execute

Use the same loop, delegation rules and failure table as the execute-increment skill
(`.agents/skills/execute-increment/SKILL.md`, sections Loop, Delegation, Failures); the task
argument may be omitted because the package has exactly one task. Result file:
`execution/result.md`; reviews: `execution/reviews/R<nn>.md`.

## Finish

When `aidf next <id>` reports the package gates, continue with the close-standalone skill.
