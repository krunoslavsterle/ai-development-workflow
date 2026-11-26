---
name: review-task
description: Independently review an AIDF task, batch or integration snapshot and record the verdict.
---

# Review task

Use the brief's `diff_command`, scope and snapshot. If the working tree has moved, report it for resubmission. Read additional code only when needed to verify a contract, caller or finding.

- **Full** — review the specification and listed `required_context`. Check acceptance criteria, contracts, errors, regressions and required tests. For `strict`, also check lifecycle, concurrency, recovery, compatibility and affected callers.
- **Delta** — start with the delta diff and previous blocking or disputed findings. Resolve, justify or withdraw those findings and check for regressions. Expand only when there is a concrete reason, and record it.
- **Batch** — apply each task's brief. Write one review and name the affected task for each finding.
- **Integration** — check cross-task contracts in the plan and focus files.

Use `.ai-framework/scripts/aidf` for evidence. Run validation only for listed `reviewer_validation_steps` via `aidf run-validation <exec> <task> --step <name>`.

Write `review_ref` with `.ai-framework/templates/review-result.md`. Copy `review_metadata` into the front matter and set `verdict` and `blocking_finding_ids`. FAIL requires at least one blocking finding. Preserve unresolved IDs and use `<review_id>-Fnn` for new ones. For each blocker give the location, violated contract, consequence and required outcome. Record preferences and speculative issues separately.

After writing, return the status, `review_ref`, reviewed snapshot and blocking IDs. If you cannot write the file, return the complete Markdown document with its front matter for the orchestrator to save verbatim.
