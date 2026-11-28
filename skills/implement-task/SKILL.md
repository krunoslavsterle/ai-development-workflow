---
name: implement-task
description: Implement a task or fix a review finding from an AIDF brief.
---

# Implement task

Use `.ai-framework/scripts/aidf` for validation. Confirm the brief matches the task
and worktree. Read the full installed `.agents/skills/ponytail/SKILL.md` in that
worktree. Read the specification, required context, and project skills assigned
by the brief. Resolve project references in that worktree. Open optional context
from the brief only to answer a concrete question. Follow project coding
standards and verify the relevant code before changing it.

Implement the acceptance criteria and required tests within scope. Report missing contracts, contradictions and out-of-scope issues in the result. Leave planning, execution transitions and Git history changes to the orchestrator or user.

For a fix in the same session, use the supplied finding IDs and review reference. For a replacement session, use the specification, relevant context and checkpoint in the brief. A validation finding can refer to a failed step or log. Report disputed findings with the violated or contradicted requirement.

Run assigned checks as directed in the brief and coordinate recorded validation
with the orchestrator. Record actual checks, evidence, deviations, resolved
findings and blockers in `result_ref` using
`.ai-framework/templates/worker-result.md`. For a reserved attempt, copy the
brief's execution ID, plan revision and attempt ID with their original YAML
types. Record the task ID and the actual final worker commit when available.

Return a short YAML status:

```yaml
task: <task>
status: ready_for_review
result_ref: <result_ref>
```

Use `blocked` with a brief `blockers` list for a missing requirement, unavailable tool or unresolved issue.
