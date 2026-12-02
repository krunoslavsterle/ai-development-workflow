---
name: plan-increment
description: Plan one continuous increment from approved requirements without preparing a gated execution package.
---

# Plan an increment

Read the authoritative requirements, project rules and affected source. Record the goal, acceptance criteria, exclusions, security contracts, useful project skills, required checks and independent review expectations in the project's ordinary plan or provider. Order tasks by actual dependency; files and implementation steps are suggestions. Identify decisions that only the owner can make. Do not invent ambiguity to request approval again for work already authorized.

Select one writer and intended checkout for the whole increment, including fixes and CI. Record the starting Git SHA for context, not as permission to edit. No manifest, schema migration, registered session, state machine, per-task proof of validation or separate branch is required. Optional: `aidf init increment ID --title TITLE` creates only local notes. Existing provider records need not be duplicated. Hand the full approved scope to execute-increment once. The [legacy planning reference](../../../.ai-framework/docs/PLANNING.md) applies only to explicitly managed historical packages.
