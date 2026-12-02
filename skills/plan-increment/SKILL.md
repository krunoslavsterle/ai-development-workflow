---
name: plan-increment
description: Plan one continuous increment from approved requirements without preparing a gated execution package.
---

# Plan an increment

Resolve the requested increment in the authoritative source named by the project's rules before searching repository content. A bare number such as `5.1` in a `plan-increment` request is an increment label: look it up in the configured provider (or the project index for a local provider), including the project's zero-padded spelling where applicable. Do not match unrelated numbered headings. If there is no unique match or the provider cannot be read, report the lookup result and ask only for the increment link or ID. Then read the authoritative requirements, project rules and affected source. Record the goal, acceptance criteria, exclusions, security contracts, useful project skills, required checks and independent review expectations in the project's ordinary plan or provider. Order tasks by actual dependency; files and implementation steps are suggestions. Identify decisions that only the owner can make. Do not invent ambiguity to request approval again for work already authorized.

Planning runs directly in the current session with the user's selected model; do not delegate or create or switch branches or worktrees. The user selects the session, model and checkout for implementation. Record the starting Git SHA for context, not as permission to edit. No manifest, schema migration, registered session, state machine, per-task proof of validation or separate branch is required. Optional: `aidf init increment ID --title TITLE` creates only local notes. Existing provider records need not be duplicated. Give the user the plan revision reference for manual invocation of `execute-increment` after authorization. Do not start implementation or review automatically. The [legacy planning reference](../../../.ai-framework/docs/PLANNING.md) applies only to explicitly managed historical packages.
