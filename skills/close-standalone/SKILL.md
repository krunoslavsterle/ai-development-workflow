---
name: close-standalone
description: Close out a finished standalone task - verify gates and acceptance, optional status sync, minimal architecture update, evidence/metrics retention, cleanup. Use after a standalone task passes review and validation.
---

# Close standalone task

`aidf` = `.ai-framework/scripts/aidf`. Same principles as close-increment, minimum paperwork.

1. `aidf status <id>`: the task is `completed`.
2. If `workflow.require_manual_acceptance`: `aidf package <id> await-acceptance`, ask the
   user, then `aidf package <id> accept --ref "<who/where>"`. Otherwise skip.
3. Sync only if the task came from an external provider (`source_ref`) or `aidf sync`
   items exist; never create online records for a local task.
4. Update an architecture document only if the change altered documented architecture.
5. `aidf closeout <id> --architecture updated|unchanged`, close listed sessions, then
   `aidf cleanup <id>`.
6. Report in three lines: outcome, evidence/metrics refs, follow-ups for the user.
