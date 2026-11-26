---
name: execute-standalone
description: Coordinate one self-contained task with review and validation gates.
---

# Execute standalone

For a new task, run `aidf init standalone --title "<title>"` using `.ai-framework/scripts/aidf`. Fill the generated `task.md` with approved criteria and routing. Add required local context only when the task needs a separate file. Record `approval_ref` if `workflow.standalone_requires_approval` applies. Run `aidf prepare <id>`.

Use the execution loop in `../execute-increment/SKILL.md`. The task argument can be omitted for a one-task package. For sync, closeout and cleanup use `close-standalone`. A local task uses its package records. External sync applies only when the task has a source reference or pending sync.
