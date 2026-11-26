---
name: implement-task
description: Implement a task or fix a review finding from an AIDF brief.
---

# Implement task

Use `.ai-framework/scripts/aidf` for validation. Confirm the brief matches the task. Read its specification and required context, and open optional context only to answer a concrete question. Follow any named project skill and project coding standards. Verify the relevant code before changing it.

Implement the acceptance criteria and required tests within scope. Report missing contracts, contradictions and out-of-scope issues in the result. Leave planning, execution transitions and Git history changes to the orchestrator or user.

For a fix in the same session, use the supplied finding IDs and review reference. For a replacement session, use the specification, relevant context and checkpoint in the brief. A validation finding can refer to a failed step or log. Report disputed findings with the violated or contradicted requirement.

Run assigned checks with `aidf run-validation <exec> <task> --step <name>`. Use the summary first and read the log when needed. Record the outcome, deviations, resolved findings and blockers in `result_ref` using `.ai-framework/templates/worker-result.md`.

Return a short YAML status:

```yaml
task: <task>
status: ready_for_review
result_ref: <result_ref>
```

Use `blocked` with a brief `blockers` list for a missing requirement, unavailable tool or unresolved issue.
